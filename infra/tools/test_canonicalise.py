import hashlib
import json
from pathlib import Path

import pytest
from canonicalise import Formatter
from schema_constants import Constants

BASELINE = Path(__file__).resolve().parents[2] / "dataset" / "connections.json"


def node(**fields):
    return {key: fields.get(key) for key in Constants.NODE_KEYS}


def edge(**fields):
    built = {key: fields.get(key) for key in Constants.EDGE_KEYS}
    built["static"] = fields.get("static", True)
    built["observed"] = fields.get("observed", False)
    return built


def document(nodes=None, edges=None):
    return {
        "schema_version": "1.1.1",
        "dataset_version": None,
        "timestamp": None,
        "source": None,
        "license": "Apache-2.0",
        "doi": None,
        "nodes": nodes
        if nodes is not None
        else [
            node(id="svc", kind="service", language="go", stack="grpc-go"),
            node(id="db:store", kind="datastore", stack="sqlite-ro"),
        ],
        "edges": edges
        if edges is not None
        else [
            edge(
                caller="svc",
                caller_endpoint="Svc/Get",
                callee="db:store",
                callee_endpoint="rows",
                type="query",
            ),
        ],
    }


def errors_for(data):
    formatter = Formatter(data)
    formatter.validate()
    return " ".join(formatter.errors)


# --check compares the tool's output against a file the same tool produced, so a
# wrong hash verifies clean. Only an independent digest catches that.
def test_hash_matches_independently_computed_digest():
    subject = {"caller_endpoint": "GET /x", "callee_endpoint": "S/M"}
    expected = hashlib.sha256(b"GET /x\x1fS/M\x1f\x1f\x1f\x1f").hexdigest()[:6]
    assert Formatter({}).hash6(subject) == expected


def test_absent_field_equals_explicit_null():
    formatter = Formatter({})
    sparse = {"caller_endpoint": "GET /x"}
    explicit = {
        "caller_endpoint": "GET /x",
        "routing_key": None,
        "headers": None,
        "selector": None,
        "role": None,
    }
    assert formatter.hash6(sparse) == formatter.hash6(explicit)


def test_only_selector_expression_participates():
    formatter = Formatter({})
    pattern = {
        "selector": {"type": "pattern", "syntax": "amqp-topic", "expression": "order.*"}
    }
    exact = {"selector": {"type": "exact", "expression": "order.*"}}
    assert formatter.hash6(pattern) == formatter.hash6(exact)
    assert formatter.hash6(pattern) != formatter.hash6({})


def test_edge_id_is_caller_callee_hash():
    formatter = Formatter({})
    subject = {"caller": "a", "callee": "db:x"}
    assert formatter.edge_id(subject) == f"a.db:x.{formatter.hash6(subject)}"


def test_serialise_orders_keys_sorts_nodes_and_ends_with_newline():
    data = document(
        nodes=[node(id="zeta", kind="service"), node(id="alpha", kind="service")],
        edges=[],
    )
    output = Formatter(data).serialise()
    parsed = json.loads(output)

    assert list(parsed) == Constants.TOP_KEYS
    assert list(parsed["nodes"][0]) == Constants.NODE_KEYS
    assert [n["id"] for n in parsed["nodes"]] == ["alpha", "zeta"]
    assert output.endswith("}\n")


def test_serialise_sorts_pattern_arrays():
    data = document(
        edges=[
            edge(
                caller="svc",
                callee="svc",
                type="rest",
                pattern=["literal-url", "env-var-config", "client-wrapper"],
            )
        ]
    )
    formatter = Formatter(data)
    formatter.complete()
    parsed = json.loads(formatter.serialise())

    assert parsed["edges"][0]["pattern"] == [
        "client-wrapper",
        "env-var-config",
        "literal-url",
    ]


def test_serialise_is_idempotent():
    formatter = Formatter(document())
    formatter.complete()
    once = formatter.serialise()

    again = Formatter(json.loads(once))
    again.complete()
    assert again.serialise() == once


def test_minimal_document_is_valid():
    assert errors_for(document()) == ""


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda d: d["edges"][0].update(callee="ghost"), "is not a declared node"),
        (lambda d: d["nodes"].append(dict(d["nodes"][0])), "duplicate id"),
        (lambda d: d["nodes"][0].update(language="rust"), "not one of"),
        (lambda d: d["edges"][0].update(callee="svc"), "must end at a datastore"),
        (
            lambda d: d["edges"][0].update(pattern=["literal-url"]),
            "'pattern' only applies to",
        ),
        (lambda d: d["edges"][0].update(static=False), "at least one of"),
        (
            lambda d: d["edges"][0].update(derived_from=["nope"]),
            "only applies to 'async-derived'",
        ),
        (lambda d: d.update(nodes=None), "must both be arrays"),
        (lambda d: d.pop("license"), "missing 'license'"),
        (lambda d: d.update(extra=1), "top level: unknown key 'extra'"),
        (lambda d: d["nodes"][0].update(extra=1), "node[0]: unknown key 'extra'"),
        (lambda d: d["edges"][0].update(extra=1), "unknown key 'extra'"),
        (lambda d: d["nodes"][1].update(kind=None), "'kind' must not be null"),
        (lambda d: d["edges"][0].update(type=None), "'type' must not be null"),
        (lambda d: d["nodes"][0].update(language=None), "services need a 'language'"),
        (
            lambda d: d["edges"][0].update(type="rest", callee="svc"),
            "'rest' edges need a non-empty 'pattern'",
        ),
        (
            lambda d: d["edges"][0].update(type="grpc", callee="svc", pattern=[]),
            "'grpc' edges need a non-empty 'pattern'",
        ),
        (
            lambda d: d["nodes"].append(node(id="idle", kind="service", language="go")),
            "node 'idle': has no edges",
        ),
    ],
)
def test_validation_rule_fires(mutate, expected):
    data = document()
    mutate(data)
    assert expected in errors_for(data)


def broker_document():
    data = document()
    data["nodes"] += [
        node(id="mq", kind="broker", stack="rabbitmq"),
        node(id="dest:mq:x", kind="destination", broker="mq", native_kind="exchange"),
    ]
    data["edges"].append(
        edge(
            caller="svc",
            caller_endpoint="Svc/Get",
            callee="dest:mq:x",
            type="async",
            routing_key="k.one",
        )
    )
    return data


def test_broker_document_is_valid():
    assert errors_for(broker_document()) == ""


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda d: d["nodes"][3].update(broker="svc"), "is not a broker node"),
        (lambda d: d["nodes"][3].update(broker=None), "is not a broker node"),
        (
            lambda d: d["nodes"][3].update(id="dest:other:x"),
            "must start with 'dest:mq:'",
        ),
        (lambda d: d["edges"][1].update(callee="mq"), "brokers carry no edges"),
        (
            lambda d: d["nodes"].append(node(id="mq2", kind="broker")),
            "node 'mq2': no destination references it",
        ),
    ],
)
def test_reference_rule_fires(mutate, expected):
    data = broker_document()
    mutate(data)
    assert expected in errors_for(data)


def test_duplicate_edge_ids_are_rejected():
    data = document()
    data["edges"].append(dict(data["edges"][0]))
    formatter = Formatter(data)
    formatter.complete()
    formatter.check_references()
    assert "duplicate id" in " ".join(formatter.errors)


@pytest.mark.parametrize(
    "pattern, key, expected",
    [
        ("order.*", "order.placed", True),
        ("order.*", "order.external.accepted", False),
        ("order.*", "order", False),
        ("order.#", "order", True),
        ("order.#", "order.external.accepted", True),
        ("#", "a.b", True),
        ("*.b.#", "a.b.c.d", True),
        ("a.#.d", "a.d", True),
        ("a.#.d", "a.b.c", False),
    ],
)
def test_topic_matches(pattern, key, expected):
    assert Formatter.topic_matches(pattern, key) is expected


def async_document():
    nodes = [
        node(id="a", kind="service", language="go"),
        node(id="b", kind="service", language="go"),
        node(id="dest:mq:x", kind="destination"),
        node(id="dest:mq:q", kind="destination"),
    ]
    edges = [
        edge(
            caller="a",
            caller_endpoint="A/Do",
            callee="dest:mq:x",
            type="async",
            routing_key=key,
        )
        for key in ("k.one", "k.two")
    ]
    edges.append(
        edge(
            caller="dest:mq:x",
            callee="dest:mq:q",
            type="async",
            selector={"type": "pattern", "syntax": "amqp-topic", "expression": "k.*"},
            role="primary",
        )
    )
    edges += [
        edge(caller="dest:mq:q", callee="b", callee_endpoint=f"on:{key}", type="async")
        for key in ("k.one", "k.two")
    ]
    return document(nodes, edges)


def derived(data):
    formatter = Formatter(data)
    formatter.complete()
    formatter.derive()
    return formatter


def derived_edges(formatter):
    return [e for e in formatter.data["edges"] if e["type"] == "async-derived"]


def test_derive_collapses_chains_into_one_edge_per_pair():
    formatter = derived(async_document())
    constituents = sorted(
        e["id"] for e in formatter.data["edges"] if e["type"] == "async"
    )

    assert formatter.errors == []
    [result] = derived_edges(formatter)
    assert (result["caller"], result["callee"]) == ("a", "b")
    assert result["caller_endpoint"] is None and result["callee_endpoint"] is None
    assert result["derived_from"] == constituents
    assert result["id"] == Formatter.edge_id(result)
    assert (result["static"], result["observed"]) == (True, False)


def test_derive_is_idempotent():
    formatter = derived(async_document())
    once = formatter.serialise()
    formatter.derive()
    assert formatter.serialise() == once


def test_derived_edge_is_observed_when_one_chain_is_fully_observed():
    data = async_document()
    for e in data["edges"]:
        e["observed"] = (
            e.get("routing_key") != "k.two" and e["callee_endpoint"] != "on:k.two"
        )
    [result] = derived_edges(derived(data))
    assert result["observed"] is True

    data["edges"][2]["observed"] = False
    [result] = derived_edges(derived(data))
    assert result["observed"] is False


@pytest.mark.parametrize(
    "mutate",
    [
        lambda edges: edges[0].update(routing_key="other.key"),
        lambda edges: edges[3].update(callee_endpoint="on:k.three"),
        lambda edges: edges[2]["selector"].update(expression="z.*"),
    ],
)
def test_edges_outside_any_chain_are_rejected(mutate):
    data = async_document()
    mutate(data["edges"])
    assert "not part of any" in " ".join(derived(data).errors)


def test_unsupported_selector_is_rejected():
    data = async_document()
    data["edges"][2]["selector"] = {"type": "hash", "expression": "order_id"}
    assert "is not supported" in " ".join(derived(data).errors)


def test_committed_baseline_is_valid_and_canonical():
    original = BASELINE.read_text()
    formatter = Formatter(json.loads(original))

    formatter.validate()
    formatter.complete()
    formatter.derive()
    formatter.check_references()

    assert formatter.errors == []
    assert formatter.serialise() == original
