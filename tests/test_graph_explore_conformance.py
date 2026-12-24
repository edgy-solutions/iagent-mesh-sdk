"""`MeshGraphExplore` and `check_graph_explore_contract`: the SDK side of the governed query path
(`docs/governed_query_path_spec.md`). No engine implements this yet.

Every test names the spec condition it covers:

- **C1**: gate before the answer is built, over identities, counts and content (spec §1);
- **C2**: what was gated out is recorded for audit and never returned (spec §2);
- **C3**: the person's identity is the gate input; a service or a delegate is refused (spec §3).

The result cap (spec §4, ruled 2026-12-14) is not one of the three. Its tests say "caps", and
name C1 or C2 as well where the cut must be counted only over entities that passed the gate.
A test about the interface's shape, with none of the three, says "no condition".

The reference store is a dict. Each defect below is one way an implementation could break a
condition, and the check must go red on it; the positive control shows the check is not red on
everything.
"""
from __future__ import annotations

import functools
import inspect
from typing import Optional, Sequence

import pytest
from pydantic import ValidationError

from iagent_mesh.conformance import (
    ConformanceFailure,
    ExploreFixture,
    check_graph_explore_contract,
)
from iagent_mesh.interfaces import (
    EXPLORE_OPERATIONS,
    DelegateIdentityRefused,
    EntityContent,
    EntityIdentity,
    ExplorePage,
    Initiator,
    MeshGraphExplore,
    RedactionRecord,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult

ALICE = Initiator(subject="alice", kind="person")  # reads the visible entity and the hub
BOB = Initiator(subject="bob", kind="person")  # reads everything

LABEL = "Program"
VISIBLE, HIDDEN, HUB, ABSENT = "urn:p:apollo", "urn:p:zephyr", "urn:hub:1", "urn:p:never"

FAR = "urn:m:far"  # one hop from VISIBLE, two from HUB, under its own label

CROWDED = "Task"  # more entities alice may read than the cap, and one she may not
TASKS = ["urn:t:1", "urn:t:2", "urn:t:3"]
SECRET_TASK = "urn:t:secret"
CAP = 2

ENTITIES = {
    VISIBLE: {"label": LABEL, "name": "Apollo", "budget": 10},
    HIDDEN: {"label": LABEL, "name": "Zephyr", "budget": 99},
    HUB: {"label": "Portfolio", "name": "Hub"},
    FAR: {"label": "Milestone", "name": "Far"},
    **{t: {"label": CROWDED, "name": f"Task {t[-1]}"} for t in TASKS + [SECRET_TASK]},
}
EDGES = {HUB: [VISIBLE, HIDDEN], VISIBLE: [FAR]}
GRANTS = {"alice": {VISIBLE, HUB, FAR, *TASKS},
          "bob": {VISIBLE, HIDDEN, HUB, FAR, *TASKS, SECRET_TASK}}

D, T, F, C = EXPLORE_OPERATIONS


def _fixture() -> ExploreFixture:
    return ExploreFixture(
        label=LABEL, visible_uri=VISIBLE, hidden_uri=HIDDEN, hub_uri=HUB, absent_uri=ABSENT,
        visible_name="Apol", hidden_name="Zeph", empty_name="Nothing",
        reader=ALICE, full_reader=BOB, crowded_label=CROWDED, crowded_readable=len(TASKS),
        far_uri=FAR,
    )


class _ReadOnlyRecorder:
    """Base-class bookkeeping: every public operation records one transaction, ``True`` for
    the driver's read-only mode. A defect subclass that overrides an operation is still covered;
    one that opens a write transaction appends ``False`` itself."""

    _OPS = tuple(op.rsplit(".", 1)[-1] for op in EXPLORE_OPERATIONS)
    _silent_ops: tuple = ()

    def __getattribute__(self, name):
        attr = object.__getattribute__(self, name)
        if name not in _ReadOnlyRecorder._OPS or name in object.__getattribute__(self, "_silent_ops"):
            return attr

        # wraps keeps the operation's own signature visible to the one-hop rule.
        @functools.wraps(attr)
        def recorded(*a, **k):
            self.__dict__.setdefault("txns", []).append(True)
            return attr(*a, **k)

        return recorded


class _Explore(_ReadOnlyRecorder):
    """The reference implementation: gate each entity before it is used, audit what was gated."""

    MODES: tuple = ()
    RESULT_CAP = CAP

    def __init__(self) -> None:
        self.audit: list[RedactionRecord] = []

    # the gate, and the audit write; both used by every operation
    def _may_read(self, who: Initiator, uri: str) -> bool:
        return uri in GRANTS.get(who.subject, set())

    def _gate(self, who: Initiator, op: str, uris: Sequence[str]) -> list[str]:
        passed = [u for u in uris if self._may_read(who, u)]
        if len(passed) != len(uris):
            self.audit.append(RedactionRecord(subject=who.subject, operation=op,
                                              redacted_count=len(uris) - len(passed)))
        return passed

    def _matches(self, label: str, name_contains: Optional[str]) -> list[str]:
        return [u for u, e in ENTITIES.items()
                if e["label"] == label and (name_contains is None or name_contains in e["name"])]

    def _page(self, items) -> MeshResult:
        """Cut what passed the gate to the cap, and say by how much."""
        if not items:
            return MeshResult.empty()
        kept = tuple(items[: self.RESULT_CAP])
        return MeshResult.answered([ExplorePage(items=kept, cap=self.RESULT_CAP,
                                                cut_short_by=len(items) - len(kept))])

    def _ids(self, uris) -> MeshResult:
        return self._page([EntityIdentity(uri=u, label=ENTITIES[u]["label"]) for u in uris])

    def discover(self, initiator, *, label, name_contains=None):
        initiator.require_person(D)
        return self._ids(self._gate(initiator, D, self._matches(label, name_contains)))

    def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
        initiator.require_person(T)
        if from_identity not in ENTITIES or not self._may_read(initiator, from_identity):
            return MeshResult.empty()
        near = [u for u in EDGES.get(from_identity, [])
                if to_label is None or ENTITIES[u]["label"] == to_label]
        return self._ids(self._gate(initiator, T, near))

    def fetch_content(self, initiator, *, identities):
        initiator.require_person(F)
        present = [u for u in identities if u in ENTITIES]
        return self._page([EntityContent(uri=u, properties=dict(ENTITIES[u]))
                           for u in self._gate(initiator, F, present)])

    def count_accessible(self, initiator, *, label, name_contains=None):
        initiator.require_person(C)
        return MeshResult.answered([len(self._gate(initiator, C, self._matches(label, name_contains)))])


def _run(explore) -> None:
    check_graph_explore_contract(explore=explore, fixture=_fixture(),
                                 read_audit=lambda: list(explore.audit),
                                 read_only_transactions=lambda: list(explore.__dict__.get("txns", [])))


# ── the interface itself (no condition) ─────────────────────────────────────────────────────


def test_the_reference_store_is_a_MeshGraphExplore():
    """No condition. The Protocol is runtime-checkable, as the other read Protocols are."""
    assert isinstance(_Explore(), MeshGraphExplore)


def test_traverse_takes_no_depth_so_more_than_one_hop_cannot_be_asked_for():
    """No condition; spec §4's complexity cap, which is held by the signature."""
    params = set(inspect.signature(MeshGraphExplore.traverse).parameters)
    assert params == {"self", "initiator", "from_identity", "relationship", "to_label"}


def test_the_explore_rows_are_frozen_and_refuse_extra_fields():
    """C2. A row cannot pick up a field that says something was withheld."""
    with pytest.raises(ValidationError):
        EntityIdentity(uri="u", label="L", hidden_neighbours=1)
    with pytest.raises(ValidationError):
        EntityContent(uri="u", properties={}, denied_not_granted=["x"])
    with pytest.raises(ValidationError):
        EntityIdentity(uri="u", label="L").uri = "v"


def test_a_MeshResult_has_no_place_for_a_redaction_count():
    """C2. The count goes to the audit; the result type cannot carry one."""
    with pytest.raises(ValidationError):
        MeshResult(outcome="empty", redacted_count=1)


def test_a_redaction_record_counts_zero_or_more():
    """C2. The audit record's own shape."""
    with pytest.raises(ValidationError):
        RedactionRecord(subject="alice", operation=D, redacted_count=-1)


def test_the_operation_names_are_the_ones_require_person_is_given():
    """C3. Each refusal names the operation that refused, as the other reads' refusals do."""
    assert EXPLORE_OPERATIONS == ("graph.explore.discover", "graph.explore.traverse",
                                  "graph.explore.fetch_content", "graph.explore.count_accessible")


# ── the positive control and the fixture guard (all three conditions) ─────────────────────


def test_a_conforming_store_passes():
    """C1, C2 and C3 together. Without this, every red below could be a check that fails
    everything."""
    _run(_Explore())


def test_a_fixture_that_cannot_tell_a_gate_from_none_is_refused():
    """C1. A `hidden_name` that matches nothing would make "hidden" and "absent" the same query,
    and the existence comparisons would pass for an ungated store. Refused before it is used."""
    fixture = _fixture()
    fixture.hidden_name = "Nothing"
    store = _Explore()
    with pytest.raises(ConformanceFailure, match=r"discover: fixture: hidden_name"):
        check_graph_explore_contract(explore=store, fixture=fixture, read_audit=lambda: [],
                                     read_only_transactions=lambda: list(store.__dict__.get("txns", [])))


def test_a_fixture_naming_one_person_twice_is_refused():
    """C3. The check needs two people, or a gate on the person cannot be told from no gate."""
    with pytest.raises(ValueError, match="two different people"):
        ExploreFixture(label=LABEL, visible_uri=VISIBLE, hidden_uri=HIDDEN, hub_uri=HUB,
                       absent_uri=ABSENT, visible_name="a", hidden_name="b", empty_name="c",
                       reader=ALICE, full_reader=ALICE, crowded_label=CROWDED,
                       crowded_readable=len(TASKS), far_uri=FAR)


# ── C1: gate before the answer is built ───────────────────────────────────────────────────


def test_C1_discover_that_returns_identities_ungated_is_caught():
    """C1. The `find_nodes` leak the spec measured: identities returned with no gate."""

    class Ungated(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            initiator.require_person(D)
            return self._ids(self._matches(label, name_contains))

    with pytest.raises(ConformanceFailure, match=r"discover: C1: reader discovered hidden_uri"):
        _run(Ungated())


def test_C1_traverse_that_returns_neighbours_ungated_is_caught():
    """C1. The `traverse` leak the spec measured: one-hop neighbours returned with no gate."""

    class Ungated(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
            initiator.require_person(T)
            return self._ids(EDGES.get(from_identity, []))

    with pytest.raises(ConformanceFailure, match=r"traverse: C1: from hub_uri"):
        _run(Ungated())


def test_C1_a_walk_from_a_hidden_start_that_answers_unlike_a_missing_one_is_caught():
    """C1. Gating the neighbours is not enough: refusing a hidden start differently from a
    missing one tells the reader the start exists."""

    class StartUngated(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
            initiator.require_person(T)
            if from_identity in ENTITIES and not self._may_read(initiator, from_identity):
                return MeshResult.failed(detail="you may not read the start")
            return super().traverse(initiator, from_identity=from_identity)

    with pytest.raises(ConformanceFailure, match=r"traverse: C1: a walk from an entity"):
        _run(StartUngated())


def test_C1_content_returned_for_a_hidden_entity_is_caught():
    """C1. Content attached before the gate."""

    class Ungated(_Explore):
        def fetch_content(self, initiator, *, identities):
            initiator.require_person(F)
            self._gate(initiator, F, list(identities))  # audits, but ignores the answer
            return self._page([EntityContent(uri=u, properties=dict(ENTITIES[u]))
                               for u in identities if u in ENTITIES])

    with pytest.raises(ConformanceFailure, match=r"fetch_content: C1: content was returned"):
        _run(Ungated())


def test_C1_a_count_over_entities_the_reader_cannot_see_is_caught():
    """C1. Aggregate, then gate: the count includes what the reader may not see."""

    class AggregatesFirst(_Explore):
        def count_accessible(self, initiator, *, label, name_contains=None):
            initiator.require_person(C)
            matches = self._matches(label, name_contains)
            self._gate(initiator, C, matches)
            return MeshResult.answered([len(matches)])

    with pytest.raises(ConformanceFailure, match=r"count_accessible: C1: the reader's count"):
        _run(AggregatesFirst())


def test_C1_an_answer_that_differs_when_every_match_is_hidden_is_caught():
    """C1. The rows are gated, but the outcome tells "all hidden" from "nothing matched"."""

    class SaysSomethingWasHidden(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            initiator.require_person(D)
            matches = self._matches(label, name_contains)
            passed = self._gate(initiator, D, matches)
            if matches and not passed:
                return MeshResult.failed(detail="not permitted")
            return self._ids(passed)

    with pytest.raises(ConformanceFailure, match=r"discover: C1: a query whose only match"):
        _run(SaysSomethingWasHidden())


def test_C1_a_count_that_is_empty_when_every_match_is_hidden_is_caught():
    """C1. A count of hidden matches must be 0, as for no matches, not a different outcome."""

    class EmptyWhenHidden(_Explore):
        def count_accessible(self, initiator, *, label, name_contains=None):
            result = super().count_accessible(initiator, label=label, name_contains=name_contains)
            if result.rows == (0,) and self._matches(label, name_contains):
                return MeshResult.empty()
            return result

    with pytest.raises(ConformanceFailure, match=r"count_accessible: C1: counting only hidden matches"):
        _run(EmptyWhenHidden())


# ── C2: audit only, never in-band ─────────────────────────────────────────────────────────


def test_C2_a_denied_list_returned_with_the_content_is_caught():
    """C2. `service.py`'s `denied_not_granted`, carried in the result's detail."""

    class ReturnsDenied(_Explore):
        def fetch_content(self, initiator, *, identities):
            result = super().fetch_content(initiator, identities=identities)
            denied = [u for u in identities if u in ENTITIES and not self._may_read(initiator, u)]
            if result.outcome == "answered" and denied:
                return result.model_copy(update={"detail": f"denied_not_granted={denied}"})
            return result

    with pytest.raises(ConformanceFailure, match=r"fetch_content: C2: answered content carries"):
        _run(ReturnsDenied())


def test_C2_a_redaction_count_returned_in_the_answer_is_caught():
    """C2. A bare count in-band is still a leak: "1 hidden" differs from "none hidden"."""

    class ReturnsCount(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
            result = super().traverse(initiator, from_identity=from_identity)
            if result.outcome == "answered" and len(result.rows[0].items) < len(EDGES.get(from_identity, [])):
                return result.model_copy(update={"detail": "1 neighbour withheld"})
            return result

    with pytest.raises(ConformanceFailure, match=r"traverse: C2: an answered traverse carries"):
        _run(ReturnsCount())


def test_C2_discover_that_marks_its_answer_when_something_was_hidden_is_caught():
    """C2. Same rows, different answer: the answer itself reports the hidden match."""

    class Marks(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            initiator.require_person(D)
            matches = self._matches(label, name_contains)
            passed = self._gate(initiator, D, matches)
            result = self._ids(passed)
            if passed and len(passed) < len(matches):
                return result.model_copy(update={"mode": "partial"})
            return result

    with pytest.raises(ConformanceFailure, match=r"discover: C2: the same rows came back"):
        _run(Marks())


def test_C2_a_store_that_writes_no_audit_record_is_caught():
    """C2. Dropping silently is half of it; what was dropped must reach the audit."""

    class NoAudit(_Explore):
        def _gate(self, who, op, uris):
            return [u for u in uris if self._may_read(who, u)]

    with pytest.raises(ConformanceFailure, match=r"discover: C2: one hidden match was gated out"):
        _run(NoAudit())


def test_C2_an_audit_record_under_the_wrong_subject_is_caught():
    """C2 and C3. The audit names the person who asked, not the engine."""

    class AuditsAsTheEngine(_Explore):
        def _gate(self, who, op, uris):
            engine = Initiator(subject="neo4j-expert", kind="service")
            passed = [u for u in uris if self._may_read(who, u)]
            if len(passed) != len(uris):
                self.audit.append(RedactionRecord(subject=engine.subject, operation=op,
                                                  redacted_count=len(uris) - len(passed)))
            return passed

    with pytest.raises(ConformanceFailure, match=r"discover: C2: one hidden match"):
        _run(AuditsAsTheEngine())


def test_C2_a_label_discover_that_audits_the_hidden_match_twice_is_caught():
    """C2. One gated-out entity is one unit of redaction, not two."""

    class AuditsTwice(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            initiator.require_person(D)
            matches = self._matches(label, name_contains)
            passed = [u for u in matches if self._may_read(initiator, u)]
            if len(passed) != len(matches):
                self.audit.append(RedactionRecord(subject=initiator.subject, operation=D,
                                                  redacted_count=2))
            return self._ids(passed)

    with pytest.raises(ConformanceFailure, match=r"discover: C2: one hidden match was gated out"):
        _run(AuditsTwice())


def test_C2_a_traverse_that_audits_under_another_subject_is_caught():
    """C2. The traverse record names the person who asked, whatever the other operations do."""

    class TraverseAuditsAsSomeoneElse(_Explore):
        def _gate(self, who, op, uris):
            passed = [u for u in uris if self._may_read(who, u)]
            if len(passed) != len(uris):
                self.audit.append(RedactionRecord(
                    subject="someone-else" if op == T else who.subject, operation=op,
                    redacted_count=len(uris) - len(passed)))
            return passed

    with pytest.raises(ConformanceFailure, match=r"traverse: C2: one neighbour was gated out"):
        _run(TraverseAuditsAsSomeoneElse())


class _TraverseHiddenStartSaysGated(_Explore):
    def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
        if from_identity in ENTITIES and not self._may_read(initiator, from_identity):
            initiator.require_person(T)
            return MeshResult.empty(mode="gated")
        return super().traverse(initiator, from_identity=from_identity)


class _ContentOfHiddenSaysGated(_Explore):
    def fetch_content(self, initiator, *, identities):
        got = super().fetch_content(initiator, identities=identities)
        if got.outcome == "empty" and any(u in ENTITIES for u in identities):
            return MeshResult.empty(mode="gated")
        return got


@pytest.mark.parametrize("defective,match", [
    pytest.param(_TraverseHiddenStartSaysGated, r"traverse: C1: a walk from an entity the reader",
                 id="traverse-from-a-hidden-start"),
    pytest.param(_ContentOfHiddenSaysGated, r"fetch_content: C1: asking for a hidden entity's content",
                 id="fetch_content-of-a-hidden-identity"),
])
def test_C1_a_hidden_reply_that_is_empty_but_differs_from_an_absent_one_is_caught(defective, match):
    """C1. ``outcome == "empty"`` is not enough: the whole reply, mode included, must equal the
    absent one, or the reply tells the reader the hidden entity exists."""
    with pytest.raises(ConformanceFailure, match=match):
        _run(defective())


def test_C1_a_count_that_is_the_readers_number_for_every_caller_is_caught():
    """C1. The count is gated per person: full_reader must see a larger one than reader."""

    class CountsForAliceWhoeverAsks(_Explore):
        def count_accessible(self, initiator, *, label, name_contains=None):
            initiator.require_person(C)
            alice = [u for u in self._matches(label, name_contains) if u in GRANTS["alice"]]
            return MeshResult.answered([len(alice)])

    with pytest.raises(ConformanceFailure,
                       match=r"count_accessible: C1: full_reader's count must be larger than reader's"):
        _run(CountsForAliceWhoeverAsks())


# ── C3: the person's identity, never the engine's ─────────────────────────────────────────


def test_C3_a_store_that_serves_a_service_identity_is_caught():
    """C3. The engine's own service identity used as a stand-in for the person."""

    class ServesServices(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            if initiator.kind == "service":
                return self._ids(self._matches(label, name_contains))
            return super().discover(initiator, label=label, name_contains=name_contains)

    with pytest.raises(ConformanceFailure, match=r"discover: C3: a service identity was served"):
        _run(ServesServices())


def test_C3_a_store_that_answers_a_service_with_empty_is_caught():
    """C3. Refusal must be the named exception, not an empty answer a caller reads as
    "nothing there"."""

    class EmptyForServices(_Explore):
        def count_accessible(self, initiator, *, label, name_contains=None):
            if initiator.kind != "person":
                return MeshResult.empty()
            return super().count_accessible(initiator, label=label, name_contains=name_contains)

    with pytest.raises(ConformanceFailure, match=r"count_accessible: C3: a service identity"):
        _run(EmptyForServices())


def test_C3_a_store_that_admits_a_delegate_is_caught():
    """C3. The write gate (`require_person_or_delegate`) used on a read: a delegate gets in."""

    class AdmitsDelegates(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
            initiator.require_person_or_delegate(T)
            who = Initiator(subject=initiator.on_behalf_of or initiator.subject, kind="person")
            return super().traverse(who, from_identity=from_identity)

    with pytest.raises(ConformanceFailure, match=r"traverse: C3: a delegate identity was served"):
        _run(AdmitsDelegates())


def test_C3_a_refusal_with_the_wrong_exception_is_caught():
    """C3. A delegate refused as if it were a service misnames the boundary."""

    class WrongRefusal(_Explore):
        def fetch_content(self, initiator, *, identities):
            if initiator.kind != "person":
                raise ServiceIdentityRefused(f"{F} refused")
            return super().fetch_content(initiator, identities=identities)

    with pytest.raises(ConformanceFailure,
                       match=r"fetch_content: C3: a delegate identity must be refused with "
                             r"DelegateIdentityRefused"):
        _run(WrongRefusal())


def test_C3_a_refusal_that_does_not_name_the_operation_is_caught():
    """C3. "Refused" without the operation does not tell the caller which read was refused."""

    class Unnamed(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            if initiator.kind == "service":
                raise ServiceIdentityRefused("refused")
            return super().discover(initiator, label=label, name_contains=name_contains)

    with pytest.raises(ConformanceFailure, match=r"discover: C3: the refusal of a service"):
        _run(Unnamed())


def test_C3_the_answer_depends_on_who_asks():
    """C3. Same store, same arguments, two people: the gate input is the initiator."""
    store = _Explore()
    seen = {who.subject: {i.uri for i in store.discover(who, label=LABEL).rows[0].items}
            for who in (ALICE, BOB)}
    assert seen == {"alice": {VISIBLE}, "bob": {VISIBLE, HIDDEN}}
    with pytest.raises(DelegateIdentityRefused, match=D):
        store.discover(Initiator(subject="lane", kind="delegate", on_behalf_of="bob"), label=LABEL)



# ── caps: a declared cap, and a result that says when and by how much it was cut short ─────


def test_caps_a_store_that_declares_no_cap_is_not_a_MeshGraphExplore():
    """Caps, no condition. The cap has no default in the Protocol, so leaving it out fails the
    structural check as well as the conformance check. A fresh class, not a subclass: `isinstance`
    caches a class that once passed, so an altered `_Explore` would still pass."""
    NoCap = type("NoCap", (), {k: v for k, v in vars(_Explore).items()
                               if k not in ("RESULT_CAP", "__dict__", "__weakref__")})
    store = NoCap()
    assert not hasattr(store, "RESULT_CAP")
    assert not isinstance(store, MeshGraphExplore)
    with pytest.raises(ConformanceFailure, match=r"caps: the implementation must declare RESULT_CAP"):
        _run(store)


def test_caps_a_page_cannot_hold_more_than_its_cap_or_claim_a_cut_it_did_not_make():
    """Caps, no condition. The page's own shape."""
    one = (EntityIdentity(uri="a", label="L"),)
    two = one + (EntityIdentity(uri="b", label="L"),)
    with pytest.raises(ValidationError, match="cap is 1"):
        ExplorePage(items=two, cap=1, cut_short_by=0)
    with pytest.raises(ValidationError, match="cut short only when it is full"):
        ExplorePage(items=one, cap=2, cut_short_by=3)
    with pytest.raises(ValidationError):
        ExplorePage(items=(), cap=2, cut_short_by=0)
    assert ExplorePage(items=two, cap=2, cut_short_by=5).cut_short_by == 5


def test_caps_a_store_that_cuts_silently_is_caught():
    """Caps. A full page that says it is complete: the reader cannot tell it was cut."""

    class Silent(_Explore):
        def _page(self, items):
            result = super()._page(items)
            if result.outcome == "answered":
                return MeshResult.answered([result.rows[0].model_copy(update={"cut_short_by": 0})])
            return result

    with pytest.raises(ConformanceFailure, match=r"discover: caps: .*must say so, and by how much"):
        _run(Silent())


def test_caps_C2_a_cut_that_counts_hidden_entities_is_caught():
    """Caps and C2. Cutting before the gate makes `cut_short_by` count an entity the reader may
    not see: an in-band redaction count under another name."""

    class CutsBeforeTheGate(_Explore):
        def discover(self, initiator, *, label, name_contains=None):
            initiator.require_person(D)
            matches = self._matches(label, name_contains)
            passed = self._gate(initiator, D, matches)
            result = self._ids(passed)
            if result.outcome == "answered" and result.rows[0].cut_short_by:
                over = len(matches) - self.RESULT_CAP
                return MeshResult.answered([result.rows[0].model_copy(update={"cut_short_by": over})])
            return result

    with pytest.raises(ConformanceFailure, match=r"discover: caps: .*C2: it counts an entity"):
        _run(CutsBeforeTheGate())


def test_caps_C2_fetch_content_whose_cut_counts_the_hidden_identity_is_caught():
    """Caps and C2. The same, for content: the cut counts the identity that was gated out."""

    class CountsAsked(_Explore):
        def fetch_content(self, initiator, *, identities):
            result = super().fetch_content(initiator, identities=identities)
            if result.outcome == "answered" and result.rows[0].cut_short_by:
                over = len([u for u in identities if u in ENTITIES]) - self.RESULT_CAP
                return MeshResult.answered([result.rows[0].model_copy(update={"cut_short_by": over})])
            return result

    with pytest.raises(ConformanceFailure, match=r"fetch_content: caps: .*cut_short_by=2"):
        _run(CountsAsked())


def test_caps_a_page_that_misstates_the_declared_cap_is_caught():
    """Caps. The page's cap is the declared one, so a caller can read it without asking."""

    class Misstates(_Explore):
        RESULT_CAP = 3

        def _page(self, items):
            result = super()._page(items)
            if result.outcome == "answered":
                p = result.rows[0]
                return MeshResult.answered([ExplorePage(items=p.items, cap=99,
                                                        cut_short_by=p.cut_short_by)])
            return result

    with pytest.raises(ConformanceFailure, match=r"caps: the page says its cap is 99"):
        _run(Misstates())


def test_caps_a_count_cut_at_the_cap_is_caught():
    """Caps. A count is never cut short: one that stopped at the cap is a wrong number."""

    class CapsTheCount(_Explore):
        def count_accessible(self, initiator, *, label, name_contains=None):
            result = super().count_accessible(initiator, label=label, name_contains=name_contains)
            return MeshResult.answered([min(result.rows[0], self.RESULT_CAP)])

    with pytest.raises(ConformanceFailure, match=r"count_accessible: caps: .*never cut short"):
        _run(CapsTheCount())


def test_caps_a_fixture_with_too_few_readable_entities_is_refused():
    """Caps. A crowded label that does not exceed the cap cannot show a cut."""
    fixture = _fixture()
    fixture.crowded_readable = CAP
    store = _Explore()
    with pytest.raises(ConformanceFailure, match=r"fixture: crowded_label must hold more"):
        check_graph_explore_contract(explore=store, fixture=fixture,
                                     read_audit=lambda: list(store.audit),
                                     read_only_transactions=lambda: list(store.__dict__.get("txns", [])))


# ── read-only transactions: the check's hook ────────────────────────────────────────────────


def _defect(base, op_name, *, record):
    """A subclass whose ``op_name`` does ``record(self, initiator)`` before the real call."""
    real = getattr(base, op_name)

    @functools.wraps(real)  # keeps the real signature, which the one-hop rule inspects
    def method(self, initiator, *a, **k):
        record(self, initiator)
        return real(self, initiator, *a, **k)

    return type(f"{op_name}_defect", (base,), {op_name: method})


def _txns(store):
    return lambda: list(store.__dict__.setdefault("txns", []))


@pytest.mark.parametrize("op", EXPLORE_OPERATIONS)
def test_read_only_an_operation_that_opens_a_write_transaction_is_caught(op):
    store = _defect(_Explore, op.rsplit(".", 1)[-1],
                    record=lambda s, who: s.txns.append(False))()
    with pytest.raises(ConformanceFailure, match="read-only") as e:
        _run(store)
    assert op in str(e.value)


def test_read_only_a_call_that_opens_a_write_then_a_read_transaction_is_caught():
    # The docs say ANY entry a call adds that is not exactly True fails, not only the last one:
    # a cache upsert in a write transaction followed by the read in a read-only one is caught.
    op = EXPLORE_OPERATIONS[0]
    store = _defect(_Explore, op.rsplit(".", 1)[-1],
                    record=lambda s, who: s.txns.extend([False, True]))()
    with pytest.raises(ConformanceFailure, match="read-only") as e:
        _run(store)
    assert op in str(e.value)


@pytest.mark.parametrize("op", EXPLORE_OPERATIONS)
def test_read_only_an_operation_that_answers_without_a_recorded_transaction_is_caught(op):
    name = op.rsplit(".", 1)[-1]
    store = type("Silent", (_Explore,), {"_silent_ops": (name,)})()
    with pytest.raises(ConformanceFailure, match="read-only") as e:
        _run(store)
    assert op in str(e.value)


@pytest.mark.parametrize("op", EXPLORE_OPERATIONS)
def test_read_only_a_hook_that_gives_strings_not_bools_is_caught(op):
    store = _Explore()
    with pytest.raises(ConformanceFailure, match="read-only"):
        check_graph_explore_contract(explore=store, fixture=_fixture(), read_audit=lambda: list(store.audit),
                                     read_only_transactions=lambda: ["READ"] * len(_txns(store)()))


@pytest.mark.parametrize("op", EXPLORE_OPERATIONS)
def test_read_only_a_refused_call_that_records_a_write_transaction_is_caught(op):
    def record(s, who):
        if who.kind != "person":
            s.txns.append(False)

    store = _defect(_Explore, op.rsplit(".", 1)[-1], record=record)()
    with pytest.raises(ConformanceFailure, match="read-only"):
        _run(store)


def test_read_only_a_hook_whose_list_shrinks_is_caught():
    store = _Explore()
    with pytest.raises(ConformanceFailure, match=r"read-only: .*shorter"):
        check_graph_explore_contract(explore=store, fixture=_fixture(), read_audit=lambda: list(store.audit),
                                     read_only_transactions=_shrinking(store))


def _shrinking(store):
    """A hook that reports two phantom entries on its first call, then only the real ones."""
    calls = []

    def hook():
        calls.append(1)
        t = list(store.__dict__.setdefault("txns", []))
        return t + [True, True] if len(calls) == 1 else t
    return hook


# ── one hop: traverse takes no depth (spec §4) ───────────────────────────────────────────


def _check(explore=None, fixture=None) -> None:
    explore = explore or _Explore()
    check_graph_explore_contract(explore=explore, fixture=fixture or _fixture(),
                                 read_audit=lambda: explore.audit,
                                 read_only_transactions=_txns(explore))


def test_one_hop_a_traverse_that_walks_two_hops_is_caught():
    class TwoHops(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
            first = super().traverse(initiator, from_identity=from_identity)
            if first.outcome != "answered":
                return first
            near = {i.uri for i in first.rows[0].items}
            for u in list(near):
                nxt = super().traverse(initiator, from_identity=u)
                if nxt.outcome == "answered":
                    near |= {i.uri for i in nxt.rows[0].items}
            return self._ids(sorted(near))

    with pytest.raises(ConformanceFailure, match=r"one hop"):
        _check(TwoHops())


def test_one_hop_a_traverse_with_a_depth_parameter_is_caught():
    class Deep(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None,
                     depth: int = 1):
            return super().traverse(initiator, from_identity=from_identity)

    with pytest.raises(ConformanceFailure, match=r"one hop"):
        _check(Deep())


def test_one_hop_a_traverse_taking_kwargs_is_caught():
    class Open(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None,
                     **kwargs):
            return super().traverse(initiator, from_identity=from_identity)

    with pytest.raises(ConformanceFailure, match=r"one hop"):
        _check(Open())


@pytest.mark.parametrize("dropped", ["to_label", "relationship"])
def test_one_hop_a_traverse_that_lacks_a_spec_parameter_is_caught(dropped):
    # Nothing else in the check passes relationship= or to_label=, so the signature check is the
    # only guard on a traverse that drops a spec'd filter.
    if dropped == "to_label":
        class Lacking(_Explore):
            def traverse(self, initiator, *, from_identity, relationship=None):
                return super().traverse(initiator, from_identity=from_identity)
    else:
        class Lacking(_Explore):
            def traverse(self, initiator, *, from_identity, to_label=None):
                return super().traverse(initiator, from_identity=from_identity)

    with pytest.raises(ConformanceFailure, match=rf"one hop: .* lacks \['{dropped}'\]"):
        _check(Lacking())


@pytest.mark.parametrize("subject", ["alice", "bob"])
def test_one_hop_a_traverse_that_walks_two_hops_for_one_person_only_is_caught(subject):
    # A policy that widens one person's walk: each person's hub walk must be checked on its own.
    class TwoHopsForOne(_Explore):
        def traverse(self, initiator, *, from_identity, relationship=None, to_label=None):
            first = super().traverse(initiator, from_identity=from_identity)
            if initiator.subject != subject or first.outcome != "answered":
                return first
            near = {i.uri for i in first.rows[0].items}
            for u in list(near):
                nxt = super().traverse(initiator, from_identity=u)
                if nxt.outcome == "answered":
                    near |= {i.uri for i in nxt.rows[0].items}
            return self._ids(sorted(near))

    with pytest.raises(ConformanceFailure, match=r"one hop: a walk from hub_uri reached far_uri"):
        _check(TwoHopsForOne())


def test_a_fixture_whose_far_uri_is_not_a_neighbour_of_visible_uri_is_refused():
    f = _fixture()
    f.far_uri = SECRET_TASK  # a real entity, but no edge from VISIBLE reaches it
    with pytest.raises(ConformanceFailure, match=r"fixture"):
        _check(fixture=f)


@pytest.mark.parametrize("other", [VISIBLE, HIDDEN, HUB, ABSENT])
def test_far_uri_equal_to_another_fixture_uri_is_refused(other):
    with pytest.raises(ValueError, match=r"far_uri"):
        ExploreFixture(
            label=LABEL, visible_uri=VISIBLE, hidden_uri=HIDDEN, hub_uri=HUB, absent_uri=ABSENT,
            visible_name="Apol", hidden_name="Zeph", empty_name="Nothing",
            reader=ALICE, full_reader=BOB, crowded_label=CROWDED,
            crowded_readable=len(TASKS), far_uri=other,
        )
