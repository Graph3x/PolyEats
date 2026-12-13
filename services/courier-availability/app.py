import signal
import threading
from concurrent import futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import courier_availability_pb2_grpc
import grpc


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()


class CourierAvailability(courier_availability_pb2_grpc.CourierAvailabilityServicer):
    pass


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
