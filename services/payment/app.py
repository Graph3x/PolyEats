import json
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

import pika
import psycopg
import requests
from flask import Flask, Response
from opentelemetry import trace
from psycopg.rows import dict_row

TIMEOUT = (2, 5)
PSP_URL = os.environ["PSP_URL"]
EVENTS = "events"
COMMANDS = "commands"
QUEUE = "payment"
BINDINGS = ("payment.cmd.authorize", "payment.cmd.refund")
QUEUE_ARGUMENTS = {"x-queue-type": "quorum", "x-delivery-limit": 5}
PREFETCH = 10
RECONNECT_DELAY = 2
ROUTING_KEY = "messaging.rabbitmq.destination.routing_key"
PUBLISHED = pika.BasicProperties(
    content_type="application/json", delivery_mode=pika.DeliveryMode.Persistent
)

app = Flask(__name__)
ready = threading.Event()
log = logging.getLogger("payment")


class Dropped(Exception):
    pass


@app.get("/health")
def health():
    return Response(status=200 if ready.is_set() else 503)


def connect() -> psycopg.Connection:
    return psycopg.connect(
        os.environ["POSTGRES_URL"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        row_factory=dict_row,
    )


def psp(path: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    response = requests.post(
        f"{PSP_URL}{path}",
        json=body,
        headers={"Idempotency-Key": key},
        timeout=TIMEOUT,
    )
    if 400 <= response.status_code < 500:
        raise Dropped(f"provider rejected with {response.status_code}")
    response.raise_for_status()
    return response.json()


def authorize(message: dict[str, Any]) -> str:
    order_id, amount = message["order_id"], message.get("amount")
    if type(amount) is not int or amount < 1:
        raise Dropped("invalid amount")
    with connect() as connection:
        charge = connection.execute(
            "SELECT status FROM charges WHERE order_id = %s", (order_id,)
        ).fetchone()
        if charge is None:
            charge = psp("/charges", {"amount": amount}, order_id)
            connection.execute(
                """
                INSERT INTO charges (order_id, charge_id, amount, status)
                VALUES (%s, %s, %s, %s)
                """,
                (order_id, charge["id"], amount, charge["status"]),
            )
    declined = charge["status"] == "declined"
    return "payment.declined" if declined else "payment.authorized"


def refund(message: dict[str, Any]) -> str:
    order_id = message["order_id"]
    with connect() as connection:
        charge = connection.execute(
            "SELECT charge_id, amount, status FROM charges WHERE order_id = %s",
            (order_id,),
        ).fetchone()
        if charge is None or charge["status"] == "declined":
            raise Dropped("nothing to refund")
        if charge["status"] == "authorized":
            body = {"chargeId": charge["charge_id"], "amount": charge["amount"]}
            psp("/refunds", body, order_id)
            connection.execute(
                "UPDATE charges SET status = 'refunded' WHERE order_id = %s",
                (order_id,),
            )
    return "payment.refunded"


HANDLERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "payment.cmd.authorize": authorize,
    "payment.cmd.refund": refund,
}


def parse(body: bytes) -> dict[str, Any]:
    try:
        message = json.loads(body)
    except ValueError as e:
        raise Dropped("malformed body") from e
    order_id = message.get("order_id") if isinstance(message, dict) else None
    if not isinstance(order_id, str) or not order_id:
        raise Dropped("malformed body")
    return message


def deliver(channel, method, properties, body: bytes) -> None:
    # The instrumentation records only the exchange; observe.py needs the key.
    trace.get_current_span().set_attribute(ROUTING_KEY, method.routing_key)
    try:
        handler = HANDLERS.get(method.routing_key)
        if handler is None:
            raise Dropped("unknown routing key")
        message = parse(body)
        outcome = handler(message)
        event = json.dumps({"order_id": message["order_id"]})
        channel.basic_publish(EVENTS, outcome, event, PUBLISHED)
    except Dropped as e:
        log.warning("dropped %s: %s", method.routing_key, e)
    except Exception:
        log.exception("failed %s", method.routing_key)
        return channel.basic_nack(method.delivery_tag, requeue=True)
    channel.basic_ack(method.delivery_tag)


def consume() -> None:
    connection = pika.BlockingConnection(pika.URLParameters(os.environ["AMQP_URL"]))
    channel = connection.channel()
    channel.exchange_declare(EVENTS, "topic", durable=True)
    channel.exchange_declare(COMMANDS, "direct", durable=True)
    channel.queue_declare(QUEUE, durable=True, arguments=QUEUE_ARGUMENTS)
    for key in BINDINGS:
        channel.queue_bind(QUEUE, COMMANDS, key)
    channel.confirm_delivery()
    channel.basic_qos(prefetch_count=PREFETCH)
    channel.basic_consume(QUEUE, deliver)
    ready.set()
    channel.start_consuming()


if __name__ == "__main__":
    server = {"host": "0.0.0.0", "port": 8080}
    threading.Thread(target=app.run, kwargs=server, daemon=True).start()
    while True:
        try:
            consume()
        except pika.exceptions.AMQPError as e:
            ready.clear()
            log.warning("broker connection lost, reconnecting: %r", e)
            time.sleep(RECONNECT_DELAY)
