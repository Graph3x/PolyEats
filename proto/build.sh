#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$root"

echo "geocoding (go)"
protoc -I . \
  --go_out=services/geocoding --go_opt=paths=source_relative \
  --go-grpc_out=services/geocoding --go-grpc_opt=paths=source_relative \
  proto/geocoding.proto

echo "routing (go)"
protoc -I . \
  --go_out=services/routing --go_opt=paths=source_relative \
  --go-grpc_out=services/routing --go-grpc_opt=paths=source_relative \
  proto/routing.proto

echo "eta (go)"
protoc -I . \
  --go_out=services/eta --go_opt=paths=source_relative \
  --go-grpc_out=services/eta --go-grpc_opt=paths=source_relative \
  proto/eta.proto
protoc -I . \
  --go_out=services/eta/routing --go_opt=paths=source_relative \
  --go-grpc_out=services/eta/routing --go-grpc_opt=paths=source_relative \
  proto/routing.proto

echo "courier-location (go)"
protoc -I . \
  --go_out=services/courier-location --go_opt=paths=source_relative \
  --go-grpc_out=services/courier-location --go-grpc_opt=paths=source_relative \
  proto/courier_location.proto

echo "auth (go)"
protoc -I . \
  --go_out=services/auth --go_opt=paths=source_relative \
  --go-grpc_out=services/auth --go-grpc_opt=paths=source_relative \
  proto/auth.proto

echo "gateway (go)"
protoc -I . \
  --go_out=services/gateway --go_opt=paths=source_relative \
  --go-grpc_out=services/gateway --go-grpc_opt=paths=source_relative \
  proto/auth.proto

echo "dispatch (go)"
protoc -I . \
  --go_out=services/dispatch/auth --go_opt=paths=source_relative \
  --go-grpc_out=services/dispatch/auth --go-grpc_opt=paths=source_relative \
  proto/auth.proto
protoc -I . \
  --go_out=services/dispatch/routing --go_opt=paths=source_relative \
  --go-grpc_out=services/dispatch/routing --go-grpc_opt=paths=source_relative \
  proto/routing.proto
protoc -I . \
  --go_out=services/dispatch/courier-availability --go_opt=paths=source_relative \
  --go-grpc_out=services/dispatch/courier-availability --go-grpc_opt=paths=source_relative \
  proto/courier_availability.proto

echo "order-tracking (python)"
python -m grpc_tools.protoc -I proto \
  --python_out=services/order-tracking \
  --pyi_out=services/order-tracking \
  --grpc_python_out=services/order-tracking \
  proto/geocoding.proto proto/eta.proto proto/courier_location.proto

echo "courier-availability (python)"
python -m grpc_tools.protoc -I proto \
  --python_out=services/courier-availability \
  --pyi_out=services/courier-availability \
  --grpc_python_out=services/courier-availability \
  proto/courier_availability.proto proto/courier_location.proto

echo "address (proto copy)"
mkdir -p services/address/src/main/proto
cp proto/geocoding.proto services/address/src/main/proto/geocoding.proto

echo "order-state (proto copy)"
mkdir -p services/order-state/src/main/proto
cp proto/order_state.proto services/order-state/src/main/proto/order_state.proto

echo "order (proto copy)"
mkdir -p services/order/src/main/proto
cp proto/order_state.proto services/order/src/main/proto/order_state.proto

echo "courier-gateway (proto copy)"
mkdir -p services/courier-gateway/src/main/proto
cp proto/courier_location.proto services/courier-gateway/src/main/proto/courier_location.proto
