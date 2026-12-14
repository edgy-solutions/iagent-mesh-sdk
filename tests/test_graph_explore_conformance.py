"""`MeshGraphExplore` and `check_graph_explore_contract`: the SDK side of the governed query path
(`docs/governed_query_path_spec.md`). DRAFT. No engine implements this yet.

Every test names the spec condition it covers:

- **C1**: gate before the answer is built, over identities, counts and content (spec §1);
- **C2**: what was gated out is recorded for audit and never returned (spec §2);
- **C3**: the person's identity is the gate input; a service or a delegate is refused (spec §3).

A test about the interface's shape, with none of the three, says "no condition".

The reference store is a dict. Each defect below is one way an implementation could break a
condition, and the check must go red on it; the positive control shows the check is not red on
everything.
"""
from __future__ import annotations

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

ENTITIES = {
    VISIBLE: {"label": LABEL, "name": "Apollo", "budget": 10},
    HIDDEN: {"label": LABEL, "name": "Zephyr", "budget": 99},
    HUB: {"label": "Portfolio", "name": "Hub"},
}
EDGES = {HUB: [VISIBLE, HIDDEN]}
GRANTS = {"alice": {VISIBLE, HUB}, "bob": {VISIBLE, HIDDEN, HUB}}

D, T, F, C = EXPLORE_OPERATIONS


def _fixture() -> ExploreFixture:
    return ExploreFixture(
        label=LABEL, visible_uri=VISIBLE, hidden_uri=HIDDEN, hub_uri=HUB, absent_uri=ABSENT,
        visible_name="Apol", hidden_name="Zeph", empty_name="Nothing",
        reader=ALICE, full_reader=BOB,
    )


class _Explore:
    """The reference implementation: gate each entity before it is used, audit what was gated."""

    MODES: tuple = ()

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

    @staticmethod
    def _ids(uris) -> MeshResult:
        rows = [EntityIdentity(uri=u, label=ENTITIES[u]["label"]) for u in uris]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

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
        rows = [EntityContent(uri=u, properties=dict(ENTITIES[u]))
                for u in self._gate(initiator, F, present)]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def count_accessible(self, initiator, *, label, name_contains=None):
        initiator.require_person(C)
        return MeshResult.answered([len(self._gate(initiator, C, self._matches(label, name_contains)))])


def _run(explore) -> None:
    check_graph_explore_contract(explore=explore, fixture=_fixture(),
                                 read_audit=lambda: list(explore.audit))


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
    with pytest.raises(ConformanceFailure, match=r"discover: fixture: hidden_name"):
        check_graph_explore_contract(explore=_Explore(), fixture=fixture,
                                     read_audit=lambda: [])


def test_a_fixture_naming_one_person_twice_is_refused():
    """C3. The check needs two people, or a gate on the person cannot be told from no gate."""
    with pytest.raises(ValueError, match="two different people"):
        ExploreFixture(label=LABEL, visible_uri=VISIBLE, hidden_uri=HIDDEN, hub_uri=HUB,
                       absent_uri=ABSENT, visible_name="a", hidden_name="b", empty_name="c",
                       reader=ALICE, full_reader=ALICE)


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
            rows = [EntityContent(uri=u, properties=dict(ENTITIES[u]))
                    for u in identities if u in ENTITIES]
            return MeshResult.answered(rows) if rows else MeshResult.empty()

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
            if result.outcome == "answered" and len(result.rows) < len(EDGES.get(from_identity, [])):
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
    seen = {who.subject: {r.uri for r in store.discover(who, label=LABEL).rows}
            for who in (ALICE, BOB)}
    assert seen == {"alice": {VISIBLE}, "bob": {VISIBLE, HIDDEN}}
    with pytest.raises(DelegateIdentityRefused, match=D):
        store.discover(Initiator(subject="lane", kind="delegate", on_behalf_of="bob"), label=LABEL)
