"""Batch 3 of sdk-linux's missing methods (2026-12-31): `linked_sources` on `MeshGraphWriter`,
for the notice count and `notice_mpns` in `promotion_stores.py`. (The other half of batch 3,
`platforms` and `types` on `MeshCatalogue.search`, is tested beside the catalogue's fake in
`tests/test_mesh_catalogue.py`.)

The in-memory writer is batch 1's, from `tests/test_record_writes.py`, which now carries
`linked_sources` too. It passes the check; each copy below with one defect fails it.
"""
from __future__ import annotations

import pytest

from iagent_mesh import (
    ConformanceFailure,
    Initiator,
    MeshGraphWriter,
    MeshResult,
    NodeMatch,
    ServiceIdentityRefused,
    check_graph_writer_linked_sources_contract,
)
from tests.test_record_writes import Store, Writer


def test_the_in_memory_store_passes_the_linked_sources_check():
    writer = Writer(Store())
    assert isinstance(writer, MeshGraphWriter)
    check_graph_writer_linked_sources_contract(writer=writer)


def test_linked_sources_refuses_a_service_and_admits_a_delegate():
    writer = Writer(Store())

    def ask(who):
        return writer.linked_sources(who, verb="V", source_labels=("L",), source_key="k",
                                     target=NodeMatch(labels=("T",), equals={"id": "y"}))

    with pytest.raises(ServiceIdentityRefused):
        ask(Initiator(subject="svc", kind="service"))
    delegate = Initiator(subject="d", kind="delegate", on_behalf_of="p")
    assert ask(delegate) == MeshResult.answered([{"targets": 0, "sources": ()}])


def test_a_missing_target_is_answered_with_zero_and_an_unlinked_one_with_one():
    writer = Writer(Store())
    writer.write_record(Initiator(subject="p", kind="person"), label="Notice", id="n",
                        properties={"case": "c"}, sequence="s")
    who = Initiator(subject="p", kind="person")

    def ask(case):
        return writer.linked_sources(who, verb="SUBJECT_TO", source_labels=("Part",),
                                     source_key="mpn",
                                     target=NodeMatch(labels=("Notice",), equals={"case": case}))

    assert ask("missing") == MeshResult.answered([{"targets": 0, "sources": ()}])
    assert ask("c") == MeshResult.answered([{"targets": 1, "sources": ()}])


class CountsLinkedTargetsOnly(Writer):
    """Counts the targets that have a link, so a notice with no parts reads as no notice."""

    def linked_sources(self, initiator, **kw):
        got = super().linked_sources(initiator, **kw)
        row = got.rows[0]
        return MeshResult.answered([{"targets": int(bool(row["sources"])) * row["targets"],
                                     "sources": row["sources"]}])


class EmptyWhenNoTarget(Writer):
    def linked_sources(self, initiator, **kw):
        got = super().linked_sources(initiator, **kw)
        return MeshResult.empty() if got.rows[0]["targets"] == 0 else got


class IgnoresAllButTheFirstLabel(Writer):
    def linked_sources(self, initiator, *, source_labels, **kw):
        return super().linked_sources(initiator, source_labels=tuple(source_labels)[:1], **kw)


class IgnoresTheVerb(Writer):
    """Reads every link into a target, whatever its verb."""

    def linked_sources(self, initiator, *, verb, **kw):
        a = super().linked_sources(initiator, verb=verb, **kw).rows[0]
        b = super().linked_sources(initiator, verb="MENTIONS", **kw).rows[0]
        return MeshResult.answered([{"targets": a["targets"],
                                     "sources": tuple(dict.fromkeys((*a["sources"],
                                                                     *b["sources"])))}])


class ListsASourceOncePerLink(Writer):
    def linked_sources(self, initiator, *, verb, source_labels, source_key, target):
        got = super().linked_sources(initiator, verb=verb, source_labels=source_labels,
                                     source_key=source_key, target=target)
        targets = {k for k in self.s.nodes if self.s._matches(k, target)}
        keys = tuple(self.s.nodes[s][source_key] for s, v, t in self.s.links
                     if v == verb and t in targets and set(source_labels) <= self.s.labels[s])
        return MeshResult.answered([{"targets": got.rows[0]["targets"], "sources": keys}])


class TrustsTheVerbAndKey(Writer):
    """Checks labels, but puts the verb and the key name into the query unchecked."""

    def linked_sources(self, initiator, *, verb, source_key, **kw):
        if verb.strip() and source_key.strip():
            return super().linked_sources(initiator, verb="SUBJECT_TO", source_key="mpn", **kw)
        raise ValueError("blank")


class ThreeForAMissingTarget(Writer):
    """rev-b's Q1: a missing target is counted as three."""

    def linked_sources(self, initiator, **kw):
        got = super().linked_sources(initiator, **kw)
        if got.rows[0]["targets"] == 0:
            return MeshResult.answered([{"targets": 3, "sources": ()}])
        return got


class SourcesForAMissingTarget(Writer):
    """rev-b's Q1: a missing target is counted as zero, but sources are listed for it."""

    def linked_sources(self, initiator, **kw):
        got = super().linked_sources(initiator, **kw)
        if got.rows[0]["targets"] == 0:
            return MeshResult.answered([{"targets": 0, "sources": ("p9",)}])
        return got


class IgnoresOneOf(Writer):
    """rev-b's Q2: reads every node with the target's labels, whatever `one_of` names."""

    def linked_sources(self, initiator, *, target, **kw):
        if target.one_of:
            target = NodeMatch.model_construct(labels=target.labels, equals=dict(target.equals),
                                               one_of={})
        return super().linked_sources(initiator, target=target, **kw)


class CountsTheFirstTargetOnly(Writer):
    """rev-b's Q2: of the values `one_of` names, reads only the first."""

    def linked_sources(self, initiator, *, target, **kw):
        if target.one_of:
            target = NodeMatch(labels=target.labels, equals={
                **target.equals, **{k: vs[0] for k, vs in target.one_of.items()}})
        return super().linked_sources(initiator, target=target, **kw)


@pytest.mark.parametrize("broken, expect", [
    (CountsLinkedTargetsOnly, "notice b exists and nothing links to it"),
    (EmptyWhenNoTarget, "a target that does not exist: outcome='empty'"),
    (IgnoresAllButTheFirstLabel, "p3 lacks the domain label"),
    (IgnoresTheVerb, "p4"),
    (ListsASourceOncePerLink, "sources lists a source twice"),
    (TrustsTheVerbAndKey, "a verb that is not a label name"),
    # ADDED 2026-12-31, rev-b's Q1 and Q2 on #57
    (ThreeForAMissingTarget, "no notice is 'none'"),
    (SourcesForAMissingTarget, "no notice is 'none'"),
    (IgnoresOneOf, "notices a and c"),
    (CountsTheFirstTargetOnly, "notices a and c"),
])
def test_the_linked_sources_check_fails_a_store_with_its_defect(broken, expect):
    with pytest.raises(ConformanceFailure, match=expect):
        check_graph_writer_linked_sources_contract(writer=broken(Store()))
