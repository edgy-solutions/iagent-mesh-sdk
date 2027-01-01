"""One result type for every mesh read: WHETHER it was answered, and HOW.

RATIFIED 2026-09-14, and built before any interface has a method — deliberately. Two axes were
arriving from opposite directions:

    outcome   answered | empty | failed | unreachable    WHETHER the substrate answered
    mode      hybrid | bm25 | ...                        HOW it answered, where a mode exists

Designing them separately produces a `status` field on the graph interface and a `mode` field on
the vector one, meaning the same thing in two vocabularies. It is ONE decision rather than two
converging ones only because the `mode` axis had no implementation yet to be consistent with —
so this is the cheapest it will ever be, and it is why the type exists before the Protocols do.

── THE DEFECT THIS TYPE EXISTS TO END ──────────────────────────────────────────────────────
**A failure and a legitimate empty are the same value today across THREE basis sites.** A SPARQL
error returns `[]`; a store that holds nothing returns `[]`; a store that cannot be reached
returns `[]`. Downstream they are indistinguishable, so:

  * a disposition dashboard renders a CONFIDENT ZERO built from a substrate failure;
  * a resolver fan-out reads a refusal as an abstention, which is worse than the refusal;
  * an ancestor walk that failed silently reverts classification to pre-ADR-0018 behaviour;
  * the fleet ran SIXTY-SEVEN DAYS with every vector search silently BM25-only, because a
    fallback with no marker in its return is a mode nobody can see.

Each of those is the same bug wearing a different consequence: **the return could not say what
happened, so every caller assumed the happy reading.**

── WHY `bool()` RAISES ─────────────────────────────────────────────────────────────────────
The likeliest way a consumer reinstates the defect is not malice, it is idiom:

    if not result:          # collapses empty, failed and unreachable into one branch
        return []

That single line is the entire bug class restored, and it reads as careful code. So this type
HAS NO TRUTH VALUE: ``bool(result)`` raises, naming the three states it refuses to collapse.
The precedent is ``numpy.ndarray``, which raises on ``bool()`` for exactly this reason — an
ambiguous truth value is better refused than guessed. **A type whose misuse is a one-liner must
make the one-liner fail.**

Callers that genuinely want "rows or an exception" have :meth:`MeshResult.require`; callers that
want to branch have ``result.outcome``. Neither is longer than the broken idiom.

── WHAT IS NOT PARAMETERISED ───────────────────────────────────────────────────────────────
**This type does not decide what its states MEAN.** Ruled per-site, because one rule is wrong at
two consumers: an empty result is a first-class ABSTAIN in a resolver fan-out and a DECISION
INPUT on a dashboard, and those want opposite handling. The contract's job is to make the
distinction expressible; the policy belongs to the caller.

**DEGRADE-OPEN IS A DISPOSITION, NOT AN EXEMPTION — and the difference is the whole value.**
The three basis sites above are a SCOPED count, not every place a bare ``[]`` is returned; a raw
scan of "except handlers returning an empty container" is wider, and at least one of those sites
**degrades OPEN on purpose**: a served-class filter whose empty means *do not filter*, where
failing closed would empty the candidate pool and take routing down globally. It is ruled to keep
that behaviour.

**It still returns this type.** It is a named operation on the interface, so its callers receive
a ``MeshResult`` and then CHOOSE to treat ``failed`` as ``empty`` — explicitly, at the call site,
with the reason written beside it. That is strictly better than today, where the rule lives in a
helper's docstring and the call site cannot see that a decision was made at all.

So the requirement is phrased over reads that go through these interfaces, and a deliberate
degrade-open is expressed THROUGH the type rather than around it. **An exemption would hide the
one decision worth showing** — which is the same failure as the collapse itself, arriving as
policy instead of as a bug.

── A READ THAT STOPPED AT ITS BOUND, added 2026-12-31 at saf's request ──────────────────────
A read with a bound (a round limit, a ceiling on rows looked at, a scroll cap) can stop before
the store is exhausted. Until now that read and one that found everything gave the same value.
``completeness`` says which: ``"complete"`` (the read ran to the end), ``"truncated"`` (it
stopped at its bound; the rows, which may be none, are what it found first, and there may be
more) or ``"unknown"`` (the provider has not said). The values and the default are those of
:class:`~iagent_mesh.enumeration.EnumerateInstancesResponse`, so one rule covers both.

**The default is ``"unknown"``, and ``"unknown"`` never reads as complete.** A provider that
has not been changed makes no claim, and :attr:`MeshResult.may_be_short` is True for it.

**The marker says only that the list may be short. It never says why.** Rows withheld from
this initiator, rows that cannot be served and a plain bound all give ``"truncated"``, the same
value with nothing beside it: no count, no ids, no cause. A marker with one value for
"withheld" and another for "too many" would tell the person what they may not read. The
provider sets it from its own bound; it is never worked out from ``len(rows) < limit``.

A cut-short read is a reply, not a failure: ``failed`` and ``unreachable`` carry no
completeness claim, so on them the field stays ``"unknown"`` (enforced).
"""

from __future__ import annotations

from typing import Generic, Literal, Optional, Sequence, TypeVar

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

__all__ = [
    "OUTCOMES",
    "Outcome",
    "COMPLETENESS",
    "Completeness",
    "MeshResult",
    "AmbiguousResultTruth",
    "ResultNotAnswered",
]

T = TypeVar("T")

#: The four states, in the order they degrade. `answered` and `empty` are both SUCCESSES — the
#: substrate was asked and replied; they differ only in whether anything matched. `failed` and
#: `unreachable` are both FAILURES, and they are separate because they have different operator
#: remedies: a failed query is a query defect, an unreachable store is a deployment one.
OUTCOMES = ("answered", "empty", "failed", "unreachable")

Outcome = Literal["answered", "empty", "failed", "unreachable"]

#: Whether a reply is the whole of what the read could find. ``"unknown"`` is the default and
#: is never read as ``"complete"``; see the module docstring.
COMPLETENESS = ("complete", "truncated", "unknown")

Completeness = Literal["complete", "truncated", "unknown"]


class AmbiguousResultTruth(TypeError):
    """``bool(MeshResult)`` — refused, because the answer would have to collapse three states."""


class ResultNotAnswered(RuntimeError):
    """:meth:`MeshResult.require` on a result that did not answer. Carries the outcome and the
    detail, so the raise names WHICH failure rather than only that there was one."""


class MeshResult(BaseModel, Generic[T]):
    """What a mesh read returns. Every read, every interface, one type."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: Outcome
    rows: tuple[T, ...] = ()
    mode: Optional[str] = None
    """HOW it was answered, where a mode exists — ``hybrid``/``bm25`` for a vector search, absent
    for a read with only one way to answer. **A degraded mode must be NAMED here rather than
    served silently**: sixty-seven days of BM25-only with nothing in any result saying so is what
    this field exists to make impossible.

    THE VOCABULARY IS NOT CLOSED HERE, AND DELIBERATELY SO. It is per-interface — ``hybrid``/
    ``bm25`` for vectors, none at all for a read with one way to answer, something else later —
    so a central enum would make every new mode an SDK release and put the vocabulary somewhere
    other than the interface that owns it. Each Protocol declares its own, and the conformance
    suite asserts an implementation emits only declared values.

    WHAT *IS* ENFORCED IS THE SPELLING, because a consumer writes ``result.mode == "bm25"`` and
    an implementation writing ``"BM25"``, ``" bm25"`` or ``"bm25 "`` produces **a mode nobody can
    match** — the same invisibility this field exists to end, one level up. This fleet has paid
    for that shape twice with IRI prefixes, where an unknown prefix passes through verbatim,
    registers cleanly and matches nothing.

    IT REFUSES RATHER THAN NORMALISING, and that is the choice worth defending. ``strip().lower()``
    would silently rewrite a caller's ``"BM25"`` into ``"bm25"`` — **a silent correction, inside a
    type built to end silent corrections.** A typo is the implementer's to fix, and a refusal is
    how they find out they made one."""

    completeness: Completeness = "unknown"
    """Whether the reply is all the read could find: ``"complete"``, ``"truncated"`` (the read
    stopped at its bound, so there may be more, on ``answered`` and on ``empty`` alike) or
    ``"unknown"`` (the provider has not said, the default). It says only that the list may be
    short, never why: withheld rows and a plain bound set the same value. The provider sets it
    from its own bound, never from ``len(rows) < limit``. On ``failed`` and ``unreachable`` it
    stays ``"unknown"``. Read it through :attr:`may_be_short`, which treats ``"unknown"`` as
    possibly short."""

    detail: Optional[str] = None
    """Why, for a failure. Required on ``failed`` and ``unreachable`` — a failure with no reason
    reaches an operator as "something went wrong" and is the reason these went unnoticed."""

    @field_validator("mode")
    @classmethod
    def _mode_is_already_normalised(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not v.strip():
            raise ValueError(
                "mode='' — an empty mode is not 'no mode'. Omit the field, or name the mode"
            )
        if v != v.strip().lower():
            raise ValueError(
                f"mode={v!r} is not normalised — write {v.strip().lower()!r}. Refused rather "
                f"than corrected: a consumer matches on this string, so a silently rewritten "
                f"spelling is a mode nobody can read, which is the defect this field prevents"
            )
        return v

    @model_validator(mode="after")
    def _states_are_coherent(self) -> "MeshResult[T]":
        if self.outcome == "answered" and not self.rows:
            raise ValueError(
                "outcome='answered' with no rows — that is `empty`. The distinction is the "
                "entire point of this type"
            )
        if self.outcome != "answered" and self.rows:
            raise ValueError(
                f"outcome={self.outcome!r} carrying {len(self.rows)} rows — a non-answered "
                f"result with data is the silent-fallback shape this type refuses"
            )
        if self.outcome in ("failed", "unreachable") and not (self.detail or "").strip():
            raise ValueError(
                f"outcome={self.outcome!r} with no detail — a failure that cannot say why is "
                f"how these stayed invisible for sixty-seven days"
            )
        if self.outcome in ("failed", "unreachable") and self.completeness != "unknown":
            raise ValueError(
                f"outcome={self.outcome!r} with completeness={self.completeness!r} — a failure "
                f"found nothing to be complete or cut short; only a reply carries the claim"
            )
        return self

    # ── constructors, so the coherent cases are the short ones ───────────────────────────

    @classmethod
    def answered(
        cls,
        rows: Sequence[T],
        *,
        mode: str | None = None,
        completeness: Completeness = "unknown",
    ) -> "MeshResult[T]":
        return cls(outcome="answered", rows=tuple(rows), mode=mode, completeness=completeness)

    @classmethod
    def empty(
        cls, *, mode: str | None = None, completeness: Completeness = "unknown"
    ) -> "MeshResult[T]":
        """ASKED, AND NOTHING MATCHED. A real answer, and not the same thing as a failure.

        With ``completeness="truncated"``, nothing matched IN WHAT THE READ COULD SEARCH before
        it stopped at its bound. A reply built on that never says "nothing was found"."""
        return cls(outcome="empty", mode=mode, completeness=completeness)

    @classmethod
    def failed(cls, detail: str, *, mode: str | None = None) -> "MeshResult[T]":
        """Asked; the substrate refused or errored."""
        return cls(outcome="failed", detail=detail, mode=mode)

    @classmethod
    def unreachable(cls, detail: str) -> "MeshResult[T]":
        """COULD NOT ASK. Separate from ``failed`` because the remedy is a deployment one."""
        return cls(outcome="unreachable", detail=detail)

    # ── reading it ───────────────────────────────────────────────────────────────────────

    @property
    def answered_ok(self) -> bool:
        """True for BOTH successes. The substrate was asked and replied; ``rows`` may be empty.

        Named rather than given to ``bool()`` on purpose: a reader of ``if r.answered_ok`` can
        see which question is being asked, where ``if r`` cannot.
        """
        return self.outcome in ("answered", "empty")

    @property
    def may_be_short(self) -> bool:
        """True unless the provider said ``"complete"``: the rows, which may be none, may not be
        all there is. ``"unknown"`` is True, because a provider that said nothing has not said
        the list is whole. The note a reply shows for it is the caller's wording, and names no
        cause: withheld rows and a plain bound look the same here.

        Raises :class:`ResultNotAnswered` on ``failed`` and ``unreachable``: a failure is not a
        short list, and must not be shown as one.
        """
        if not self.answered_ok:
            raise ResultNotAnswered(
                f"may_be_short on a read that did not answer: outcome={self.outcome!r} "
                f"detail={self.detail!r}"
            )
        return self.completeness != "complete"

    def require(self, what: str = "read") -> tuple[T, ...]:
        """Rows, or raise naming the outcome. The safe one-liner, so nobody writes the unsafe one.

        An ``empty`` result returns ``()`` — it answered. Only a FAILURE raises.
        """
        if not self.answered_ok:
            raise ResultNotAnswered(
                f"{what} did not answer: outcome={self.outcome!r} detail={self.detail!r}"
            )
        return self.rows

    def __bool__(self) -> bool:  # noqa: D105 — the docstring is the module's
        raise AmbiguousResultTruth(
            f"MeshResult has no truth value (outcome={self.outcome!r}). `if result:` would "
            f"collapse empty, failed and unreachable into one branch, which is the defect this "
            f"type exists to end. Use `result.outcome`, `result.answered_ok`, or "
            f"`result.require()`."
        )

    def __len__(self) -> int:
        """Row count. NOT a truth value — ``len()`` is explicit about what it counts, and a
        caller writing ``len(r) == 0`` has said "no rows" rather than "falsy"."""
        return len(self.rows)
