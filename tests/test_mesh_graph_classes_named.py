"""`MeshGraph.classes_named` and `check_mesh_graph_classes_named_contract` (ordered 2026-12-22).

The reference store below passes the arm. Each defect is one way to break one obligation, and
the arm must go red on it with that obligation's own words; saf's mutant is the one that drops
the class restriction and so returns an instance.
"""
from __future__ import annotations

import inspect

import pytest
from pydantic import ValidationError

from iagent_mesh import (
    MESH_GRAPH_SERVICE_READS,
    ClassesNamedFixture,
    ConformanceFailure,
    Initiator,
    MeshGraph,
    MeshGraphWriter,
    MeshResult,
    check_mesh_graph_classes_named_contract,
)
from iagent_mesh.interfaces import EdgeIdentity, EdgeIdentityFilter
from iagent_mesh.interfaces import ServiceIdentityRefused
from iagent_mesh.write_results import MeshWriteResult

CLASSES = {
    "http://ex.org/mesh/core#Part": "Part",
    "http://ex.org/ns/cost#Unit": "Unit",
    "http://ex.org/a/geo#Region": "Region A",
    "http://ex.org/b/geo#Region": "Region B",
    "http://ex.org/ns/mesh#Doc": "Doc",
    "http://ex.org/ns/bare#Thing": None,  # no label
    "http://ex.org/ns/xtax#Rate": "Rate",  # the lookalike namespace
}
INSTANCES = {
    "http://ex.org/data/mesh#Doc",
    "http://ex.org/data/inst#Widget",
}

FIXTURE = ClassesNamedFixture(
    class_uri="http://ex.org/mesh/core#Part",
    unique_curie="cost:Unit",
    unique_curie_uri="http://ex.org/ns/cost#Unit",
    ambiguous_curie="geo:Region",
    ambiguous_uris=("http://ex.org/b/geo#Region", "http://ex.org/a/geo#Region"),
    shadowed_curie="mesh:Doc",
    shadowed_class_uri="http://ex.org/ns/mesh#Doc",
    shadowed_instance_uri="http://ex.org/data/mesh#Doc",
    instance_only_curie="inst:Widget",
    instance_only_uri="http://ex.org/data/inst#Widget",
    unlabelled_class_uri="http://ex.org/ns/bare#Thing",
    lookalike_curie="tax:Rate",
    lookalike_uri="http://ex.org/ns/xtax#Rate",
    iri_name="http://elsewhere.example/other/cost#Unit",
    iri_tail_class_uri="http://ex.org/ns/cost#Unit",
    absent_name="nope:Nothing",
)


class _Graph:
    """In-memory reference. The class attributes are the defects' switches."""

    MODES: tuple[str, ...] = ()
    restrict_to_classes = True
    anchored = True
    suffix_match_iris = False
    find_unlabelled = True
    first_match_only = False
    row_for_unmatched = True
    dedupe = True
    reject_bad_names = True

    def _gate(self, initiator):
        initiator.require_person_or_service("graph.classes_named")

    def _matches(self, name):
        pool = set(CLASSES) if self.restrict_to_classes else set(CLASSES) | INSTANCES
        if not self.find_unlabelled:
            pool = {u for u in pool if CLASSES.get(u, "x") is not None}
        if "://" in name:
            hit = {u for u in pool if u == name}
            if self.suffix_match_iris:
                tail = name.rsplit("/", 1)[-1]
                hit |= {u for u in pool if u.endswith("/" + tail)}
            return sorted(hit)
        prefix, sep, local = name.partition(":")
        hit = {u for u in pool if u == name}
        if sep and prefix.strip() and local.strip():
            tail = ("/" if self.anchored else "") + prefix + "#" + local
            hit |= {u for u in pool if u.endswith(tail)}
        out = sorted(hit)
        return out[:1] if self.first_match_only else out

    def classes_named(self, initiator, names):
        self._gate(initiator)
        if self.reject_bad_names:
            if not names or isinstance(names, (str, bytes)):
                raise ValueError("names must be a non-empty sequence of str")
            if any(not isinstance(n, str) or not n.strip() for n in names):
                raise ValueError("every name must be a non-blank str")
        elif not names:
            return MeshResult.empty()
        seq = list(dict.fromkeys(names)) if self.dedupe else list(names)
        rows = [{"name": n, "uris": self._matches(n)} for n in seq]
        if not self.row_for_unmatched:
            rows = [r for r in rows if r["uris"]]
        return MeshResult.answered(rows) if rows else MeshResult.empty()


def _arm(g):
    check_mesh_graph_classes_named_contract(graph=g, fixture=FIXTURE)


def test_the_reference_passes_the_arm():
    _arm(_Graph())


def test_classes_named_is_a_service_read_and_the_protocol_has_it():
    assert "classes_named" in MESH_GRAPH_SERVICE_READS
    assert len(MESH_GRAPH_SERVICE_READS) == 8
    assert "classes_named" in dir(MeshGraph)
    assert inspect.signature(MeshGraph.classes_named).parameters.keys() == {"self", "initiator", "names"}


def _defect(**switches):
    return type("Defect", (_Graph,), switches)()


@pytest.mark.parametrize(
    "switches,why",
    [
        # saf's mutant: no class restriction, so the instance is matched and returned
        ({"restrict_to_classes": False}, "instance shadow"),
        ({"anchored": False}, "unanchored suffix"),
        ({"suffix_match_iris": True}, "iri suffix"),
        ({"find_unlabelled": False}, "unlabelled"),
        ({"first_match_only": True}, "ambiguous"),
        ({"row_for_unmatched": False}, "missing row"),
        ({"dedupe": False}, "duplicate row"),
        ({"reject_bad_names": False}, "validation: an empty names"),
    ],
    ids=["no-class-restriction", "unanchored", "iri-suffix", "drops-unlabelled",
         "first-match-only", "omits-unmatched-row", "duplicate-row", "accepts-empty-names"],
)
def test_each_planted_defect_fails_the_arm(switches, why):
    with pytest.raises(ConformanceFailure, match=f"graph.classes_named: {why}"):
        _arm(_defect(**switches))


def test_a_read_that_refuses_a_service_is_caught():
    class G(_Graph):
        def _gate(self, initiator):
            initiator.require_person("graph.classes_named")

    with pytest.raises(ConformanceFailure, match="graph.classes_named: identity: refused a SERVICE"):
        _arm(G())


def test_a_read_that_admits_a_delegate_is_caught():
    class G(_Graph):
        def _gate(self, initiator):
            return None

    with pytest.raises(ConformanceFailure, match="graph.classes_named: identity: admitted a DELEGATE"):
        _arm(G())


def test_a_read_that_refuses_a_delegate_with_the_service_refusal_is_caught():
    class G(_Graph):
        def _gate(self, initiator):
            if initiator.kind == "delegate":
                raise ServiceIdentityRefused("wrong condition")

    with pytest.raises(ConformanceFailure, match="wrong condition"):
        _arm(G())


def test_a_failed_outcome_for_a_store_that_was_asked_is_caught():
    class G(_Graph):
        def classes_named(self, initiator, names):
            self._gate(initiator)
            return MeshResult.failed("boom")

    with pytest.raises(ConformanceFailure, match="graph.classes_named: outcome"):
        _arm(G())


def test_a_row_with_extra_keys_is_caught():
    class G(_Graph):
        def classes_named(self, initiator, names):
            out = super().classes_named(initiator, names)
            return MeshResult.answered([{**r, "label": "x"} for r in out.rows])

    with pytest.raises(ConformanceFailure, match="graph.classes_named: rows"):
        _arm(G())


def test_the_reference_matching_rule_on_the_edges():
    g = _Graph()
    p = Initiator(subject="p", kind="person")
    row = lambda n: g.classes_named(p, [n]).rows[0]["uris"]  # noqa: E731
    assert row("cost:") == [] and row(":Unit") == [] and row("Unit") == []
    assert row("cost:Unit") == ["http://ex.org/ns/cost#Unit"]


# ── the fixture refuses a set of values that cannot tell the defect from the fix ──


def _fx(**over):
    return ClassesNamedFixture(**{**FIXTURE.model_dump(), **over})


def test_the_fixture_is_frozen():
    with pytest.raises(ValidationError):
        FIXTURE.class_uri = "x"


@pytest.mark.parametrize(
    "over",
    [
        {"shadowed_instance_uri": "http://ex.org/ns/mesh#Doc"},  # instance == class
        {"lookalike_uri": "http://ex.org/ns/tax#Rate"},  # a real namespace, not a lookalike
        {"iri_name": "http://ex.org/ns/cost#Unit"},  # equals the class it should only resemble
        {"instance_only_uri": "http://ex.org/data/other#Widget"},  # does not end the CURIE
        {"ambiguous_uris": ("http://ex.org/a/geo#Region",) * 2},
        {"unique_curie": "http://ex.org/cost#Unit"},  # an IRI, not a CURIE
    ],
)
def test_the_fixture_refuses_values_that_cannot_discriminate(over):
    with pytest.raises(ValidationError):
        _fx(**over)


# ── a service never reaches a write ──
#
# FOUND, not added for the arm: `tests/test_writer_interfaces.py` proves `Initiator.
# require_person_or_delegate` refuses a service, and `check_writer_offline` proves a writer does,
# but only over a one-method fake (`write_edge`). Nothing exercised every `MeshGraphWriter`
# method. This does, with the same service identity the arm above uses.

_SERVICE = Initiator(subject="conformance-service", kind="service")
_ID = EdgeIdentity(subject="s", verb="v", object="o", key="k")
_FILTER = EdgeIdentityFilter(subject="s")


class _Writer:
    def _gate(self, initiator, op):
        initiator.require_person_or_delegate(op)

    def write_edge(self, initiator, *, identity, payload=None):
        self._gate(initiator, "graph.write_edge")
        return MeshWriteResult.written()

    def delete_edges(self, initiator, *, identity_filter):
        self._gate(initiator, "graph.delete_edges")
        return MeshWriteResult.written()

    def has_edges(self, initiator, *, identity_filter):
        self._gate(initiator, "graph.has_edges")
        return MeshResult.empty()

    def write_node(self, initiator, *, label, id, payload=None):
        self._gate(initiator, "graph.write_node")
        return MeshWriteResult.written()

    def has_node(self, initiator, *, label, id):
        self._gate(initiator, "graph.has_node")
        return MeshResult.empty()

    def delete_node(self, initiator, *, label, id):
        self._gate(initiator, "graph.delete_node")
        return MeshWriteResult.written()


_WRITES = {
    "write_edge": lambda w, i: w.write_edge(i, identity=_ID),
    "delete_edges": lambda w, i: w.delete_edges(i, identity_filter=_FILTER),
    "has_edges": lambda w, i: w.has_edges(i, identity_filter=_FILTER),
    "write_node": lambda w, i: w.write_node(i, label="L", id="1"),
    "has_node": lambda w, i: w.has_node(i, label="L", id="1"),
    "delete_node": lambda w, i: w.delete_node(i, label="L", id="1"),
}


def test_the_table_covers_every_graph_writer_method():
    """So a method added to the Protocol later cannot slip past the refusal test below."""
    assert isinstance(_Writer(), MeshGraphWriter)
    assert set(_WRITES) == {n for n in dir(MeshGraphWriter) if not n.startswith("_")} - {"MODES"}


@pytest.mark.parametrize("name", sorted(_WRITES))
def test_a_service_is_refused_by_every_graph_writer_method(name):
    w = _Writer()
    with pytest.raises(ServiceIdentityRefused):
        _WRITES[name](w, _SERVICE)
    # positive control: the same call by a person is admitted
    assert _WRITES[name](w, Initiator(subject="p", kind="person")) is not None
