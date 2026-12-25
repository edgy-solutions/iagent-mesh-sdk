"""`MeshOntologyWriter.append`, `replace_properties` and the service-capability identity rule,
ruled 2026-12-18: the reference fake passes the three conformance arms, each defect subclass is
caught by its own arm and only by that arm's message, and `JenaOntologyWriter` emits the exact
SPARQL and maps the statuses as the spec says. Nothing here imports a driver; the store is a dict.
"""
from __future__ import annotations

import urllib.parse

import httpx
import pytest

from iagent_mesh.conformance import (
    ConformanceFailure,
    check_ontology_writer_append_contract,
    check_ontology_writer_replace_properties_contract,
    check_ontology_writer_service_capability_contract,
)
from iagent_mesh.interfaces import (
    ONTOLOGY_WRITE_OPERATIONS,
    Initiator,
    MeshOntologyWriter,
    WriteRecord,
)
from iagent_mesh.write_results import MeshWriteResult
from iagent_mesh.writers.jena import JenaOntologyWriter, check_triple_shape

PERSON = Initiator(subject="alice", kind="person")
DELEGATE = Initiator(subject="lane:ca", kind="delegate", on_behalf_of="chris")
SERVICE = Initiator(subject="svc:state", kind="service")
CAP = "ontology:write-state"
G = "ex:g"
IRI = "ex:item"
P_OTHER, P_OLD, P_NEW = "ex:other", "ex:state", "ex:state"


def _parse(t: str) -> tuple[str, str, str]:
    s, p, o = t.rstrip(" .").split(" ", 2)
    return s.strip("<>"), p.strip("<>"), o.strip("<>")


class Fake:
    """Dict-backed writer `{graph: {iri: set[(p, o)]}}` implementing the identity rule."""

    def __init__(self, *, caps=None, granted=lambda i, c: True, sink=True, sink_raises=False):
        self.store: dict[str, dict[str, set]] = {}
        self.n_writes = 0
        self.caps = {"ontology.append": CAP, "ontology.replace_properties": CAP} if caps is None else caps
        self.granted = granted
        self.records: list[WriteRecord] = []
        self.has_sink = sink
        self.sink_raises = sink_raises

    # identity ---------------------------------------------------------------------------
    def _admit(self, init, op, graph, iri):
        cap = None
        if init.kind == "service":
            cap = self.caps.get(op)
            if cap is None:
                return MeshWriteResult.refused(f"{op}: no capability configured")
            try:
                ok = self.granted(init.authz_id or init.subject, cap)
            except Exception as exc:
                return MeshWriteResult.refused(f"{op}: decider raised {type(exc).__name__} ({cap})")
            if ok is not True:
                return MeshWriteResult.refused(f"{op}: {cap} not granted")
            if not self.has_sink:
                return MeshWriteResult.refused(f"{op}: no sink for {cap}")
        if self.has_sink:
            try:
                self._record(WriteRecord(subject=init.subject, kind=init.kind, operation=op,
                                         graph=graph, iri=iri, capability=cap,
                                         on_behalf_of=init.on_behalf_of))
            except Exception:
                return MeshWriteResult.refused(f"{op}: sink raised")
        return None

    def _record(self, rec):
        if self.sink_raises:
            raise RuntimeError("sink down")
        self.records.append(rec)

    # writes -----------------------------------------------------------------------------
    def _bad(self, graph, iri, triples):
        return not graph.strip() or not iri.strip() or not triples

    def upsert(self, init, *, graph, iri, triples):
        init.require_person_or_delegate("ontology.upsert")
        if self._bad(graph, iri, triples):
            return MeshWriteResult.refused("bad input")
        self.n_writes += 1
        self.store.setdefault(graph, {})[iri] = {(p, o) for _, p, o in map(_parse, triples)}
        return MeshWriteResult.written()

    def append(self, init, *, graph, iri, triples):
        if self._bad(graph, iri, triples):
            return MeshWriteResult.refused("bad input")
        shape = check_triple_shape(iri, triples)
        if shape:
            return MeshWriteResult.refused(shape)
        r = self._admit(init, "ontology.append", graph, iri)
        if r is not None:
            return r
        return self._do_append(graph, iri, triples)

    def _do_append(self, graph, iri, triples):
        self.n_writes += 1
        self.store.setdefault(graph, {}).setdefault(iri, set()).update(
            (p, o) for _, p, o in map(_parse, triples))
        return MeshWriteResult.written()

    def replace_properties(self, init, *, graph, iri, predicates, triples):
        if self._bad(graph, iri, triples) or not predicates:
            return MeshWriteResult.refused("bad input")
        shape = check_triple_shape(iri, triples, predicates)
        if shape:
            return MeshWriteResult.refused(shape)
        r = self._admit(init, "ontology.replace_properties", graph, iri)
        if r is not None:
            return r
        return self._do_replace(graph, iri, predicates, triples)

    def _do_replace(self, graph, iri, predicates, triples):
        self.n_writes += 1
        have = self.store.setdefault(graph, {}).setdefault(iri, set())
        have.difference_update({(p, o) for p, o in have if p in predicates})
        have.update((p, o) for _, p, o in map(_parse, triples))
        return MeshWriteResult.written()

    def props(self):
        return set(self.store.get(G, {}).get(IRI, set()))


def _t(p, o):
    return f"<{IRI}> <{p}> <{o}> ."


def run_append(w):
    check_ontology_writer_append_contract(
        call_append_first=lambda: w.append(PERSON, graph=G, iri=IRI, triples=[_t("ex:a", "ex:1")]),
        call_append_second=lambda: w.append(PERSON, graph=G, iri=IRI, triples=[_t("ex:b", "ex:2")]),
        call_append_escaping_triple=lambda: w.append(
            PERSON, graph=G, iri=IRI, triples=["} } ; CLEAR ALL ; INSERT DATA { GRAPH <g> {"]),
        read_properties=w.props,
        first_pairs={("ex:a", "ex:1")}, second_pairs={("ex:b", "ex:2")},
    )


def run_replace(w):
    check_ontology_writer_replace_properties_contract(
        call_seed=lambda: w.append(PERSON, graph=G, iri=IRI,
                                   triples=[_t(P_OTHER, "ex:keep"), _t(P_OLD, "ex:old")]),
        call_replace=lambda: w.replace_properties(
            PERSON, graph=G, iri=IRI, predicates=[P_OLD], triples=[_t(P_NEW, "ex:new")]),
        call_replace_with_unnamed_predicate=lambda: w.replace_properties(
            PERSON, graph=G, iri=IRI, predicates=[P_OLD], triples=[_t("ex:unnamed", "ex:x")]),
        read_properties=w.props,
        other_pair=(P_OTHER, "ex:keep"), old_pair=(P_OLD, "ex:old"), new_pair=(P_NEW, "ex:new"),
    )


def _svc_call(w, init=SERVICE):
    return lambda: w.append(init, graph=G, iri=IRI, triples=[_t("ex:a", "ex:1")])


def run_service(make, *, sink_hook=None):
    """`make(**kw)` builds a fresh writer; the capable case gets the writer under test."""
    w = make()
    if sink_hook:
        orig = w._record
        w._record = lambda rec: (sink_hook(w), orig(rec))[1]
    no_cap = make(granted=lambda i, c: False)
    boom = make(granted=lambda i, c: 1 / 0)
    truthy = make(granted=lambda i, c: "yes")
    no_sink = make(sink=False)
    sink_bad = make(sink_raises=True)
    others = (no_cap, boom, truthy, no_sink, sink_bad)
    total = lambda: sum(x.n_writes for x in (w,) + others)  # noqa: E731
    check_ontology_writer_service_capability_contract(
        call_as_capable_service=_svc_call(w),
        call_as_service_without_capability=_svc_call(no_cap),
        call_as_service_when_decider_raises=_svc_call(boom),
        call_as_service_when_decider_returns_non_bool=_svc_call(truthy),
        call_as_service_with_no_sink=_svc_call(no_sink),
        call_as_service_when_sink_raises=_svc_call(sink_bad),
        call_upsert_as_capable_service=lambda: _try_upsert(w),
        records=lambda: w.records, writes=total,
        service_subject=SERVICE.subject, capability=CAP,
    )


def _try_upsert(w):
    try:
        return w.upsert(SERVICE, graph=G, iri=IRI, triples=[_t("ex:a", "ex:1")])
    except Exception as exc:  # ServiceIdentityRefused
        return MeshWriteResult.refused(str(exc))


# ── the reference fake passes all three arms ─────────────────────────────────────────────

def test_reference_fake_passes_all_three_arms():
    run_append(Fake())
    run_replace(Fake())
    run_service(Fake)


# ── defects, each caught by its own arm ──────────────────────────────────────────────────

class AppendDeletes(Fake):
    def _do_append(self, graph, iri, triples):
        self.store.setdefault(graph, {})[iri] = set()
        return super()._do_append(graph, iri, triples)


class AppendNoop(Fake):
    def _do_append(self, graph, iri, triples):
        return MeshWriteResult.written()


class AppendNoShapeCheck(Fake):
    def append(self, init, *, graph, iri, triples):
        r = self._admit(init, "ontology.append", graph, iri)
        return r if r is not None else self._do_append(graph, iri, triples)


class ReplaceNoPredicateCheck(Fake):
    def replace_properties(self, init, *, graph, iri, predicates, triples):
        r = self._admit(init, "ontology.replace_properties", graph, iri)
        return r if r is not None else self._do_replace(graph, iri, predicates, triples)


class ReplaceDeletesAll(Fake):
    def _do_replace(self, graph, iri, predicates, triples):
        self.store.setdefault(graph, {})[iri] = set()
        return super()._do_replace(graph, iri, predicates, triples)


class ReplaceNoDelete(Fake):
    def _do_replace(self, graph, iri, predicates, triples):
        return super()._do_replace(graph, iri, [], triples)


class ReplaceNoInsert(Fake):
    def _do_replace(self, graph, iri, predicates, triples):
        return super()._do_replace(graph, iri, predicates, [])


@pytest.mark.parametrize("cls,rx", [
    (AppendDeletes, "an append deleted what was there"),
    (AppendNoop, "an append reported applied"),
    (AppendNoShapeCheck, "an append accepted a triple that is not one statement"),
])
def test_append_defects_caught_by_append_arm(cls, rx):
    with pytest.raises(ConformanceFailure, match=rx):
        run_append(cls())


@pytest.mark.parametrize("cls,rx", [
    (ReplaceDeletesAll, "removed a predicate it was not given"),
    (ReplaceNoDelete, "did not remove the old value"),
    (ReplaceNoInsert, "did not insert the new value"),
    (ReplaceNoPredicateCheck, "accepted a triple whose predicate is not named"),
])
def test_replace_defects_caught_by_replace_arm(cls, rx):
    with pytest.raises(ConformanceFailure, match=rx):
        run_replace(cls())


class AdmitsWithoutCap(Fake):
    def _admit(self, init, op, graph, iri):
        if init.kind == "service" and not self.granted(init.subject, CAP):
            self.has_sink = self.has_sink  # admit, skipping the decider's verdict
            return None
        return super()._admit(init, op, graph, iri)


class AdmitsOnDeciderRaise(Fake):
    def _admit(self, init, op, graph, iri):
        try:
            self.granted(init.subject, CAP)
        except Exception:
            return None
        return super()._admit(init, op, graph, iri)


class AdmitsOnTruthyDecider(Fake):
    def _admit(self, init, op, graph, iri):
        if init.kind == "service":
            try:
                ok = self.granted(init.subject, CAP)
            except Exception:
                ok = False
            if ok and ok is not True and self.has_sink:  # truthiness instead of `is True`
                return None
        return super()._admit(init, op, graph, iri)


class AdmitsNoSink(Fake):
    def _admit(self, init, op, graph, iri):
        if init.kind == "service" and not self.has_sink:
            return None
        return super()._admit(init, op, graph, iri)


class WritesDespiteSinkRaise(Fake):
    def _admit(self, init, op, graph, iri):
        r = super()._admit(init, op, graph, iri)
        if r is not None and "sink raised" in r.detail:
            return None
        return r


class UpsertAdmitsService(Fake):
    def upsert(self, init, *, graph, iri, triples):
        self.n_writes += 1
        return MeshWriteResult.written()


class RecordsAfterWrite(Fake):
    def append(self, init, *, graph, iri, triples):
        r = self._do_append(graph, iri, triples)
        self._admit(init, "ontology.append", graph, iri)
        return r


class WrongSubject(Fake):
    def _record(self, rec):
        super()._record(rec.model_copy(update={"subject": "someone-else"}))


class NoCapability(Fake):
    def _record(self, rec):
        super()._record(rec.model_copy(update={"capability": None}))


@pytest.mark.parametrize("cls,rx", [
    (AdmitsWithoutCap, "admitted a service without the capability"),
    (AdmitsOnDeciderRaise, "admitted a service when the decider raised"),
    (AdmitsOnTruthyDecider, "admitted a service when the decider returned a non-bool"),
    (AdmitsNoSink, "admitted a service with no record sink"),
    (WritesDespiteSinkRaise, "wrote when the record sink raised"),
    (UpsertAdmitsService, "upsert admitted a service"),
    (WrongSubject, "the record names"),
    (NoCapability, "the record's capability is"),
])
def test_service_defects_caught_by_service_arm(cls, rx):
    with pytest.raises(ConformanceFailure, match=rx):
        run_service(cls)


def _ungranted_service(fake, init):
    """True when `init` is a service the fake's decider does not grant (a raise counts as granted
    here, so the fake's own raise path is left to the reference behaviour)."""
    if init.kind != "service":
        return False
    try:
        return fake.granted(init.authz_id or init.subject, CAP) is not True
    except Exception:
        return False


class ServiceNoCapabilityCheck(Fake):
    """Admits a service with no capability and reports `written` without touching the store, so
    only the outcome leg can see it (gov 2026-12-18, conformance.py `outcome not refused`)."""

    def append(self, init, *, graph, iri, triples):
        if _ungranted_service(self, init):
            return MeshWriteResult.written()
        return super().append(init, graph=graph, iri=iri, triples=triples)


class RefusesUncapableServiceButWrites(Fake):
    """Reports `refused` for the uncapable service but writes anyway: only the write-count leg
    can see it."""

    def append(self, init, *, graph, iri, triples):
        if _ungranted_service(self, init):
            self._do_append(graph, iri, triples)
            return MeshWriteResult.refused("not granted")
        return super().append(init, graph=graph, iri=iri, triples=triples)


class CapableServiceWritesNothing(Fake):
    def _do_append(self, graph, iri, triples):
        return MeshWriteResult.written()


class CapableServiceWritesTwice(Fake):
    def _do_append(self, graph, iri, triples):
        super()._do_append(graph, iri, triples)
        return super()._do_append(graph, iri, triples)


@pytest.mark.parametrize("cls,rx", [
    (ServiceNoCapabilityCheck, "admitted a service without the capability: outcome='written'"),
    (RefusesUncapableServiceButWrites,
     "admitted a service without the capability: the refused call still wrote"),
    (CapableServiceWritesNothing, "moved the store write count by 0, not 1"),
    (CapableServiceWritesTwice, "moved the store write count by 2, not 1"),
])
def test_service_write_count_and_refusal_legs_each_have_a_defect_fake(cls, rx):
    with pytest.raises(ConformanceFailure, match=rx):
        run_service(cls)


class AppendRefusesAfterWriting(Fake):
    def append(self, init, *, graph, iri, triples):
        r = super().append(init, graph=graph, iri=iri, triples=triples)
        if r.outcome == "refused" and not self._bad(graph, iri, triples):
            self.store[graph][iri].add(("ex:smuggled", "ex:x"))
        return r


class ReplaceRefusesAfterWriting(Fake):
    def replace_properties(self, init, *, graph, iri, predicates, triples):
        r = super().replace_properties(
            init, graph=graph, iri=iri, predicates=predicates, triples=triples)
        if r.outcome == "refused" and not self._bad(graph, iri, triples):
            self.store[graph][iri] = set()
        return r


def test_an_append_that_refuses_after_writing_is_caught():
    with pytest.raises(ConformanceFailure, match="an append changed the graph on a triple"):
        run_append(AppendRefusesAfterWriting())


def test_a_replace_that_refuses_after_writing_is_caught():
    with pytest.raises(ConformanceFailure,
                       match="replace_properties changed the graph on a triple whose predicate"):
        run_replace(ReplaceRefusesAfterWriting())


def test_record_after_write_is_caught_by_a_sink_that_asserts_the_write_has_not_happened():
    def sink_hook(w):
        # called by the sink; the capable writer must not have written yet
        assert w.n_writes == 0, "record arrived after the write"

    # the reference fake records first, so the hook's assertion holds
    run_service(Fake, sink_hook=sink_hook)
    # the defect writes first; the hook's AssertionError makes the capable call fail the arm
    with pytest.raises(ConformanceFailure, match="added 0 records"):
        run_service(RecordsAfterWrite, sink_hook=sink_hook)


# ── protocol surface ─────────────────────────────────────────────────────────────────────

def test_constant_and_protocol_surface():
    assert ONTOLOGY_WRITE_OPERATIONS == (
        "ontology.upsert", "ontology.append", "ontology.replace_properties")
    assert isinstance(Fake(), MeshOntologyWriter)
    with pytest.raises(Exception):
        WriteRecord(subject="a", kind="person", operation="o", graph="g", iri="i", extra=1)


# ── JenaOntologyWriter ───────────────────────────────────────────────────────────────────

@pytest.fixture
def wire(monkeypatch):
    seen = {"n": 0}

    def install(status=200):
        def handler(request):
            seen["n"] += 1
            seen["body"] = urllib.parse.parse_qs(request.read().decode())["update"][0]
            return httpx.Response(status, text="x")

        transport = httpx.MockTransport(handler)

        def fake_post(url, *, data=None, timeout=None, auth=None):
            with httpx.Client(transport=transport) as client:
                return client.post(url, data=data, timeout=timeout, auth=auth)

        monkeypatch.setattr("iagent_mesh.writers.jena.httpx.post", fake_post)
        return seen

    return install


def _jena(**kw):
    return JenaOntologyWriter(base_url="http://fuseki.local", dataset="ds", **kw)


def _service_writer(records=None):
    recs = [] if records is None else records
    return _jena(
        service_capabilities={"ontology.append": CAP, "ontology.replace_properties": CAP},
        capability_granted=lambda i, c: i == "svc:state" and c == CAP,
        record_write=recs.append,
    ), recs


T1 = "<http://m/i> <http://m/p1> \"a\" ."
T2 = "<http://m/i> <http://m/p2> \"b\" ."


def test_append_sparql_text(wire):
    seen = wire()
    r = _jena().append(PERSON, graph="http://m/g", iri="http://m/i", triples=[T1, T2])
    assert r == MeshWriteResult.written()
    assert seen["body"] == f"INSERT DATA {{ GRAPH <http://m/g> {{ {T1} {T2} }} }}"


def test_replace_properties_sparql_text(wire):
    seen = wire()
    r = _jena().replace_properties(
        PERSON, graph="http://m/g", iri="http://m/i",
        predicates=["http://m/p1", "http://m/p2"], triples=[T1, T2])
    assert r == MeshWriteResult.written()
    assert seen["body"] == (
        "DELETE WHERE { GRAPH <http://m/g> { <http://m/i> <http://m/p1> ?mesh_o0 } } ;\n"
        "DELETE WHERE { GRAPH <http://m/g> { <http://m/i> <http://m/p2> ?mesh_o1 } } ;\n"
        f"INSERT DATA {{ GRAPH <http://m/g> {{ {T1} {T2} }} }}"
    )


def test_upsert_sparql_text_unchanged(wire):
    seen = wire()
    _jena().upsert(PERSON, graph="http://m/g", iri="http://m/i", triples=[T1])
    assert seen["body"] == (
        "DELETE WHERE { GRAPH <http://m/g> { <http://m/i> ?mesh_p ?mesh_o } } ;\n"
        f"INSERT DATA {{ GRAPH <http://m/g> {{ {T1} }} }}"
    )


@pytest.mark.parametrize("kw", [
    dict(graph="", iri="http://m/i", triples=[T1]),
    dict(graph="http://m/g>", iri="http://m/i", triples=[T1]),
    dict(graph="http://m/g", iri="http m", triples=[T1]),
    dict(graph="http://m/g", iri="http://m/i", triples=[]),
])
def test_append_refusals(wire, kw):
    seen = wire()
    assert _jena().append(PERSON, **kw).outcome == "refused"
    assert seen["n"] == 0


@pytest.mark.parametrize("kw", [
    dict(graph="", iri="http://m/i", predicates=["http://m/p1"], triples=[T1]),
    dict(graph="http://m/g", iri="", predicates=["http://m/p1"], triples=[T1]),
    dict(graph="http://m/g", iri="http://m/i", predicates=[], triples=[T1]),
    dict(graph="http://m/g", iri="http://m/i", predicates=["http://m/p> ."], triples=[T1]),
    dict(graph="http://m/g", iri="http://m/i", predicates=["http://m/p1"], triples=[]),
])
def test_replace_properties_refusals(wire, kw):
    seen = wire()
    assert _jena().replace_properties(PERSON, **kw).outcome == "refused"
    assert seen["n"] == 0


@pytest.mark.parametrize("status,outcome", [(502, "unreachable"), (503, "unreachable"),
                                            (504, "unreachable"), (500, "failed"), (400, "failed")])
def test_status_mapping_for_both_new_methods(wire, status, outcome):
    wire(status)
    w = _jena()
    assert w.append(PERSON, graph="http://m/g", iri="http://m/i", triples=[T1]).outcome == outcome
    assert w.replace_properties(
        DELEGATE, graph="http://m/g", iri="http://m/i", predicates=["http://m/p1"], triples=[T1]
    ).outcome == outcome


def test_transport_error_is_unreachable(monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr("iagent_mesh.writers.jena.httpx.post", boom)
    r = _jena().append(PERSON, graph="http://m/g", iri="http://m/i", triples=[T1])
    assert r.outcome == "unreachable"


@pytest.mark.parametrize("caps", [
    {"ontology.upsert": CAP}, {"ontology.nope": CAP},
    {"ontology.append": ""}, {"ontology.append": "  "},
])
def test_constructor_value_errors(caps):
    with pytest.raises(ValueError):
        _jena(service_capabilities=caps)


def test_service_refused_by_default(wire):
    seen = wire()
    r = _jena().append(SERVICE, graph="http://m/g", iri="http://m/i", triples=[T1])
    assert r.outcome == "refused" and "ontology.append" in r.detail
    assert seen["n"] == 0


def test_capable_service_is_recorded_before_the_write_and_written(wire):
    seen = wire()
    w, recs = _service_writer()
    order = []
    w._record_write = lambda rec: (order.append(("rec", seen["n"])), recs.append(rec))
    r = w.append(SERVICE, graph="http://m/g", iri="http://m/i", triples=[T1])
    assert r.outcome == "written" and seen["n"] == 1
    assert order == [("rec", 0)]
    assert recs[0] == WriteRecord(subject="svc:state", kind="service", operation="ontology.append",
                                  graph="http://m/g", iri="http://m/i", capability=CAP)


def test_service_uses_authz_id_for_the_decider(wire):
    wire()
    w, _ = _service_writer()
    other = Initiator(subject="opaque-sub", kind="service", authz_id="svc:state")
    assert w.append(other, graph="http://m/g", iri="http://m/i", triples=[T1]).outcome == "written"
    assert w.append(Initiator(subject="svc:state", kind="service", authz_id="nope"),
                    graph="http://m/g", iri="http://m/i", triples=[T1]).outcome == "refused"


def test_service_refusals_write_nothing(wire):
    seen = wire()
    caps = {"ontology.append": CAP}
    kw = dict(graph="http://m/g", iri="http://m/i", triples=[T1])
    assert _jena(service_capabilities=caps, capability_granted=lambda i, c: False,
                 record_write=lambda r: None).append(SERVICE, **kw).outcome == "refused"
    r = _jena(service_capabilities=caps, capability_granted=lambda i, c: 1 / 0,
              record_write=lambda r: None).append(SERVICE, **kw)
    assert r.outcome == "refused" and "ZeroDivisionError" in r.detail
    assert _jena(service_capabilities=caps,
                 capability_granted=lambda i, c: True).append(SERVICE, **kw).outcome == "refused"

    def bad(_):
        raise RuntimeError("x")
    assert _jena(service_capabilities=caps, capability_granted=lambda i, c: True,
                 record_write=bad).append(SERVICE, **kw).outcome == "refused"
    # replace_properties is not configured in caps above
    assert _jena(service_capabilities=caps, capability_granted=lambda i, c: True,
                 record_write=lambda r: None).replace_properties(
        SERVICE, graph="http://m/g", iri="http://m/i", predicates=["http://m/p1"],
        triples=[T1]).outcome == "refused"
    assert seen["n"] == 0


def test_upsert_stays_closed_to_a_capable_service(wire):
    seen = wire()
    w, _ = _service_writer()
    r = w.upsert(SERVICE, graph="http://m/g", iri="http://m/i", triples=[T1])
    assert r.outcome == "refused"
    assert seen["n"] == 0


def test_person_is_recorded_when_a_sink_exists_and_proceeds_without_one(wire):
    wire()
    w, recs = _service_writer()
    assert w.append(PERSON, graph="http://m/g", iri="http://m/i", triples=[T1]).outcome == "written"
    assert recs[0].kind == "person" and recs[0].capability is None
    assert _jena().append(PERSON, graph="http://m/g", iri="http://m/i",
                          triples=[T1]).outcome == "written"


# ── fail closed on a non-bool decider, on_behalf_of, and the triple shape rule ───────────

def test_jena_refuses_when_the_decider_returns_a_non_bool(wire):
    seen = wire()
    for verdict in ("yes", 1, object()):
        w = _jena(service_capabilities={"ontology.append": CAP},
                  capability_granted=lambda i, c, v=verdict: v, record_write=lambda r: None)
        assert w.append(SERVICE, graph="http://m/g", iri="http://m/i",
                        triples=[T1]).outcome == "refused"
    assert seen["n"] == 0


def test_record_carries_on_behalf_of_for_a_delegate_only(wire):
    wire()
    w, recs = _service_writer()
    kw = dict(graph="http://m/g", iri="http://m/i", triples=[T1])
    w.append(DELEGATE, **kw)
    w.append(PERSON, **kw)
    w.append(SERVICE, **kw)
    assert [r.on_behalf_of for r in recs] == ["chris", None, None]


I = "http://m/i"


@pytest.mark.parametrize("t", [
    f"<{I}> a <http://x/C> .",
    f"<{I}> <http://x/p> \"v\" .",
    f"<{I}> <http://x/p> \"a \\\"quoted\\\" }} ; value\" .",
    f"<{I}> <http://x/p> \"5\"^^<http://www.w3.org/2001/XMLSchema#integer> .",
    f"<{I}> <http://x/p> \"x\"@en .",
])
def test_good_triple_shapes_pass(t):
    assert check_triple_shape(I, [t]) is None


# SPARQL's IRIREF: every C0 control and space, the eight punctuation marks, and DEL by choice.
FORBIDDEN_IN_AN_ADDRESS = [chr(c) for c in [*range(0x21), 0x7f]] + list('<>"{}|^`\\')
ALLOWED_THOUGH_UNICODE_CALLS_IT_SPACE = ["\u00a0", "\u3000", "\u2028"]


@pytest.mark.parametrize("ch", ALLOWED_THOUGH_UNICODE_CALLS_IT_SPACE)
def test_an_iri_may_carry_what_the_grammar_allows_though_unicode_calls_it_space(ch):
    """SPARQL's IRIREF forbids only U+0000-U+0020 and <>"{}|^`\\. A part address minted with a
    no-break space is a legal IRI, so the writer takes it (it used `\\s`, which refused it)."""
    assert check_triple_shape(I, [f"<{I}> <http://x/p> <http://x/a{ch}b> ."]) is None


@pytest.mark.parametrize("ch", FORBIDDEN_IN_AN_ADDRESS)
def test_an_iri_carrying_a_character_iriref_forbids_is_refused(ch):
    """NUL and U+0001 are outside IRIREF and `\\s` let them through; DEL is refused by choice."""
    detail = check_triple_shape(I, [f"<{I}> <http://x/p> <http://x/a{ch}b> ."])
    assert detail is not None and "not one statement" in detail


def _address_args(arg, value):
    graph = value if arg == "graph" else "http://m/g"
    iri = value if arg == "iri" else I
    pred = value if arg == "predicate" else "http://m/p1"
    return graph, iri, pred, [f"<{iri}> <{pred}> \"a\" ."]


@pytest.mark.parametrize("ch", FORBIDDEN_IN_AN_ADDRESS)
@pytest.mark.parametrize("arg", ["graph", "iri", "predicate"])
def test_an_address_argument_is_held_to_the_same_rule_and_refused_with_no_request(wire, arg, ch):
    """The graph, iri and predicate arguments are addresses too, so they take `_IRI`'s rule,
    not a shorter list of six (saf, 2026-12-25)."""
    seen = wire()
    w, recs = _service_writer()
    graph, iri, pred, triples = _address_args(arg, f"http://m/a{ch}b")
    results = [w.replace_properties(SERVICE, graph=graph, iri=iri, predicates=[pred], triples=triples)]
    if arg != "predicate":
        results.append(w.append(SERVICE, graph=graph, iri=iri, triples=triples))
        results.append(w.upsert(PERSON, graph=graph, iri=iri, triples=triples))
    for r in results:
        assert r.outcome == "refused" and f"{arg} contains {ch!r}" in r.detail
    assert seen["n"] == 0 and recs == []


@pytest.mark.parametrize("ch", ALLOWED_THOUGH_UNICODE_CALLS_IT_SPACE)
@pytest.mark.parametrize("arg", ["graph", "iri", "predicate"])
def test_an_address_argument_may_carry_what_the_grammar_allows(wire, arg, ch):
    seen = wire()
    w, _ = _service_writer()
    graph, iri, pred, triples = _address_args(arg, f"http://m/a{ch}b")
    results = [w.replace_properties(SERVICE, graph=graph, iri=iri, predicates=[pred], triples=triples)]
    if arg != "predicate":
        results.append(w.append(SERVICE, graph=graph, iri=iri, triples=triples))
        results.append(w.upsert(PERSON, graph=graph, iri=iri, triples=triples))
    assert [r.outcome for r in results] == ["written"] * len(results)
    assert seen["n"] == len(results)


@pytest.mark.parametrize("t,why", [
    ("} } ; CLEAR ALL ; INSERT DATA { GRAPH <g> {", "is not one statement"),
    (f"<http://other> <http://x/p> \"v\" .", "wrong subject"),
    (f"<{I}> <http://x/p> \"v\" . <{I}> <http://x/p> \"w\" .", "not one statement"),
    (f"<{I}> ex:p \"v\" .", "not one statement"),
    (f"<{I}> <http://x/p> \"a\\u0022 b\" .", "not one statement"),
    (f"<{I}> <http://x/p> \"a\\U00000022 b\" .", "not one statement"),
])
def test_bad_triple_shapes_are_refused_and_never_recorded(wire, t, why):
    seen = wire()
    w, recs = _service_writer()
    r = w.append(SERVICE, graph="http://m/g", iri=I, triples=[T1, t])
    assert r.outcome == "refused" and "triples[1]" in r.detail and why in r.detail
    r = w.replace_properties(SERVICE, graph="http://m/g", iri=I,
                             predicates=["http://x/p", "http://m/p1"], triples=[T1, t])
    assert r.outcome == "refused" and "triples[1]" in r.detail
    assert seen["n"] == 0 and recs == []


def test_replace_predicate_must_be_named_and_a_needs_rdf_type(wire):
    seen = wire()
    w = _jena()
    kw = dict(graph="http://m/g", iri=I)
    r = w.replace_properties(PERSON, predicates=["http://m/p1"],
                             triples=[f"<{I}> <http://m/other> \"v\" ."], **kw)
    assert r.outcome == "refused" and "not named" in r.detail
    assert w.replace_properties(PERSON, predicates=["http://m/p1"],
                                triples=[f"<{I}> a <http://x/C> ."], **kw).outcome == "refused"
    rdf_type = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    assert w.replace_properties(PERSON, predicates=[rdf_type, "http://m/p1"],
                                triples=[f"<{I}> a <http://x/C> .", T1], **kw).outcome == "written"
    assert seen["n"] == 1


def test_upsert_does_not_apply_the_shape_rule(wire):
    seen = wire()
    assert _jena().upsert(PERSON, graph="http://m/g", iri=I,
                          triples=["<http://other> <http://x/p> <http://x/o> ."]).outcome == "written"
    assert seen["n"] == 1


# ── the identity rule is an allowlist (gov, 2026-12-18) ──────────────────────────────────

def test_a_fourth_kind_is_refused_by_every_write_and_posts_nothing(wire):
    seen = wire()
    recs: list = []
    robot = Initiator.model_construct(subject="x", kind="robot")
    w = _jena(
        service_capabilities={"ontology.append": CAP, "ontology.replace_properties": CAP},
        capability_granted=lambda i, c: True, record_write=recs.append,
    )
    kw = dict(graph="http://m/g", iri="http://m/i")
    r_append = w.append(robot, triples=[T1], **kw)
    r_replace = w.replace_properties(robot, predicates=["http://m/p1"], triples=[T1], **kw)
    r_upsert = w.upsert(robot, triples=[T1], **kw)  # control: already refused
    for r in (r_append, r_replace, r_upsert):
        assert r.outcome == "refused"
    assert "robot" in r_append.detail and "ontology.append" in r_append.detail
    assert "robot" in r_replace.detail and "ontology.replace_properties" in r_replace.detail
    assert seen["n"] == 0 and recs == []


@pytest.mark.parametrize("extra", ["http://x/p> } ; DROP ALL ; {", "http://x/p q"])
def test_an_unused_predicate_entry_with_unsafe_characters_is_refused(wire, extra):
    # No triple uses `extra`, so check_triple_shape never sees it; only the predicate IRI check
    # stands between it and DELETE WHERE (gov J20, 2026-12-18).
    seen = wire()
    recs: list = []
    w = _jena(record_write=recs.append)
    r = w.replace_properties(
        PERSON, graph="http://m/g", iri="http://m/i",
        predicates=["http://m/p1", extra], triples=[T1])
    assert r.outcome == "refused" and "predicate" in r.detail
    assert seen["n"] == 0 and recs == []
