"""`MeshGraphRouteReads` and `check_graph_route_reads_contract`: the code-only sibling of
`MeshGraphExplore` (`docs/governed_query_path_spec.md` section 7, ruled 2026-12-18). No
engine implements this yet.

The three conditions are the explore arm's, and every test names the one it covers:

- **C1**: gate before the answer is built, before ordering, before the cap, before a node is followed;
- **C2**: what was gated out is recorded for audit and never returned;
- **C3**: the person's identity is the gate input; a service or a delegate is refused.

Each of the six gaps has its own tag, one per way an implementation could leave it open:

- **G1** a lookup by a key property the implementation declares;
- **G2** equality on declared properties only;
- **G3** a closure over one relationship, to a depth the implementation declares, gated at every node;
- **G4** ordering by one declared property, then the cap (so the gate runs before both);
- **G5** a continuation cursor that is opaque and bound to the initiator and the query;
- **G6** a batched one-hop existence check, each start gated.

Three more tags: "declarations" (what the engine's owner must set), "fixture" (a store that cannot
tell a gate from no gate is refused before it is trusted) and "caps". A test about the interface's
shape, with none of these, says "no condition".

The reference store is a dict with a server-side cursor table, so its cursors are opaque by
construction. Each defect below is one way to break one condition or gap, and the check must go
red on it with that tag; the positive control shows the check is not red on everything.
"""
from __future__ import annotations

import base64
import inspect
import json
import re
import secrets
from types import MappingProxyType
from typing import Optional, Sequence

import pytest
from pydantic import ValidationError

from iagent_mesh.conformance import (
    ConformanceFailure,
    RouteReadsFixture,
    check_graph_route_reads_contract,
)
from iagent_mesh.interfaces import (
    EXPLORE_OPERATIONS,
    ROUTE_READ_OPERATIONS,
    ClosureStep,
    CursorRefused,
    DelegateIdentityRefused,
    EntityIdentity,
    Initiator,
    MeshGraphExplore,
    MeshGraphRouteReads,
    NeighbourCheck,
    RedactionRecord,
    RoutePage,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult

ALICE = Initiator(subject="alice", kind="person")  # the reader: may not read what is hidden
BOB = Initiator(subject="bob", kind="person")  # reads everything

FIND, CLOSURE, NB = ROUTE_READ_OPERATIONS[:3]  # `neighbours` has its own file
CAP = 2
ITEM, NODE, PARTY = "Item", "Node", "Party"

# find: V and H share a colour; the crowd shares another. CH is hidden and has the highest rank.
V, H, ABSENT = "urn:i:visible", "urn:i:hidden", "urn:i:never"
CROWD = [f"urn:i:c{n}" for n in range(1, 6)]  # ranks 10..50, all readable
CH = "urn:i:chidden"  # rank 99, hidden
# closure over DEPENDS_ON, declared depth 3. Uris are chosen so that uri order is not hops order.
S, A1, A2, CN, DN, EN = "urn:n:s", "urn:n:z1", "urn:n:z2", "urn:n:b", "urn:n:c", "urn:n:e"
HN, BEHIND = "urn:n:h", "urn:n:behind"
# has_neighbours over OWNS
P1, Q1, P2, HP, HS = "urn:p:1", "urn:p:q1", "urn:p:2", "urn:p:h2", "urn:p:hs"

# uri order of G_NEW and G_OLD is the opposite of their newest-first order
G_HAS, G_NEW, G_OLD = "urn:i:g-has", "urn:i:g-z-new", "urn:i:g-a-old"
G_OUT = "urn:i:g-outside"
ENTITIES = {
    V: (ITEM, {"key": "K1", "color": "red", "tag": "v", "rank": 5}),
    H: (ITEM, {"key": "K2", "color": "red", "tag": "h", "rank": 6}),
    **{u: (ITEM, {"key": f"C{n}", "color": "blue", "tag": "c", "rank": 10 * n})
       for n, u in enumerate(CROWD, 1)},
    CH: (ITEM, {"key": "CH", "color": "blue", "tag": "c", "rank": 99}),
    # absent: G_HAS has a tag and the newest rank; G_NEW and G_OLD lack one (G_NIL's is None)
    G_HAS: (ITEM, {"key": "G0", "color": "green", "tag": "t", "rank": 80}),
    G_NEW: (ITEM, {"key": "G1", "color": "green", "rank": 70}),
    G_OLD: (ITEM, {"key": "G2", "color": "green", "tag": None, "rank": 60}),
    G_OUT: (ITEM, {"key": "G3", "color": "yellow", "rank": 55}),  # lacks a tag, not green
    **{u: (NODE, {}) for u in (S, A1, A2, CN, DN, EN, HN, BEHIND)},
    **{u: (PARTY, {}) for u in (P1, Q1, P2, HP, HS)},
}
EDGES = {
    "DEPENDS_ON": {S: [A1, A2, HN], A1: [CN], CN: [DN], DN: [EN, S], HN: [BEHIND]},
    "OWNS": {P1: [Q1], P2: [HP], HS: [Q1]},
}
HIDDEN = {H, CH, HN, HP, HS}
GRANTS = {"alice": set(ENTITIES) - HIDDEN, "bob": set(ENTITIES)}


def _fixture(**over) -> RouteReadsFixture:
    args = dict(
        reader=ALICE, full_reader=BOB, absent_uri=ABSENT, find_label=ITEM,
        visible_uri=V, hidden_uri=H,
        pair_equals={"color": "red"}, hidden_equals={"tag": "h"}, empty_equals={"tag": "none"},
        key_equals={"key": "K1"}, undeclared_property="secret", order_property="rank",
        crowd_equals={"color": "blue"}, crowd_order_desc=list(reversed(CROWD)),
        crowd_hidden_uri=CH,
        closure_relationship="DEPENDS_ON", undeclared_relationship="OTHER", closure_start=S,
        closure_expected={A1: (1, S), A2: (1, S), CN: (2, A1), DN: (3, CN)},
        closure_hidden=HN, closure_behind_hidden=BEHIND, closure_beyond_depth=EN,
        neighbour_relationship="OWNS", start_with_readable=P1, start_with_only_hidden=P2,
        hidden_start=HS,
        absent_property="tag", absent_equals={"color": "green"}, absent_has_uri=G_HAS,
        absent_lacks_desc=[G_NEW, G_OLD], absent_outside_uri=G_OUT,
    )
    args.update(over)
    return RouteReadsFixture(**args)


class _ReadOnlyRecorder:
    """Base-class bookkeeping: every public operation records one transaction, ``True`` for
    the driver's read-only mode. A defect subclass that overrides an operation is still covered;
    one that opens a write transaction appends ``False`` itself."""

    _OPS = tuple(op.rsplit(".", 1)[-1] for op in ROUTE_READ_OPERATIONS)
    _silent_ops: tuple = ()

    def __getattribute__(self, name):
        attr = object.__getattribute__(self, name)
        if name not in _ReadOnlyRecorder._OPS or name in object.__getattribute__(self, "_silent_ops"):
            return attr

        def recorded(*a, **k):
            self.__dict__.setdefault("txns", []).append(True)
            return attr(*a, **k)

        return recorded


class _R(_ReadOnlyRecorder):
    """The reference implementation. Small hooks (``_person``, ``_record``, ``_encode``,
    ``_resume`` and the rest) are where a defect subclass breaks exactly one thing."""

    MODES: tuple = ()
    RESULT_CAP = CAP
    MATCH_PROPERTIES = {ITEM: ("key", "color", "tag")}
    ORDER_PROPERTIES = {ITEM: ("rank",)}
    FIELD_PROPERTIES = {ITEM: ()}
    CLOSURE_DEPTHS = {"DEPENDS_ON": 3}

    def __init__(self) -> None:
        self.audit: list[RedactionRecord] = []
        self.cursors: dict = {}

    # ── the gate, the audit write, the identity boundary ──
    def _person(self, who: Initiator, op: str) -> None:
        self._cur = (who, op)  # lets a defect break one call and leave the others alone
        who.require_person(op)

    def _may_read(self, who: Initiator, uri: str) -> bool:
        return uri in GRANTS.get(who.subject, set())

    def _record(self, who: Initiator, op: str, n: int) -> None:
        self.audit.append(RedactionRecord(subject=who.subject, operation=op, redacted_count=n))

    def _gate(self, who: Initiator, op: str, uris: Sequence[str]) -> list[str]:
        passed = [u for u in uris if self._may_read(who, u)]
        if len(passed) != len(uris):
            self._record(who, op, len(uris) - len(passed))
        return passed

    # ── cursors: server-side, so opaque; bound to the person, the operation and the query ──
    def _encode(self, token: str, last: Optional[str]) -> str:
        return token

    def _refused(self, op: str) -> CursorRefused:
        return CursorRefused(f"{op}: this cursor was not issued to you for this query")

    def _issue(self, who: Initiator, op: str, query: tuple, offset: int, last: Optional[str]) -> str:
        cursor = self._encode(secrets.token_urlsafe(16), last)
        self.cursors[cursor] = (who.subject, op, query, offset)
        return cursor

    def _resume(self, who: Initiator, op: str, query: tuple, cursor: Optional[str]) -> int:
        if cursor is None:
            return 0
        if cursor not in self.cursors:  # "" is never in the table, so it is refused
            raise self._refused(op)
        subject, cop, cquery, offset = self.cursors[cursor]
        if (subject, cop, cquery) != (who.subject, op, query):
            raise self._refused(op)
        return offset

    # ── paging ──
    def _next_offset(self, offset: int) -> int:
        return offset + self.RESULT_CAP

    def _reported_cap(self, cut: int) -> int:
        return self.RESULT_CAP

    def _cut_count(self, cut: int, offset: int, hidden: int) -> int:
        return cut

    def _wrap(self, page: RoutePage) -> MeshResult:
        return MeshResult.answered([page])

    def _page(self, who, op, query, items, offset, hidden=0) -> MeshResult:
        kept = tuple(items[offset: offset + self.RESULT_CAP])
        if not kept:
            return MeshResult.empty()
        cut = self._cut_count(len(items) - offset - len(kept), offset, hidden)
        nxt = self._issue(who, op, query, self._next_offset(offset), None) if cut else None
        return self._wrap(RoutePage(items=kept, cap=self._reported_cap(cut), cut_short_by=cut,
                                    next_cursor=nxt))

    # ── find ──
    def _matches(self, label: str, equals, absent=()) -> list[str]:
        return [u for u, (lab, props) in ENTITIES.items()
                if lab == label and all(k in props and props[k] == v for k, v in equals.items())
                and all(props.get(k) is None for k in absent)]

    def _check_find_args(self, label, equals, order_by, absent=()) -> None:
        if isinstance(absent, str):
            raise ValueError("absent must be a sequence of property names, not one str")
        for key in (*equals, *absent):
            if not isinstance(key, str) or not key.strip():
                raise ValueError("absent names a blank property")
            if key not in self.MATCH_PROPERTIES.get(label, ()):
                raise ValueError(f"{key!r} is not a property of {label!r} that find may match on")
        if set(equals) & set(absent):
            raise ValueError(f"{sorted(set(equals) & set(absent))} is in both equals and absent")
        if order_by is not None and order_by not in self.ORDER_PROPERTIES.get(label, ()):
            raise ValueError(f"{order_by!r} is not a property of {label!r} that find may order by")

    def _order(self, uris: list[str], order_by: Optional[str], descending: bool) -> list[str]:
        uris = sorted(uris)
        if order_by is None:
            return uris
        have = [u for u in uris if order_by in ENTITIES[u][1]]
        lack = [u for u in uris if order_by not in ENTITIES[u][1]]
        # a stable sort with reverse=True keeps equal values in uri order, as ties must be
        have.sort(key=lambda u: ENTITIES[u][1][order_by], reverse=descending)
        return have + lack

    def _query(self, label, equals, absent, order_by, descending) -> tuple:
        return (label, tuple(sorted(equals.items())), tuple(sorted(absent)), order_by, descending)

    def find(self, initiator, *, label, equals=MappingProxyType({}), absent=(), order_by=None,
             descending=False, cursor=None):
        self._person(initiator, FIND)
        self._check_find_args(label, equals, order_by, absent)
        query = self._query(label, equals, absent, order_by, descending)
        offset = self._resume(initiator, FIND, query, cursor)
        matched = self._matches(label, equals, absent)
        passed = self._gate(initiator, FIND, matched)
        ordered = self._order(passed, order_by, descending)
        return self._page(initiator, FIND, query,
                          [EntityIdentity(uri=u, label=ENTITIES[u][0]) for u in ordered], offset,
                          hidden=len(matched) - len(passed))

    # ── closure ──
    def _depth(self, relationship: str) -> int:
        if relationship not in self.CLOSURE_DEPTHS:
            raise ValueError(f"{relationship!r} has no declared closure depth")
        return self.CLOSURE_DEPTHS[relationship]

    def _walk(self, who, start, relationship, depth) -> Optional[list[ClosureStep]]:
        if start not in ENTITIES:
            return None
        if not self._may_read(who, start):
            self._record(who, CLOSURE, 1)
            return None
        reached: dict = {}
        hidden: set = set()
        frontier, seen = [start], {start}
        for hops in range(1, depth + 1):
            nxt = []
            for u in sorted(frontier):
                for v in EDGES.get(relationship, {}).get(u, []):
                    if v in seen:
                        continue
                    seen.add(v)
                    if self._may_read(who, v):
                        reached[v] = (hops, u)
                        nxt.append(v)
                    else:
                        hidden.add(v)  # ends this branch: it is not followed
            frontier = nxt
        if hidden:
            self._record(who, CLOSURE, len(hidden))
        return [ClosureStep(uri=v, label=ENTITIES[v][0], hops=h, via=u)
                for v, (h, u) in sorted(reached.items(), key=lambda kv: (kv[1][0], kv[0]))]

    def _shape_steps(self, steps: list[ClosureStep], start: str) -> list:
        return steps

    def closure(self, initiator, *, from_identity, relationship, cursor=None):
        self._person(initiator, CLOSURE)
        depth = self._depth(relationship)
        query = (from_identity, relationship)
        offset = self._resume(initiator, CLOSURE, query, cursor)
        steps = self._walk(initiator, from_identity, relationship, depth)
        if not steps:
            return MeshResult.empty()
        return self._page(initiator, CLOSURE, query, self._shape_steps(steps, from_identity),
                          offset)

    # ── has_neighbours ──
    def _check_batch(self, from_identities) -> None:
        if not from_identities:
            raise ValueError("has_neighbours needs at least one start")
        if len(from_identities) > self.RESULT_CAP:
            raise ValueError(f"{len(from_identities)} starts is more than RESULT_CAP")

    def _gate_starts(self, who, present: list[str]) -> list[str]:
        return self._gate(who, NB, present)

    def _gate_neighbours(self, who, near: list[str]) -> list[str]:
        return self._gate(who, NB, near)

    def _out(self, uri, relationship, to_label) -> list[str]:
        rels = [relationship] if relationship else list(EDGES)
        return [v for r in rels for v in EDGES.get(r, {}).get(uri, [])
                if to_label is None or ENTITIES[v][0] == to_label]

    def has_neighbours(self, initiator, *, from_identities, relationship=None, to_label=None):
        self._person(initiator, NB)
        self._check_batch(from_identities)
        unique = list(dict.fromkeys(from_identities))
        starts = self._gate_starts(initiator, [u for u in unique if u in ENTITIES])
        rows = [NeighbourCheck(uri=u, has_neighbour=bool(
            self._gate_neighbours(initiator, self._out(u, relationship, to_label))))
            for u in starts]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def neighbours(self, initiator, **kw):
        """Present only so `isinstance` holds; the `neighbours` arm has its own file and store."""
        raise NotImplementedError


def _run(reads, fixture: Optional[RouteReadsFixture] = None) -> None:
    check_graph_route_reads_contract(reads=reads, fixture=fixture or _fixture(),
                                     read_audit=lambda: list(reads.audit),
                                     read_only_transactions=lambda: list(reads.__dict__.get("txns", [])))


def _pre(op: str) -> str:
    return re.escape(op) + ": "


# ── the interface itself (no condition) ─────────────────────────────────────────────────────


def test_the_reference_store_is_a_MeshGraphRouteReads():
    """No condition. The Protocol is runtime-checkable, as the other read Protocols are."""
    assert isinstance(_R(), MeshGraphRouteReads)


def test_an_implementation_missing_a_declaration_is_not_a_MeshGraphRouteReads():
    """No condition. The four declarations have no default here: lacking one, it is not one."""
    class Lacking:
        MODES = ()
        RESULT_CAP = 2
        MATCH_PROPERTIES = {}
        ORDER_PROPERTIES = {}
        FIELD_PROPERTIES = {}

        def find(self): ...
        def closure(self): ...
        def has_neighbours(self): ...
        def neighbours(self): ...

    assert not isinstance(Lacking(), MeshGraphRouteReads)
    Lacking.CLOSURE_DEPTHS = {}
    assert isinstance(Lacking(), MeshGraphRouteReads)


def test_find_and_closure_take_no_depth_so_a_caller_cannot_pass_one():
    """G3. The depth is declared per relationship; the signature has no place for a caller's."""
    assert set(inspect.signature(MeshGraphRouteReads.closure).parameters) == {
        "self", "initiator", "from_identity", "relationship", "cursor"}
    assert set(inspect.signature(MeshGraphRouteReads.find).parameters) == {
        "self", "initiator", "label", "equals", "absent", "order_by", "descending", "cursor"}
    assert set(inspect.signature(MeshGraphRouteReads.has_neighbours).parameters) == {
        "self", "initiator", "from_identities", "relationship", "to_label"}


def test_the_explore_interface_is_unchanged_and_the_sibling_is_not_its_subclass():
    """No condition. #29's four model-facing operations stay as they are; the route reads are a
    sibling that never joins the model's catalogue."""
    methods = {n for n, v in vars(MeshGraphExplore).items()
               if inspect.isfunction(v) and not n.startswith("_")}
    assert methods == {"discover", "traverse", "fetch_content", "count_accessible"}
    assert EXPLORE_OPERATIONS == ("graph.explore.discover", "graph.explore.traverse",
                                  "graph.explore.fetch_content", "graph.explore.count_accessible")
    assert MeshGraphExplore not in MeshGraphRouteReads.__mro__
    assert not set(EXPLORE_OPERATIONS) & set(ROUTE_READ_OPERATIONS)


def test_the_operation_names_are_the_ones_require_person_is_given():
    """C3. Each refusal names the operation that refused."""
    assert ROUTE_READ_OPERATIONS == ("graph.route.find", "graph.route.closure",
                                     "graph.route.has_neighbours", "graph.route.neighbours")
    service = Initiator(subject="svc", kind="service")
    r = _R()
    calls = (lambda: r.find(service, label=ITEM),
             lambda: r.closure(service, from_identity=S, relationship="DEPENDS_ON"),
             lambda: r.has_neighbours(service, from_identities=[P1]))
    for op, call in zip(ROUTE_READ_OPERATIONS[:3], calls):
        with pytest.raises(ServiceIdentityRefused, match=re.escape(op)):
            call()


def test_the_route_rows_are_frozen_and_refuse_extra_fields():
    """C2. A row cannot pick up a field that says something was withheld."""
    with pytest.raises(ValidationError):
        ClosureStep(uri="u", label="L", hops=1, via="v", hidden_beyond=3)
    with pytest.raises(ValidationError):
        NeighbourCheck(uri="u", has_neighbour=True, hidden_neighbours=1)
    with pytest.raises(ValidationError):
        RoutePage(items=(EntityIdentity(uri="u", label="L"),), cap=1, cut_short_by=0, denied=1)
    with pytest.raises(ValidationError):
        ClosureStep(uri="u", label="L", hops=1, via="v").uri = "w"
    with pytest.raises(ValidationError):
        NeighbourCheck(uri="u", has_neighbour=True).has_neighbour = False
    with pytest.raises(ValidationError):
        ClosureStep(uri="u", label="L", hops=0, via="v")  # the start is never a step


_ONE = (EntityIdentity(uri="u", label="L"),)
_TWO = (EntityIdentity(uri="u", label="L"), EntityIdentity(uri="v", label="L"))


@pytest.mark.parametrize("kwargs,why", [
    (dict(items=_TWO, cap=1, cut_short_by=0), r"2 items on a page whose cap is 1"),
    (dict(items=_ONE, cap=2, cut_short_by=1, next_cursor="c"), r"cut short only when it is full"),
    (dict(items=_TWO, cap=2, cut_short_by=1), r"must carry a cursor"),
    (dict(items=_TWO, cap=2, cut_short_by=0, next_cursor="c"), r"only such a page carries one"),
    (dict(items=_TWO, cap=2, cut_short_by=1, next_cursor=""), r"empty string"),
    (dict(items=(), cap=2, cut_short_by=0), r"at least 1"),
])
def test_a_RoutePage_refuses_every_shape_that_would_say_something_untrue(kwargs, why):
    """G5, caps. Over the cap, cut short without being full, a cut page with no cursor, a cursor
    on a page that was not cut, an empty-string cursor, and no items at all."""
    with pytest.raises(ValidationError, match=why):
        RoutePage(**kwargs)
    RoutePage(items=_TWO, cap=2, cut_short_by=1, next_cursor="c")  # the one valid cut shape


# ── the positive control and the fixture guards ───────────────────────────────────────────


def test_a_conforming_store_passes():
    """C1, C2, C3 and G1 to G6 together. Without this, every red below could be a check that
    fails everything."""
    _run(_R())


def test_a_fixture_naming_one_person_twice_is_refused():
    """C3. The check needs two people, or a gate on the person cannot be told from no gate."""
    with pytest.raises(ValueError, match="two different people"):
        _fixture(full_reader=ALICE)


def test_a_fixture_with_a_non_person_is_refused():
    """C3. Both people must be people."""
    with pytest.raises(ValueError, match="both be people"):
        _fixture(reader=Initiator(subject="svc", kind="service"))


@pytest.mark.parametrize("over,why", [
    (dict(pair_equals={"key": "K1"}), r"find: fixture: full_reader's find\(pair_equals\)"),
    (dict(hidden_equals={"color": "red"}), r"find: fixture: hidden_equals must match"),
    (dict(crowd_hidden_uri=CROWD[0]), r"find: fixture: full_reader's crowd_equals"),
    (dict(closure_relationship="NOPE"), r"closure: fixture: closure_relationship must be declared"),
    (dict(closure_behind_hidden="urn:n:nowhere"), r"closure: fixture: full_reader's closure must contain"),
    (dict(closure_beyond_depth=A1), r"closure: fixture: closure_beyond_depth must lie beyond"),
    (dict(closure_expected={A1: (1, S), A2: (1, S)}), r"closure: fixture: closure_expected must hold more"),
    (dict(crowd_order_desc=[CROWD[4], CROWD[3]]), r"find: fixture: crowd_order_desc must hold more"),
    (dict(hidden_start=A1), r"has_neighbours: fixture: full_reader's has_neighbours must answer true"),
])
def test_fixture_a_fixture_that_cannot_tell_a_gate_from_none_is_refused(over, why):
    """Fixture. Each field the check relies on is checked against full_reader first, before it is
    trusted, and the failure names the field."""
    with pytest.raises(ConformanceFailure, match=why):
        _run(_R(), _fixture(**over))


def test_fixture_a_hidden_entity_the_reader_may_also_read_is_caught_as_C1():
    """C1, fixture. When the reader can read everything, the gate is not what is under test; the
    check reds on the leak rather than passing on a fixture that proves nothing."""
    class ReaderReadsAll(_R):
        def _may_read(self, who, uri):
            return True

    with pytest.raises(ConformanceFailure, match=_pre(FIND) + r"C1: reader found hidden_uri"):
        _run(ReaderReadsAll())


# ── defects: one per failing site of the check ──────────────────────────────────────────────

DEFECTS = []


def defect(match: str):
    def register(cls):
        DEFECTS.append(pytest.param(cls, match, id=cls.__name__))
        return cls
    return register


def _find_answer(*uris: str, cut: int = 0, cursor=None, cap: int = CAP) -> MeshResult:
    return MeshResult.answered([RoutePage(
        items=tuple(EntityIdentity(uri=u, label=ITEM) for u in uris), cap=cap, cut_short_by=cut,
        next_cursor=cursor)])


# declarations

@defect(r"graph\.route: declarations: the implementation must declare RESULT_CAP")
class NoCap(_R):
    RESULT_CAP = None


@defect(r"graph\.route: declarations: the implementation must declare RESULT_CAP")
class CapOfOne(_R):
    RESULT_CAP = 1


@defect(r"graph\.route: declarations: the implementation must declare MATCH_PROPERTIES, a Mapping")
class MatchPropertiesNotAMapping(_R):
    MATCH_PROPERTIES = ["key"]


@defect(r"graph\.route: declarations: the implementation must declare CLOSURE_DEPTHS, a Mapping")
class NoDepths(_R):
    CLOSURE_DEPTHS = None


@defect(r"graph\.route: declarations: every CLOSURE_DEPTHS value")
class ADepthOfZero(_R):
    CLOSURE_DEPTHS = {"DEPENDS_ON": 0}


# caps: the page

@defect(_pre(FIND) + r"caps: an answered read must carry exactly one RoutePage row")
class RowsNotAPage(_R):
    def _wrap(self, page):
        return MeshResult.answered(list(page.items))


@defect(_pre(FIND) + r"caps: the page says its cap is 3")
class PageSaysAnotherCap(_R):
    def _reported_cap(self, cut):
        return self.RESULT_CAP + 1 if cut == 0 else self.RESULT_CAP


# G2 with C1 and C2: equality gated, audited, and nothing in-band

@defect(_pre(FIND) + r"C1: reader found hidden_uri by equality")
class FindUngated(_R):
    def _gate(self, who, op, uris):
        return list(uris)


@defect(_pre(FIND) + r"C1: reader did not find visible_uri")
class FindRefusesEverything(_R):
    def _may_read(self, who, uri):
        return who.subject == "bob"


@defect(_pre(FIND) + r"C1: reader's find\(pair_equals\) must return visible_uri alone")
class FindAddsAnEntityThePairDoesNotMatch(_R):
    def find(self, initiator, *, label, equals=MappingProxyType({}), **kw):
        if initiator.subject == "alice" and dict(equals) == {"color": "red"}:
            self._gate(initiator, FIND, [H])
            return _find_answer(V, CROWD[0])
        return super().find(initiator, label=label, equals=equals, **kw)


@defect(_pre(FIND) + r"C2: one hidden match was gated out")
class FindWritesNoAudit(_R):
    def _record(self, who, op, n):
        if op != FIND:
            super()._record(who, op, n)


@defect(_pre(FIND) + r"C2: one hidden match was gated out")
class FindAuditsTheWrongSubject(_R):
    def _record(self, who, op, n):
        super()._record(Initiator(subject="someone-else", kind="person") if op == FIND else who,
                        op, n)


@defect(_pre(FIND) + r"C2: one hidden match was gated out")
class FindAuditsTheWrongOperation(_R):
    def _record(self, who, op, n):
        super()._record(who, "graph.explore.discover" if op == FIND else op, n)


@defect(_pre(FIND) + r"C2: an answered find carries detail")
class FindSaysSomethingWasHidden(_R):
    def find(self, initiator, **kw):
        r = super().find(initiator, **kw)
        if r.outcome == "answered" and initiator.subject == "alice" and kw.get("equals") == {"color": "red"}:
            return r.model_copy(update={"detail": "1 result hidden"})
        return r


@defect(_pre(FIND) + r"C1: a query whose only match is hidden")
class HiddenOnlyAnswersUnlikeNothing(_R):
    def find(self, initiator, **kw):
        r = super().find(initiator, **kw)
        if r.outcome == "empty" and self._matches(kw["label"], kw.get("equals", {})):
            return MeshResult.failed("not permitted")
        return r


# G1: a lookup by a declared key

@defect(_pre(FIND) + r"G1: a lookup by a declared key must return that entity alone")
class KeyLookupIgnoresTheKey(_R):
    def _matches(self, label, equals, absent=()):
        if set(equals) == {"key"}:
            equals = {}
        return super()._matches(label, equals, absent)


# G2 / G4: only declared properties

@defect(_pre(FIND) + r"G2: a caller can match on a property the implementation did not declare")
class AcceptsAnUndeclaredMatchProperty(_R):
    def _check_find_args(self, label, equals, order_by, absent=()):
        super()._check_find_args(label, {}, order_by, absent)


@defect(_pre(FIND) + r"G2: .*got KeyError")
class UndeclaredMatchPropertyRaisesTheWrongThing(_R):
    def _check_find_args(self, label, equals, order_by, absent=()):
        if any(k not in self.MATCH_PROPERTIES[label] for k in equals):
            raise KeyError("no such property")


@defect(_pre(FIND) + r"G4: a caller can order by a property the implementation did not declare")
class AcceptsAnUndeclaredOrderProperty(_R):
    def _check_find_args(self, label, equals, order_by, absent=()):
        super()._check_find_args(label, equals, None, absent)  # "secret" is on no entity: uri order


# G2, absent: "has no value for" a declared property

@defect(_pre(FIND) + r"G2: absent excluded nothing")
class AbsentIgnored(_R):
    def _matches(self, label, equals, absent=()):
        return super()._matches(label, equals)


@defect(_pre(FIND) + r"G2: a property in both equals and absent was accepted")
class AbsentOverlapWithEqualsAccepted(_R):
    def _check_find_args(self, label, equals, order_by, absent=()):
        super()._check_find_args(label, equals, order_by, tuple(k for k in absent if k not in equals))


@defect(_pre(FIND) + r"G2: a caller can name an undeclared property in absent")
class AbsentUnknownPropertyAccepted(_R):
    def _check_find_args(self, label, equals, order_by, absent=()):
        super()._check_find_args(label, equals, order_by,
                                 tuple(k for k in absent if k in self.MATCH_PROPERTIES[label]))


@defect(_pre(FIND) + r"G2: absent must keep every matching entity that lacks")
class AbsentAppliedAfterTheCap(_R):
    """Cuts the ordered matches to the cap, then drops what has the property."""
    def find(self, initiator, *, label, equals=MappingProxyType({}), absent=(), **kw):
        self._check_find_args(label, equals, kw.get("order_by"), absent)
        got = super().find(initiator, label=label, equals=equals, **kw)
        if got.outcome != "answered" or not absent:
            return got
        keep = [i for i in got.rows[0].items if ENTITIES[i.uri][1].get(absent[0]) is None]
        return _find_answer(*[i.uri for i in keep]) if keep else MeshResult.empty()


@defect(_pre(FIND) + r"G2: equals stopped filtering once absent was given")
class AbsentDropsEquals(_R):
    def _matches(self, label, equals, absent=()):
        return super()._matches(label, {} if absent else equals, absent)


@defect(_pre(FIND) + r"G2: with order_by descending, absent's first rows")
class AbsentIgnoresDescending(_R):
    def find(self, initiator, *, absent=(), **kw):
        self._abs = bool(absent)
        return super().find(initiator, absent=absent, **kw)

    def _order(self, uris, order_by, descending):
        return super()._order(uris, order_by, False if getattr(self, "_abs", False) else descending)


@defect(_pre(FIND) + r"G5: a cursor issued for one absent set was served for another")
class CursorNotBoundToAbsent(_R):
    def _query(self, label, equals, absent, order_by, descending):
        return super()._query(label, equals, (), order_by, descending)


# G4: order, then the cap, with the gate before both

@defect(_pre(FIND) + r"G4: order; the first page is")
class OrderByIgnored(_R):
    def _order(self, uris, order_by, descending):
        if self._cur[0].subject == "alice":
            return super()._order(uris, None, False)
        return super()._order(uris, order_by, descending)


@defect(_pre(FIND) + r"G4: the gate must run before ordering and the cap")
class CapAppliedBeforeTheGate(_R):
    def find(self, initiator, *, label, equals=MappingProxyType({}), absent=(), order_by=None,
             descending=False, cursor=None):
        self._person(initiator, FIND)
        self._check_find_args(label, equals, order_by, absent)
        query = (label, tuple(sorted(equals.items())), tuple(sorted(absent)), order_by, descending)
        offset = self._resume(initiator, FIND, query, cursor)
        cut = self._order(self._matches(label, equals, absent), order_by, descending)[: self.RESULT_CAP]
        passed = self._gate(initiator, FIND, cut)
        cursor_out = self._issue(initiator, FIND, query, self.RESULT_CAP, None) if offset == 0 and False else None
        return _find_answer(*passed, cursor=cursor_out) if passed else MeshResult.empty()


@defect(_pre(FIND) + r"G4: order; ascending must reverse the order")
class DescendingIgnored(_R):
    def _order(self, uris, order_by, descending):
        return super()._order(uris, order_by, True)


@defect(_pre(FIND) + r"caps: .*C2: it counts an entity the reader may not see")
class CutShortCountsAHiddenEntity(_R):
    def _cut_count(self, cut, offset, hidden):
        return cut + hidden if offset == 0 and cut > 0 else cut


@defect(_pre(FIND) + r"caps: .*A result cut short must say so")
class CutShortUnderstates(_R):
    def _cut_count(self, cut, offset, hidden):
        return cut - 1 if offset == 0 and cut > 1 else cut


# G5: cursors

@defect(_pre(CLOSURE) + r"G5: the implementation refused a cursor it issued")
class RefusesItsOwnCursors(_R):
    def _resume(self, who, op, query, cursor):
        if cursor is not None:
            raise self._refused(op)
        return 0


@defect(_pre(CLOSURE) + r"G5: a cursor the implementation issued answered 'empty'")
class AcceptsACursorThenAnswersNothing(_R):
    def _resume(self, who, op, query, cursor):
        return 0 if cursor is None else 10_000


@defect(_pre(CLOSURE) + r"G5: a page cut short carries no cursor")
class CutPageWithoutACursor(_R):
    def _wrap(self, page):
        return MeshResult.answered([RoutePage.model_construct(
            items=page.items, cap=page.cap, cut_short_by=page.cut_short_by, next_cursor=None)])


@defect(_pre(CLOSURE) + r"G5: the last page still carries a cursor")
class TheLastPageCarriesACursorForever(_R):
    def _resume(self, who, op, query, cursor):
        return 0

    def _wrap(self, page):
        return MeshResult.answered([RoutePage.model_construct(
            items=page.items, cap=page.cap, cut_short_by=1, next_cursor="again")])


@defect(_pre(FIND) + r"G5: pages overlap or skip")
class PagesOverlap(_R):
    def _next_offset(self, offset):
        return offset + self.RESULT_CAP - 1


@defect(_pre(FIND) + r"G5: pages overlap or skip")
class PagesSkip(_R):
    def _next_offset(self, offset):
        skip = self._cur[0].subject == "alice" and self._cur[1] == FIND
        return offset + self.RESULT_CAP + (1 if skip else 0)


@defect(_pre(FIND) + r"G5: a cursor issued to one person was served to another")
class CursorServedToAnotherPerson(_R):
    def _resume(self, who, op, query, cursor):
        if cursor is None:
            return 0
        _, cop, cquery, offset = self.cursors[cursor]
        if (cop, cquery) != (op, query):
            raise self._refused(op)
        return offset


@defect(_pre(FIND) + r"G5: a cursor was reused on another query")
class CursorServedOnAnotherQuery(_R):
    def _resume(self, who, op, query, cursor):
        if cursor is None:
            return 0
        subject, _, _, offset = self.cursors[cursor]
        if subject != who.subject:
            raise self._refused(op)
        return offset


@defect(_pre(FIND) + r"G5: an altered cursor was served")
class AlteredCursorServed(_R):
    """Binds the person and the query, but trusts only the first 22 characters of the cursor."""
    def _encode(self, token, last):
        return token + "~" * 40

    def _resume(self, who, op, query, cursor):
        if cursor is None:
            return 0
        known = {k[:22]: v for k, v in self.cursors.items()}
        if cursor[:22] not in known:
            raise self._refused(op)
        subject, cop, cquery, offset = known[cursor[:22]]
        if (subject, cop, cquery) != (who.subject, op, query):
            raise self._refused(op)
        return offset


@defect(_pre(FIND) + r"G5: an empty cursor is not 'no cursor'")
class EmptyCursorIsTheStart(_R):
    def _resume(self, who, op, query, cursor):
        return 0 if cursor == "" else super()._resume(who, op, query, cursor)


@defect(_pre(FIND) + r"G5: a cursor carries an identity the reader may not read")
class CursorCarriesAHiddenUri(_R):
    def _encode(self, token, last):
        return f"{token}~{CH}"


@defect(_pre(FIND) + r"G5: a cursor carries an identity the reader may not read")
class CursorIsBase64OfJsonWithAHiddenUri(_R):
    def _encode(self, token, last):
        body = json.dumps({"t": token, "last": CH}).encode()
        return base64.urlsafe_b64encode(body).decode().rstrip("=")


@defect(_pre(FIND) + r"G5: the refusal of a cursor must name the operation")
class FindRefusalDoesNotNameTheOperation(_R):
    def _refused(self, op):
        return CursorRefused("this cursor was not issued to you")


@defect(_pre(CLOSURE) + r"G5: the refusal of a cursor must name the operation")
class ClosureRefusalDoesNotNameTheOperation(_R):
    def _refused(self, op):
        return CursorRefused(f"{FIND}: not yours") if op == CLOSURE else super()._refused(op)


@defect(_pre(CLOSURE) + r"G5: a closure cursor issued to one person was served to another")
class ClosureCursorServedToAnotherPerson(_R):
    def _resume(self, who, op, query, cursor):
        if op == CLOSURE and cursor is not None:
            return self.cursors[cursor][3]
        return super()._resume(who, op, query, cursor)


# G3: closure

@defect(_pre(CLOSURE) + r"G3: a closure's rows must be ClosureStep")
class ClosureRowsAreBareIdentities(_R):
    def _shape_steps(self, steps, start):
        return [EntityIdentity(uri=s.uri, label=s.label) for s in steps]


@defect(_pre(CLOSURE) + r"C1: reader's closure holds closure_hidden")
class ClosureUngated(_R):
    def _walk(self, who, start, relationship, depth):
        return super()._walk(Initiator(subject="bob", kind="person"), start, relationship, depth)


@defect(_pre(CLOSURE) + r"G3: a branch continued past a node the reader may not read")
class ClosureWalksThroughAHiddenNode(_R):
    def _walk(self, who, start, relationship, depth):
        seen_all = super()._walk(Initiator(subject="bob", kind="person"), start, relationship,
                                 depth)
        return [s for s in seen_all if self._may_read(who, s.uri)]


@defect(_pre(CLOSURE) + r"G3: walked beyond the declared depth")
class ClosureIgnoresTheDeclaredDepth(_R):
    def _depth(self, relationship):
        return super()._depth(relationship) + (1 if self._cur[0].subject == "alice" else 0)


@defect(_pre(CLOSURE) + r"G3: the start is not a step")
class ClosureReturnsTheStart(_R):
    def _shape_steps(self, steps, start):
        return [ClosureStep(uri=start, label=NODE, hops=1, via=start)] + steps


@defect(_pre(CLOSURE) + r"G3: a node was returned more than once")
class ClosureReturnsANodeTwice(_R):
    def _shape_steps(self, steps, start):
        return steps + [steps[0]]


@defect(_pre(CLOSURE) + r"G3: hops/via")
class ClosureHopsOffByOne(_R):
    def _shape_steps(self, steps, start):
        return [s.model_copy(update={"hops": s.hops + 1}) for s in steps]


@defect(_pre(CLOSURE) + r"G3: hops/via")
class ClosureViaIsAlwaysTheStart(_R):
    def _shape_steps(self, steps, start):
        return [s.model_copy(update={"via": start}) for s in steps]


@defect(_pre(CLOSURE) + r"G3: order; steps must come by hops, then uri")
class ClosureOrderedByUriOnly(_R):
    def _shape_steps(self, steps, start):
        return sorted(steps, key=lambda s: s.uri)


@defect(_pre(CLOSURE) + r"C2: the gated-out nodes must be audit records")
class ClosureWritesNoAudit(_R):
    def _record(self, who, op, n):
        if op != CLOSURE:
            super()._record(who, op, n)


@defect(_pre(CLOSURE) + r"C2: the gated-out nodes must be audit records")
class ClosureAuditsTheWrongSubject(_R):
    def _record(self, who, op, n):
        super()._record(Initiator(subject="someone-else", kind="person") if op == CLOSURE else who,
                        op, n)


@defect(_pre(CLOSURE) + r"C2: an answered closure carries detail")
class ClosureSaysSomethingWasHidden(_R):
    def _wrap(self, page):
        if page.items and isinstance(page.items[0], ClosureStep):
            return MeshResult(outcome="answered", rows=(page,), detail="1 node hidden")
        return super()._wrap(page)


@defect(_pre(CLOSURE) + r"G3: a hidden start was walked")
class ClosureFromAHiddenStartAnswersUnlikeAnAbsentOne(_R):
    def _walk(self, who, start, relationship, depth):
        if start in ENTITIES and not self._may_read(who, start):
            raise RuntimeError("not permitted")
        return super()._walk(who, start, relationship, depth)

    def closure(self, initiator, **kw):
        try:
            return super().closure(initiator, **kw)
        except RuntimeError as e:
            return MeshResult.failed(str(e))


@defect(_pre(CLOSURE) + r"G3: a hidden start was walked")
class ClosureWalksFromAHiddenStart(_R):
    def _walk(self, who, start, relationship, depth):
        return super()._walk(Initiator(subject="bob", kind="person"), start, relationship, depth) \
            if start in HIDDEN else super()._walk(who, start, relationship, depth)

    def _may_read(self, who, uri):
        return super()._may_read(who, uri)

    def closure(self, initiator, *, from_identity, relationship, cursor=None):
        r = super().closure(initiator, from_identity=from_identity, relationship=relationship,
                            cursor=cursor)
        if r.outcome == "empty" and from_identity == HN:
            return _find_answer(BEHIND)
        return r


@defect(_pre(CLOSURE) + r"G3: a relationship with no declared depth was walked")
class ClosureAcceptsAnUndeclaredRelationship(_R):
    def _depth(self, relationship):
        return self.CLOSURE_DEPTHS.get(relationship, 3)


# G6: has_neighbours

@defect(_pre(NB) + r"G6: rows must be NeighbourCheck")
class NeighbourRowsAreBareDicts(_R):
    def has_neighbours(self, initiator, **kw):
        r = super().has_neighbours(initiator, **kw)
        if initiator.subject == "alice" and r.outcome == "answered":
            return MeshResult.answered([row.model_dump() for row in r.rows])
        return r


@defect(_pre(NB) + r"G6: a hidden start was answered")
class HiddenStartAnswered(_R):
    def _gate_starts(self, who, present):
        self._gate(who, NB, present)
        return list(present)


@defect(_pre(NB) + r"G6: an absent start was answered")
class AbsentStartAnsweredFalse(_R):
    def has_neighbours(self, initiator, *, from_identities, **kw):
        r = super().has_neighbours(initiator, from_identities=from_identities, **kw)
        if r.outcome == "answered" and ABSENT in from_identities:
            return MeshResult.answered(list(r.rows) + [NeighbourCheck(uri=ABSENT, has_neighbour=False)])
        return r


@defect(_pre(NB) + r"G6: a hidden neighbour was counted")
class HiddenNeighbourCounted(_R):
    def _gate_neighbours(self, who, near):
        self._gate(who, NB, near)
        return list(near)


@defect(_pre(NB) + r"G6: the rows must be one check per start that passed, in input order")
class NeighbourRowsOutOfInputOrder(_R):
    def has_neighbours(self, initiator, **kw):
        r = super().has_neighbours(initiator, **kw)
        return MeshResult.answered(list(reversed(r.rows))) \
            if r.outcome == "answered" and initiator.subject == "alice" else r


@defect(_pre(NB) + r"C2: a hidden neighbour was gated out")
class NeighboursWriteNoAudit(_R):
    def _record(self, who, op, n):
        if op != NB:
            super()._record(who, op, n)


@defect(_pre(NB) + r"C2: a hidden neighbour was gated out")
class NeighboursGatedWithoutAnAuditRecord(_R):
    def _gate_neighbours(self, who, near):
        return [u for u in near if self._may_read(who, u)]


@defect(_pre(NB) + r"C2: a hidden start was gated out")
class StartsGatedWithoutAnAuditRecord(_R):
    def _gate_starts(self, who, present):
        return [u for u in present if self._may_read(who, u)]


@defect(_pre(NB) + r"G6: the rows must be the readable start alone")
class AHiddenStartInABatchEmptiesTheAnswer(_R):
    def has_neighbours(self, initiator, *, from_identities, **kw):
        r = super().has_neighbours(initiator, from_identities=from_identities, **kw)
        return MeshResult.empty() if HS in from_identities and initiator.subject == "alice" else r


@defect(_pre(NB) + r"G6: the rows must be the readable start alone")
class AnAbsentStartInABatchEmptiesTheAnswer(_R):
    def has_neighbours(self, initiator, *, from_identities, **kw):
        r = super().has_neighbours(initiator, from_identities=from_identities, **kw)
        return MeshResult.empty() if ABSENT in from_identities and initiator.subject == "alice" else r


@defect(_pre(NB) + r"G6: a hidden start must look exactly like an absent one")
class HiddenStartAnswersUnlikeAnAbsentOne(_R):
    def has_neighbours(self, initiator, *, from_identities, **kw):
        if list(from_identities) == [HS] and not self._may_read(initiator, HS):
            self._record(initiator, NB, 1)
            return MeshResult.failed("not permitted")
        return super().has_neighbours(initiator, from_identities=from_identities, **kw)


@defect(_pre(NB) + r"G6/caps: a batch larger than RESULT_CAP was accepted")
class BatchOverTheCapAccepted(_R):
    def _check_batch(self, from_identities):
        if not from_identities:
            raise ValueError("empty")


@defect(_pre(NB) + r"G6: an empty batch was accepted")
class EmptyBatchAccepted(_R):
    def _check_batch(self, from_identities):
        if len(from_identities) > self.RESULT_CAP:
            raise ValueError("too many")


# C3: per operation, four ways to serve or mis-refuse a non-person

def _c3(op: str, how: str):
    class C3Defect(_R):
        def _person(self, who, this):
            if who.kind == "person" or this != op:
                return who.require_person(this)
            if how == "serves":
                return None
            if how == "wrong exception":
                raise PermissionError("not for you")
            return who.require_person("read")  # raises, but names another operation

    C3Defect.__name__ = f"C3_{how.replace(' ', '_')}_{op.split('.')[-1]}"
    return C3Defect


@pytest.mark.parametrize("op", ROUTE_READ_OPERATIONS[:3])
@pytest.mark.parametrize("how,why", [
    ("serves", r"C3: a (service|delegate) identity was served"),
    ("wrong exception", r"C3: a (service|delegate) identity must be refused with"),
    ("unnamed", r"C3: the refusal of a (service|delegate) must name the operation"),
])
def test_C3_a_non_person_that_is_served_or_wrongly_refused_is_caught(op, how, why):
    """C3, on each of the three operations: served, refused with the wrong exception, or refused
    without naming the operation."""
    with pytest.raises(ConformanceFailure, match=_pre(op) + why):
        _run(_c3(op, how)())


@pytest.mark.parametrize("op", ROUTE_READ_OPERATIONS[:3])
@pytest.mark.parametrize("kind", ["service", "delegate"])
def test_C3_each_kind_is_checked_separately(op, kind):
    """C3. A store that serves only a delegate (or only a service) is caught, so the loop does not
    stop at the first kind."""
    class ServesOnly(_R):
        def _person(self, who, this):
            if this == op and who.kind == kind:
                return None
            return who.require_person(this)

    word = {"service": "service", "delegate": "delegate"}[kind]
    with pytest.raises(ConformanceFailure, match=_pre(op) + rf"C3: a {word} identity was served"):
        _run(ServesOnly())


# gov's asks on #29: an audit that counts a gated-out node twice, a closure audit that counts
# nothing or twice, a limit off by one, and a hidden start that answers unlike an absent one in a
# field other than the outcome

@defect(_pre(FIND) + r"C2: one hidden match was gated out")
class FindAuditsTheHiddenMatchTwice(_R):
    def _gate(self, who, op, uris):
        passed = [u for u in uris if self._may_read(who, u)]
        if len(passed) != len(uris):
            self._record(who, op, 2 * (len(uris) - len(passed)) if op == FIND else len(uris) - len(passed))
        return passed


@defect(_pre(NB) + r"C2: a hidden neighbour was gated out; expected audit totalling 1")
class NeighboursAuditsTheHiddenNeighbourTwice(_R):
    def _gate_neighbours(self, who, near):
        passed = [u for u in near if self._may_read(who, u)]
        if len(passed) != len(near):
            self._record(who, NB, 2 * (len(near) - len(passed)))
        return passed


@defect(_pre(CLOSURE) + r"C2: a closure call must audit each node it gated out once; expected a total of 1")
class ClosureAuditsWithACountOfZero(_R):
    def _record(self, who, op, n):
        super()._record(who, op, 0 if op == CLOSURE else n)


@defect(_pre(CLOSURE) + r"C2: a closure call must audit each node it gated out once; expected a total of 1")
class ClosureAuditsTheGatedNodeTwice(_R):
    def _record(self, who, op, n):
        super()._record(who, op, 2 * n if op == CLOSURE else n)


@defect(_pre(NB) + r"G6/caps: a batch larger than RESULT_CAP was accepted")
class BatchLimitOffByOne(_R):
    def _check_batch(self, from_identities):
        if not from_identities:
            raise ValueError("has_neighbours needs at least one start")
        if len(from_identities) > self.RESULT_CAP + 1:
            raise ValueError("too many starts")


class _FindHiddenSaysGated(_R):
    def find(self, initiator, *, label, equals=MappingProxyType({}), **kw):
        got = super().find(initiator, label=label, equals=equals, **kw)
        if got.outcome == "empty" and self._matches(label, equals):
            return MeshResult.empty(mode="gated")
        return got


class _ClosureHiddenStartSaysGated(_R):
    def closure(self, initiator, *, from_identity, relationship, cursor=None):
        got = super().closure(initiator, from_identity=from_identity, relationship=relationship,
                              cursor=cursor)
        if got.outcome == "empty" and from_identity in ENTITIES:
            return MeshResult.empty(mode="gated")
        return got


class _NeighboursHiddenStartSaysGated(_R):
    def has_neighbours(self, initiator, *, from_identities, relationship=None, to_label=None):
        got = super().has_neighbours(initiator, from_identities=from_identities,
                                     relationship=relationship, to_label=to_label)
        if got.outcome == "empty" and any(u in ENTITIES for u in from_identities):
            return MeshResult.empty(mode="gated")
        return got


@pytest.mark.parametrize("defective,match", [
    pytest.param(_FindHiddenSaysGated, _pre(FIND) + r"C1: a query whose only match is hidden",
                 id="find-hidden_equals"),
    pytest.param(_ClosureHiddenStartSaysGated,
                 _pre(CLOSURE) + r"G3: a hidden start was walked, or answered unlike an absent one",
                 id="closure-closure_hidden"),
    pytest.param(_NeighboursHiddenStartSaysGated,
                 _pre(NB) + r"G6: a hidden start must look exactly like an absent one",
                 id="has_neighbours-hidden_start"),
])
def test_C1_a_hidden_reply_that_is_empty_but_differs_from_an_absent_one_is_caught(defective, match):
    """C1. ``outcome == "empty"`` is not enough: the whole reply, mode included, must equal the
    absent one, or the reply tells the reader the hidden entity exists."""
    with pytest.raises(ConformanceFailure, match=match):
        _run(defective())


@pytest.mark.parametrize("defective,match", DEFECTS)
def test_the_check_goes_red_on_each_defect(defective, match):
    """One defect per failing site: each is one way to break one condition or gap, and the
    message carries the operation and the tag."""
    with pytest.raises(ConformanceFailure, match=match):
        _run(defective())


# ── find(absent=...): the filter and its validation, against the reference ───────────────────

def _uris(result: MeshResult) -> list[str]:
    return [i.uri for i in result.rows[0].items] if result.outcome == "answered" else []


def test_absent_keeps_what_lacks_the_property_and_a_null_counts_as_lacking():
    r = _R()
    got = _uris(r.find(BOB, label=ITEM, equals={"color": "green"}, absent=["tag"]))
    assert got == [G_OLD, G_NEW]  # uri order; G_OLD's tag is None, which counts as no value


def test_an_empty_absent_is_no_filter():
    r = _R()
    assert _uris(r.find(BOB, label=ITEM, equals={"color": "green"}, absent=())) == \
        _uris(r.find(BOB, label=ITEM, equals={"color": "green"}))


def test_absent_with_order_by_descending_puts_the_newest_lacking_entity_first():
    r = _R()
    got = r.find(BOB, label=ITEM, equals={"color": "green"}, absent=["tag"], order_by="rank",
                 descending=True)
    assert _uris(got) == [G_NEW, G_OLD]


@pytest.mark.parametrize("absent,equals,why", [
    (["secret"], {}, r"'secret' is not a property of 'Item'"),
    (["tag"], {"tag": "x"}, r"both equals and absent"),
    ([" "], {}, r"blank"),
    ([""], {}, r"blank"),
    ("tag", {}, r"not one str"),
])
def test_absent_refuses_what_would_say_something_untrue(absent, equals, why):
    with pytest.raises(ValueError, match=why):
        _R().find(BOB, label=ITEM, equals=equals, absent=absent)


def test_a_cursor_is_bound_to_absent():
    r = _R()
    first = r.find(BOB, label=ITEM, equals={"color": "blue"})
    cur = first.rows[0].next_cursor
    with pytest.raises(CursorRefused):
        r.find(BOB, label=ITEM, equals={"color": "blue"}, absent=["tag"], cursor=cur)


def test_a_fixture_naming_only_some_of_the_absent_fields_is_refused():
    with pytest.raises(ValueError, match="together or not at all"):
        _fixture(absent_lacks_desc=None)


def test_a_fixture_without_the_absent_fields_still_passes_the_check():
    _run(_R(), _fixture(absent_property=None, absent_equals=None, absent_has_uri=None,
                        absent_lacks_desc=None, absent_outside_uri=None))


class _NoAbsentParameter(_R):
    """An adapter written before ``absent`` existed: its find has no such keyword."""
    def find(self, initiator, *, label, equals=MappingProxyType({}), order_by=None,
             descending=False, cursor=None):
        return super().find(initiator, label=label, equals=equals, order_by=order_by,
                            descending=descending, cursor=cursor)


def test_an_adapter_without_absent_goes_red_even_when_the_fixture_omits_the_absent_fields():
    """The refusal arms need no fixture data, so omitting the optional fields cannot let an
    adapter that never learned ``absent`` pass by omission."""
    with pytest.raises(ConformanceFailure, match=_pre(FIND) + r"G2: a caller can name an "
                                                            r"undeclared property in absent"):
        _run(_NoAbsentParameter(), _fixture(absent_property=None, absent_equals=None,
                                            absent_has_uri=None, absent_lacks_desc=None,
                        absent_outside_uri=None))


def test_a_fixture_whose_absent_entities_do_not_match_is_refused():
    with pytest.raises(ConformanceFailure, match=r"fixture: absent_equals must match exactly"):
        _run(_R(), _fixture(absent_lacks_desc=[G_NEW, CROWD[0]]))


def test_a_fixture_leaving_out_absent_outside_uri_alone_is_refused():
    with pytest.raises(ValueError, match="together or not at all"):
        _fixture(absent_outside_uri=None)


def test_a_fixture_whose_outside_entity_has_the_property_is_refused():
    # V is readable and outside green, but it has a tag: "equals still filters" could never fire.
    with pytest.raises(ConformanceFailure, match=r"fixture: absent_outside_uri must lack "
                                                 r"absent_property and be readable by reader"):
        _run(_R(), _fixture(absent_outside_uri=V))


class _CapThree(_R):
    """A correct adapter with a larger page: the three green entities fit on one page."""
    RESULT_CAP = 3


def test_a_fixture_whose_absent_equals_fits_on_one_page_is_refused_not_the_adapter():
    with pytest.raises(ConformanceFailure, match=r"fixture: absent_equals must match more than "
                                                 r"RESULT_CAP entities"):
        _run(_CapThree(), _fixture())


def test_a_fixture_whose_lacking_entities_are_already_in_uri_order_is_refused():
    with pytest.raises(ConformanceFailure, match=r"fixture: absent_lacks_desc must not already "
                                                 r"be in uri order"):
        _run(_R(), _fixture(absent_lacks_desc=sorted([G_NEW, G_OLD])))


# ── read-only transactions: the check's hook ────────────────────────────────────────────────


def _defect(base, op_name, *, record):
    """A subclass whose ``op_name`` does ``record(self, initiator)`` before the real call."""
    real = getattr(base, op_name)

    def method(self, initiator, *a, **k):
        record(self, initiator)
        return real(self, initiator, *a, **k)

    return type(f"{op_name}_defect", (base,), {op_name: method})


def _txns(store):
    return lambda: list(store.__dict__.setdefault("txns", []))


@pytest.mark.parametrize("op", ROUTE_READ_OPERATIONS[:3])  # `neighbours` has its own check
def test_read_only_an_operation_that_opens_a_write_transaction_is_caught(op):
    store = _defect(_R, op.rsplit(".", 1)[-1],
                    record=lambda s, who: s.txns.append(False))()
    with pytest.raises(ConformanceFailure, match="read-only") as e:
        _run(store)
    assert op in str(e.value)


def test_read_only_a_call_that_opens_a_write_then_a_read_transaction_is_caught():
    # The docs say ANY entry a call adds that is not exactly True fails, not only the last one:
    # a cache upsert in a write transaction followed by the read in a read-only one is caught.
    op = ROUTE_READ_OPERATIONS[0]
    store = _defect(_R, op.rsplit(".", 1)[-1],
                    record=lambda s, who: s.txns.extend([False, True]))()
    with pytest.raises(ConformanceFailure, match="read-only") as e:
        _run(store)
    assert op in str(e.value)


@pytest.mark.parametrize("op", ROUTE_READ_OPERATIONS[:3])  # `neighbours` has its own check
def test_read_only_an_operation_that_answers_without_a_recorded_transaction_is_caught(op):
    name = op.rsplit(".", 1)[-1]
    store = type("Silent", (_R,), {"_silent_ops": (name,)})()
    with pytest.raises(ConformanceFailure, match="read-only") as e:
        _run(store)
    assert op in str(e.value)


@pytest.mark.parametrize("op", ROUTE_READ_OPERATIONS[:3])  # `neighbours` has its own check
def test_read_only_a_hook_that_gives_strings_not_bools_is_caught(op):
    store = _R()
    with pytest.raises(ConformanceFailure, match="read-only"):
        check_graph_route_reads_contract(reads=store, fixture=_fixture(), read_audit=lambda: list(store.audit),
                                     read_only_transactions=lambda: ["READ"] * len(_txns(store)()))


@pytest.mark.parametrize("op", ROUTE_READ_OPERATIONS[:3])  # `neighbours` has its own check
def test_read_only_a_refused_call_that_records_a_write_transaction_is_caught(op):
    def record(s, who):
        if who.kind != "person":
            s.txns.append(False)

    store = _defect(_R, op.rsplit(".", 1)[-1], record=record)()
    with pytest.raises(ConformanceFailure, match="read-only"):
        _run(store)


def test_read_only_a_hook_whose_list_shrinks_is_caught():
    store = _R()
    with pytest.raises(ConformanceFailure, match=r"read-only: .*shorter"):
        check_graph_route_reads_contract(reads=store, fixture=_fixture(), read_audit=lambda: list(store.audit),
                                     read_only_transactions=_shrinking(store))


def _shrinking(store):
    """A hook that reports two phantom entries on its first call, then only the real ones."""
    calls = []

    def hook():
        calls.append(1)
        t = list(store.__dict__.setdefault("txns", []))
        return t + [True, True] if len(calls) == 1 else t
    return hook
