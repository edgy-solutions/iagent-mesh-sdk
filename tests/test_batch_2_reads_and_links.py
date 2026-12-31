"""Batch 2 of sdk-linux's missing methods (2026-12-28): `merge_links` on `MeshGraphWriter`,
`shape` and `labels_of` on `MeshGraph`, and `construct_where`, `holds_triples` and
`store_answers` on `MeshOntology`.

In-memory stores implement each one and pass its conformance check. Each check is then run
against a copy with one defect, and must fail. The writer is batch 1's, from
`tests/test_record_writes.py`, which now carries `merge_links` too.
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from iagent_mesh import (
    LABEL_NAME_PATTERN,
    ConformanceFailure,
    Initiator,
    ServiceIdentityRefused,
    MeshGraph,
    MeshGraphWriter,
    MeshOntology,
    MeshResult,
    MeshWriteResult,
    NodeMatch,
    ShapeFixture,
    check_graph_shape_contract,
    check_graph_writer_merge_links_contract,
    check_ontology_construct_where_contract,
    check_ontology_holds_triples_contract,
    check_store_answers_contract,
    check_writer_offline,
)
from tests.test_record_writes import Store, Writer, _blank

# ── merge_links ─────────────────────────────────────────────────────────────────────────────


def _merge_check(writer: Writer, store: Store) -> None:
    check_graph_writer_merge_links_contract(writer=writer, read_incoming=store.read_incoming)


def test_the_in_memory_store_passes_the_merge_links_check():
    store = Store()
    writer = Writer(store)
    assert isinstance(writer, MeshGraphWriter)
    _merge_check(writer, store)


def test_merge_links_refuses_a_service_and_admits_a_delegate():
    writer = Writer(Store())
    check_writer_offline(writer, operations=[
        ("graph.merge_links", lambda who: writer.merge_links(
            who, verb="V", source_labels=("L",), source_key={"k": "x"},
            target=NodeMatch(labels=("T",), equals={"id": "y"}))),
    ])


class MakesASourceForNothing(Writer):
    """Makes the source node before it knows a target matched, as a MERGE before the MATCH
    would."""

    def merge_links(self, initiator, *, source_labels, source_key, **kw):
        if "id" in source_key:
            self.s._upsert(source_labels[0], source_key["id"])
        return super().merge_links(initiator, source_labels=source_labels,
                                   source_key=source_key, **kw)


class AddsASecondLink(Writer):
    """CREATE where MERGE belongs: a repeat adds a link beside the first."""

    def merge_links(self, initiator, *, verb, **kw):
        if any(v == verb for _, v, _ in self.s.links):
            verb = f"{verb}\u200b"  # a second, distinct link of what reads as the same verb
        return super().merge_links(initiator, verb=verb, **kw)


class KeepsOnNone(Writer):
    """Skips a None value instead of removing the property."""

    def merge_links(self, initiator, *, properties={}, **kw):
        kept = {k: v for k, v in properties.items() if v is not None}
        return super().merge_links(initiator, properties=kept, **kw)


class TrustsTheTargetMatch(Writer):
    """Leaves the target's label check to NodeMatch's own validation."""

    def merge_links(self, initiator, *, target, **kw):
        if isinstance(target, NodeMatch) and not all(
                re.fullmatch(LABEL_NAME_PATTERN, l) for l in target.labels):
            target = NodeMatch(labels=("Unchecked",), equals=dict(target.equals))
        return super().merge_links(initiator, target=target, **kw)


@pytest.mark.parametrize("broken, expect", [
    (MakesASourceForNothing, "made a source node"),
    (TrustsTheTargetMatch, "built without validation"),
    (AddsASecondLink, "incoming links, expected exactly one"),
    (KeepsOnNone, "None must remove the link property"),
])
def test_the_merge_links_check_fails_a_store_with_its_defect(broken, expect):
    store = Store()
    with pytest.raises(ConformanceFailure, match=expect):
        _merge_check(broken(store), store)


# ── shape and labels_of ─────────────────────────────────────────────────────────────────────


class Graph:
    """Nodes as (labels, properties), links as (from index, verb, to index)."""

    def __init__(self, nodes: list, links: list, *, limit_passed: bool = False) -> None:
        self.nodes, self.links, self.limit_passed = nodes, links, limit_passed

    def _past_limit(self) -> MeshResult:
        return MeshResult.unreachable("the read passed its time limit")

    @staticmethod
    def _names(*names: Any) -> None:
        for n in names:
            if not isinstance(n, str) or not re.fullmatch(LABEL_NAME_PATTERN, n):
                raise ValueError(f"{n!r} is not a label name")

    def _inside(self, within: str) -> list:
        return [i for i, (ls, _) in enumerate(self.nodes) if within in ls]

    def _links(self, inside: list) -> set:
        return {(tuple(sorted(self.nodes[a][0])), v, tuple(sorted(self.nodes[b][0])))
                for a, v, b in self.links if a in inside and b in inside}

    def shape(self, initiator, *, within, touching=None):
        initiator.require_person("graph.shape")
        self._names(within, *(() if touching is None else (touching,)))
        if self.limit_passed:
            return self._past_limit()
        inside = self._inside(within)
        sets = {tuple(sorted(self.nodes[i][0])) for i in inside}
        links = self._links(inside)
        if touching is not None:
            links = {l for l in links if touching in l[0] or touching in l[2]}
            sets = {s for s in sets if touching in s}
            if not sets:
                return MeshResult.empty()
            sets |= {e for l in links for e in (l[0], l[2])}
        if not sets:
            return MeshResult.empty()
        return MeshResult.answered([{"labels": tuple(sorted(sets)),
                                     "links": tuple(sorted(links))}])

    def labels_of(self, initiator, *, within, uri):
        initiator.require_person("graph.labels_of")
        self._names(within)
        _blank(uri)
        if self.limit_passed:
            return self._past_limit()
        rows = [{"labels": tuple(sorted(ls))} for ls, p in self.nodes
                if within in ls and p.get("uri") == uri]
        return MeshResult.answered(rows) if rows else MeshResult.empty()


def _graph(cls: type = Graph, **kw: Any) -> Graph:
    nodes = [
        ({"Dom", "Part"}, {"uri": "u-1"}),
        ({"Dom", "Notice"}, {"uri": "n-1"}),
        ({"Dom", "Supplier"}, {}),
        ({"Other", "Part"}, {"uri": "u-out"}),
        ({"Dom", "Part", "Extra"}, {"uri": "u-1"}),
    ]
    links = [(0, "SUBJECT_TO", 1), (1, "ISSUED_BY", 2), (0, "LEAVES", 3)]
    return cls(nodes, links, **kw)


def _shape_fixture() -> ShapeFixture:
    part, notice, supplier = ("Dom", "Part"), ("Dom", "Notice"), ("Dom", "Supplier")
    return ShapeFixture(
        within="Dom",
        label_sets=(part, notice, supplier, ("Dom", "Extra", "Part")),
        links=((part, "SUBJECT_TO", notice), (notice, "ISSUED_BY", supplier)),
        touching="Supplier",
        touching_label_sets=(notice, supplier),
        touching_links=((notice, "ISSUED_BY", supplier),),
        outside_label="Other",
        outside_verb="LEAVES",
        empty_within="Nowhere",
        uri="u-1",
        uri_label_sets=(part, ("Dom", "Extra", "Part")),
        outside_uri="u-out",
        unlinked_touching="Extra",
        unlinked_touching_label_sets=(("Dom", "Extra", "Part"),),
    )


def _shape_check(cls: type) -> None:
    check_graph_shape_contract(_graph(cls), _shape_fixture(),
                               timed_out=_graph(cls, limit_passed=True))


def test_the_in_memory_graph_passes_the_shape_check():
    _shape_check(Graph)


def test_the_shape_check_leaves_the_time_limit_out_when_no_timed_out_graph_is_given():
    check_graph_shape_contract(_graph(), _shape_fixture())


class ShowsLinksLeavingWithin(Graph):
    def _links(self, inside: list) -> set:
        return {(tuple(sorted(self.nodes[a][0])), v, tuple(sorted(self.nodes[b][0])))
                for a, v, b in self.links if a in inside or b in inside}


class IgnoresTouching(Graph):
    def shape(self, initiator, *, within, touching=None):
        return super().shape(initiator, within=within)


class AdmitsAService(Graph):
    def shape(self, initiator, **kw):
        return super().shape(Initiator(subject="p", kind="person"), **kw)


class LabelsOfIgnoresWithin(Graph):
    def labels_of(self, initiator, *, within, uri):
        initiator.require_person("graph.labels_of")
        rows = [{"labels": tuple(sorted(ls))} for ls, p in self.nodes if p.get("uri") == uri]
        return MeshResult.answered(rows) if rows else MeshResult.empty()


class UnlinkedTouchingIsEmpty(Graph):
    def shape(self, initiator, *, within, touching=None):
        got = super().shape(initiator, within=within, touching=touching)
        if touching is not None and got.outcome == "answered" and not got.rows[0]["links"]:
            return MeshResult.empty()
        return got


class RaisesPastItsLimit(Graph):
    def _past_limit(self) -> MeshResult:
        raise TimeoutError("the read took too long")


class EmptyPastItsLimit(Graph):
    """Past its time limit it answers empty, as if the store had been asked, and does not raise."""

    def _past_limit(self) -> MeshResult:
        return MeshResult.empty()


class UnlinkedTouchingHasNoLabels(Graph):
    """For a touching label no link touches, it answers with no label sets as well as no links."""

    def shape(self, initiator, *, within, touching=None):
        got = super().shape(initiator, within=within, touching=touching)
        if touching is not None and got.outcome == "answered" and not got.rows[0]["links"]:
            return MeshResult.answered([{"labels": (), "links": ()}])
        return got


@pytest.mark.parametrize("broken, expect", [
    (ShowsLinksLeavingWithin, "answered labels=.*links="),
    (UnlinkedTouchingIsEmpty, "a label no link touches: outcome='empty'"),
    (RaisesPastItsLimit, "past its time limit it raised TimeoutError"),
    (EmptyPastItsLimit, "past its time limit: outcome='empty'"),
    (UnlinkedTouchingHasNoLabels, "which no link touches, answered labels=\\(\\) links=\\(\\)"),
    (IgnoresTouching, "does not discriminate"),
    (AdmitsAService, "answered a service"),
    (LabelsOfIgnoresWithin, "a uri outside within"),
])
def test_the_shape_check_fails_a_graph_with_its_defect(broken, expect):
    with pytest.raises(ConformanceFailure, match=expect):
        _shape_check(broken)


def test_the_shape_fixture_refuses_a_touching_that_keeps_every_link():
    f = _shape_fixture()
    with pytest.raises(ConformanceFailure, match="touching_links"):
        ShapeFixture(**{**f.__dict__, "touching": "Dom", "touching_links": f.links})


def test_the_shape_fixture_refuses_an_unlinked_touching_that_a_link_touches():
    f = _shape_fixture()
    with pytest.raises(ConformanceFailure, match="no link may have it at an end"):
        ShapeFixture(**{**f.__dict__, "unlinked_touching": "Part",
                        "unlinked_touching_label_sets": (("Dom", "Part"),)})


# ── construct_where, holds_triples, store_answers ──────────────────────────────────────────

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
G1, G2, G3 = "http://internal/D", "http://internal/D_INSTANCES", "http://internal/X"
RULE, CHANGE_CLASS = "http://x/Rule", "http://x/changeClass"
_TRIPLES = [
    (G1, "http://x/r1", RDF_TYPE, f"<{RULE}>"),
    (G1, "http://x/r1", "http://x/cond", '"false"^^xsd:boolean'),
    (G2, "http://x/c1", CHANGE_CLASS, "<http://x/cc1>"),
    (G2, "http://x/c1", "http://x/label", '"Major"@en'),
    (G2, "http://x/r1", "http://x/note", '"typed in G1 only"@en'),
    (G1, "http://x/x1", "http://x/label", '"unselected"@en'),
    (G3, "http://x/r2", RDF_TYPE, f"<{RULE}>"),
    (G3, "http://x/r2", "http://x/cond", '"true"^^xsd:boolean'),
]


def _iris(where: str, values: Any, *, required: bool = False) -> tuple:
    if isinstance(values, str):
        raise ValueError(f"{where} is a bare str")
    values = tuple(values)
    if (required and not values) or any(not isinstance(v, str) or not v.strip() for v in values):
        raise ValueError(f"{where} is empty or holds a blank IRI")
    return values


class Ontology:
    MODES: tuple = ()

    def __init__(self, triples: list = _TRIPLES, up: bool = True,
                 vocabulary: tuple = (RULE, CHANGE_CLASS)) -> None:
        self.t, self.up, self.vocabulary = triples, up, frozenset(vocabulary)

    def _service_may(self, initiator, types: tuple, preds: tuple) -> None:
        if initiator.kind == "service" and not {*types, *preds} <= self.vocabulary:
            raise ServiceIdentityRefused("ontology.construct_where: a service reads the rule "
                                         "vocabulary only")

    def ask(self, initiator, *, iri, graph=None):
        raise NotImplementedError

    def construct(self, initiator, *, subject, graph=None):
        raise NotImplementedError

    def _term(self, o: str) -> str:
        return o

    def _in(self, graph: str, wanted: tuple) -> bool:
        return graph in wanted

    def construct_where(self, initiator, *, graphs, of_type=(), with_predicate=()):
        initiator.require_person_or_service("ontology.construct_where")
        graphs = _iris("graphs", graphs, required=True)
        types, preds = _iris("of_type", of_type), _iris("with_predicate", with_predicate)
        if not types and not preds:
            raise ValueError("no type and no predicate would read every triple")
        self._service_may(initiator, types, preds)
        picked = set()
        for g in {G for G, *_ in self.t if self._in(G, graphs)}:
            here = [(s, p, o) for G, s, p, o in self.t if G == g]
            subjects = {s for s, p, o in here
                        if (p == RDF_TYPE and o.strip("<>") in types) or p in preds}
            picked |= {(s, p, o) for s, p, o in here if s in subjects}
        if not picked:
            return MeshResult.empty()
        return MeshResult.answered([f"<{s}> <{p}> {self._term(o)} ." for s, p, o in sorted(picked)])

    def holds_triples(self, initiator, *, graphs):
        initiator.require_person_or_service("ontology.holds_triples")
        graphs = _iris("graphs", graphs, required=True)
        if any(self._in(G, graphs) for G, *_ in self.t):
            return MeshResult.answered([{"holds": True}])
        return MeshResult.empty()

    def store_answers(self):
        if self.up:
            return MeshResult.answered([{"answers": True}])
        return MeshResult.unreachable("the store did not answer")


def _construct_check(impl: Ontology) -> None:
    check_ontology_construct_where_contract(
        impl, graphs=(G1, G2), of_type=(RULE,), with_predicate=(CHANGE_CLASS,),
        type_terms=('"false"^^xsd:boolean',), predicate_terms=('"Major"@en',),
        unselected_terms=('"unselected"@en', '"true"^^xsd:boolean'),
        cross_graph_terms=('"typed in G1 only"@en',),
        absent_type="http://x/Nothing",
        service_vocabulary=(RULE, CHANGE_CLASS), content_type="http://x/Part")


def _holds_check(impl: Ontology) -> None:
    check_ontology_holds_triples_contract(impl, filled_graph=G1,
                                          empty_graph="http://internal/EMPTY")


def test_the_in_memory_ontology_passes_the_three_checks():
    impl = Ontology()
    assert isinstance(impl, MeshOntology)
    _construct_check(impl)
    _holds_check(impl)
    check_store_answers_contract(Ontology(), Ontology(up=False))


class DropsTypes(Ontology):
    def _term(self, o: str) -> str:
        return re.sub(r'"(\^\^\S+|@\S+)$', '"', o)


class ReadsEveryGraph(Ontology):
    def _in(self, graph: str, wanted: tuple) -> bool:
        return True


class SelectsAcrossGraphs(Ontology):
    """A subject typed in one named graph brings in its triples from every graph named."""

    def construct_where(self, initiator, *, graphs, of_type=(), with_predicate=()):
        got = super().construct_where(initiator, graphs=graphs, of_type=of_type,
                                      with_predicate=with_predicate)
        if got.outcome != "answered":
            return got
        subjects = {r.split(">")[0].lstrip("<") for r in got.rows}
        extra = [f"<{s}> <{p}> {o} ." for G, s, p, o in self.t if G in graphs and s in subjects]
        return MeshResult.answered(sorted(set(got.rows) | set(extra)))


class AdmitsADelegate(Ontology):
    def construct_where(self, initiator, **kw):
        return super().construct_where(Initiator(subject="s", kind="service"), **kw)


class ServiceReadsContent(Ontology):
    def _service_may(self, initiator, types, preds):
        return None


class ChecksTheFirstTermOnly(Ontology):
    def _service_may(self, initiator, types, preds):
        super()._service_may(initiator, types[:1], preds[:1])


class ChecksTypesOnly(Ontology):
    def _service_may(self, initiator, types, preds):
        super()._service_may(initiator, types, ())


class RefusesAPersonContent(Ontology):
    def _service_may(self, initiator, types, preds):
        super()._service_may(Initiator(subject="s", kind="service"), types, preds)


class FallbackAnswers(Ontology):
    def store_answers(self):
        return MeshResult.answered([{"answers": True}])


class RaisesWhenDown(Ontology):
    def store_answers(self):
        if not self.up:
            raise ConnectionError("refused")
        return super().store_answers()


@pytest.mark.parametrize("broken, expect", [
    (DropsTypes, "does not contain"),
    (ReadsEveryGraph, "which it does not select"),
    (SelectsAcrossGraphs, "contains '\"typed in G1 only\"@en'"),
    (AdmitsADelegate, "answered a delegate"),
    # ADDED 2026-12-31, saf's ruling: a service reads the rule vocabulary only
    (ServiceReadsContent, "a service asked for a content type and was answered"),
    (ChecksTheFirstTermOnly, "a service asked for a rule type and a content type"),
    (ChecksTypesOnly, "a service asked for a content type as a predicate"),
    (RefusesAPersonContent, "a person asking for a content type was refused"),
])
def test_the_construct_where_check_fails_a_store_with_its_defect(broken, expect):
    with pytest.raises(ConformanceFailure, match=expect):
        _construct_check(broken())


def test_the_holds_triples_check_fails_a_store_that_reads_every_graph():
    with pytest.raises(ConformanceFailure, match="a graph that holds none"):
        _holds_check(ReadsEveryGraph())


@pytest.mark.parametrize("broken, expect", [
    (FallbackAnswers, "expected 'unreachable'"),
    (RaisesWhenDown, "must report unreachable and never raise"),
])
def test_the_store_answers_check_fails_a_probe_that_cannot_fail(broken, expect):
    with pytest.raises(ConformanceFailure, match=expect):
        check_store_answers_contract(broken(), broken(up=False))


# ── what it costs implementers ─────────────────────────────────────────────────────────────


def _stub(protocol: type, leave_out: tuple) -> Any:
    names = [n for n in dir(protocol) if not n.startswith("_") and n != "MODES"]
    attrs: dict = {n: (lambda self, *a, **k: None) for n in names if n not in leave_out}
    if hasattr(protocol, "MODES"):
        attrs["MODES"] = ()
    return type("Stub", (), attrs)()


@pytest.mark.parametrize("protocol, new", [
    (MeshGraphWriter, ("merge_links",)),
    (MeshGraph, ("shape", "labels_of")),
    (MeshOntology, ("construct_where", "holds_triples", "store_answers")),
])
def test_a_class_without_the_new_methods_no_longer_passes_isinstance(protocol, new):
    assert isinstance(_stub(protocol, ()), protocol)
    for name in new:
        assert not isinstance(_stub(protocol, (name,)), protocol), name


def test_merge_links_reports_a_count_and_no_watermark():
    store = Store()
    writer = Writer(store)
    writer.write_node(Initiator(subject="p", kind="person"), label="T", id="t", payload={})
    got = writer.merge_links(Initiator(subject="p", kind="person"), verb="V",
                             source_labels=("S",), source_key={"k": "x"},
                             target=NodeMatch(labels=("T",), equals={"id": "t"}))
    assert got == MeshWriteResult.written(count=1)
