"""`MeshGraphRouteReads.neighbours` and `check_graph_route_reads_neighbours_contract`: one hop in
either direction, paged by offset, with a total. No engine implements this yet.

The conditions are the route reads' (C1 gate at both ends, C2 audit never in-band, C3 person
only). Each planted defect below breaks exactly one obligation and the arm must go red on it with
a distinctive substring; the positive control shows the arm is not red on everything.
"""
from __future__ import annotations

import inspect
import re
from typing import Optional

import pytest
from pydantic import ValidationError

from iagent_mesh import (
    CountedPage as RootCountedPage,
    NeighboursFixture as RootNeighboursFixture,
    check_graph_route_reads_neighbours_contract as root_check,
)
from iagent_mesh.conformance import (
    ConformanceFailure,
    NeighboursFixture,
    check_graph_route_reads_neighbours_contract,
)
from iagent_mesh.interfaces import (
    ROUTE_READ_OPERATIONS,
    CountedPage,
    EntityFields,
    EntityIdentity,
    Initiator,
    MeshGraphExplore,
    MeshGraphRouteReads,
    RedactionRecord,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult

OP = "graph.route.neighbours"
ALICE = Initiator(subject="alice", kind="person")  # the reader: may not read what is hidden
BOB = Initiator(subject="bob", kind="person")  # reads everything
CAP = 2
PART, OTHER = "Part", "Other"
REL, OREL = "SUBJECT_TO", "MENTIONS"

S, ABSENT = "urn:s:start", "urn:s:never"
A, B, C, HIN = "urn:n:a", "urn:n:b", "urn:n:c", "urn:n:0h"  # point into S; B by two edges
X, Y = "urn:n:x", "urn:n:y"  # S points to them
OR1, OR2 = "urn:n:orel1", "urn:n:orel2"  # joined to S by another relationship
OL1, OL2 = "urn:o:1", "urn:o:2"  # another label, joined by REL
OH, HH = "urn:s:onlyhidden", "urn:n:hh"
HS, P1 = "urn:s:hiddenstart", "urn:n:p1"
CS = "urn:s:crowd"
CROWD = [f"urn:n:c{n}" for n in range(1, 6)]
CH = "urn:n:0hidden"  # hidden, and sorts before every readable crowd member

ENTITIES = {
    S: (PART, {}), OH: (PART, {}), HS: (PART, {}), CS: (PART, {}),
    **{u: (PART, {}) for u in (B, HIN, X, Y, OR1, OR2, HH, P1)},
    A: (PART, {"mpn": "MPN-A", "secret": "s"}), C: (PART, {"mpn": "MPN-C"}),
    **{u: (OTHER, {}) for u in (OL1, OL2)},
    # ranks: a tie (c1, c3), a missing value (c4)
    CROWD[0]: (PART, {"rank": 3}), CROWD[1]: (PART, {"rank": 1}), CROWD[2]: (PART, {"rank": 3}),
    CROWD[3]: (PART, {}), CROWD[4]: (PART, {"rank": 2}),
    CH: (PART, {"rank": 99}),
}
EDGES = {  # relationship -> (from, to), repeats are parallel edges
    REL: [(A, S), (B, S), (B, S), (C, S), (HIN, S), (S, X), (S, Y), (OL1, S), (S, OL2),
          (HH, OH), (P1, HS), *[(u, CS) for u in (*CROWD, CH)]],
    OREL: [(OR1, S), (S, OR2)],
}
HIDDEN = {HIN, HH, HS, CH}
GRANTS = {"alice": set(ENTITIES) - HIDDEN, "bob": set(ENTITIES)}


def _fixture(**over) -> NeighboursFixture:
    args = dict(
        reader=ALICE, full_reader=BOB, absent_uri=ABSENT, relationship=REL, label=PART, start=S,
        in_expected=(A, B, C), out_expected=(X, Y), double_edge_uri=B, hidden_in_uri=HIN,
        other_relationship=OREL, other_relationship_uris=(OR1, OR2),
        other_label=OTHER, other_label_uris=(OL1, OL2),
        start_with_only_hidden=OH, hidden_start=HS,
        crowd_start=CS, crowd_expected=tuple(CROWD), crowd_hidden_uri=CH,
        order_property="rank",
        crowd_order_desc=(CROWD[0], CROWD[2], CROWD[4], CROWD[1], CROWD[3]),
        crowd_order_asc=(CROWD[1], CROWD[4], CROWD[0], CROWD[2], CROWD[3]),
        undeclared_property="secret",
        field_property="mpn", field_value="MPN-A", with_field_uri=A, without_field_uri=B,
    )
    args.update(over)
    return NeighboursFixture(**args)


class _N:
    """The reference implementation. Hooks are where a defect subclass breaks one thing."""

    MODES: tuple = ()
    RESULT_CAP = CAP
    MATCH_PROPERTIES = {PART: ("key",)}
    ORDER_PROPERTIES = {PART: ("rank",), OTHER: ()}
    FIELD_PROPERTIES = {PART: ("mpn",), OTHER: ()}
    CLOSURE_DEPTHS = {REL: 1}

    def __init__(self) -> None:
        self.audit: list[RedactionRecord] = []

    def _person(self, who: Initiator) -> None:
        who.require_person(OP)

    def _may_read(self, who: Initiator, uri: str) -> bool:
        return uri in GRANTS.get(who.subject, set())

    def _record(self, who: Initiator, n: int) -> None:
        self.audit.append(RedactionRecord(subject=who.subject, operation=OP, redacted_count=n))

    def _validate(self, of_identity, relationship, direction, label, order_by, offset, fields=()) -> None:
        for name, v in (("of_identity", of_identity), ("relationship", relationship),
                        ("label", label)):
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"{name} must not be blank")
        if direction not in ("out", "in"):
            raise ValueError(f"direction must be 'out' or 'in', got {direction!r}")
        if order_by is not None and order_by not in self.ORDER_PROPERTIES.get(label, ()):
            raise ValueError(f"{order_by!r} is not a property of {label!r} that neighbours may order by")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError(f"offset must be a non-negative int, got {offset!r}")
        self._validate_fields(label, fields)

    def _validate_fields(self, label, fields) -> None:
        if isinstance(fields, str):
            raise ValueError("fields must be a sequence of names, not a str")
        for name in fields:
            if not isinstance(name, str) or not name.strip():
                raise ValueError("a field must not be blank")
        if len(set(fields)) != len(fields):
            raise ValueError("a field was named twice")
        for name in fields:
            if name not in self.FIELD_PROPERTIES.get(label, ()):
                raise ValueError(f"{name!r} is not a property of {label!r} that neighbours may return")

    def _found(self, start, relationship, direction, label) -> list[str]:
        rels = [relationship]
        out = []
        for r in rels:
            for a, b in EDGES.get(r, []):
                if direction == "out" and a == start:
                    out.append(b)
                elif direction == "in" and b == start:
                    out.append(a)
        return [u for u in out if ENTITIES[u][0] == label]

    def _unique(self, found: list[str]) -> list[str]:
        return list(dict.fromkeys(found))

    def _gate(self, who, found: list[str]) -> list[str]:
        passed = [u for u in found if self._may_read(who, u)]
        if len(passed) != len(found):
            self._record(who, len(found) - len(passed))
        return passed

    def _start_denied(self, who) -> MeshResult:
        self._record(who, 1)
        return MeshResult.empty()

    def _order(self, uris, order_by, descending) -> list[str]:
        uris = sorted(uris)
        if order_by is None:
            return uris
        have = [u for u in uris if order_by in ENTITIES[u][1]]
        lack = [u for u in uris if order_by not in ENTITIES[u][1]]
        have.sort(key=lambda u: ENTITIES[u][1][order_by], reverse=descending)
        return have + lack

    def _build(self, items, offset, total) -> CountedPage:
        return CountedPage(items=items, cap=self.RESULT_CAP, offset=offset, total=total)

    def _item(self, u, fields):
        if not fields:
            return EntityIdentity(uri=u, label=ENTITIES[u][0])
        return EntityFields(uri=u, label=ENTITIES[u][0],
                            fields={k: ENTITIES[u][1].get(k) for k in fields})

    def _answer(self, found, passed, ordered, offset, fields=()) -> MeshResult:
        items = tuple(self._item(u, fields) for u in ordered[offset: offset + self.RESULT_CAP])
        return MeshResult.answered([self._build(items, offset, len(ordered))])

    def neighbours(self, initiator, *, of_identity, relationship, direction, label,
                   order_by=None, descending=False, offset=0, fields=()):
        self._person(initiator)
        self._validate(of_identity, relationship, direction, label, order_by, offset, fields)
        if of_identity not in ENTITIES:
            return MeshResult.empty()
        if not self._may_read(initiator, of_identity):
            return self._start_denied(initiator)
        found = self._unique(self._found(of_identity, relationship, direction, label))
        passed = self._gate(initiator, found)
        ordered = self._order(passed, order_by, descending)
        return self._answer(found, passed, ordered, offset, fields)


def _run(reads, fixture: Optional[NeighboursFixture] = None) -> None:
    check_graph_route_reads_neighbours_contract(
        reads=reads, fixture=fixture or _fixture(), read_audit=lambda: list(reads.audit))


def _lying(items, offset, total, cap=CAP) -> CountedPage:
    """A page that a defective store builds by skipping the validator."""
    return CountedPage.model_construct(items=items, cap=cap, offset=offset, total=total)


# ── the interface itself ───────────────────────────────────────────────────────────────────


def test_the_positive_control_the_reference_passes_the_arm():
    _run(_N())


def test_the_reference_is_a_MeshGraphRouteReads_and_a_store_without_neighbours_is_not():
    class Old:
        MODES = ()
        RESULT_CAP = 2
        MATCH_PROPERTIES = {}
        ORDER_PROPERTIES = {}
        FIELD_PROPERTIES = {}
        CLOSURE_DEPTHS = {}

        def find(self): ...
        def closure(self): ...
        def has_neighbours(self): ...

    class Reference(_N):
        def find(self): ...
        def closure(self): ...
        def has_neighbours(self): ...

    assert isinstance(Reference(), MeshGraphRouteReads)
    assert not isinstance(Old(), MeshGraphRouteReads)


def test_the_signature_has_no_cursor_and_no_default_direction():
    params = inspect.signature(MeshGraphRouteReads.neighbours).parameters
    assert set(params) == {"self", "initiator", "of_identity", "relationship", "direction",
                           "label", "order_by", "descending", "offset", "fields"}
    assert params["direction"].default is inspect.Parameter.empty


def test_the_operation_is_listed_and_explore_is_unchanged():
    assert ROUTE_READ_OPERATIONS[3] == OP
    methods = {n for n, v in vars(MeshGraphExplore).items()
               if inspect.isfunction(v) and not n.startswith("_")}
    assert methods == {"discover", "traverse", "fetch_content", "count_accessible"}
    assert not any("neighbours" in m for m in methods)


def test_the_names_are_exported_from_the_package_root():
    assert RootCountedPage is CountedPage
    assert RootNeighboursFixture is NeighboursFixture
    assert root_check is check_graph_route_reads_neighbours_contract


def test_the_refusal_of_a_service_names_the_operation():
    with pytest.raises(ServiceIdentityRefused, match=re.escape(OP)):
        _N().neighbours(Initiator(subject="svc", kind="service"), of_identity=S,
                        relationship=REL, direction="in", label=PART)


# ── CountedPage ────────────────────────────────────────────────────────────────────────────

_E = tuple(EntityIdentity(uri=f"u{n}", label="L") for n in range(3))


@pytest.mark.parametrize("kwargs,why", [
    (dict(items=_E[:1], cap=2, offset=0, total=3), "short mid-list"),
    (dict(items=_E[:3], cap=2, offset=0, total=3), "over the cap"),
    (dict(items=_E[:1], cap=2, offset=3, total=3), "non-empty past the end"),
    (dict(items=_E[:1], cap=2, offset=5, total=3), "non-empty well past the end"),
    (dict(items=(), cap=2, offset=0, total=3), "empty with neighbours to show"),
    (dict(items=_E[:2], cap=2, offset=2, total=3), "full where one is left"),
])
def test_a_CountedPage_refuses_every_shape_that_would_say_something_untrue(kwargs, why):
    with pytest.raises(ValidationError):
        CountedPage(**kwargs)


@pytest.mark.parametrize("kwargs", [
    dict(items=_E[:2], cap=2, offset=0, total=3),
    dict(items=_E[2:], cap=2, offset=2, total=3),
    dict(items=(), cap=2, offset=3, total=3),
    dict(items=(), cap=2, offset=0, total=0),
    dict(items=(), cap=2, offset=9, total=3),
])
def test_a_CountedPage_admits_the_true_shapes_including_an_empty_one(kwargs):
    CountedPage(**kwargs)


def test_a_CountedPage_is_frozen_and_refuses_extra_fields():
    with pytest.raises(ValidationError):
        CountedPage(items=(), cap=1, offset=0, total=0, denied=1)
    with pytest.raises(ValidationError):
        CountedPage(items=(), cap=1, offset=0, total=0).total = 1


# ── the fixture refuses to be vacuous ─────────────────────────────────────────────────────


@pytest.mark.parametrize("over,why", [
    (dict(out_expected=(A, B, C)), r"fixture 'neighbours: direction' does not discriminate"),
    (dict(crowd_order_desc=tuple(CROWD)), r"fixture 'neighbours: order' does not discriminate"),
    (dict(crowd_hidden_uri="urn:n:zzz"), r"fixture:"),
])
def test_a_fixture_that_cannot_tell_the_defect_from_the_fix_is_refused(over, why):
    with pytest.raises(ConformanceFailure, match=why):
        _run(_N(), _fixture(**over))


def test_the_fixture_needs_two_different_people():
    with pytest.raises(ValueError):
        _fixture(full_reader=ALICE)


# ── planted defects: each breaks one obligation and the arm names it ───────────────────────


class IgnoresDirection(_N):
    def _found(self, start, relationship, direction, label):
        return super()._found(start, relationship, "out", label)


class IgnoresRelationship(_N):
    def _found(self, start, relationship, direction, label):
        return [u for r in EDGES for u in super()._found(start, r, direction, label)]


class DuplicatesATwoEdgeNeighbour(_N):
    def _unique(self, found):
        return found

    def _answer(self, found, passed, ordered, offset, fields=()):  # total stays the count of distinct ones
        items = tuple(EntityIdentity(uri=u, label=ENTITIES[u][0])
                      for u in ordered[offset: offset + self.RESULT_CAP])
        return MeshResult.answered([_lying(items, offset, len(ordered))])


class CountsAGatedOutNeighbourInTotal(_N):
    def _answer(self, found, passed, ordered, offset, fields=()):
        items = tuple(EntityIdentity(uri=u, label=ENTITIES[u][0])
                      for u in ordered[offset: offset + self.RESULT_CAP])
        return MeshResult.answered([_lying(items, offset, len(found))])


class GatesAfterTheOffset(_N):
    def neighbours(self, initiator, *, of_identity, relationship, direction, label,
                   order_by=None, descending=False, offset=0, fields=()):
        self._person(initiator)
        self._validate(of_identity, relationship, direction, label, order_by, offset, fields)
        if of_identity not in ENTITIES:
            return MeshResult.empty()
        if not self._may_read(initiator, of_identity):
            return self._start_denied(initiator)
        found = self._order(self._unique(self._found(of_identity, relationship, direction, label)),
                            order_by, descending)
        window = found[offset: offset + self.RESULT_CAP]  # cut before the gate
        passed = self._gate(initiator, window)
        total = len([u for u in found if self._may_read(initiator, u)])
        items = tuple(EntityIdentity(uri=u, label=ENTITIES[u][0]) for u in passed)
        return MeshResult.answered([_lying(items, offset, total)])


class AnswersAGatedOutStartDifferently(_N):
    def _start_denied(self, who):
        self._record(who, 1)
        return MeshResult.answered([CountedPage(items=(), cap=CAP, offset=0, total=0)])


class AnswersEmptyForAStartWithNoNeighbours(_N):
    def _answer(self, found, passed, ordered, offset, fields=()):
        if not ordered:
            return MeshResult.empty()
        return super()._answer(found, passed, ordered, offset, fields)


class IgnoresTheOffset(_N):
    def _answer(self, found, passed, ordered, offset, fields=()):
        items = tuple(EntityIdentity(uri=u, label=ENTITIES[u][0]) for u in ordered[: self.RESULT_CAP])
        return MeshResult.answered([_lying(items, offset, len(ordered))])


class TotalCountsOnlyThePage(_N):
    def _answer(self, found, passed, ordered, offset, fields=()):
        items = tuple(EntityIdentity(uri=u, label=ENTITIES[u][0])
                      for u in ordered[offset: offset + self.RESULT_CAP])
        return MeshResult.answered([_lying(items, offset, len(items))])


class WrongTieOrder(_N):
    def _order(self, uris, order_by, descending):
        if order_by is None:
            return sorted(uris)
        have = sorted((u for u in uris if order_by in ENTITIES[u][1]), reverse=True)
        lack = sorted(u for u in uris if order_by not in ENTITIES[u][1])
        have.sort(key=lambda u: ENTITIES[u][1][order_by], reverse=descending)  # ties: uri desc
        return have + lack


class AcceptsANegativeOffset(_N):
    def _validate(self, of_identity, relationship, direction, label, order_by, offset, fields=()):
        super()._validate(of_identity, relationship, direction, label, order_by, max(0, offset), fields)

    def neighbours(self, initiator, *, offset=0, **kw):
        return super().neighbours(initiator, offset=max(0, offset), **kw)


class IdentitiesWhenFieldsAsked(_N):
    def _item(self, u, fields):
        return super()._item(u, ())


class ReturnsFieldsWhenNoneWereAsked(_N):
    """Answers every read with EntityFields, an empty map when no fields were asked."""
    def _item(self, u, fields):
        return EntityFields(uri=u, label=ENTITIES[u][0],
                            fields={k: ENTITIES[u][1].get(k) for k in fields})


class DropsTheKeyForALackingProperty(_N):
    def _item(self, u, fields):
        if not fields:
            return super()._item(u, fields)
        return EntityFields(uri=u, label=ENTITIES[u][0],
                            fields={k: ENTITIES[u][1][k] for k in fields if k in ENTITIES[u][1]})


class ReturnsAnUndeclaredProperty(_N):
    def _item(self, u, fields):
        if not fields:
            return super()._item(u, fields)
        return EntityFields(uri=u, label=ENTITIES[u][0],
                            fields={**{k: ENTITIES[u][1].get(k) for k in fields},
                                    **({"secret": ENTITIES[u][1]["secret"]}
                                       if "secret" in ENTITIES[u][1] else {})})


class ReordersWhenFieldsAreGiven(_N):
    def _order(self, uris, order_by, descending):
        r = super()._order(uris, order_by, descending)
        return list(reversed(r)) if getattr(self, "_with_fields", False) else r

    def neighbours(self, initiator, **kw):
        self._with_fields = bool(kw.get("fields"))
        return super().neighbours(initiator, **kw)


class AcceptsAStrAsFields(_N):
    def _validate_fields(self, label, fields):
        if not isinstance(fields, str):
            super()._validate_fields(label, fields)

    def _item(self, u, fields):
        return super()._item(u, () if isinstance(fields, str) else fields)


class AcceptsABlankField(_N):
    def _validate_fields(self, label, fields):
        super()._validate_fields(label, tuple(f for f in fields if f.strip()))


class AcceptsADuplicateField(_N):
    def _validate_fields(self, label, fields):
        super()._validate_fields(label, tuple(dict.fromkeys(fields)))


class AcceptsAnUndeclaredField(_N):
    def _validate_fields(self, label, fields):
        if isinstance(fields, str):
            return super()._validate_fields(label, fields)
        super()._validate_fields(label, tuple(f for f in fields if not f.strip() or f in self.FIELD_PROPERTIES[label]))


class LeaksAGatedOutNeighbourWhenFieldsAreGiven(_N):
    def _gate(self, who, found):
        passed = super()._gate(who, found)
        return found if getattr(self, "_with_fields", False) else passed

    def neighbours(self, initiator, **kw):
        self._with_fields = bool(kw.get("fields"))
        return super().neighbours(initiator, **kw)


class AdmitsAService(_N):
    def _person(self, who):
        if who.kind == "service":
            return None
        who.require_person(OP)


class PutsADeniedCountInDetail(_N):
    def _answer(self, found, passed, ordered, offset, fields=()):
        r = super()._answer(found, passed, ordered, offset, fields)
        if len(found) != len(passed):
            return MeshResult(outcome="answered", rows=r.rows,
                              detail=f"{len(found) - len(passed)} withheld")
        return r


class DoesNotRecordAGatedOutNeighbour(_N):
    def _gate(self, who, found):
        return [u for u in found if self._may_read(who, u)]


class ForgetsToValidateTheOrderProperty(_N):
    def _validate(self, of_identity, relationship, direction, label, order_by, offset, fields=()):
        super()._validate(of_identity, relationship, direction, label, None, offset, fields)


DEFECTS = [
    (IgnoresDirection, r"direction: 'in' returned an entity that start points to"),
    (IgnoresRelationship, r"relationship: a neighbour by 'MENTIONS' was returned"),
    (DuplicatesATwoEdgeNeighbour, r"duplicates: a neighbour with two edges"),
    (CountsAGatedOutNeighbourInTotal, r"C2: total is \d+ but reader may read 3"),
    (GatesAfterTheOffset, r"paging: a short page"),
    (AnswersAGatedOutStartDifferently, r"C1: a gated-out start answered"),
    (AnswersEmptyForAStartWithNoNeighbours, r"answered: a start that passes the gate with no "
                                            r"readable neighbour"),
    (IgnoresTheOffset, r"paging: an overfull page"),
    (TotalCountsOnlyThePage, r"C2: total is 2 but reader may read 3"),
    (WrongTieOrder, r"order: by 'rank' descending"),
    (AcceptsANegativeOffset, r"validation: a negative offset was accepted"),
    (IdentitiesWhenFieldsAsked, r"F2: with fields every item must be an EntityFields"),
    (ReturnsFieldsWhenNoneWereAsked, r"F1: without fields every item must be an EntityIdentity"),
    (DropsTheKeyForALackingProperty, r"F3: the fields of urn:n:b must be exactly"),
    (ReturnsAnUndeclaredProperty, r"F3: the fields of urn:n:a must be exactly"),
    (ReordersWhenFieldsAreGiven, r"F2: with fields the pages, their order and total"),
    (AcceptsAStrAsFields, r"F4: a str was accepted as fields"),
    (AcceptsABlankField, r"F4: a blank field was accepted as fields"),
    (AcceptsADuplicateField, r"F4: a field named twice was accepted as fields"),
    (AcceptsAnUndeclaredField, r"F4: an undeclared field was accepted as fields"),
    (LeaksAGatedOutNeighbourWhenFieldsAreGiven, r"F5: a gated-out neighbour"),
    (AdmitsAService, r"C3: a service identity was served"),
    (PutsADeniedCountInDetail, r"C2: an answered neighbours read carries detail"),
    (DoesNotRecordAGatedOutNeighbour, r"C2: one hidden neighbour was gated out"),
    (ForgetsToValidateTheOrderProperty, r"validation: an order_by that is not declared"),
]


@pytest.mark.parametrize("defect,why", DEFECTS, ids=[d.__name__ for d, _ in DEFECTS])
def test_each_planted_defect_fails_the_arm_and_names_it(defect, why):
    with pytest.raises(ConformanceFailure, match=re.escape(OP) + ": .*?" + why):
        _run(defect())


def test_CountedPage_refuses_a_mix_of_identities_and_fields():
    mixed = (EntityIdentity(uri="a", label="L"), EntityFields(uri="b", label="L", fields={"k": 1}))
    with pytest.raises(ValidationError, match="EntityIdentity.*EntityFields"):
        CountedPage(items=mixed, cap=2, offset=0, total=2)
    CountedPage(items=mixed[1:], cap=2, offset=1, total=2)


def test_EntityFields_keeps_the_order_asked_and_none_for_a_lacking_property():
    r = _N().neighbours(ALICE, of_identity=S, relationship=REL, direction="in", label=PART,
                        fields=("mpn",))
    assert [dict(i.fields) for i in r.rows[0].items] == [{"mpn": "MPN-A"}, {"mpn": None}]
    r = _N().neighbours(ALICE, of_identity=S, relationship=REL, direction="in", label=PART)
    assert all(type(i) is EntityIdentity for i in r.rows[0].items)


def test_a_store_that_does_not_declare_FIELD_PROPERTIES_is_not_a_route_read():
    class Bare:
        MODES = ()
        RESULT_CAP = 2
        MATCH_PROPERTIES = {}
        ORDER_PROPERTIES = {}
        CLOSURE_DEPTHS = {}

        def find(self): ...
        def closure(self): ...
        def has_neighbours(self): ...
        def neighbours(self): ...

    assert not isinstance(Bare(), MeshGraphRouteReads)


def test_a_store_that_does_not_declare_RESULT_CAP_fails_before_anything_is_read():
    class Undeclared(_N):
        RESULT_CAP = None

    with pytest.raises(ConformanceFailure, match=r"declarations: .*RESULT_CAP"):
        _run(Undeclared())
