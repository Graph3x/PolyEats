import os
from datetime import datetime, timezone
from typing import Annotated

import eta_pb2
import eta_pb2_grpc
import geocoding_pb2
import geocoding_pb2_grpc
import grpc
import uvicorn
from auth import Caller, verify
from clients import grpc_channel
from fastapi import Depends, FastAPI, Request, Response

TIMEOUT = 5.0

# Stand in for live data until courier-location exists and order.* is consumed.
COURIER_POSITION = (49.7175, 14.4661)
RESTAURANT_POSITION = (49.7200, 14.4700)
DELIVERY_POSITION = (49.7105, 14.4610)

app = FastAPI()
geocoding = geocoding_pb2_grpc.GeocodingStub(grpc_channel(os.environ["GEOCODING_ADDR"]))
eta = eta_pb2_grpc.EtaStub(grpc_channel(os.environ["ETA_ADDR"]))


@app.get("/health")
def health():
    return Response(status_code=200)


@app.exception_handler(grpc.RpcError)
def upstream_failed(request: Request, e: grpc.RpcError):
    timed_out = e.code() == grpc.StatusCode.DEADLINE_EXCEEDED
    return Response(status_code=504 if timed_out else 502)


def at(position):
    latitude, longitude = position
    return eta_pb2.Location(
        coordinates=eta_pb2.Coordinates(lat=latitude, lon=longitude)
    )


@app.get("/tracking/{order_id}")
def tracking(order_id: str, caller: Annotated[Caller, Depends(verify)]):
    metadata = [("authorization", f"Bearer {caller.token}")]
    latitude, longitude = COURIER_POSITION
    request = geocoding_pb2.ReverseGeocodeRequest(
        coordinates=geocoding_pb2.Coordinates(lat=latitude, lon=longitude)
    )
    address = geocoding.ReverseGeocode(
        request, timeout=TIMEOUT, metadata=metadata
    ).address
    estimate = eta.Estimate(
        eta_pb2.EstimateRequest(
            courier=eta_pb2.Coordinates(lat=latitude, lon=longitude),
            pickup=at(RESTAURANT_POSITION),
            dropoff=at(DELIVERY_POSITION),
        ),
        timeout=TIMEOUT,
        metadata=metadata,
    )
    return {
        "orderId": order_id,
        "courierLocation": {
            "street": address.street,
            "buildingNumber": address.building_number,
            "city": address.city,
            "postalCode": address.postal_code,
        },
        "arrivalAt": datetime.fromtimestamp(
            estimate.arrival_at, timezone.utc
        ).isoformat(),
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8080)
