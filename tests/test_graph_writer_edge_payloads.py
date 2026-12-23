"""`MeshGraphWriter.edge_payloads` (added 2026-12-22) and its conformance arm.

A reference in-memory writer passes `check_graph_writer_edge_payloads_contract`; each planted
defect, one per obligation, must FAIL it with a message naming that obligation. Nothing here
imports a driver.
"""
from __future__ import annotations

import pytest

from iagent_mesh.conformance import ConformanceFailure, check_graph_writer_edge_payloads_contract
from iagent_mesh.interfaces import (
    EdgeIdentity,
    EdgeIdentityFilter,
    Initiator,
    MeshGraphWriter,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult
from iagent_mesh.write_results import MeshWriteResult

PERSON = Initiator(subject="alice", kind="person")
SERVICE = Initiator(subject="svc", kind="service")
IDENTITY = EdgeIdentity(subject="s", verb="offers", object="o", key="urn:tool:1")
IDENTITY2 = EdgeIdentity(subject="s", verb="offers", object="o", key="urn:tool:0")
PAYLOAD = {"endpoint_url": "http://x", "provider": "p", "timeout_s": "30"}
UNWRITTEN = EdgeIdentityFilter(subject="nobody")


class Store:
    """The reference: edges keyed by identity, payloads stored as given."""

    def __init__(self) -> None:
        self.edges: dict[tuple[str, str, str, str], dict[str, str]] = {}
        self.asked = 0

    def write_edge(self, initiator, *, identity, payload=None):
        initiator.require_person_or_delegate("graph.write_edge")
        self.edges[(identity.subject, identity.verb, identity.object, identity.key)] = dict(
            payload or {}
        )
        return MeshWriteResult.written()

    def _matching(self, f):
        for ident, payload in sorted(self.edges.items()):
            if all(b in (None, v) for b, v in zip((f.subject, f.verb, f.object, f.key), ident)):
                yield ident, payload

    def _check_fields(self, fields):
        if isinstance(fields, str):
            raise ValueError("fields must be a sequence of names, not a bare str")
        if not fields:
            raise ValueError("fields must not be empty")
        if any(not n.strip() for n in fields):
            raise ValueError("fields must not hold a blank name")
        if len(set(fields)) != len(fields):
            raise ValueError("fields must not hold duplicates")

    def edge_payloads(self, initiator, *, identity_filter, fields):
        initiator.require_person_or_delegate("graph.edge_payloads")
        self._check_fields(fields)
        self.asked += 1
        rows = [self._row(i, p, fields) for i, p in self._matching(identity_filter)]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def _row(self, ident, payload, fields):
        s, v, o, k = ident
        return {"subject": s, "verb": v, "object": o, "key": k,
                "payload": {n: payload[n] for n in fields if n in payload}}


def run(store, *, service=True):
    check_graph_writer_edge_payloads_contract(
        call_write_edge=lambda: store.write_edge(PERSON, identity=IDENTITY, payload=PAYLOAD),
        written_identity=IDENTITY,
        written_payload=PAYLOAD,
        call_write_second_edge=lambda: store.write_edge(
            PERSON, identity=IDENTITY2, payload=PAYLOAD),
        second_identity=IDENTITY2,
        call_edge_payloads=lambda f, fields: store.edge_payloads(
            PERSON, identity_filter=f, fields=fields),
        unwritten_filter=UNWRITTEN,
        call_edge_payloads_as_service=(
            (lambda: store.edge_payloads(
                SERVICE, identity_filter=EdgeIdentityFilter(subject="s"), fields=["provider"]))
            if service else None),
    )


def test_the_reference_store_passes_the_arm():
    store = Store()
    run(store)
    # present, absent and the two-edge order read; every refused `fields` stopped before the store
    assert store.asked == 3


def test_the_reference_store_is_a_MeshGraphWriter_only_with_the_method():
    class Partial:
        write_edge = delete_edges = has_edges = write_node = has_node = delete_node = (
            lambda *a, **k: None)

    assert not isinstance(Partial(), MeshGraphWriter)


def test_a_service_is_refused_by_the_reference():
    with pytest.raises(ServiceIdentityRefused):
        Store().edge_payloads(SERVICE, identity_filter=EdgeIdentityFilter(subject="s"),
                              fields=["a"])


def test_a_payload_with_fewer_than_three_keys_is_a_fixture_error():
    store = Store()
    with pytest.raises(ValueError, match="at least 3 keys"):
        check_graph_writer_edge_payloads_contract(
            call_write_edge=lambda: store.write_edge(PERSON, identity=IDENTITY, payload={"a": "1"}),
            written_identity=IDENTITY, written_payload={"a": "1", "b": "2"},
            call_write_second_edge=lambda: None, second_identity=IDENTITY2,
            call_edge_payloads=lambda f, fl: store.edge_payloads(PERSON, identity_filter=f,
                                                                 fields=fl),
            unwritten_filter=UNWRITTEN,
        )


def test_a_write_that_did_not_apply_fails_before_reading():
    store = Store()
    with pytest.raises(ConformanceFailure, match=r"graph\.edge_payloads.*did not apply"):
        check_graph_writer_edge_payloads_contract(
            call_write_edge=lambda: MeshWriteResult.failed("down"),
            written_identity=IDENTITY, written_payload=PAYLOAD,
            call_write_second_edge=lambda: None, second_identity=IDENTITY2,
            call_edge_payloads=lambda f, fl: store.edge_payloads(PERSON, identity_filter=f,
                                                                 fields=fl),
            unwritten_filter=UNWRITTEN,
        )
    assert store.asked == 0


# ── planted defects, one per obligation ──────────────────────────────────────────────────

def _fails(store, match, **kw):
    with pytest.raises(ConformanceFailure, match=r"graph\.edge_payloads.*" + match):
        run(store, **kw)


def test_DEFECT_returns_every_payload_key_ignoring_fields():
    class Defect(Store):
        def _row(self, ident, payload, fields):
            return super()._row(ident, payload, list(payload))

    _fails(Defect(), "`fields` was ignored")


def test_DEFECT_returns_None_for_a_missing_key_instead_of_omitting_it():
    class Defect(Store):
        def _row(self, ident, payload, fields):
            row = super()._row(ident, payload, fields)
            row["payload"] = {n: payload.get(n) for n in fields}
            return row

    _fails(Defect(), "never-written key")


def test_DEFECT_answers_answered_for_the_unwritten_filter():
    class Defect(Store):
        def edge_payloads(self, initiator, *, identity_filter, fields):
            initiator.require_person_or_delegate("graph.edge_payloads")
            self._check_fields(fields)
            rows = [self._row(i, p, fields) for i, p in self._matching(identity_filter)]
            return MeshResult.answered(rows or [{"payload": {}}])

    _fails(Defect(), "does not discriminate|not 'empty'")


def test_DEFECT_accepts_empty_fields():
    class Defect(Store):
        def _check_fields(self, fields):
            if isinstance(fields, str) or (fields and len(set(fields)) != len(fields)):
                raise ValueError("bad")

    _fails(Defect(), r"fields=\[\] .*accepted")


def test_DEFECT_accepts_a_bare_str():
    class Defect(Store):
        def _check_fields(self, fields):
            if isinstance(fields, str):
                return
            super()._check_fields(fields)

    _fails(Defect(), "bare str.*accepted")


def test_DEFECT_does_not_refuse_a_service():
    class Defect(Store):
        def edge_payloads(self, initiator, *, identity_filter, fields):
            return super().edge_payloads(PERSON, identity_filter=identity_filter, fields=fields)

    _fails(Defect(), "accepted a SERVICE")


def test_DEFECT_returns_only_identity_like_has_edges_rows():
    class Defect(Store):
        def _row(self, ident, payload, fields):
            row = super()._row(ident, payload, fields)
            del row["payload"]
            return row

    _fails(Defect(), "identity only")


class _Raw:
    """A result shape `MeshResult` itself refuses to build, for defects that return one."""

    def __init__(self, outcome, rows):
        self.outcome, self.rows, self.detail = outcome, rows, None


def test_DEFECT_returns_an_edge_twice():
    class Defect(Store):
        def edge_payloads(self, initiator, *, identity_filter, fields):
            r = super().edge_payloads(initiator, identity_filter=identity_filter, fields=fields)
            if r.outcome == "answered" and identity_filter.key is not None:
                return MeshResult.answered(list(r.rows) * 2)
            return r

    _fails(Defect(), "one edge but produced 2")


def test_DEFECT_swaps_subject_and_object_in_the_row():
    class Defect(Store):
        def _row(self, ident, payload, fields):
            row = super()._row(ident, payload, fields)
            row["subject"], row["object"] = row["object"], row["subject"]
            return row

    _fails(Defect(), "row subject")


def test_DEFECT_answers_failed_for_an_unmatched_filter():
    class Defect(Store):
        def edge_payloads(self, initiator, *, identity_filter, fields):
            r = super().edge_payloads(initiator, identity_filter=identity_filter, fields=fields)
            return MeshResult.failed("no such edge") if r.outcome == "empty" else r

    _fails(Defect(), "not 'empty'")


def test_DEFECT_carries_rows_on_an_empty_result():
    class Defect(Store):
        def edge_payloads(self, initiator, *, identity_filter, fields):
            r = super().edge_payloads(initiator, identity_filter=identity_filter, fields=fields)
            if r.outcome == "empty":
                return _Raw("empty", [{"subject": "s"}])
            return r

    _fails(Defect(), "'empty' result carried")


def test_DEFECT_accepts_a_duplicate_name():
    class Defect(Store):
        def _check_fields(self, fields):
            super()._check_fields(list(dict.fromkeys(fields)) if not isinstance(fields, str)
                                  else fields)

    _fails(Defect(), "a duplicate name.*accepted")


def test_DEFECT_accepts_a_blank_name():
    class Defect(Store):
        def _check_fields(self, fields):
            if list(fields) == [""]:
                return
            super()._check_fields(fields)

    _fails(Defect(), "a blank name.*accepted")


def test_DEFECT_accepts_a_whitespace_only_name():
    class Defect(Store):
        def _check_fields(self, fields):
            if list(fields) == ["  "]:
                return
            super()._check_fields(fields)

    _fails(Defect(), "whitespace-only name.*accepted")


def test_DEFECT_raises_something_other_than_ValueError_for_bad_fields():
    class Defect(Store):
        def _check_fields(self, fields):
            try:
                super()._check_fields(fields)
            except ValueError as exc:
                raise TypeError(str(exc)) from exc

    _fails(Defect(), "must raise ValueError, got TypeError")


def test_DEFECT_refuses_a_service_with_the_wrong_exception():
    class Defect(Store):
        def edge_payloads(self, initiator, *, identity_filter, fields):
            if initiator.kind == "service":
                raise PermissionError("no")
            return super().edge_payloads(initiator, identity_filter=identity_filter,
                                         fields=fields)

    _fails(Defect(), "ServiceIdentityRefused, got PermissionError")


def test_DEFECT_returns_rows_in_the_order_they_were_written():
    class Defect(Store):
        def _matching(self, f):
            for ident, payload in self.edges.items():
                if all(b in (None, v) for b, v in zip((f.subject, f.verb, f.object, f.key),
                                                      ident)):
                    yield ident, payload

    _fails(Defect(), "not ordered")


def test_DEFECT_returns_rows_in_reverse_order():
    class Defect(Store):
        def _matching(self, f):
            return reversed(list(super()._matching(f)))

    _fails(Defect(), "not ordered")


def test_a_second_edge_that_sorts_after_the_first_is_a_fixture_error():
    store = Store()
    with pytest.raises(ValueError, match="sort before"):
        check_graph_writer_edge_payloads_contract(
            call_write_edge=lambda: None, written_identity=IDENTITY2, written_payload=PAYLOAD,
            call_write_second_edge=lambda: None, second_identity=IDENTITY,
            call_edge_payloads=lambda f, fl: store.edge_payloads(PERSON, identity_filter=f,
                                                                 fields=fl),
            unwritten_filter=UNWRITTEN,
        )
