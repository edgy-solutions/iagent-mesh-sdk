"""The write half's own boundary: `require_person_or_delegate`, `Embedder`, and the three sibling
write Protocols — exercised the same way `test_interfaces.py` exercises the read half, with a
deliberately broken implementation proving each arm bites.

RULED 2026-09-27: sibling Protocols, never new methods on the read interfaces (asserted here by
re-checking the read Protocols stay untouched); a wider allowlist at the write boundary than the
read boundary's `require_person` (person-only); `written_without_vector` opt-in only.
"""
from __future__ import annotations

import pytest

from iagent_mesh.interfaces import (
    DelegateIdentityRefused,
    EdgeIdentity,
    Embedder,
    Initiator,
    MeshGraph,
    MeshGraphWriter,
    MeshOntology,
    MeshOntologyWriter,
    MeshVectors,
    MeshVectorsWriter,
    ServiceIdentityRefused,
)
from iagent_mesh.write_results import MeshWriteResult

PERSON = Initiator(subject="alice", kind="person")
DELEGATE = Initiator(subject="lane:ca", kind="delegate", on_behalf_of="chris")
SERVICE = Initiator(subject="svc:anything", kind="service")


# ── the write boundary: a WIDER allowlist than require_person ────────────────────────────

def test_a_service_identity_is_refused_and_the_raise_names_the_operation():
    with pytest.raises(ServiceIdentityRefused, match="ontology.upsert"):
        SERVICE.require_person_or_delegate("ontology.upsert")


def test_a_person_passes_through_unchanged():
    """POSITIVE CONTROL. A check that refused everything would satisfy the arm above."""
    assert PERSON.require_person_or_delegate("op") is PERSON


def test_a_DELEGATE_is_ADMITTED_here_unlike_at_the_read_boundary():
    """THE PROPERTY THIS METHOD EXISTS TO ADD. `require_person` refuses a delegate;
    `require_person_or_delegate` — the write boundary, ruled 2026-09-27 — admits it. A shared
    fixture proves the two gates actually differ rather than one being a copy of the other."""
    assert DELEGATE.require_person_or_delegate("op") is DELEGATE
    with pytest.raises(DelegateIdentityRefused):
        DELEGATE.require_person("op")


def test_a_service_is_refused_the_SAME_way_at_both_boundaries():
    """A service is refused by BOTH gates, and by the SAME exception — the write boundary is
    wider by one kind, not a differently-shaped gate."""
    with pytest.raises(ServiceIdentityRefused):
        SERVICE.require_person("op")
    with pytest.raises(ServiceIdentityRefused):
        SERVICE.require_person_or_delegate("op")


def test_no_new_exception_for_a_delegate_at_the_write_boundary():
    """A delegate never reaches the branch that would raise DelegateIdentityRefused here — there
    is nothing left for it to be refused FOR. That exception stays scoped to require_person."""
    try:
        DELEGATE.require_person_or_delegate("op")
    except DelegateIdentityRefused:
        pytest.fail("require_person_or_delegate must never raise DelegateIdentityRefused")


# ── the read interfaces stay untouched ────────────────────────────────────────────────────

def test_the_read_interfaces_gained_NO_new_method():
    """Ruled: sibling Protocols, never new methods on the read interfaces. Pinning the exact
    method sets so a write method added here-by-mistake is caught by name, not by a vaguer
    'still read-only' shape check.

    AMENDED 2026-10-30, architect ruling: `is_safety_critical` joined `MeshGraph` as a TYPE-ONLY
    stub — no implementation, no producer wired — so the interface surface is complete ahead of
    a concrete graph-backed client (v0.9.13). Still a read (it answers a question, writes
    nothing), so it is the same kind of widening `verbs_for`'s row-shape change was: the method
    SET pinned here moves because the ruling said so, not because the "never new methods" rule
    was relaxed for writes.

    AMENDED AGAIN 2026-12-11, architect ruling, opening the adoption-to-zero conversion order:
    `fields` joined `MeshVectors` so `weaviate_expert` and `ontology_service` can drop a direct
    vendor-client call for schema introspection — named first in that order because both
    conversions are blocked on it. Still a read (rows describe a collection's declared
    properties, nothing is written), same kind of widening as `is_safety_critical`'s.

    AMENDED A THIRD TIME 2026-12-11, same ruling, items 3 of 4: `store_answers` and `close`
    joined BOTH `MeshGraph` and `MeshVectors` so `ontology_service` can drop a bare
    `verify_connectivity()`/`is_ready()`/`driver.close()`/`client.close()` against each vendor
    client. Neither writes; `store_answers` is a liveness read with no initiator (a probe of the
    infrastructure, not a read on anyone's behalf) and `close` is the first lifecycle method on
    either Protocol — not a read at all, hence `-> None` rather than `MeshResult`, which is why
    it does not strain the "never new methods on the read interfaces" rule the same way a new
    read would: the rule guards against a WRITE arriving disguised as a read, and shutdown is
    neither."""
    assert {n for n in dir(MeshGraph) if not n.startswith("_") and n != "MODES"} == {
        "registry", "providers_for", "classes_with_a_verb", "data_assets_for",
        "edge", "path", "operable_subjects", "verbs_for", "ancestors", "is_safety_critical",
        "store_answers", "close",
        # AMENDED 2026-12-18, architect ruling (graph read part (a)): three schema reads joined
        # MeshGraph. Each is a read; none writes.
        "ancestors_batch", "not_offered", "labels_for",
        # ADDED with lane/ca-class-edges: a person-only read of the class map.
        "class_edges",
        # ORDERED 2026-12-22 by the architect: a schema read, admitted for a service.
        "classes_named",
        # ADDED 2026-12-28, batch 2 of sdk-linux's missing methods: two person-only reads of
        # the live graph's shape.
        "shape", "labels_of",
    }
    assert {n for n in dir(MeshOntology) if not n.startswith("_") and n != "MODES"} == {
        "ask", "construct",
        # ADDED 2026-12-28, batch 2: three reads. None writes.
        "construct_where", "holds_triples", "store_answers",
    }
    assert {n for n in dir(MeshVectors) if not n.startswith("_") and n != "MODES"} == {
        "embedding_model", "nominate", "collection_present", "fields",
        "store_answers", "close",
    }


# ── the writer protocols exist with the ruled shape ───────────────────────────────────────

def test_MeshGraphWriter_declares_write_and_delete_as_the_write_half():
    """AMENDED 2026-09-29, on the worker's own packet back: `delete_edges` joined `write_edge` as
    part of the write half, not a later addition — three of the registrar's four graph paths
    delete, and the writer and the cleanup must agree on identity. AMENDED AGAIN 2026-09-30, on
    the promotion adapter's own rejection packet back: `has_edges` joined as the existence check
    that adapter named as missing. AMENDED AGAIN 2026-10-01, opening v0.9.6 scope on the
    architect's own order: `write_node` joined as a genuinely NEW method (v0.9.5 tagged this
    Protocol, so widening it now means exactly that, per the Protocol's own 2026-09-29 rule) — for
    Lane 1 moving the ingest node off `Neo4jIngestGraph`. AMENDED AGAIN 2026-10-01, opening v0.9.7
    scope: `has_node` and `delete_node` joined as the read and cleanup halves `write_node`'s own
    docstring left open, named as a thing that could follow on its own packet back — this is that
    packet, on the architect's own order. AMENDED AGAIN 2026-12-22: `edge_payloads` joined as a new
    method, the registrar's read-back of the edge it has just written. AMENDED AGAIN 2026-12-28:
    `write_record`, `update_records`, `delete_node_if_unlinked` and `delete_links` joined, batch 1
    of sdk-linux's table of raw writes with no SDK method. AMENDED AGAIN 2026-12-31:
    `linked_sources` joined, batch 3, the read behind the notice count and `notice_mpns`."""
    assert {n for n in dir(MeshGraphWriter) if not n.startswith("_")} == {
        "write_edge", "delete_edges", "has_edges", "write_node", "has_node", "delete_node",
        "edge_payloads",
        # ADDED 2026-12-28, batch 1 of sdk-linux's missing methods
        "write_record", "update_records", "delete_node_if_unlinked", "delete_links",
        # ADDED 2026-12-28, batch 2
        "merge_links",
        # ADDED 2026-12-31, batch 3
        "linked_sources",
    }


def test_MeshOntologyWriter_requires_graph_not_optional():
    """The asymmetry with MeshOntology.ask's optional `graph` is deliberate: a write choosing
    'anywhere' is the unscoped default-graph insert this Protocol exists to make unrepresentable."""
    import inspect

    sig = inspect.signature(MeshOntologyWriter.upsert)
    assert sig.parameters["graph"].default is inspect.Parameter.empty, (
        "graph must be REQUIRED on the writer — an optional graph reopens the unscoped-write path"
    )


def test_MeshOntologyWriter_method_set():
    """AMENDED 2026-12-18, on the architect's ruling: `append` joined `upsert` as the
    insert-only method, and `replace_properties` as the per-predicate replace that does not wipe
    the IRI's other triples. A service holding a declared capability may call those two."""
    names = {n for n in dir(MeshOntologyWriter) if not n.startswith("_")}
    assert names == {"upsert", "append", "replace_properties"}


def test_MeshVectorsWriter_declares_write_and_relocate_as_SEPARATE_methods():
    """The hazard ruled against 2026-09-27: one method taking an optional vector would make
    'supply your own vector' look like a normal parameter on the everyday write path. AMENDED
    2026-09-30, on the promotion adapter's own rejection packet back: `delete` joined as genuinely
    new capability — unlike the graph writer's two needs, nothing here answered it beforehand.
    AMENDED 2026-10-07, opening v0.9.9 scope: `has` joined as the existence-check sibling that
    gives this Protocol write/has/delete parity with `MeshGraphWriter`'s own trio, in SHAPE —
    see `MeshVectorsWriter`'s own docstring for why that parity keeps this Protocol's short
    names rather than adopting the graph writer's `_node`-suffixed ones."""
    names = {n for n in dir(MeshVectorsWriter) if not n.startswith("_")}
    assert names == {"write", "write_with_payload", "relocate", "delete", "has"}


def test_write_defaults_vector_required_to_True():
    import inspect

    sig = inspect.signature(MeshVectorsWriter.write)
    assert sig.parameters["vector_required"].default is True


def test_write_with_payload_signature_and_write_is_unchanged():
    """`write_with_payload` is keyword-only after initiator with a required payload, and `write`
    keeps the five parameters it has always had."""
    import inspect

    from iagent_mesh.write_results import MeshWriteResult

    sig = inspect.signature(MeshVectorsWriter.write_with_payload)
    params = list(sig.parameters.values())
    assert [p.name for p in params] == [
        "self", "initiator", "collection", "id", "text", "payload", "domains", "vector_required",
    ]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in params[2:])
    assert sig.parameters["payload"].default is inspect.Parameter.empty
    assert sig.parameters["domains"].default == ()
    assert sig.parameters["vector_required"].default is True
    assert sig.return_annotation in (MeshWriteResult, "MeshWriteResult")

    write = inspect.signature(MeshVectorsWriter.write)
    assert [p.name for p in list(write.parameters.values())[2:]] == [
        "collection", "id", "text", "domains", "vector_required",
    ]


def test_relocate_takes_a_vector_and_NOT_text():
    """Relocation is not a shortcut for `write` — it must not be embeddable-from-text."""
    import inspect

    sig = inspect.signature(MeshVectorsWriter.relocate)
    assert "vector" in sig.parameters
    assert "text" not in sig.parameters


def test_Embedder_declares_embed_and_identity():
    assert {n for n in dir(Embedder) if not n.startswith("_")} == {"embed", "identity"}


# ── conformance: check_writer_offline must bite ───────────────────────────────────────────

from iagent_mesh.conformance import ConformanceFailure, check_writer_offline  # noqa: E402


_IDENTITY = EdgeIdentity(subject="s", verb="v", object="o", key="k")


class _ConformingGraphWriter:
    def write_edge(self, initiator: Initiator, *, identity: EdgeIdentity, payload=None) -> MeshWriteResult:
        initiator.require_person_or_delegate("graph.write_edge")
        return MeshWriteResult.written()


def _run_offline(writer) -> None:
    check_writer_offline(
        writer,
        operations=[("write_edge", lambda i: writer.write_edge(i, identity=_IDENTITY))],
    )


def test_A_CONFORMING_WRITER_PASSES():
    """POSITIVE CONTROL. Without this, every red below could be an arm that refuses everything."""
    _run_offline(_ConformingGraphWriter())


def test_A_WRITER_THAT_ACCEPTS_A_SERVICE_IDENTITY_IS_CAUGHT():
    class Broken(_ConformingGraphWriter):
        def write_edge(self, initiator, *, identity, payload=None):
            return MeshWriteResult.written()  # no identity gate at all

    with pytest.raises(ConformanceFailure, match="accepted a SERVICE identity"):
        _run_offline(Broken())


def test_A_WRITER_THAT_REFUSES_A_DELEGATE_IS_CAUGHT():
    """THE ARM ONLY THE WRITE SIDE NEEDS. `check_offline` (the read arm) never has to test this,
    because reads keep the narrower person-only gate. A writer that reused `require_person`
    instead of `require_person_or_delegate` would refuse the exact identity ruling item 4 admits,
    and this is the arm that catches that mistake."""
    class Broken(_ConformingGraphWriter):
        def write_edge(self, initiator, *, identity, payload=None):
            initiator.require_person("graph.write_edge")  # the READ gate, wrong one for a write
            return MeshWriteResult.written()

    with pytest.raises(ConformanceFailure, match="refused a DELEGATE identity"):
        _run_offline(Broken())


def test_A_WRITER_RETURNING_A_BARE_BOOL_IS_CAUGHT():
    class Broken(_ConformingGraphWriter):
        def write_edge(self, initiator, *, identity, payload=None):
            initiator.require_person_or_delegate("graph.write_edge")
            return True  # not a MeshWriteResult

    with pytest.raises(ConformanceFailure, match="not MeshWriteResult"):
        _run_offline(Broken())


def test_AN_EMPTY_operation_list_IS_REFUSED():
    with pytest.raises(ConformanceFailure, match="no operations supplied"):
        check_writer_offline(_ConformingGraphWriter(), operations=[])
