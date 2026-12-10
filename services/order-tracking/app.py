import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any

import aio_pika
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
BINDING = "order.*"
ROUTING_KEY = "messaging.rabbitmq.destination.routing_key"

FINISHED = ("delivered", "cancelled")

# Stands in for a live position until courier-location exists.
COURIER_POSITION = (49.7175, 14.4661)

geocoding = geocoding_pb2_grpc.GeocodingStub(grpc_channel(os.environ["GEOCODING_ADDR"]))
eta = eta_pb2_grpc.EtaStub(grpc_channel(os.environ["ETA_ADDR"]))
log = logging.getLogger("order-tracking")

orders: dict[str, dict[str, Any]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    connection = await aio_pika.connect_robust(os.environ["AMQP_URL"])
    channel = await connection.channel()
    events = await channel.declare_exchange(
        EVENTS, aio_pika.ExchangeType.TOPIC, durable=True
    )
    # Each instance gets its own queue, so every instance sees every event.
    queue = await channel.declare_queue(exclusive=True)
    await queue.bind(events, BINDING)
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
        update = {
            "account_id": event["account_id"],
            "restaurant_id": event["restaurant_id"],
            "status": key.removeprefix("order."),
        }
        if key == "order.accepted":
            update["pickup_at"] = int(
                datetime.fromisoformat(event["pickup_at"]).timestamp()
            )
        orders.setdefault(event["order_id"], {"pickup_at": 0}).update(update)
    except (ValueError, KeyError, TypeError) as e:
        log.warning("dropped %s: %r", key, e)


@app.get("/health")
def health():
    return Response(status_code=200)


@app.exception_handler(grpc.RpcError)
def upstream_failed(request: Request, e: grpc.RpcError):
    timed_out = e.code() == grpc.StatusCode.DEADLINE_EXCEEDED
    return Response(status_code=504 if timed_out else 502)


def owner(kind: str, owner_id: str) -> eta_pb2.Location:
    return eta_pb2.Location(owner=eta_pb2.Owner(type=kind, id=owner_id))


@app.get("/tracking/{order_id}")
def tracking(order_id: str, caller: Annotated[Caller, Depends(verify)]):
    if order_id not in orders:
        raise HTTPException(404)
    order = dict(orders[order_id])
    if caller.subject != order["account_id"]:
        raise HTTPException(403)

    metadata = [("authorization", f"Bearer {caller.token}")]
    latitude, longitude = COURIER_POSITION
    request = geocoding_pb2.ReverseGeocodeRequest(
        coordinates=geocoding_pb2.Coordinates(lat=latitude, lon=longitude)
    )
    address = geocoding.ReverseGeocode(
        request, timeout=TIMEOUT, metadata=metadata
    ).address

    arrival_at = None
    if order["status"] not in FINISHED:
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
        arrival_at = datetime.fromtimestamp(
            estimate.arrival_at, timezone.utc
        ).isoformat()

    return {
        "orderId": order_id,
        "status": order["status"],
        "courierLocation": {
            "street": address.street,
            "buildingNumber": address.building_number,
            "city": address.city,
            "postalCode": address.postal_code,
        },
        "arrivalAt": arrival_at,
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
