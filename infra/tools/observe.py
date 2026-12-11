import argparse
import json
import re
import sys
from collections.abc import Generator
from typing import Any
from urllib.parse import urlsplit

import canonicalise
from schema_constants import Constants

SERVER, CLIENT, PRODUCER, CONSUMER = 2, 3, 4, 5
SUPPORTED_TYPES = {"rest", "grpc", "grpc-stream", "query", "async", "async-derived"}
ROUTING_KEY = "messaging.rabbitmq.destination.routing_key"
UPGRADE = "http.request.header.upgrade"
KEY_VALUE = {"redis", "valkey"}
EXTERNAL = {
    "api.payments.example": "payment-external-stub",
    "push.notify.example": "notify-external-stub",
}
TABLE = re.compile(r"\b(?:FROM|INTO|UPDATE|JOIN)\s+([\w.]+)", re.IGNORECASE)


def get_attributes(item: dict) -> dict[str, Any]:
    return {
        attribute["key"]: next(iter(attribute["value"].values()), None)
        for attribute in item.get("attributes", [])
    }


def parse_resource_spans(resource_spans: dict[str, Any], service: str) -> Generator:
    for scope_spans in resource_spans.get("scopeSpans", []):
        for span in scope_spans.get("spans", []):
            yield {
                "key": (span["traceId"], span["spanId"]),
                "parent": (span["traceId"], span.get("parentSpanId", "")),
                "service": service,
                "kind": span.get("kind"),
                "name": span["name"],
                "attributes": get_attributes(span),
            }


def spans(path: str) -> Generator:
    with open(path) as source:
        for line in source:
            if not line.strip():
                continue
            for resource_spans in json.loads(line).get("resourceSpans", []):
                service = get_attributes(resource_spans.get("resource", {})).get(
                    "service.name"
                )
                yield from parse_resource_spans(resource_spans, service)


def endpoint(server):
    attrs = server["attributes"]
    if server["kind"] == CONSUMER:
        return f"on:{attrs.get(ROUTING_KEY)}"
    if "rpc.method" in attrs:
        method = attrs["rpc.method"]
        full = method if "/" in method else f"{attrs.get('rpc.service')}/{method}"
        service, method = full.lstrip("/").split("/")
        return f"{service.rsplit('.', 1)[-1]}/{method}"
    # Captured headers are exported as string arrays.
    upgrade = attrs.get(UPGRADE) or {}
    values = [
        value.get("stringValue", "").lower() for value in upgrade.get("values", [])
    ]
    if "websocket" in values:
        return f"WS {attrs.get('http.route') or attrs.get('url.path')}"
    if attrs.get("http.route"):
        method = attrs.get("http.request.method") or attrs.get("http.method")
        return f"{method} {attrs['http.route']}"
    return server["name"]


def enclosing_server(span, by_key):
    while span is not None and span["kind"] not in (SERVER, CONSUMER):
        parent = by_key.get(span["parent"])
        span = parent if parent and parent["service"] == span["service"] else None
    return span


def destination(span):
    attrs = span["attributes"]
    name = attrs.get("messaging.destination.name") or attrs.get("messaging.destination")
    return f"dest:{attrs['messaging.system']}:{name}"


def deliveries(collected, by_key):
    delivered = set()
    for consumer in collected:
        producer = by_key.get(consumer["parent"])
        if consumer["kind"] != CONSUMER or not producer or producer["kind"] != PRODUCER:
            continue
        # pika and aio-pika record no routing key; the other end of the pair does.
        key = consumer["attributes"].get(ROUTING_KEY) or producer["attributes"].get(
            ROUTING_KEY
        )
        if key is None:
            continue
        consumer["attributes"][ROUTING_KEY] = key
        span = producer
        while (
            span and span["kind"] == PRODUCER and span["service"] == producer["service"]
        ):
            span["attributes"].setdefault(ROUTING_KEY, key)
            span = by_key.get(span["parent"])
        delivered.add((destination(producer), key, consumer["service"]))
    return delivered


def forwarded_endpoints(collected, by_key, servers):
    renamed = {}
    for span in collected:
        server = enclosing_server(span, by_key)
        upstream = servers.get(span["key"])
        if (
            span["kind"] != CLIENT
            or "url.full" not in span["attributes"]
            or not server
            or not upstream
        ):
            continue
        method, _, route = endpoint(server).partition(" ")
        if not route.endswith("/"):
            continue
        prefix = route.removesuffix("/")
        if (
            server["attributes"].get("url.path")
            == prefix + urlsplit(span["attributes"]["url.full"]).path
        ):
            renamed[server["key"]] = (
                f"{method} {prefix}{endpoint(upstream).partition(' ')[2]}"
            )
    return renamed


def tables(attrs):
    name = (
        attrs.get("db.collection.name")
        or attrs.get("db.mongodb.collection")
        or attrs.get("db.sql.table")
    )
    if name:
        return [name]
    statement = attrs.get("db.query.text") or attrs.get("db.statement") or ""
    # ON CONFLICT ... DO UPDATE SET names no table.
    return sorted({name for name in TABLE.findall(statement) if name.upper() != "SET"})


def external(attrs):
    url = urlsplit(attrs.get("http.url", ""))
    node = EXTERNAL.get(url.hostname)
    return node and ("rest", node, f"{attrs['http.method']} {url.path}")


def callee(client_span: dict, servers: dict):
    attrs = client_span["attributes"]
    system = attrs.get("db.system") or attrs.get("db.system.name")
    # Every service owns its datastore, and sqlite spans carry no database name.
    datastore = f"db:{client_span['service']}"
    if system in KEY_VALUE:
        return [("query", datastore, None)]
    if system:
        return [("query", datastore, name) for name in tables(attrs)]

    server = servers.get(client_span["key"])
    if server is None:
        target = external(attrs)
        return [target] if target else []
    edge_type = "grpc" if "rpc.method" in attrs else "rest"
    return [(edge_type, server["service"], endpoint(server))]


def targets(span, servers):
    if span["kind"] == PRODUCER:
        key = span["attributes"].get(ROUTING_KEY)
        return [("async", destination(span), None, key)] if key else []
    if span["kind"] == CLIENT:
        return [(*target, None) for target in callee(span, servers)]
    return []


def observed_edges(path: str, kinds: dict):
    collected = list(spans(path))
    by_key = {span["key"]: span for span in collected}
    servers = {span["parent"]: span for span in collected if span["kind"] == SERVER}
    delivered = deliveries(collected, by_key)
    forwarded = forwarded_endpoints(collected, by_key, servers)

    edges = {}
    undeclared = set()

    for span in collected:
        found = targets(span, servers)
        server = found and enclosing_server(span, by_key)
        if not server:
            continue

        for edge_type, callee_node, callee_endpoint, routing_key in found:
            undeclared |= {span["service"], callee_node} - kinds.keys()

            edge = dict.fromkeys(Constants.EDGE_KEYS)
            edge |= {
                "caller": span["service"],
                "caller_endpoint": None
                if (callee_node, callee_endpoint) in Constants.SERVICE_WIDE
                else forwarded.get(server["key"]) or endpoint(server),
                "callee": callee_node,
                "callee_endpoint": callee_endpoint,
                "type": edge_type,
                "routing_key": routing_key,
                "static": False,
                "observed": True,
            }
            edge["id"] = canonicalise.Formatter.edge_id(edge)
            edges[edge["id"]] = edge

    if undeclared:
        sys.exit(f"undeclared nodes observed: {sorted(undeclared)}")
    return edges, delivered


def inferred_edges(delivered, edges, kinds):
    asynchronous = [edge for edge in edges if edge["type"] == "async"]
    routes = [
        edge
        for edge in asynchronous
        if kinds.get(edge["caller"]) == kinds.get(edge["callee"]) == "destination"
    ]
    delivers = [
        edge
        for edge in asynchronous
        if kinds.get(edge["caller"]) == "destination"
        and kinds.get(edge["callee"]) != "destination"
    ]

    inferred, unexplained = set(), []
    for exchange, key, consumer in sorted(delivered):
        hits = {
            (route["id"], deliver["id"])
            for route in routes
            if route["caller"] == exchange
            and canonicalise.Formatter.selects(route["selector"], key)
            for deliver in delivers
            if deliver["caller"] == route["callee"]
            and deliver["callee"] == consumer
            and deliver["callee_endpoint"] == f"on:{key}"
        }
        if not hits:
            unexplained.append(f"{exchange} {key} -> {consumer}")
        inferred |= {edge_id for hit in hits for edge_id in hit}

    if unexplained:
        sys.exit(f"deliveries the static topology does not explain: {unexplained}")
    return inferred


def main():
    parser = argparse.ArgumentParser(
        description="mark connections.json edges observed from the collector's OTLP JSON trace export"
    )
    parser.add_argument("traces")
    parser.add_argument("connections")
    arguments = parser.parse_args()

    with open(arguments.connections) as source:
        data = json.load(source)

    unsupported = {edge["type"] for edge in data["edges"]} - SUPPORTED_TYPES
    if unsupported:
        sys.exit(f"observed scan does not support edge types {sorted(unsupported)}")

    kinds = {node["id"]: node["kind"] for node in data["nodes"]}
    observed, delivered = observed_edges(arguments.traces, kinds)
    inferred = inferred_edges(delivered, data["edges"], kinds)

    declared = {edge["id"] for edge in data["edges"]}
    for edge in data["edges"]:
        edge["observed"] = edge["id"] in observed or edge["id"] in inferred
    data["edges"] = [
        edge for edge in data["edges"] if edge["static"] or edge["observed"]
    ]
    data["edges"] += [
        edge for edge_id, edge in observed.items() if edge_id not in declared
    ]

    formatter = canonicalise.Formatter(data)
    formatter.validate()
    formatter.report()
    formatter.derive()
    formatter.check_references()
    formatter.report()
    with open(arguments.connections, "w") as destination:
        destination.write(formatter.serialise())

    mismatched = False
    for edge in data["edges"]:
        if not edge["observed"]:
            print(f"static only:  {edge['id']}")
            mismatched = True
        elif not edge["static"]:
            print(f"runtime only: {edge['id']}")
            mismatched = True
    print(f"{sum(edge['observed'] for edge in data['edges'])} edges observed")
    if mismatched:
        sys.exit("static and observed edges differ")


if __name__ == "__main__":
    main()
