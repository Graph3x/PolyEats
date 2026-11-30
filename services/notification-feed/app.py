import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Annotated, Any
from urllib.parse import quote

import aio_pika
import redis.asyncio as redis
import requests
import uvicorn
from aio_pika.abc import AbstractIncomingMessage
from auth import Caller, verify
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from opentelemetry import trace

TTL = 7 * 24 * 60 * 60
TIMEOUT = (2, 5)
ACCOUNT_URL = os.environ["ACCOUNT_URL"]
NOTIFY_URL = os.environ["NOTIFY_URL"]
EVENTS = "events"
QUEUE = "notification-feed"
BINDINGS = ("order.*", "courier.assigned")
QUEUE_ARGUMENTS = {"x-queue-type": "quorum", "x-delivery-limit": 5}
PREFETCH = 10
ROUTING_KEY = "messaging.rabbitmq.destination.routing_key"

store = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
log = logging.getLogger("notification-feed")


class Dropped(Exception):
    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    connection = await aio_pika.connect_robust(os.environ["AMQP_URL"])
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=PREFETCH)
    events = await channel.declare_exchange(
        EVENTS, aio_pika.ExchangeType.TOPIC, durable=True
    )
    queue = await channel.declare_queue(
        QUEUE, durable=True, arguments=QUEUE_ARGUMENTS
    )
    for key in BINDINGS:
        await queue.bind(events, key)
    await queue.consume(deliver)
    yield
    await connection.close()


app = FastAPI(lifespan=lifespan)


def require_owner(caller: Caller, account_id: str) -> None:
    if caller.subject != account_id:
        raise HTTPException(403)


def text(event: dict[str, Any], field: str) -> str:
    value = event.get(field)
    if not isinstance(value, str) or not value:
        raise Dropped(f"missing {field}")
    return value


def parse(body: bytes) -> dict[str, Any]:
    try:
        event = json.loads(body)
    except ValueError as e:
        raise Dropped("malformed body") from e
    if not isinstance(event, dict):
        raise Dropped("malformed body")
    text(event, "order_id")
    return event


async def push(account_id: str, key: str, event: dict[str, Any]) -> None:
    email = await store.get(f"email:{account_id}")
    message = {
        "recipient": email or account_id,
        "channel": "email" if email else "push",
        "body": f"{key} {event['order_id']}",
    }
    response = await asyncio.to_thread(
        requests.post, f"{NOTIFY_URL}/messages", json=message, timeout=TIMEOUT
    )
    if 400 <= response.status_code < 500:
        raise Dropped(f"provider rejected with {response.status_code}")
    response.raise_for_status()


async def notify(account_id: str, key: str, event: dict[str, Any]) -> None:
    feed, field = f"feed:{account_id}", f"{key}:{event['order_id']}"
    if await store.hexists(feed, field):
        return
    await push(account_id, key, event)
    entry = event | {"key": key, "received_at": time.time()}
    await store.hset(feed, field, json.dumps(entry))
    await store.expire(feed, TTL)


async def assigned(event: dict[str, Any]) -> None:
    order = f"order:{event['order_id']}"
    courier = text(event, "courier_id")
    await store.hset(order, "courier_id", courier)
    await store.expire(order, TTL)
    await notify(courier, "courier.assigned", event)
    ready = await store.hget(order, "ready")
    if ready:
        await notify(courier, "order.ready", json.loads(ready))


async def changed(key: str, event: dict[str, Any]) -> None:
    customer, restaurant = text(event, "account_id"), text(event, "restaurant_id")
    courier = None
    if key == "order.ready":
        order = f"order:{event['order_id']}"
        await store.hset(order, "ready", json.dumps(event))
        await store.expire(order, TTL)
        courier = await store.hget(order, "courier_id")
    await notify(customer, key, event)
    if key == "order.placed":
        await notify(restaurant, key, event)
    if courier:
        await notify(courier, key, event)


async def deliver(message: AbstractIncomingMessage) -> None:
    key = message.routing_key or ""
    # The instrumentation records only the exchange; observe.py needs the key.
    trace.get_current_span().set_attribute(ROUTING_KEY, key)
    try:
        event = parse(message.body)
        if key == "courier.assigned":
            await assigned(event)
        else:
            await changed(key, event)
    except Dropped as e:
        log.warning("dropped %s: %s", key, e)
    except Exception:
        log.exception("failed %s", key)
        return await message.nack(requeue=True)
    await message.ack()


@app.exception_handler(requests.HTTPError)
def dependency_rejected(request: Request, e: requests.HTTPError):
    return Response(status_code=422 if e.response.status_code == 404 else 502)


@app.exception_handler(requests.Timeout)
def dependency_timed_out(request: Request, e: requests.Timeout):
    return Response(status_code=504)


@app.exception_handler(requests.RequestException)
def dependency_failed(request: Request, e: requests.RequestException):
    return Response(status_code=502)


@app.get("/health")
def health():
    return Response(status_code=200)


@app.get("/feeds/{account_id}")
async def get_feed(account_id: str, caller: Annotated[Caller, Depends(verify)]):
    require_owner(caller, account_id)
    stored = await store.hgetall(f"feed:{account_id}")
    entries = [json.loads(entry) for entry in stored.values()]
    return sorted(entries, key=lambda entry: entry["received_at"])


@app.put("/feeds/{account_id}/email")
async def subscribe_email(
    account_id: str, caller: Annotated[Caller, Depends(verify)]
):
    require_owner(caller, account_id)
    response = await asyncio.to_thread(
        requests.get,
        f"{ACCOUNT_URL}/accounts/{quote(account_id, safe='')}",
        headers={"Authorization": f"Bearer {caller.token}"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    await store.set(f"email:{account_id}", response.json()["email"])
    return Response(status_code=204)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
