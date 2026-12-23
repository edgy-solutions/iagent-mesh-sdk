"""``MeshGraph.class_edges``: a reference implementation passes the arm, and each planted defect
fails it with a distinctive message. The arm is only worth having if each defect is caught."""

from __future__ import annotations

from typing import Optional, Sequence

import pytest

from iagent_mesh import (
    ClassEdgesFixture,
    ConformanceFailure,
    Initiator,
    MeshGraph,
    MeshResult,
    check_mesh_graph_class_edges_contract,
)
from iagent_mesh.interfaces import MESH_GRAPH_SERVICE_READS

PERSON = Initiator(subject="person:chris", kind="person")

SUB = "subClassOf"
LONE, S, P1, P2, G = "urn:c:lone", "urn:c:s", "urn:c:p1", "urn:c:p2", "urn:c:g"
K, N, M = "urn:c:k", "urn:c:n", "urn:c:m"
CHAIN = tuple(f"urn:c:chain{i}" for i in range(5))
INST, INST2 = "urn:i:widget-7", "urn:i:gadget-9"

CLASSES = {u: ["Class", "OntologyClass"] for u in
           (LONE, S, P1, P2, G, K, N, M, *CHAIN)}
CLASSES[S] = ["Thing", "OntologyClass", "Class"]   # unsorted on purpose; the store's own order
EDGES = [
    (S, P1, SUB), (S, P2, SUB), (P1, G, SUB), (P2, G, SUB),
    (N, K, "relatesTo"),
    (M, INST2, "hasPart"),
    *[(CHAIN[i], CHAIN[i + 1], SUB) for i in range(4)],
]


class _Ref:
    """A reference in-memory ``MeshGraph.class_edges``; ``defect`` plants one named fault."""

    MODES: tuple[str, ...] = ()

    def __init__(self, defect: Optional[str] = None):
        self.defect = defect

    def class_edges(self, initiator, uris: Sequence[str], *, ancestors_of=None, max_hops=8):
        d = self.defect
        if d == "admits_service":
            initiator.require_person_or_service("graph.class_edges")
        else:
            initiator.require_person("graph.class_edges")
        if d != "accepts_empty" and not uris:
            raise ValueError("uris is empty")
        if isinstance(uris, str):
            raise ValueError("uris is a bare str")
        if any(not u.strip() for u in uris):
            raise ValueError("blank uri")
        if ancestors_of is not None and not ancestors_of.strip():
            raise ValueError("blank ancestors_of")
        if isinstance(max_hops, bool) or not 1 <= max_hops <= 8:
            raise ValueError("max_hops out of range")
        hops = 8 if d == "ignores_max_hops" else max_hops

        asked = set(uris)
        in_uris = {u for u in asked if u in CLASSES}
        nodes = set(in_uris)
        edges: list[tuple[str, str, str]] = []
        if d == "echoes_instance":
            nodes |= {u for u in asked if u not in CLASSES}

        for s, t, r in EDGES:
            out_hit = s in in_uris
            in_hit = t in in_uris and d != "outgoing_only"
            if not (out_hit or in_hit):
                continue
            if d != "non_class_edge" and (s not in CLASSES or t not in CLASSES):
                continue
            edges.append((s, t, r))
            if d == "neighbour_nodes":
                nodes |= {x for x in (s, t) if x in CLASSES}

        if ancestors_of is not None and ancestors_of in CLASSES:
            nodes.add(ancestors_of)
            frontier = [ancestors_of]
            for _ in range(hops):
                nxt = []
                for c in frontier:
                    ups = [(s, t, r) for s, t, r in EDGES if s == c and r == SUB]
                    if d == "one_predecessor":
                        ups = sorted(ups)[:1]
                    for e in ups:
                        edges.append(e)
                        nodes.add(e[1])
                        nxt.append(e[1])
                frontier = nxt

        if d == "no_lone_node":
            touched = {x for e in edges for x in e[:2]}
            nodes = {n for n in nodes if n in touched}
        if d != "duplicates":
            edges = sorted(set(edges))
        else:
            edges = sorted(edges)
        rows = [{"kind": "node", "uri": u, "labels": sorted(CLASSES.get(u, []))}
                for u in sorted(nodes)]
        rows += [{"kind": "edge", "source": s, "target": t, "relationship": r}
                 for s, t, r in edges]
        return MeshResult.answered(rows) if rows else MeshResult.empty()


def _fixture() -> ClassEdgesFixture:
    return ClassEdgesFixture(
        person=PERSON, lone_class=LONE, subject=S, parents=(P1, P2),
        walk_nodes=(S, P1, P2, G),
        walk_edges=((S, P1, SUB), (S, P2, SUB), (P1, G, SUB), (P2, G, SUB)),
        linked_class=K, incoming_neighbour=N, incoming_edge=(N, K, "relatesTo"),
        instance_uri=INST, mixed_class=M, instance_neighbour=INST2,
        chain=CHAIN, chain_max_hops=2,
    )


def _run(defect=None):
    check_mesh_graph_class_edges_contract(graph=_Ref(defect), fixture=_fixture())


def test_the_reference_passes_the_arm():
    _run()


def test_the_reference_is_not_a_mesh_graph_alone_and_the_read_is_person_only():
    assert "class_edges" not in MESH_GRAPH_SERVICE_READS
    assert not isinstance(_Ref(), MeshGraph)  # a MeshGraph needs every read, not this one only


@pytest.mark.parametrize("defect,message", [
    ("one_predecessor", "dropped edges"),
    ("no_lone_node", "must still get its node row"),
    ("outgoing_only", "was not returned with its direction"),
    ("echoes_instance", "was revealed"),
    ("non_class_edge", "an edge to the non-class neighbour"),
    ("ignores_max_hops", "was not honoured"),
    ("duplicates", "appears more than once"),
    ("accepts_empty", "empty uris was accepted"),
    ("admits_service", "accepted a service identity"),
    ("neighbour_nodes", "a node row for"),
])
def test_each_planted_defect_fails_the_arm(defect, message):
    with pytest.raises(ConformanceFailure, match=message) as exc:
        _run(defect)
    assert str(exc.value).startswith("graph.class_edges: ")


def test_a_fixture_whose_chain_never_passes_the_limit_is_refused():
    f = _fixture()
    short = ClassEdgesFixture(**{**f.__dict__, "chain": CHAIN[:3]})
    with pytest.raises(ConformanceFailure, match="chain must reach beyond"):
        check_mesh_graph_class_edges_contract(graph=_Ref(), fixture=short)


def test_a_fixture_with_one_parent_is_refused():
    f = _fixture()
    same = ClassEdgesFixture(**{**f.__dict__, "parents": (P1, P1)})
    with pytest.raises(ConformanceFailure, match="does not discriminate"):
        check_mesh_graph_class_edges_contract(graph=_Ref(), fixture=same)
