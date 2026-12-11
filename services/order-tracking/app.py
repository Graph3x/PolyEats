import contextvars
import json
import logging
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any

import aio_pika
import courier_location_pb2
import courier_location_pb2_grpc
import eta_pb2
import eta_pb2_grpc
import geocoding_pb2
import geocoding_pb2_grpc
import grpc
import uvicorn
from aio_pika.abc import AbstractIncomingMessage
from auth import Caller, verify
from clients import grpc_channel
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from opentelemetry import trace

TIMEOUT = 5.0
EVENTS = "events"
BINDINGS = ("order.*", "courier.assigned")
ROUTING_KEY = "messaging.rabbitmq.destination.routing_key"

FINISHED = ("delivered", "cancelled")

geocoding = geocoding_pb2_grpc.GeocodingStub(grpc_channel(os.environ["GEOCODING_ADDR"]))
eta = eta_pb2_grpc.EtaStub(grpc_channel(os.environ["ETA_ADDR"]))
courier_location_addr = os.environ["COURIER_LOCATION_ADDR"]
log = logging.getLogger("order-tracking")

lock = threading.Lock()
orders: dict[str, dict[str, Any]] = {}
watches: dict[str, grpc.Channel] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    connection = await aio_pika.connect_robust(os.environ["AMQP_URL"])
    channel = await connection.channel()
    events = await channel.declare_exchange(
        EVENTS, aio_pika.ExchangeType.TOPIC, durable=True
    )
    # Each instance gets its own queue, so every instance sees every event.
    queue = await channel.declare_queue(exclusive=True)
    for binding in BINDINGS:
        await queue.bind(events, binding)
    await queue.consume(deliver, no_ack=True)
    yield
    await connection.close()


app = FastAPI(lifespan=lifespan)


async def deliver(message: AbstractIncomingMessage) -> None:
    key = message.routing_key or ""
    # The instrumentation records only the exchange; observe.py needs the key.
    trace.get_current_span().set_attribute(ROUTING_KEY, key)
    try:
        event = json.loads(message.body)
        if key == "courier.assigned":
            update = {"courier_id": event["courier_id"]}
        else:
            update = {
                "account_id": event["account_id"],
                "restaurant_id": event["restaurant_id"],
                "status": key.removeprefix("order."),
            }
        if key == "order.accepted":
            update["pickup_at"] = int(
                datetime.fromisoformat(event["pickup_at"]).timestamp()
            )
    except (ValueError, KeyError, TypeError) as e:
        log.warning("dropped %s: %r", key, e)
        return

    with lock:
        orders.setdefault(event["order_id"], {"pickup_at": 0}).update(update)
        finished = update.get("status") in FINISHED
        channel = watches.pop(event["order_id"], None) if finished else None
    if channel:
        channel.close()


def follow(
    order_id: str,
    channel: grpc.Channel,
    request: courier_location_pb2.WatchRequest,
    metadata: list,
) -> None:
    stub = courier_location_pb2_grpc.CourierLocationStub(channel)
    try:
        for position in stub.Watch(request, metadata=metadata):
            with lock:
                orders[order_id]["position"] = (position.lat, position.lon)
    except grpc.RpcError as e:
        if e.code() != grpc.StatusCode.CANCELLED:
            log.warning("watch for %s ended: %r", order_id, e)
    finally:
        with lock:
            if watches.get(order_id) is channel:
                del watches[order_id]
        channel.close()


def watch(order_id: str, courier_id: str, metadata: list) -> None:
    channel = grpc_channel(courier_location_addr)
    watches[order_id] = channel
    request = courier_location_pb2.WatchRequest(courier_id=courier_id)
    # The instrumented stream starts its span on first read, so the thread needs the request's context.
    context = contextvars.copy_context()
    threading.Thread(
        target=context.run,
        args=(follow, order_id, channel, request, metadata),
        daemon=True,
    ).start()


@app.get("/health")
def health():
    return Response(status_code=200)


@app.exception_handler(grpc.RpcError)
def upstream_failed(request: Request, e: grpc.RpcError):
    timed_out = e.code() == grpc.StatusCode.DEADLINE_EXCEEDED
    return Response(status_code=504 if timed_out else 502)


def owner(kind: str, owner_id: str) -> eta_pb2.Location:
    return eta_pb2.Location(owner=eta_pb2.Owner(type=kind, id=owner_id))


def locate(position: tuple[float, float], metadata: list) -> dict[str, str]:
    latitude, longitude = position
    request = geocoding_pb2.ReverseGeocodeRequest(
        coordinates=geocoding_pb2.Coordinates(lat=latitude, lon=longitude)
    )
    address = geocoding.ReverseGeocode(
        request, timeout=TIMEOUT, metadata=metadata
    ).address
    return {
        "street": address.street,
        "buildingNumber": address.building_number,
        "city": address.city,
        "postalCode": address.postal_code,
    }


def arrive(order: dict[str, Any], position: tuple[float, float], metadata: list) -> str:
    latitude, longitude = position
    estimate = eta.Estimate(
        eta_pb2.EstimateRequest(
            courier=eta_pb2.Coordinates(lat=latitude, lon=longitude),
            pickup=owner("restaurant", order["restaurant_id"]),
            dropoff=owner("user", order["account_id"]),
            picked_up=order["status"] == "picked_up",
            pickup_at=order["pickup_at"],
        ),
        timeout=TIMEOUT,
        metadata=metadata,
    )
    return datetime.fromtimestamp(estimate.arrival_at, timezone.utc).isoformat()


@app.get("/tracking/{order_id}")
def tracking(order_id: str, caller: Annotated[Caller, Depends(verify)]):
    metadata = [("authorization", f"Bearer {caller.token}")]
    with lock:
        order = dict(orders.get(order_id, {}))
        if "account_id" not in order:
            raise HTTPException(404)
        if caller.subject != order["account_id"]:
            raise HTTPException(403)
        active = order["status"] not in FINISHED
        if active and "courier_id" in order and order_id not in watches:
            watch(order_id, order["courier_id"], metadata)

    position = order.get("position")
    return {
        "orderId": order_id,
        "status": order["status"],
        "courierLocation": locate(position, metadata) if position else None,
        "arrivalAt": arrive(order, position, metadata) if position and active else None,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
