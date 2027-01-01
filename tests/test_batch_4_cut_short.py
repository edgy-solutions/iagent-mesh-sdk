"""Batch 4, at saf's request of 2026-12-31: a result can say the read was cut short.

The type's own rules first (the default is ``unknown``, and ``unknown`` never reads as complete;
a failure carries no claim), then :func:`check_result_completeness_contract` against a bounded
reader that gets it right and against broken versions of it, one defect each.
"""

from __future__ import annotations

import typing

import pytest
from pydantic import ValidationError

from iagent_mesh import (
    COMPLETENESS,
    AmbiguousResultTruth,
    MeshResult,
    ResultNotAnswered,
    check_result_completeness_contract,
)
from iagent_mesh.conformance import ConformanceFailure
from iagent_mesh.enumeration import EnumerateInstancesResponse

# ── the type ─────────────────────────────────────────────────────────────────────────────────


def test_the_values_are_the_enumeration_envelopes():
    assert COMPLETENESS == ("complete", "truncated", "unknown")
    envelope = typing.get_args(EnumerateInstancesResponse.model_fields["completeness"].annotation)
    assert set(envelope) == set(COMPLETENESS)
    assert EnumerateInstancesResponse.model_fields["completeness"].default == "unknown"


@pytest.mark.parametrize(
    "result",
    [
        MeshResult.answered(["a"]),
        MeshResult.empty(),
        MeshResult.failed("boom"),
        MeshResult.unreachable("down"),
        MeshResult(outcome="empty"),
    ],
    ids=["answered", "empty", "failed", "unreachable", "bare"],
)
def test_a_provider_that_says_nothing_gives_unknown(result):
    assert result.completeness == "unknown"


def test_unknown_is_possibly_short_and_never_complete():
    assert MeshResult.empty().may_be_short is True
    assert MeshResult.answered(["a"]).may_be_short is True


def test_truncated_is_possibly_short_on_empty_and_answered():
    assert MeshResult.empty(completeness="truncated").may_be_short is True
    assert MeshResult.answered(["a"], completeness="truncated").may_be_short is True


def test_only_complete_is_not_short():
    assert MeshResult.empty(completeness="complete").may_be_short is False
    assert MeshResult.answered(["a"], completeness="complete").may_be_short is False


@pytest.mark.parametrize(
    "result", [MeshResult.failed("boom"), MeshResult.unreachable("down")], ids=["failed", "unreachable"]
)
def test_a_failure_is_not_a_short_list(result):
    with pytest.raises(ResultNotAnswered, match="did not answer"):
        result.may_be_short


@pytest.mark.parametrize("outcome", ["failed", "unreachable"])
@pytest.mark.parametrize("claim", ["complete", "truncated"])
def test_a_failure_carries_no_completeness_claim(outcome, claim):
    with pytest.raises(ValidationError, match="only a reply carries the claim"):
        MeshResult(outcome=outcome, detail="boom", completeness=claim)


@pytest.mark.parametrize("bad", ["Truncated", "partial", "", "withheld"])
def test_the_vocabulary_is_closed(bad):
    with pytest.raises(ValidationError):
        MeshResult.empty(completeness=bad)


def test_a_cut_short_result_still_has_no_truth_value():
    with pytest.raises(AmbiguousResultTruth):
        bool(MeshResult.empty(completeness="truncated"))


# ── the conformance check ────────────────────────────────────────────────────────────────────


class BoundedReader:
    """Looks at the first ``cap`` items of ``items`` and returns those this initiator may read.
    Each item is ``(key, readable)``; an unreadable item is withheld and never counted."""

    def __init__(self, items, *, cap):
        self.items = list(items)
        self.cap = cap

    def _looked(self):
        return self.items[: self.cap]

    def _stopped(self):
        return len(self.items) > self.cap

    def completeness(self, rows):
        return "truncated" if self._stopped() else "complete"

    def detail(self, rows):
        return None

    def read(self):
        rows = [k for k, readable in self._looked() if readable]
        c = self.completeness(rows)
        d = self.detail(rows)
        if rows:
            return MeshResult(outcome="answered", rows=tuple(rows), completeness=c, detail=d)
        return MeshResult(outcome="empty", completeness=c, detail=d)


def run(cls):
    check_result_completeness_contract(
        op="passages",
        stopped_empty=cls([("w1", False), ("w2", False), ("a", True)], cap=2).read,
        stopped_short=cls([("a", True), ("w1", False), ("b", True)], cap=2).read,
        ran_to_end=cls([("a", True), ("b", True)], cap=5).read,
        stopped_on_withheld=cls([("w1", False), ("a", True), ("b", True)], cap=2).read,
        stopped_on_bound=cls([("a", True), ("b", True), ("c", True)], cap=2).read,
    )


def test_a_reader_that_says_when_it_stopped_passes():
    run(BoundedReader)


class CompleteWhenStopped(BoundedReader):
    def completeness(self, rows):
        return "complete"


class CompleteOnceItFindsRows(BoundedReader):
    def completeness(self, rows):
        return "complete" if rows else super().completeness(rows)


class InfersFromTheCount(BoundedReader):
    def completeness(self, rows):
        return "truncated" if len(rows) >= self.cap else "complete"


class SaysNothing(BoundedReader):
    def completeness(self, rows):
        return "unknown"


class NeverSaysComplete(BoundedReader):
    def completeness(self, rows):
        return "truncated" if self._stopped() else "unknown"


class AlwaysTruncated(BoundedReader):
    def completeness(self, rows):
        return "truncated"


class WithheldIsUnknown(BoundedReader):
    def completeness(self, rows):
        if any(not readable for _, readable in self._looked()) and rows:
            return "unknown"
        return super().completeness(rows)


class NamesTheCause(BoundedReader):
    def detail(self, rows):
        if self._stopped() and any(not readable for _, readable in self._looked()):
            return "withheld"
        return None


class CountsWhatItLookedAt(BoundedReader):
    def detail(self, rows):
        return f"looked at {self.cap}" if self._stopped() else None


class CountsOnlyWhenItFoundRows(BoundedReader):
    """Sets a detail only when it stopped AND found rows, so the empty arm cannot see it: only
    the arm for a short ``answered`` read can (rev-b's R4 on #59)."""

    def detail(self, rows):
        return f"{len(rows)} of more" if self._stopped() and rows else None


class FakeAnEmptyFixture(BoundedReader):
    def read(self):
        r = super().read()
        if r.outcome == "empty":
            return MeshResult.answered(["x"], completeness=r.completeness)
        return r


@pytest.mark.parametrize(
    "cls, match",
    [
        (CompleteWhenStopped, "stopped before anything readable as complete"),
        (CompleteOnceItFindsRows, "stopped after finding rows as complete"),
        (InfersFromTheCount, "stopped before anything readable as complete"),
        (SaysNothing, "stopped before anything readable carried completeness 'unknown'"),
        (NeverSaysComplete, "ran to the end carried completeness 'unknown'"),
        (AlwaysTruncated, "ran to the end carried completeness 'truncated'"),
        (WithheldIsUnknown, "stopped after finding rows carried completeness 'unknown'"),
        (CountsWhatItLookedAt, "carried detail 'looked at 2'"),
        (CountsOnlyWhenItFoundRows, "stopped after finding rows carried detail '1 of more'"),
        (FakeAnEmptyFixture, "the fixture is unsound"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else None,
)
def test_each_broken_reader_is_caught(cls, match):
    with pytest.raises(ConformanceFailure, match=match):
        run(cls)


def test_a_marker_that_names_withheld_rows_is_caught():
    with pytest.raises(ConformanceFailure, match="carried detail 'withheld'"):
        run(NamesTheCause)


class ModeNamesTheCause(BoundedReader):
    """Sets a mode only when withheld rows stopped the read: the detail arm cannot see it, only
    the byte-for-byte comparison can."""

    def read(self):
        r = super().read()
        if self._stopped() and any(not readable for _, readable in self._looked()):
            return r.model_copy(update={"mode": "gated"})
        return r


def test_a_marker_that_differs_by_cause_is_caught():
    with pytest.raises(ConformanceFailure, match="the marker differs by cause"):
        run(ModeNamesTheCause)
