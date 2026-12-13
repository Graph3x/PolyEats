import functools
import json
import os
import signal
import threading
from concurrent import futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import courier_availability_pb2
import courier_availability_pb2_grpc
import courier_location_pb2
import courier_location_pb2_grpc
import grpc
import httpx
import redis
from auth import verify

TIMEOUT = 5.0
RADIUS_M = 3000
RESTAURANT_TTL = 60 * 60
NEARBY_TTL = 10
PROFILE_TTL = 30
ADDRESS_URL = os.environ["ADDRESS_URL"]
COURIER_PROFILE_URL = os.environ["COURIER_PROFILE_URL"]

store = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
client = httpx.Client(timeout=httpx.Timeout(TIMEOUT, connect=2.0))
courier_location = courier_location_pb2_grpc.CourierLocationStub(
    grpc.insecure_channel(os.environ["COURIER_LOCATION_ADDR"])
)


def cached(prefix, ttl):
    def decorate(load):
        @functools.wraps(load)
        def wrapper(key, *args):
            stored = store.get(f"{prefix}:{key}")
            if stored is not None:
                return json.loads(stored)
            value = load(key, *args)
            store.set(f"{prefix}:{key}", json.dumps(value), ex=ttl)
            return value

        return wrapper

    return decorate


@cached("restaurant", RESTAURANT_TTL)
def restaurant(restaurant_id, headers, context):
    response = client.get(
        f"{ADDRESS_URL}/addresses",
        params={"ownerType": "restaurant", "ownerId": restaurant_id},
        headers=headers,
    )
    response.raise_for_status()
    addresses = response.json()
    if not addresses:
        context.abort(grpc.StatusCode.NOT_FOUND, "restaurant has no address")
    return {"lat": addresses[0]["lat"], "lon": addresses[0]["lon"]}


@cached("nearby", NEARBY_TTL)
def nearby(restaurant_id, center, metadata):
    request = courier_location_pb2.NearbyRequest(
        center=courier_location_pb2.Position(**center), radius_m=RADIUS_M
    )
    response = courier_location.Nearby(request, metadata=metadata, timeout=TIMEOUT)
    return [
        {"courier_id": c.courier_id, "lat": c.position.lat, "lon": c.position.lon}
        for c in response.couriers
    ]


@cached("profile", PROFILE_TTL)
def status(courier_id, headers):
    response = client.get(
        f"{COURIER_PROFILE_URL}/couriers/{quote(courier_id)}", headers=headers
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()["status"]


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()


class CourierAvailability(courier_availability_pb2_grpc.CourierAvailabilityServicer):
    def Available(self, request, context):
        caller = verify(context)
        restaurant_id = request.restaurant_id
        if not restaurant_id:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "restaurant_id is required")
        headers = {"Authorization": f"Bearer {caller.token}"}
        metadata = (("authorization", f"Bearer {caller.token}"),)

        try:
            center = restaurant(restaurant_id, headers, context)
            couriers = nearby(restaurant_id, center, metadata)
            available = [
                c for c in couriers if status(c["courier_id"], headers) == "online"
            ]
        except httpx.TimeoutException:
            context.abort(grpc.StatusCode.DEADLINE_EXCEEDED, "dependency timed out")
        except grpc.RpcError as e:
            if e.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
                context.abort(e.code(), "courier-location timed out")
            context.abort(grpc.StatusCode.UNAVAILABLE, "courier-location failed")
        except (httpx.HTTPError, redis.RedisError):
            context.abort(grpc.StatusCode.UNAVAILABLE, "dependency unavailable")

        return courier_availability_pb2.AvailableResponse(
            couriers=[
                courier_availability_pb2.AvailableCourier(
                    courier_id=c["courier_id"],
                    position=courier_availability_pb2.Position(
                        lat=c["lat"], lon=c["lon"]
                    ),
                )
                for c in available
            ]
        )


def main():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    courier_availability_pb2_grpc.add_CourierAvailabilityServicer_to_server(
        CourierAvailability(), server
    )
    server.add_insecure_port("[::]:9090")
    server.start()

    health = ThreadingHTTPServer(("", 8080), Health)
    threading.Thread(target=health.serve_forever, daemon=True).start()

    stopped = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    stopped.wait()

    health.shutdown()
    server.stop(5).wait()


if __name__ == "__main__":
    main()
