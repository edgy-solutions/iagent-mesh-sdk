"""Batch 1 of sdk-linux's missing methods (2026-12-28): `write_record`, `update_records`,
`delete_node_if_unlinked` and `delete_links` on `MeshGraphWriter`, `list_mine` on
`MeshArtifacts`, and the `count` and `watermark` fields on `MeshWriteResult`. Batch 6
(2027-01-01) adds `RecordLink.target_clear`, at sdk-linux's request.

An in-memory store implements all five and passes every new conformance check. Each check is
then run against a copy with one defect, and must fail; a check that passes a broken store
proves nothing.
"""
from __future__ import annotations

import copy
import itertools
import re
from typing import Any, Mapping, Optional, Sequence

import pytest
from pydantic import ValidationError

from iagent_mesh import (
    LABEL_NAME_PATTERN,
    RECORD_RESERVED_PROPERTIES,
    ConformanceFailure,
    DelegateIdentityRefused,
    Initiator,
    ListMineFixture,
    MeshArtifacts,
    MeshGraphWriter,
    MeshResult,
    MeshWriteResult,
    NodeMatch,
    RecordLink,
    ServiceIdentityRefused,
    check_graph_writer_delete_links_contract,
    check_graph_writer_delete_node_if_unlinked_contract,
    check_graph_writer_update_records_contract,
    check_graph_writer_write_record_contract,
    check_mesh_artifacts_list_mine_contract,
    check_writer_offline,
)

_VALUE_TYPES = (str, bool, int, float, type(None))


def _names(where: str, names: Any) -> tuple:
    if isinstance(names, str):
        raise ValueError(f"{where} is a bare str, not a sequence of names")
    names = tuple(names)
    if any(not isinstance(n, str) or not n.strip() for n in names):
        raise ValueError(f"{where} holds a blank name")
    return names


def _values(where: str, values: Mapping[str, Any], *, reserved: bool = True,
            none: bool = True) -> dict:
    out = dict(values)
    for k, v in out.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError(f"{where} has a blank name")
        if reserved and k in RECORD_RESERVED_PROPERTIES:
            raise ValueError(f"{where} names reserved {k!r}")
        if not isinstance(v, _VALUE_TYPES) or (v is None and not none):
            raise ValueError(f"{where}[{k!r}] = {v!r} is not a RecordValue")
    return out


def _blank(*values: str) -> None:
    for v in values:
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"blank argument {v!r}")


class Store:
    """Nodes keyed by (label, id), extra labels per node, links keyed by (source, verb, target),
    and named counters. Every write validates first and then applies, so a refused call changes
    nothing; the store is a dict, so there is no half-way failure to roll back."""

    def __init__(self) -> None:
        self.nodes: dict[tuple, dict] = {}
        self.labels: dict[tuple, set] = {}
        self.links: dict[tuple, dict] = {}
        self.sequences: dict[str, int] = {}
        self._ids = itertools.count(1)

    # ── what the conformance checks read back ──
    def read_node(self, label: str, id: str) -> Optional[dict]:
        node = self.nodes.get((label, id))
        return None if node is None else dict(node)

    def read_links(self, label: str, id: str) -> list:
        return [(verb, t[0], t[1], dict(props))
                for (s, verb, t), props in self.links.items() if s == (label, id)]

    def read_incoming(self, label: str, id: str) -> list:
        return [(verb, s, frozenset(self.labels[s]), dict(self.nodes[s]), dict(props))
                for (s, verb, t), props in self.links.items() if t == (label, id)]

    # ── helpers ──
    def _upsert(self, label: str, id: str) -> tuple[dict, bool]:
        key = (label, id)
        if key in self.nodes:
            return self.nodes[key], False
        self.nodes[key] = {"id": id}
        self.labels[key] = {label}
        return self.nodes[key], True

    def _target(self, label: str, match: Mapping[str, Any]) -> tuple:
        for key, node in self.nodes.items():
            if key[0] == label and all(node.get(k) == v for k, v in match.items()):
                return key
        id = match["id"] if "id" in match else f"_t{next(self._ids)}"
        node, _ = self._upsert(label, id)
        node.update(match)
        return (label, id)

    def _step(self, sequence: str) -> int:
        self.sequences[sequence] = self.sequences.get(sequence, 0) + 1
        return self.sequences[sequence]

    @staticmethod
    def _set(node: dict, values: Mapping[str, Any], *, keep_on_none: bool = False) -> None:
        for k, v in values.items():
            if v is None:
                if not keep_on_none:
                    node.pop(k, None)
            else:
                node[k] = v

    def _matches(self, key: tuple, m: NodeMatch) -> bool:
        node = self.nodes[key]
        return (set(m.labels) <= self.labels[key]
                and all(k in node and node[k] == v for k, v in m.equals.items())
                and all(node.get(k) in vs for k, vs in m.one_of.items()))

    def _linked(self, key: tuple) -> bool:
        return any(s == key or t == key for s, _, t in self.links)


class Writer:
    def __init__(self, store: Store) -> None:
        self.s = store

    # the existing methods the new checks lean on, and the ones isinstance asks for
    def write_edge(self, initiator, *, identity, payload={}):
        raise NotImplementedError

    def delete_edges(self, initiator, *, identity_filter):
        raise NotImplementedError

    def has_edges(self, initiator, *, identity_filter):
        raise NotImplementedError

    def edge_payloads(self, initiator, *, identity_filter, fields):
        raise NotImplementedError

    def delete_node(self, initiator, *, label, id):
        raise NotImplementedError

    def write_node(self, initiator, *, label, id, payload={}):
        initiator.require_person_or_delegate("graph.write_node")
        node, _ = self.s._upsert(label, id)
        node.update(payload)
        return MeshWriteResult.written()

    def has_node(self, initiator, *, label, id):
        initiator.require_person_or_delegate("graph.has_node")
        if (label, id) in self.s.nodes:
            return MeshResult.answered([{"label": label, "id": id}])
        return MeshResult.empty()

    # ── batch 1 ──
    def write_record(self, initiator, *, label, id, properties, on_create={}, links=(),
                     sequence):
        initiator.require_person_or_delegate("graph.write_record")
        _blank(label, id, sequence)
        props = _values("properties", properties)
        created = _values("on_create", on_create)
        if set(props) & set(created):
            raise ValueError("a name in both properties and on_create")
        links = tuple(links)
        if any(not isinstance(l, RecordLink) for l in links):
            raise ValueError("a link is not a RecordLink")
        ident = [(l.verb, l.target_label, tuple(sorted(l.target_key.items()))) for l in links]
        if len(set(ident)) != len(ident):
            raise ValueError("two links share one identity")
        self._refuse_set_and_clear(links)
        watermark = self.s._step(sequence)  # THE COUNTER moves first
        node, new = self.s._upsert(label, id)
        if new:
            self.s._set(node, created)
        self.s._set(node, props)
        for l in links:
            t = self.s._target(l.target_label, l.target_key)
            self.s._set(self.s.nodes[t], l.target_properties, keep_on_none=True)
            for name in l.target_clear:
                self.s.nodes[t].pop(name, None)
            edge = self.s.links.setdefault(((label, id), l.verb, t), {})
            self.s._set(edge, l.properties)
        node["watermark"] = watermark
        return MeshWriteResult.written(watermark=watermark)

    def _refuse_set_and_clear(self, links) -> None:
        """Rule 6 of batch 6: two links reaching one target, one naming in target_properties
        (None too) what the other clears. One link cannot do it alone: RecordLink refuses it."""
        named: dict[tuple, tuple[set, set]] = {}
        for l in links:
            sets, clears = named.setdefault(
                (l.target_label, tuple(sorted(l.target_key.items()))), (set(), set()))
            sets.update(l.target_properties)
            clears.update(l.target_clear)
        if any(sets & clears for sets, clears in named.values()):
            raise ValueError("two links to one target, one setting what the other clears")

    def _update_args(self, label, equals, set_, append, only_if_absent, only_if_present,
                     sequence):
        _blank(label, sequence)
        eq = _values("equals", equals, reserved=False, none=False)
        if not eq:
            raise ValueError("an empty equals matches every record")
        to_set = _values("set", set_)
        to_append = _values("append", append)
        if any(not isinstance(v, str) for v in to_append.values()):
            raise ValueError("an append value must be a string")
        if not to_set and not to_append:
            raise ValueError("nothing to set or append")
        if set(to_set) & set(to_append):
            raise ValueError("a name in both set and append")
        absent = _names("only_if_absent", only_if_absent)
        present = _names("only_if_present", only_if_present)
        if set(absent) & set(present):
            raise ValueError("a name in both conditions")
        return eq, to_set, to_append, absent, present

    def update_records(self, initiator, *, label, equals, set={}, append={},
                       only_if_absent=(), only_if_present=(), sequence):
        initiator.require_person_or_delegate("graph.update_records")
        eq, to_set, to_append, absent, present = self._update_args(
            label, equals, set, append, only_if_absent, only_if_present, sequence)
        hits = [n for (lbl, _), n in self.s.nodes.items() if lbl == label
                and all(k in n and n[k] == v for k, v in eq.items())
                and all(n.get(a) is None for a in absent)
                and all(n.get(p) is not None for p in present)]
        if not hits:
            return MeshWriteResult.written(count=0)
        mark = self.s._step(sequence)
        for n in hits:
            self.s._set(n, to_set)
            for k, v in to_append.items():
                n[k] = list(n.get(k) or ()) + [v]
            n["watermark"] = mark
        return MeshWriteResult.written(count=len(hits), watermark=mark)

    def delete_node_if_unlinked(self, initiator, *, label, id):
        initiator.require_person_or_delegate("graph.delete_node_if_unlinked")
        _blank(label, id)
        key = (label, id)
        if key not in self.s.nodes or self.s._linked(key):
            return MeshWriteResult.written(count=0)
        del self.s.nodes[key], self.s.labels[key]
        return MeshWriteResult.written(count=1)

    # ── batch 2 (tests/test_batch_2_reads_and_links.py) ──
    def merge_links(self, initiator, *, verb, source_labels, source_key, target,
                    properties={}):
        initiator.require_person_or_delegate("graph.merge_links")
        _blank(verb)
        labels = _names("source_labels", source_labels)
        if not labels or len(set(labels)) != len(labels):
            raise ValueError("source_labels must name at least one label, each once")
        key = _values("source_key", source_key, reserved=False, none=False)
        props = _values("properties", properties, reserved=False)
        if not key:
            raise ValueError("an empty source_key names no node")
        if "watermark" in key or "watermark" in props:
            raise ValueError("watermark is the sequence's, never a caller's")
        if not isinstance(target, NodeMatch):
            raise ValueError("target must be a NodeMatch")
        if not all(re.fullmatch(LABEL_NAME_PATTERN, l) for l in (*labels, *target.labels)):
            raise ValueError("a label does not match LABEL_NAME_PATTERN")
        targets = [k for k in self.s.nodes if self.s._matches(k, target)]
        if not targets:
            return MeshWriteResult.written(count=0)
        src = next((k for k, n in self.s.nodes.items() if set(labels) <= self.s.labels[k]
                    and all(k2 in n and n[k2] == v for k2, v in key.items())), None)
        if src is None:
            src = (labels[0], key.get("id") or f"_s{next(self.s._ids)}")
            node, _ = self.s._upsert(*src)
            node.update(key)
            self.s.labels[src] = set(labels)
        for t in targets:
            self.s._set(self.s.links.setdefault((src, verb, t), {}), props)
        return MeshWriteResult.written(count=len(targets))

    # ── batch 3 ──
    def linked_sources(self, initiator, *, verb, source_labels, source_key, target):
        initiator.require_person_or_delegate("graph.linked_sources")
        _blank(verb, source_key)
        labels = _names("source_labels", source_labels)
        if not labels or len(set(labels)) != len(labels):
            raise ValueError("source_labels must name at least one label, each once")
        if not isinstance(target, NodeMatch):
            raise ValueError("target must be a NodeMatch")
        if not all(re.fullmatch(LABEL_NAME_PATTERN, n)
                   for n in (verb, source_key, *labels, *target.labels)):
            raise ValueError("a name does not match LABEL_NAME_PATTERN")
        targets = {k for k in self.s.nodes if self.s._matches(k, target)}
        keys = []
        for s, v, t in self.s.links:
            if (v == verb and t in targets and set(labels) <= self.s.labels[s]
                    and source_key in self.s.nodes[s]
                    and self.s.nodes[s][source_key] not in keys):
                keys.append(self.s.nodes[s][source_key])
        return MeshResult.answered([{"targets": len(targets), "sources": tuple(keys)}])

    def delete_links(self, initiator, *, verb, source, target):
        initiator.require_person_or_delegate("graph.delete_links")
        _blank(verb)
        if not isinstance(source, NodeMatch) or not isinstance(target, NodeMatch):
            raise ValueError("source and target must each be a NodeMatch")
        if not all(re.fullmatch(LABEL_NAME_PATTERN, l) for l in (*source.labels, *target.labels)):
            raise ValueError("a label does not match LABEL_NAME_PATTERN")
        gone = [k for k in self.s.links if k[1] == verb
                and self.s._matches(k[0], source) and self.s._matches(k[2], target)]
        for k in gone:
            del self.s.links[k]
        return MeshWriteResult.written(count=len(gone))


class Artifacts:
    """Artifacts as (kind, owner subject, properties with an id)."""

    def __init__(self, rows: Sequence[tuple]) -> None:
        self.rows = list(rows)

    def get(self, initiator, *, kind, id):
        raise NotImplementedError

    def list_by_kind(self, initiator, *, kind):
        raise NotImplementedError

    def list_mine(self, initiator, *, kind, newest_by, limit, equals={}, present=(), fields=()):
        initiator.require_person("artifacts.list_mine")
        _blank(kind, newest_by)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError(f"limit={limit!r} is not an int of 1 or more")
        eq = _values("equals", equals, reserved=False, none=False)
        present = _names("present", present)
        fields = _names("fields", fields)
        if len(set(fields)) != len(fields) or "id" in fields:
            raise ValueError("fields repeats a name or names id")
        mine = [p for k, owner, p in self.rows if k == kind and owner == initiator.subject
                and all(k2 in p and p[k2] == v for k2, v in eq.items())
                and all(p.get(n) is not None for n in present)]
        mine = sorted(mine, key=lambda p: (-(newest_by in p),
                                           -p[newest_by] if newest_by in p else 0, p["id"]))
        rows = [{"id": p["id"], **{f: p[f] for f in fields if f in p}} for p in mine[:limit]]
        return MeshResult.answered(rows) if rows else MeshResult.empty()


OWNER = Initiator(subject="owner", kind="person")
OTHER = Initiator(subject="other", kind="person")


def _artifact_rows() -> list:
    a = "answer-artifact"
    return [
        (a, "owner", {"id": "a-2", "valid_as_of": 30, "status": "complete", "duration_ms": 5}),
        (a, "owner", {"id": "a-1", "valid_as_of": 20, "status": "complete"}),
        (a, "owner", {"id": "a-3", "valid_as_of": 20, "status": "pending", "duration_ms": 7}),
        (a, "owner", {"id": "a-0", "status": "complete"}),
        (a, "other", {"id": "b-1", "valid_as_of": 99, "status": "complete"}),
        ("other-kind", "owner", {"id": "k-1", "valid_as_of": 100}),
    ]


def _fixture() -> ListMineFixture:
    return ListMineFixture(
        owner=OWNER, other=OTHER, kind="answer-artifact", newest_by="valid_as_of",
        mine_newest_first=("a-2", "a-1", "a-3", "a-0"), others=("b-1",),
        equals_property="status", equals_value="complete",
        equals_ids=frozenset({"a-2", "a-1", "a-0"}),
        present_property="duration_ms", present_ids=frozenset({"a-2", "a-3"}),
        field="duration_ms", field_values={"a-2": 5, "a-3": 7},
        other_kind="other-kind", owner_other_kind_id="k-1", empty_kind="nothing-here",
    )


def _writer_checks(writer: Writer, store: Store) -> list:
    return [
        lambda: check_graph_writer_write_record_contract(
            writer=writer, read_node=store.read_node, read_links=store.read_links),
        lambda: check_graph_writer_update_records_contract(writer=writer,
                                                           read_node=store.read_node),
        lambda: check_graph_writer_delete_node_if_unlinked_contract(writer=writer),
        lambda: check_graph_writer_delete_links_contract(writer=writer,
                                                         read_links=store.read_links),
    ]


# ── the conforming store passes ─────────────────────────────────────────────────────────────


def test_the_in_memory_store_passes_every_new_writer_check():
    store = Store()
    writer = Writer(store)
    assert isinstance(writer, MeshGraphWriter)
    for check in _writer_checks(writer, store):
        check()


def test_the_in_memory_artifacts_pass_the_list_mine_check():
    artifacts = Artifacts(_artifact_rows())
    assert isinstance(artifacts, MeshArtifacts)
    check_mesh_artifacts_list_mine_contract(artifacts=artifacts, fixture=_fixture())


def test_the_new_writes_refuse_a_service_and_admit_a_delegate():
    store = Store()
    writer = Writer(store)
    check_writer_offline(writer, operations=[
        ("graph.write_record", lambda who: writer.write_record(
            who, label="L", id="x", properties={}, sequence="s")),
        ("graph.update_records", lambda who: writer.update_records(
            who, label="L", equals={"id": "x"}, set={"a": 1}, sequence="s")),
        ("graph.delete_node_if_unlinked", lambda who: writer.delete_node_if_unlinked(
            who, label="L", id="y")),
        ("graph.delete_links", lambda who: writer.delete_links(
            who, verb="V", source=NodeMatch(labels=("L",), equals={"id": "x"}),
            target=NodeMatch(labels=("L",), equals={"id": "y"}))),
    ])


def test_a_class_without_the_new_methods_is_no_longer_a_mesh_graph_writer():
    class Older:
        pass
    for name in ("write_edge", "delete_edges", "has_edges", "edge_payloads", "write_node",
                 "has_node", "delete_node"):
        setattr(Older, name, getattr(Writer, name))
    assert not isinstance(Older(), MeshGraphWriter)


def test_delete_links_matches_every_label_of_an_end():
    store = Store()
    writer = Writer(store)
    p = OWNER
    writer.write_record(p, label="Component", id="c-1", properties={"mpn": "a"}, sequence="s",
                        links=[RecordLink(verb="SUBJECT_TO", target_label="Notice",
                                          target_key={"id": "n-1"},
                                          target_properties={"ingest": "i"})])
    target = NodeMatch(labels=("Notice",), equals={"ingest": "i"})
    two = NodeMatch(labels=("Component", "domain_x"), equals={"mpn": "a"})
    assert writer.delete_links(p, verb="SUBJECT_TO", source=two, target=target).count == 0
    store.labels[("Component", "c-1")].add("domain_x")
    assert writer.delete_links(p, verb="SUBJECT_TO", source=two, target=target).count == 1


# ── each check fails a store with one defect ────────────────────────────────────────────────


class OnCreateEveryTime(Writer):
    """Sets on_create on every write, so a creation time moves."""

    def write_record(self, initiator, *, label, id, properties, on_create={}, links=(),
                     sequence):
        merged = {**properties, **on_create}
        return super().write_record(initiator, label=label, id=id, properties=merged,
                                    links=links, sequence=sequence)


class MovesOnNoMatch(Writer):
    """Moves the counter even when nothing matched."""

    def update_records(self, initiator, **kw):
        out = super().update_records(initiator, **kw)
        if out.count == 0:
            self.s._step(kw["sequence"])
        return out


class DeletesLinked(Writer):
    """Deletes a node that is only the target of a link (checks outgoing links only)."""

    def delete_node_if_unlinked(self, initiator, *, label, id):
        initiator.require_person_or_delegate("graph.delete_node_if_unlinked")
        _blank(label, id)
        key = (label, id)
        if key not in self.s.nodes or any(s == key for s, _, _ in self.s.links):
            return MeshWriteResult.written(count=0)
        del self.s.nodes[key]
        return MeshWriteResult.written(count=1)


class IgnoresTarget(Writer):
    """Deletes the verb's links from the source to ANY target."""

    def delete_links(self, initiator, *, verb, source, target):
        anything = NodeMatch(labels=target.labels, one_of={"ingest": ("i-1", "i-2")})
        return super().delete_links(initiator, verb=verb, source=source, target=anything)


class DropsListTargets(Writer):
    """Sets only the scalar target properties, so a list such as entitled domains is lost."""

    def write_record(self, initiator, *, links=(), **kw):
        flat = [l.model_copy(update={"target_properties": {
            k: v for k, v in l.target_properties.items() if not isinstance(v, tuple)}})
            for l in links]
        return super().write_record(initiator, links=flat, **kw)


class TrustsTheNodeMatch(Writer):
    """Leaves the label check to NodeMatch's own validation."""

    def delete_links(self, initiator, *, verb, source, target):
        initiator.require_person_or_delegate("graph.delete_links")
        _blank(verb)
        if not isinstance(source, NodeMatch) or not isinstance(target, NodeMatch):
            raise ValueError("source and target must each be a NodeMatch")
        gone = [k for k in self.s.links if k[1] == verb
                and self.s._matches(k[0], source) and self.s._matches(k[2], target)]
        for k in gone:
            del self.s.links[k]
        return MeshWriteResult.written(count=len(gone))


class ClearsTargetOnNone(Writer):
    """Treats a None in target_properties as a clear, as it is on a record's own properties."""

    def write_record(self, initiator, *, links=(), **kw):
        out = super().write_record(initiator, links=links, **kw)
        for l in links:
            t = self.s._target(l.target_label, l.target_key)
            for k, v in l.target_properties.items():
                if v is None:
                    self.s.nodes[t].pop(k, None)
        return out


class ClearsListTargetOnNone(Writer):
    """Keeps a scalar target value on None but clears a list one, as a store that writes a
    list with its own SET (and filters only the scalar map's nulls) would."""

    def write_record(self, initiator, *, links=(), **kw):
        out = super().write_record(initiator, links=links, **kw)
        for l in links:
            t = self.s._target(l.target_label, l.target_key)
            node = self.s.nodes[t]
            for k, v in l.target_properties.items():
                if v is None and isinstance(node.get(k), tuple):
                    del node[k]
        return out


class MovesOnRefusal(Writer):
    """Takes its number first, as THE COUNTER says, but checks that each link is a RecordLink
    only after that and does not give the number back, so one refused call moves the counter
    by exactly one."""

    def write_record(self, initiator, *, links=(), sequence, **kw):
        if any(not isinstance(l, RecordLink) for l in links):
            initiator.require_person_or_delegate("graph.write_record")
            self.s._step(sequence)
            raise ValueError("a link is not a RecordLink")
        return super().write_record(initiator, links=links, sequence=sequence, **kw)


class IgnoresTargetClear(Writer):
    """Writes every link as if target_clear were empty: the store from before batch 6."""

    def write_record(self, initiator, *, links=(), **kw):
        kept = [l.model_copy(update={"target_clear": ()}) if isinstance(l, RecordLink) else l
                for l in links]
        return super().write_record(initiator, links=kept, **kw)


class ReplacesTheTarget(Writer):
    """Clears by writing the target afresh from its key and this link's values, which drops
    every other value an earlier record stored on it."""

    def write_record(self, initiator, *, links=(), **kw):
        out = super().write_record(initiator, links=links, **kw)
        for l in links:
            if l.target_clear:
                node = self.s.nodes[self.s._target(l.target_label, l.target_key)]
                kept = {k: node[k] for k in ("id", *l.target_key)}
                node.clear()
                node.update(kept)
                self.s._set(node, l.target_properties, keep_on_none=True)
        return out


class StampsTheClear(Writer):
    """Clears what it is told, and also records on the target which names it cleared."""

    def write_record(self, initiator, *, links=(), **kw):
        out = super().write_record(initiator, links=links, **kw)
        for l in links:
            if l.target_clear:
                node = self.s.nodes[self.s._target(l.target_label, l.target_key)]
                node["cleared"] = list(l.target_clear)
        return out


class EmptyTupleClears(Writer):
    """Takes an empty tuple in target_properties for a clear."""

    def write_record(self, initiator, *, links=(), **kw):
        out = super().write_record(initiator, links=links, **kw)
        for l in links:
            node = self.s.nodes[self.s._target(l.target_label, l.target_key)]
            for k, v in l.target_properties.items():
                if v == ():
                    node.pop(k, None)
        return out


class FailsOnAnAbsentClear(Writer):
    """Fails a write that clears a name the target does not hold."""

    def write_record(self, initiator, *, links=(), **kw):
        for l in links:
            if not isinstance(l, RecordLink):
                continue
            node = self.s.nodes.get((l.target_label, l.target_key.get("id")), {})
            if any(n not in node for n in l.target_clear):
                return MeshWriteResult.failed("the store reports no such property")
        return super().write_record(initiator, links=links, **kw)


class AllowsSetAndClear(Writer):
    """Lets one link set what another clears on the same target, last link winning."""

    def _refuse_set_and_clear(self, links) -> None:
        return None


class RefusesOnlyAValue(Writer):
    """Refuses a set against a clear, but takes a None against a clear for no conflict."""

    def _refuse_set_and_clear(self, links) -> None:
        super()._refuse_set_and_clear([l.model_copy(update={"target_properties": {
            k: v for k, v in l.target_properties.items() if v is not None}}) for l in links])


class ClearsBeforeRefusing(Writer):
    """Applies each link's clear to the target it already has, and only then refuses."""

    def _refuse_set_and_clear(self, links) -> None:
        for l in links:
            node = self.s.nodes.get((l.target_label, l.target_key.get("id")))
            for name in l.target_clear if node is not None else ():
                node.pop(name, None)
        super()._refuse_set_and_clear(links)


class WatermarkOnNoMatch(Writer):
    """Reports the sequence's current number when nothing matched, without moving it."""

    def update_records(self, initiator, **kw):
        out = super().update_records(initiator, **kw)
        if out.count == 0:
            return MeshWriteResult.written(
                count=0, watermark=max(1, self.s.sequences.get(kw["sequence"], 0)))
        return out


@pytest.mark.parametrize("broken,index,expect", [
    (OnCreateEveryTime, 0, "on_create must be set only when the node is new"),
    (DropsListTargets, 0, "a tuple of strings in target_properties"),
    (TrustsTheNodeMatch, 3, "built without validation"),
    (ClearsTargetOnNone, 0, "must leave the target's value; 'tag' reads None"),
    (ClearsListTargetOnNone, 0, "a later None must leave it; 'domains' reads None"),
    (MovesOnRefusal, 0, "the next write must carry 3"),
    (IgnoresTargetClear, 0, "must be absent from the target afterwards; 'tag' reads 'set'"),
    (ReplacesTheTarget, 0, "a clear must change nothing else on the target"),
    (StampsTheClear, 0, "a clear must change nothing else on the target"),
    (EmptyTupleClears, 0, "must be stored as an empty list, not taken for a clear"),
    (FailsOnAnAbsentClear, 0, "'never', which the target never had: outcome='failed'"),
    (AllowsSetAndClear, 0, "one setting what the other clears: must raise ValueError"),
    (RefusesOnlyAValue, 0, "one leaving \\(None\\) what the other clears: must raise ValueError"),
    (ClearsBeforeRefusing, 0, "a refused write must leave its target as it was"),
    (MovesOnNoMatch, 1, "watermark=6"),
    (WatermarkOnNoMatch, 1, "must match nothing \\(only_if_absent\\) and carry no watermark"),
    (DeletesLinked, 2, "incoming link must stay"),
    (IgnoresTarget, 3, "expected count=2"),
])
def test_each_writer_check_fails_a_store_with_its_defect(broken, index, expect):
    store = Store()
    with pytest.raises(ConformanceFailure, match=expect):
        _writer_checks(broken(store), store)[index]()


class ListsEveryone(Artifacts):
    """Lists the kind for everyone, not the caller's own."""

    def list_mine(self, initiator, **kw):
        saved = self.rows
        self.rows = [(k, initiator.subject, p) for k, _, p in saved]
        try:
            return super().list_mine(initiator, **kw)
        finally:
            self.rows = saved


def test_the_list_mine_check_fails_a_list_of_everyones_records():
    with pytest.raises(ConformanceFailure, match="only the caller's own"):
        check_mesh_artifacts_list_mine_contract(artifacts=ListsEveryone(_artifact_rows()),
                                                fixture=_fixture())


def test_list_mine_refuses_a_service_and_a_delegate_by_name():
    a = Artifacts(_artifact_rows())
    kw = dict(kind="answer-artifact", newest_by="valid_as_of", limit=5)
    with pytest.raises(ServiceIdentityRefused, match="artifacts.list_mine"):
        a.list_mine(Initiator(subject="svc", kind="service"), **kw)
    with pytest.raises(DelegateIdentityRefused, match="artifacts.list_mine"):
        a.list_mine(Initiator(subject="d", kind="delegate", on_behalf_of="owner"), **kw)


# ── the models ─────────────────────────────────────────────────────────────────────────────


def test_record_link_refuses_what_cannot_be_merged():
    ok = RecordLink(verb="CITES", target_label="Source", target_key={"uri": "u"})
    assert ok.properties == {} and ok.target_properties == {}
    for bad in (
        dict(verb=" ", target_label="S", target_key={"k": 1}),
        dict(verb="V", target_label="", target_key={"k": 1}),
        dict(verb="V", target_label="S", target_key={}),
        dict(verb="V", target_label="S", target_key={"k": None}),
        dict(verb="V", target_label="S", target_key={"k": 1}, target_properties={"k": 2}),
        dict(verb="V", target_label="S", target_key={"k": [1]}),
        dict(verb="V", target_label="S", target_key={"k": ("a",)}),
        dict(verb="V", target_label="S", target_key={"k": 1}, properties={"p": ("a",)}),
        dict(verb="V", target_label="S", target_key={"k": 1}, target_properties={"t": (1,)}),
        dict(verb="V", target_label="S", target_key={"k": 1}, properties={" ": 1}),
        dict(verb="V", target_label="S", target_key={"k": 1}, extra=1),
    ):
        with pytest.raises(ValidationError):
            RecordLink(**bad)


def test_target_clear_is_empty_by_default_and_keeps_the_names_in_order():
    link = RecordLink(verb="V", target_label="S", target_key={"k": 1})
    assert link.target_clear == ()
    link = RecordLink(verb="V", target_label="S", target_key={"k": 1}, target_clear=["b", "a"])
    assert link.target_clear == ("b", "a")


@pytest.mark.parametrize("bad,why", [
    (dict(target_clear="tag"), "valid tuple"),
    (dict(target_clear=(1,)), "valid string"),
    (dict(target_clear=(" ",)), "blank property name"),
    (dict(target_clear=("a", "a")), "repeats a name"),
    (dict(target_clear=("k",)), "both target_key and target_clear"),
    (dict(target_clear=("t",), target_properties={"t": "v"}), "both target_properties and "),
    (dict(target_clear=("t",), target_properties={"t": None}), "both target_properties and "),
])
def test_target_clear_refuses_a_name_it_cannot_clear_unambiguously(bad, why):
    with pytest.raises(ValueError, match=why):
        RecordLink(verb="V", target_label="S", target_key={"k": 1}, **bad)


def test_two_links_to_one_target_may_set_one_name_and_clear_another():
    store = Store()
    writer = Writer(store)

    def to(verb, **kw):
        return RecordLink(verb=verb, target_label="T", target_key={"id": "t"}, **kw)

    writer.write_record(OWNER, label="R", id="r", properties={}, sequence="s",
                        links=[to("A", target_properties={"x": "1", "y": "2"})])
    writer.write_record(OWNER, label="R", id="r", properties={}, sequence="s",
                        links=[to("A", target_properties={"x": "3"}),
                               to("B", target_clear=("y",))])
    assert store.read_node("T", "t") == {"id": "t", "x": "3"}
    writer.write_record(OWNER, label="R", id="r", properties={}, sequence="s",
                        links=[to("A", target_clear=("x",)), to("B", target_clear=("x",))])
    assert store.read_node("T", "t") == {"id": "t"}


def test_target_properties_take_a_list_of_strings_and_nothing_else_does():
    link = RecordLink(verb="V", target_label="S", target_key={"k": 1},
                      target_properties={"domains": ["A", "B"], "none": None, "one": "A"})
    assert link.target_properties == {"domains": ("A", "B"), "none": None, "one": "A"}


def test_record_values_keep_their_type():
    link = RecordLink(verb="V", target_label="S", target_key={"k": "1"},
                      properties={"a": True, "b": 1, "c": 1.5, "d": None})
    assert [type(v) for v in link.properties.values()] == [bool, int, float, type(None)]
    assert type(link.target_key["k"]) is str


def test_node_match_needs_a_label_and_a_constraint():
    assert NodeMatch(labels=("A",), one_of={"mpn": ()}).one_of == {"mpn": ()}
    for bad in (
        dict(labels=(), equals={"a": 1}),
        dict(labels=("A",)),
        dict(labels=("A", " "), equals={"a": 1}),
        dict(labels=("A", "A"), equals={"a": 1}),
        dict(labels=("A",), equals={"a": None}),
        dict(labels=("A",), one_of={"a": (None,)}),
        dict(labels=("A",), equals={"a": 1}, one_of={"a": (1,)}),
        dict(labels=("A",), one_of={"a": "xyz"}),
        dict(labels=("A", "has space"), equals={"a": 1}),
        dict(labels=("x) DETACH DELETE (n",), equals={"a": 1}),
        dict(labels=("1digit",), equals={"a": 1}),
    ):
        with pytest.raises(ValidationError):
            NodeMatch(**bad)


def test_write_result_carries_a_count_and_a_watermark_only_when_written():
    assert MeshWriteResult.written().count is None
    assert MeshWriteResult.written(count=0).count == 0
    assert MeshWriteResult.written(count=2, watermark=7).watermark == 7
    for bad in (dict(count=-1), dict(watermark=0), dict(count=True), dict(count="1")):
        with pytest.raises(ValidationError):
            MeshWriteResult.written(**bad)
    for outcome in ("refused", "failed", "unreachable", "written_without_vector"):
        with pytest.raises(ValidationError):
            MeshWriteResult(outcome=outcome, detail="why", count=1)
        with pytest.raises(ValidationError):
            MeshWriteResult(outcome=outcome, detail="why", watermark=1)


def test_the_fixture_refuses_an_order_a_sort_by_id_would_pass():
    f = _fixture()
    with pytest.raises(ValueError, match="id order"):
        ListMineFixture(**{**f.__dict__, "mine_newest_first": ("a-0", "a-1", "a-2", "a-3")})
