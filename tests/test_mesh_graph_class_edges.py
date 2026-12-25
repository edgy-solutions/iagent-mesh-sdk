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
from iagent_mesh.interfaces import (
    MESH_GRAPH_SERVICE_READS,
    DelegateIdentityRefused,
    ServiceIdentityRefused,
)

PERSON = Initiator(subject="person:chris", kind="person")

SUB = "subClassOf"
LONE, S, P1, P2, G = "urn:c:lone", "urn:c:s", "urn:c:p1", "urn:c:p2", "urn:c:g"
K, N, M, OUT = "urn:c:k", "urn:c:n", "urn:c:m", "urn:c:out"
CHAIN = tuple(f"urn:c:chain{i}" for i in range(5))
INST, INST2 = "urn:i:widget-7", "urn:i:gadget-9"

CLASSES = {u: ["Class", "OntologyClass"] for u in
           (LONE, S, P1, P2, G, K, N, M, OUT, *CHAIN)}
CLASSES[S] = ["Thing", "OntologyClass", "Class"]   # unsorted on purpose; the store's own order
EDGES = [
    (S, P1, SUB), (S, P2, SUB), (P1, G, SUB), (P2, G, SUB),
    (N, K, "relatesTo"),
    (G, OUT, "relatesTo"),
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
        elif d == "admits_delegate":
            if initiator.kind != "delegate":
                initiator.require_person("graph.class_edges")
        elif d == "service_wrong_refusal" and initiator.kind == "service":
            raise DelegateIdentityRefused("wrong type")
        elif d == "delegate_wrong_refusal" and initiator.kind == "delegate":
            raise ServiceIdentityRefused("wrong type")
        else:
            initiator.require_person("graph.class_edges")
        if d != "accepts_empty" and not uris:
            raise ValueError("uris is empty")
        if isinstance(uris, str) and d != "accepts_bare_str":
            if d == "bare_str_type_error":
                raise TypeError("uris is a bare str")
            raise ValueError("uris is a bare str")
        if d != "accepts_blank_entry" and any(not u.strip() for u in uris):
            raise ValueError("blank uri")
        if d != "accepts_blank_ancestors_of" and ancestors_of is not None \
                and not ancestors_of.strip():
            raise ValueError("blank ancestors_of")
        if d != "accepts_bool_max_hops" and isinstance(max_hops, bool):
            raise ValueError("max_hops is a bool")
        if max_hops < (0 if d == "accepts_max_hops_0" else 1):
            raise ValueError("max_hops below 1")
        if max_hops > (9 if d == "accepts_max_hops_9" else 8):
            raise ValueError("max_hops above 8")
        hops = 8 if d == "ignores_max_hops" else max_hops
        if d == "walks_one_short":
            hops = max(hops - 1, 0)

        asked = set(uris)
        in_uris = {u for u in asked if u in CLASSES}
        if d == "answered_for_nothing" and not in_uris and not (
                ancestors_of is not None and ancestors_of in CLASSES):
            return MeshResult.answered([{"kind": "node", "uri": "x", "labels": []}])
        nodes = set(in_uris)
        edges: list[tuple[str, str, str]] = []
        if d == "echoes_instance":
            nodes |= {u for u in asked if u not in CLASSES}
        if d == "refuses_instance" and asked - in_uris:
            return MeshResult.failed("cannot read an instance")

        for s, t, r in EDGES:
            out_hit = s in in_uris
            in_hit = t in in_uris and d != "outgoing_only"
            if not (out_hit or in_hit):
                continue
            if d != "non_class_edge" and (s not in CLASSES or t not in CLASSES):
                continue
            if d == "drops_outgoing_edge" and out_hit and not in_hit and r != SUB:
                continue
            if d == "reverses_outgoing_edge" and out_hit and not in_hit and r != SUB:
                edges.append((t, s, r))
                continue
            if d == "reverses_incoming_edge" and in_hit and not out_hit and r != SUB:
                edges.append((t, s, r))
                continue
            edges.append((s, t, r))
            if d == "outgoing_far_node" and out_hit and t in CLASSES:
                nodes.add(t)
            if d == "neighbour_nodes":
                nodes |= {x for x in (s, t) if x in CLASSES}

        if ancestors_of is not None and ancestors_of in CLASSES:
            nodes.add(ancestors_of)
            frontier = [ancestors_of]
            for i in range(hops):
                nxt = []
                for c in frontier:
                    if d == "follows_every_relationship":
                        ups = [e for e in EDGES if e[0] == c]
                    else:
                        ups = [e for e in EDGES if e[0] == c and e[2] == SUB]
                    if d == "one_predecessor":
                        ups = sorted(ups)[:1]
                    for e in ups:
                        if not (d == "last_edge_missing" and i == hops - 1):
                            edges.append(e)
                        nodes.add(e[1])
                        nxt.append(e[1])
                frontier = nxt
            if d == "extra_walk_edge":
                edges.append((G, LONE, "relatesTo"))
            if d == "extra_edge_many" and len(uris) > 3:
                edges.append((G, LONE, "relatesTo"))

        if d == "no_lone_node":
            touched = {x for e in edges for x in e[:2]}
            nodes = {n for n in nodes if n in touched}
        if d != "duplicates":
            edges = sorted(set(edges))
        else:
            edges = sorted(edges)
        if d == "edges_unsorted":
            edges = sorted(edges, reverse=True)
        node_uris = sorted(nodes, reverse=(d == "nodes_unsorted"))
        rows = [{"kind": "node", "uri": u,
                 "labels": (CLASSES.get(u, []) if d == "labels_unsorted"
                            else sorted(CLASSES.get(u, [])))}
                for u in node_uris]
        if d == "node_extra_key":
            rows = [{**r, "extra": 1} for r in rows]
        if d == "dup_nodes" and len(uris) > 3 and rows:
            rows.insert(1, dict(rows[0]))
        erows = [{"kind": "edge", "source": s, "target": t, "relationship": r}
                 for s, t, r in edges]
        if d == "edge_extra_key":
            erows = [{**r, "extra": 1} for r in erows]
        if d == "lone_edge" and LONE in in_uris:
            erows.append({"kind": "edge", "source": LONE, "target": LONE, "relationship": "x"})
        rows = erows + rows if d == "node_after_edge" else rows + erows
        return MeshResult.answered(rows) if rows else MeshResult.empty()


def _fixture() -> ClassEdgesFixture:
    return ClassEdgesFixture(
        person=PERSON, lone_class=LONE, subject=S, parents=(P1, P2),
        walk_nodes=(S, P1, P2, G),
        walk_edges=((S, P1, SUB), (S, P2, SUB), (P1, G, SUB), (P2, G, SUB)),
        linked_class=K, incoming_neighbour=N, incoming_edge=(N, K, "relatesTo"),
        instance_uri=INST, mixed_class=M, instance_neighbour=INST2,
        chain=CHAIN, chain_max_hops=2, leaving_edge=(G, OUT, "relatesTo"),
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
    # the outgoing one-hop edge, and its far end
    ("outgoing_far_node", "the far end of an outgoing edge"),
    ("drops_outgoing_edge", "the outgoing edge .* was not returned"),
    # direction: a one-hop edge returned with its ends swapped (rev-b, #49)
    ("reverses_outgoing_edge", "the outgoing edge .* was not returned"),
    ("reverses_incoming_edge", "the incoming edge .* was not returned"),
    # row shape
    ("node_after_edge", "a node row follows an edge row"),
    ("node_extra_key", "a node row must hold exactly"),
    ("labels_unsorted", "labels must be a sorted list"),
    ("edge_extra_key", "an edge row must hold exactly"),
    # a lone class has no edge rows
    ("lone_edge", "produced edge rows"),
    # an instance is a read that still answers for the class beside it
    ("refuses_instance", "produced 'failed', not 'answered'"),
    # cut short, both the node check and the edge check
    ("walks_one_short", "cut short: no node row"),
    ("last_edge_missing", "cut short: missing edges"),
    # order and duplicates, node rows and edge rows
    ("nodes_unsorted", "node rows are not sorted"),
    ("dup_nodes", "a node appears more than once"),
    ("edges_unsorted", "edge rows are not sorted"),
    # validation, one row each
    ("accepts_bare_str", "a bare str as uris was accepted"),
    ("accepts_blank_entry", "a blank entry in uris was accepted"),
    ("accepts_blank_ancestors_of", "a blank ancestors_of was accepted"),
    ("accepts_max_hops_0", "max_hops 0 was accepted"),
    ("accepts_max_hops_9", "max_hops 9 was accepted"),
    ("accepts_bool_max_hops", "max_hops True was accepted"),
    ("bare_str_type_error", "raised TypeError, not ValueError"),
    # identity
    ("admits_delegate", "accepted a delegate identity"),
    ("service_wrong_refusal", "was refused with DelegateIdentityRefused, not ServiceIdentityRefused"),
    ("delegate_wrong_refusal", "was refused with ServiceIdentityRefused, not DelegateIdentityRefused"),
    # the empty outcome, and an exact edge set
    ("answered_for_nothing", "produced 'answered', not 'empty'"),
    ("extra_walk_edge", "the walk returned extra edges"),
    ("follows_every_relationship", "the walk returned extra edges"),
    ("extra_edge_many", "edge rows are not exactly the walk plus"),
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


@pytest.mark.parametrize("changes,message", [
    ({"incoming_neighbour": P1, "incoming_edge": (P1, K, "relatesTo")},
     "incoming_neighbour must be on no walk"),
    ({"chain": (G, *CHAIN[1:])}, "chain must not meet walk_nodes"),
    ({"walk_nodes": (P1, P2, G), "walk_edges": ((P1, G, SUB), (P2, G, SUB), (S, P1, SUB),
                                                (S, P2, SUB))}, "subject must be in walk_nodes"),
    ({"leaving_edge": (G, OUT, SUB)}, "leaving_edge must be a non-subclass edge"),
    ({"leaving_edge": (LONE, OUT, "relatesTo")}, "leaving_edge must be a non-subclass edge"),
    ({"leaving_edge": (G, P1, "relatesTo")}, "leaving_edge must be a non-subclass edge"),
    ({"walk_edges": ((S, P1, SUB), (S, P2, SUB), (P1, G, SUB), (P2, G, SUB), (G, OUT, "relatesTo"))},
     "walk_edges must not hold the leaving_edge"),
])
def test_a_bad_fixture_is_refused(changes, message):
    bad = ClassEdgesFixture(**{**_fixture().__dict__, **changes})
    with pytest.raises(ConformanceFailure, match=message):
        check_mesh_graph_class_edges_contract(graph=_Ref(), fixture=bad)
