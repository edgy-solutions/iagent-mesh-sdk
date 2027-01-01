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
from iagent_mesh.interfaces import EdgeIdentity, EdgeIdentityFilter, NodeMatch
from iagent_mesh.interfaces import DelegateIdentityRefused, ServiceIdentityRefused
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
    bare_local="Unit",
    blank_side_name=":Unit",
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
    bare_by_suffix = False
    blank_side_by_suffix = False
    instance_fallback_for_curies = False  # an instance answers a CURIE no class matches
    instance_exact = frozenset()  # instance uris that match by equality
    reverse_uris = False
    sort_rows_by_name = False
    uris_as_tuple = False
    uris_with_a_non_str = False

    def _gate(self, initiator):
        initiator.require_person_or_service("graph.classes_named")

    def _validate(self, names):
        if not names or isinstance(names, (str, bytes)):
            raise ValueError("names must be a non-empty sequence of str")
        if any(not isinstance(n, str) for n in names):
            raise ValueError("every name must be a str")
        if any(n == "" for n in names):
            raise ValueError("an empty name")
        if any(not n.strip() for n in names):
            raise ValueError("a blank name")
        return list(names)

    def _matches(self, name):
        pool = set(CLASSES) if self.restrict_to_classes else set(CLASSES) | INSTANCES
        if not self.find_unlabelled:
            pool = {u for u in pool if CLASSES.get(u, "x") is not None}
        if "://" in name:
            hit = {u for u in pool if u == name} | (set(self.instance_exact) & {name})
            if self.suffix_match_iris:
                tail = name.rsplit("/", 1)[-1]
                hit |= {u for u in pool if u.endswith("/" + tail)}
            return self._order(hit)
        prefix, sep, local = name.partition(":")
        hit = {u for u in pool if u == name} | (set(self.instance_exact) & {name})
        if sep and prefix.strip() and local.strip():
            tail = ("/" if self.anchored else "") + prefix + "#" + local
            hit |= {u for u in pool if u.endswith(tail)}
            if self.instance_fallback_for_curies and not (hit & set(CLASSES)):
                hit |= {u for u in INSTANCES if u.endswith("/" + prefix + "#" + local)}
        elif self.bare_by_suffix and not sep:
            hit |= {u for u in pool if u.endswith("#" + name)}
        elif self.blank_side_by_suffix and sep and local.strip():
            hit |= {u for u in pool if u.endswith("#" + local)}
        return self._order(hit)

    def _order(self, hit):
        out = sorted(hit, reverse=self.reverse_uris)
        out = out[:1] if self.first_match_only else out
        if self.uris_as_tuple:
            return tuple(out)
        if self.uris_with_a_non_str:
            return [*out, 7]
        return out

    def classes_named(self, initiator, names):
        self._gate(initiator)
        names = self._validate(names)
        seq = list(dict.fromkeys(names)) if self.dedupe else list(names)
        if self.sort_rows_by_name:
            seq = sorted(seq)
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


_SHADOWED_INST = FIXTURE.shadowed_instance_uri
_ONLY_INST = FIXTURE.instance_only_uri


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
        ({"bare_by_suffix": True}, "bare local"),
        ({"blank_side_by_suffix": True}, "blank side"),
        ({"reverse_uris": True}, "unsorted"),
        ({"sort_rows_by_name": True}, "row order"),
        ({"uris_as_tuple": True}, "rows: 'uris' must be a list of str"),
        ({"uris_with_a_non_str": True}, "rows: 'uris' must be a list of str"),
        # H18: a CURIE only an instance ends in
        ({"instance_fallback_for_curies": True}, "instance only"),
        # H19, H20: an instance's own uri, by equality
        ({"instance_exact": frozenset({_SHADOWED_INST})}, r"instance exact \(shadowed\)"),
        ({"instance_exact": frozenset({_ONLY_INST})}, r"instance exact \(instance only\)"),
    ],
    ids=["no-class-restriction", "unanchored", "iri-suffix", "drops-unlabelled",
         "first-match-only", "omits-unmatched-row", "duplicate-row", "bare-local-by-suffix",
         "blank-side-by-suffix", "unsorted-uris", "rows-sorted-by-name", "uris-a-tuple",
         "uris-a-non-str", "instance-by-curie-fallback", "instance-equal-shadowed",
         "instance-equal-instance-only"],
)
def test_each_planted_defect_fails_the_arm(switches, why):
    with pytest.raises(ConformanceFailure, match=f"graph.classes_named: {why}"):
        _arm(_defect(**switches))


def _skipping(case, replacement):
    """A store whose validation lets one case through, as ``replacement`` says."""
    def _validate(self, names):
        out = replacement(self, names)
        return out if out is not None else _Graph._validate(self, names)
    return type("Skips_" + case, (_Graph,), {"_validate": _validate})()


_VALIDATION_DEFECTS = {
    "an empty names": lambda self, n: [] if not n and not isinstance(n, (str, bytes)) else None,
    "a bare str as names": lambda self, n: [n] if isinstance(n, str) else None,
    "bytes as names": lambda self, n: [n.decode()] if isinstance(n, bytes) else None,
    "a non-str entry": lambda self, n: (
        [str(x) for x in n] if not isinstance(n, (str, bytes)) and n
        and any(not isinstance(x, str) for x in n) else None),
    "a blank entry": lambda self, n: (
        [x for x in n] if not isinstance(n, (str, bytes)) and n
        and any(isinstance(x, str) and x and not x.strip() for x in n) else None),
    "an empty-string entry": lambda self, n: (
        list(n) if not isinstance(n, (str, bytes)) and n == [""] else None),
}


@pytest.mark.parametrize("case", sorted(_VALIDATION_DEFECTS))
def test_each_validation_row_has_a_defect_that_skips_it(case):
    # `_skipping` returns the names unvalidated for exactly one row; the arm must name that row
    with pytest.raises(ConformanceFailure, match=f"graph.classes_named: validation: {case} must raise"):
        _arm(_skipping(case, _VALIDATION_DEFECTS[case]))


def test_a_validation_that_raises_type_error_is_caught():
    class G(_Graph):
        def _validate(self, names):
            if any(not isinstance(n, str) for n in names if not isinstance(names, (str, bytes))):
                raise TypeError("entries must be str")
            return super()._validate(names)

    with pytest.raises(ConformanceFailure,
                       match="graph.classes_named: validation: a non-str entry raised TypeError"):
        _arm(G())


def test_a_read_that_validates_before_the_identity_check_is_caught():
    class ValidatesBeforeIdentity(_Graph):
        def classes_named(self, initiator, names):
            names = self._validate(names)
            return super().classes_named(initiator, names)

    with pytest.raises(ConformanceFailure, match="graph.classes_named: identity order"):
        _arm(ValidatesBeforeIdentity())


def test_a_read_that_refuses_a_person_is_caught():
    class G(_Graph):
        def _gate(self, initiator):
            if initiator.kind == "person":
                raise DelegateIdentityRefused("no people here")
            initiator.require_person_or_service("graph.classes_named")

    with pytest.raises(ConformanceFailure, match="graph.classes_named: identity: refused a PERSON"):
        _arm(G())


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


def test_a_read_that_refuses_a_service_for_bad_names_is_caught():
    # A service is admitted; its bad names are a ValueError, never an identity refusal. Every
    # good-names call admits the service, so only check (i)'s validation loop sees this.
    class ServiceRefusedOnBadNames(_Graph):
        def classes_named(self, initiator, names):
            self._gate(initiator)
            try:
                self._validate(names)
            except ValueError as e:
                if initiator.kind == "service":
                    raise ServiceIdentityRefused(f"bad names from a service: {e}") from e
                raise
            return super().classes_named(initiator, names)

    with pytest.raises(ConformanceFailure,
                       match="graph.classes_named: identity: refused a service while validating"):
        _arm(ServiceRefusedOnBadNames())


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
        # H35: the tail of iri_name is no class's /prefix#Local, so the row would test nothing
        {"iri_name": "http://elsewhere.example/other/cost#Other"},
        {"bare_local": "Other"},
        {"bare_local": "cost:Unit"},
        {"blank_side_name": "x:Unit"},
        {"blank_side_name": ":Other"},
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

    def edge_payloads(self, initiator, *, identity_filter, fields):
        self._gate(initiator, "graph.edge_payloads")
        return MeshResult.empty()

    # added 2026-12-28, batch 1 of sdk-linux's missing methods
    def write_record(self, initiator, *, label, id, properties, on_create=None, links=(),
                     sequence):
        self._gate(initiator, "graph.write_record")
        return MeshWriteResult.written(watermark=1)

    def update_records(self, initiator, *, label, equals, set=None, append=None,
                       only_if_absent=(), only_if_present=(), sequence):
        self._gate(initiator, "graph.update_records")
        return MeshWriteResult.written(count=0)

    def delete_node_if_unlinked(self, initiator, *, label, id):
        self._gate(initiator, "graph.delete_node_if_unlinked")
        return MeshWriteResult.written(count=0)

    def delete_links(self, initiator, *, verb, source, target):
        self._gate(initiator, "graph.delete_links")
        return MeshWriteResult.written(count=0)

    def merge_links(self, initiator, *, verb, source_labels, source_key, target,
                    properties={}):
        self._gate(initiator, "graph.merge_links")
        return MeshWriteResult.written(count=0)

    # added 2026-12-31, batch 3
    def linked_sources(self, initiator, *, verb, source_labels, source_key, target):
        self._gate(initiator, "graph.linked_sources")
        return MeshResult.answered([{"targets": 0, "sources": ()}])


_WRITES = {
    "write_edge": lambda w, i: w.write_edge(i, identity=_ID),
    "delete_edges": lambda w, i: w.delete_edges(i, identity_filter=_FILTER),
    "has_edges": lambda w, i: w.has_edges(i, identity_filter=_FILTER),
    "write_node": lambda w, i: w.write_node(i, label="L", id="1"),
    "has_node": lambda w, i: w.has_node(i, label="L", id="1"),
    "delete_node": lambda w, i: w.delete_node(i, label="L", id="1"),
    "edge_payloads": lambda w, i: w.edge_payloads(i, identity_filter=_FILTER, fields=["note"]),
    "write_record": lambda w, i: w.write_record(i, label="L", id="1", properties={},
                                                sequence="s"),
    "update_records": lambda w, i: w.update_records(i, label="L", equals={"id": "1"},
                                                    set={"a": 1}, sequence="s"),
    "delete_node_if_unlinked": lambda w, i: w.delete_node_if_unlinked(i, label="L", id="1"),
    "delete_links": lambda w, i: w.delete_links(
        i, verb="V", source=NodeMatch(labels=("L",), equals={"id": "1"}),
        target=NodeMatch(labels=("L",), equals={"id": "2"})),
    "merge_links": lambda w, i: w.merge_links(
        i, verb="V", source_labels=("L",), source_key={"k": "x"},
        target=NodeMatch(labels=("L",), equals={"id": "2"})),
    "linked_sources": lambda w, i: w.linked_sources(
        i, verb="V", source_labels=("L",), source_key="k",
        target=NodeMatch(labels=("L",), equals={"id": "2"})),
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
