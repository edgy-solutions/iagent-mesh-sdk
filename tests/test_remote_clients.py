"""Tests for the v0.9.13 concrete ``MeshGraph`` remote client.

No live gateway is called anywhere here — every ``httpx.Client`` is a stub built from
``httpx.MockTransport``, which is the injection seam ``MeshGraphRemoteClient`` is built to take
(see ``iagent_mesh/remote_clients.py``'s constructor).
"""

import httpx
import pytest

from iagent_mesh.interfaces import Initiator, MeshGraph
from iagent_mesh.remote_clients import MeshGraphRemoteClient

BASE_URL = "http://mesh-gateway.test"


def _initiator() -> Initiator:
    return Initiator(subject="person:chris", kind="person")


def _client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_is_structurally_a_meshgraph():
    client = MeshGraphRemoteClient(BASE_URL, _client_for(lambda r: httpx.Response(200)))
    assert isinstance(client, MeshGraph)


def test_construction_warns_deprecated():
    with pytest.warns(DeprecationWarning, match="deprecated"):
        MeshGraphRemoteClient(BASE_URL, _client_for(lambda r: httpx.Response(200)))


# ── success mapping ─────────────────────────────────────────────────────────────────────────


def test_registry_maps_a_successful_response_into_mesh_result():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/mesh/graph/registry"
        return httpx.Response(200, json={"outcome": "answered", "rows": [{"persona": "ops"}]})

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.registry(_initiator())

    assert result.outcome == "answered"
    assert result.rows == ({"persona": "ops"},)


def test_providers_for_maps_an_empty_response_into_mesh_result():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/mesh/graph/providers_for"
        return httpx.Response(200, json={"outcome": "empty"})

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.providers_for(_initiator(), "mesh:resolveInstance")

    assert result.outcome == "empty"
    assert result.rows == ()


def test_ancestors_maps_a_successful_response_into_mesh_result():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/mesh/graph/ancestors"
        return httpx.Response(200, json={"outcome": "answered", "rows": ["urn:a", "urn:b"]})

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.ancestors(_initiator(), "urn:thing", max_hops=5)

    assert result.outcome == "answered"
    assert result.rows == ("urn:a", "urn:b")


def test_is_safety_critical_maps_a_successful_response_into_mesh_result():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/mesh/graph/is_safety_critical"
        return httpx.Response(200, json={"outcome": "answered", "rows": [True]})

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.is_safety_critical(_initiator(), mpn="MPN-1", domain="aero")

    assert result.outcome == "answered"
    assert result.rows == (True,)


# ── failure mapping: non-2xx and transport error both land on `unreachable` ───────────────────


def test_non_2xx_status_maps_to_unreachable_not_an_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="gateway down for maintenance")

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.registry(_initiator())

    assert result.outcome == "unreachable"
    assert "503" in result.detail


def test_transport_failure_maps_to_unreachable_not_an_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.providers_for(_initiator(), "mesh:resolveInstance")

    assert result.outcome == "unreachable"
    assert "ConnectError" in result.detail


def test_is_safety_critical_transport_failure_maps_to_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.is_safety_critical(_initiator(), mpn="MPN-1", domain="aero")

    assert result.outcome == "unreachable"
    assert "ConnectTimeout" in result.detail


def test_malformed_response_body_maps_to_unreachable_not_an_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"outcome": "not-a-real-outcome"})

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    result = client.registry(_initiator())

    assert result.outcome == "unreachable"


# ── initiator on the wire ───────────────────────────────────────────────────────────────────


def test_initiator_is_serialized_into_the_request_body():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"outcome": "empty"})

    client = MeshGraphRemoteClient(BASE_URL, _client_for(handler))
    client.edge(_initiator(), "urn:subject", "mesh:verb")

    assert captured["body"]["initiator"] == {
        "subject": "person:chris",
        "kind": "person",
        "on_behalf_of": None,
        "authz_id": None,
    }
    assert captured["body"]["subject"] == "urn:subject"
    assert captured["body"]["verb"] == "mesh:verb"


# ── the three schema reads added with the service-admitted boundary: op name and body ───────


def _sent(call) -> tuple:
    """Run `call(client)` against a stub and return (path, body) of the one request it sent."""
    import json

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"outcome": "empty"})

    call(MeshGraphRemoteClient(BASE_URL, _client_for(handler)))
    return captured["path"], captured["body"]


_WIRE_INITIATOR = {"subject": "person:chris", "kind": "person", "on_behalf_of": None, "authz_id": None}


def test_ancestors_batch_sends_its_op_name_iris_max_hops_and_the_initiator():
    path, body = _sent(lambda c: c.ancestors_batch(_initiator(), ["urn:a", "urn:b"], max_hops=4))
    assert path == "/mesh/graph/ancestors_batch"
    assert body == {"initiator": _WIRE_INITIATOR, "iris": ["urn:a", "urn:b"], "max_hops": 4}


def test_not_offered_sends_its_op_name_and_the_initiator():
    path, body = _sent(lambda c: c.not_offered(_initiator()))
    assert path == "/mesh/graph/not_offered"
    assert body == {"initiator": _WIRE_INITIATOR}


def test_classes_named_sends_its_op_name_names_and_the_initiator():
    path, body = _sent(lambda c: c.classes_named(_initiator(), ["cost:Unit", "urn:a"]))
    assert path == "/mesh/graph/classes_named"
    assert body == {"initiator": _WIRE_INITIATOR, "names": ["cost:Unit", "urn:a"]}


def test_labels_for_sends_its_op_name_uris_and_the_initiator():
    path, body = _sent(lambda c: c.labels_for(_initiator(), ["urn:a", "urn:b"]))
    assert path == "/mesh/graph/labels_for"
    assert body == {"initiator": _WIRE_INITIATOR, "uris": ["urn:a", "urn:b"]}


def test_class_edges_sends_its_op_name_uris_ancestors_of_max_hops_and_the_initiator():
    path, body = _sent(
        lambda c: c.class_edges(_initiator(), ["urn:a"], ancestors_of="urn:b", max_hops=3)
    )
    assert path == "/mesh/graph/class_edges"
    assert body == {"initiator": _WIRE_INITIATOR, "uris": ["urn:a"],
                    "ancestors_of": "urn:b", "max_hops": 3}


def test_shape_sends_its_op_name_within_touching_and_the_initiator():
    path, body = _sent(lambda c: c.shape(_initiator(), within="Dom", touching="Part"))
    assert path == "/mesh/graph/shape"
    assert body == {"initiator": _WIRE_INITIATOR, "within": "Dom", "touching": "Part"}


def test_labels_of_sends_its_op_name_within_uri_and_the_initiator():
    path, body = _sent(lambda c: c.labels_of(_initiator(), within="Dom", uri="urn:a"))
    assert path == "/mesh/graph/labels_of"
    assert body == {"initiator": _WIRE_INITIATOR, "within": "Dom", "uri": "urn:a"}
