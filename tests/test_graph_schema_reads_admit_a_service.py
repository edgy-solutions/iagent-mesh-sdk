"""MeshGraph schema reads admit a service identity (ruled 2026-12-18).

Covers `Initiator.require_person_or_service`, `check_offline(service_admitted=...)` and
`check_mesh_graph_service_read_reveals_no_instance`, each against an in-memory reference
`MeshGraph` and a defect subclass aimed at one check. A defect that fails only its own arm is the
evidence the arm tests what it says.
"""

from __future__ import annotations

import pytest

from iagent_mesh import MESH_GRAPH_SERVICE_READS
from iagent_mesh.conformance import (
    ConformanceFailure,
    check_mesh_graph_service_read_reveals_no_instance,
    check_offline,
)
from iagent_mesh.interfaces import (
    DelegateIdentityRefused,
    Initiator,
    MeshGraph,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult

PERSON = Initiator(subject="p", kind="person")
SERVICE = Initiator(subject="s", kind="service")
DELEGATE = Initiator(subject="d", kind="delegate", on_behalf_of="p")

INST_A = "urn:inst:widget-7"
INST_B = "urn:inst:gadget-9"
INST_C = "http://example.org/inst/ns#Gadget"  # only an instance ends in "/ns#Gadget"
CLS_A = "urn:cls:Part"
CLS_B = "urn:cls:Thing"
CLS_C = "urn:cls:Widget"
VERB = "urn:verb:inspect"
HIDDEN_VERB = "urn:verb:internal"


# ── Initiator.require_person_or_service ──


def test_a_person_and_a_service_are_returned_as_is():
    assert PERSON.require_person_or_service("x") is PERSON
    assert SERVICE.require_person_or_service("x") is SERVICE


def test_a_delegate_is_refused_and_the_message_names_the_operation():
    with pytest.raises(DelegateIdentityRefused, match="some_schema_read"):
        DELEGATE.require_person_or_service("some_schema_read")


def test_a_fourth_kind_built_past_validation_is_refused_not_admitted():
    """`kind` is a Literal of three, so a fourth arrives only through `model_construct`. The
    allowlist refuses it by construction, never by a fall-through."""
    robot = Initiator.model_construct(subject="x", kind="robot", on_behalf_of=None, authz_id=None)
    with pytest.raises(ServiceIdentityRefused, match="graph.registry"):
        robot.require_person_or_service("graph.registry")


# ── the reference fake ──


class _SchemaGraph:
    """An in-memory MeshGraph over a store with classes, verbs and instances."""

    MODES: tuple[str, ...] = ()
    labels = {CLS_A: "Part", CLS_B: "Thing", CLS_C: "Widget"}
    parents = {CLS_C: CLS_A, CLS_A: CLS_B}
    instances = {INST_A: CLS_C, INST_B: CLS_A, INST_C: CLS_A}

    # identity gates, overridable by a defect
    def _schema_gate(self, initiator, op):
        initiator.require_person_or_service(op)

    def _person_gate(self, initiator, op):
        initiator.require_person(op)

    def _chain(self, iri, max_hops):
        out = [iri]
        while iri in self.parents and len(out) <= max_hops:
            iri = self.parents[iri]
            out.append(iri)
        return out

    # the eight schema reads
    def registry(self, initiator):
        self._schema_gate(initiator, "registry")
        return MeshResult.answered([{"persona": "engineer", "domain": "hardware"}])

    def providers_for(self, initiator, verb):
        self._schema_gate(initiator, "providers_for")
        return MeshResult.answered([{
            "endpoint_url": "http://engine/x", "provider": "engine-o", "timeout_s": None,
            "domains": [], "id_namespaces": ["mpn"],
        }])

    def classes_with_a_verb(self, initiator, domains, *, include_referents=False):
        self._schema_gate(initiator, "classes_with_a_verb")
        return MeshResult.answered([{"uri": CLS_A}])

    def ancestors(self, initiator, iri, *, max_hops):
        self._schema_gate(initiator, "ancestors")
        if iri not in self.labels:
            return MeshResult.empty()
        return MeshResult.answered(self._chain(iri, max_hops))

    def ancestors_batch(self, initiator, iris, *, max_hops):
        self._schema_gate(initiator, "ancestors_batch")
        if not iris:
            raise ValueError("iris is empty")
        rows = [{"iri": i, "chain": self._chain(i, max_hops)} for i in iris if i in self.labels]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def not_offered(self, initiator):
        self._schema_gate(initiator, "not_offered")
        return MeshResult.answered([{"verb_iri": HIDDEN_VERB}])

    def labels_for(self, initiator, uris):
        self._schema_gate(initiator, "labels_for")
        if not uris:
            raise ValueError("uris is empty")
        rows = [{"uri": u, "label": self.labels[u]} for u in uris if u in self.labels]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def classes_named(self, initiator, names):
        self._schema_gate(initiator, "classes_named")
        if not names:
            raise ValueError("names is empty")
        rows = [{"name": n, "uris": sorted(u for u in self.labels if u == n)}
                for n in dict.fromkeys(names)]
        return MeshResult.answered(rows)

    # the six person-only reads
    def data_assets_for(self, initiator, iri):
        self._person_gate(initiator, "data_assets_for")
        return MeshResult.answered([{"urn": u} for u in self.instances])

    def edge(self, initiator, subject, verb):
        self._person_gate(initiator, "edge")
        return MeshResult.empty()

    def path(self, initiator, start, end, *, cost_classes):
        self._person_gate(initiator, "path")
        return MeshResult.empty()

    def operable_subjects(self, initiator, domain):
        self._person_gate(initiator, "operable_subjects")
        return MeshResult.empty()

    def verbs_for(self, initiator, subject, *, max_hops):
        self._person_gate(initiator, "verbs_for")
        return MeshResult.empty()

    def is_safety_critical(self, initiator, *, mpn, domain):
        self._person_gate(initiator, "is_safety_critical")
        return MeshResult.empty()

    def class_edges(self, initiator, uris, *, ancestors_of=None, max_hops=8):
        self._person_gate(initiator, "class_edges")
        return MeshResult.empty()

    # ADDED 2026-12-28 with batch 2: two person-only reads of the live graph's shape.
    def shape(self, initiator, *, within, touching=None):
        self._person_gate(initiator, "shape")
        return MeshResult.empty()

    def labels_of(self, initiator, *, within, uri):
        self._person_gate(initiator, "labels_of")
        return MeshResult.empty()

    def store_answers(self):
        return MeshResult.answered([{"ok": True}])

    def close(self):
        return None


def _all_ops(g):
    return [
        ("registry", lambda i: g.registry(i)),
        ("providers_for", lambda i: g.providers_for(i, VERB)),
        ("classes_with_a_verb", lambda i: g.classes_with_a_verb(i, ["hardware"])),
        ("ancestors", lambda i: g.ancestors(i, CLS_C, max_hops=3)),
        ("ancestors_batch", lambda i: g.ancestors_batch(i, [CLS_C, INST_A], max_hops=3)),
        ("not_offered", lambda i: g.not_offered(i)),
        ("labels_for", lambda i: g.labels_for(i, [CLS_A, INST_A, INST_B])),
        ("classes_named", lambda i: g.classes_named(i, [CLS_A, INST_A, "ns:Gadget"])),
        ("data_assets_for", lambda i: g.data_assets_for(i, CLS_C)),
        ("edge", lambda i: g.edge(i, CLS_C, VERB)),
        ("path", lambda i: g.path(i, CLS_C, CLS_A, cost_classes=["cheap"])),
        ("operable_subjects", lambda i: g.operable_subjects(i, "hardware")),
        ("verbs_for", lambda i: g.verbs_for(i, CLS_C, max_hops=3)),
        ("is_safety_critical", lambda i: g.is_safety_critical(i, mpn="m", domain="hardware")),
        ("class_edges", lambda i: g.class_edges(i, [CLS_C], ancestors_of=CLS_C)),
        ("shape", lambda i: g.shape(i, within="Dom")),
        ("labels_of", lambda i: g.labels_of(i, within="Dom", uri=INST_A)),
    ]


PERSON_ONLY = ("data_assets_for", "edge", "path", "operable_subjects", "verbs_for",
               "is_safety_critical", "class_edges", "shape", "labels_of")


def _run_offline(g, **kw):
    check_offline(g, operations=_all_ops(g), service_admitted=MESH_GRAPH_SERVICE_READS, **kw)


def _run_reveal(g, *, ops=None, instances=(INST_A, INST_B, INST_C), present=None):
    table = dict(_all_ops(g))
    ops = ops if ops is not None else {n: table[n] for n in MESH_GRAPH_SERVICE_READS}
    check_mesh_graph_service_read_reveals_no_instance(
        operations=ops,
        instance_identifiers=instances,
        call_instances_present=present or (lambda: g.data_assets_for(PERSON, CLS_C)),
    )


def test_the_fake_is_a_mesh_graph():
    assert isinstance(_SchemaGraph(), MeshGraph)


def test_the_constant_names_eight_reads():
    assert len(MESH_GRAPH_SERVICE_READS) == 8
    assert not set(MESH_GRAPH_SERVICE_READS) & set(PERSON_ONLY)


def test_the_fake_passes_offline_with_the_schema_reads_admitted():
    _run_offline(_SchemaGraph())


def test_the_fake_passes_offline_over_the_person_only_reads_with_no_service_admitted():
    g = _SchemaGraph()
    ops = [(n, c) for n, c in _all_ops(g) if n in PERSON_ONLY]
    assert len(ops) == 9  # 7, then shape and labels_of joined 2026-12-28
    check_offline(g, operations=ops)


def test_the_fake_passes_the_reveal_arm():
    _run_reveal(_SchemaGraph())


def test_a_service_read_returns_no_instance_identifier():
    g = _SchemaGraph()
    for name, call in _all_ops(g):
        if name in MESH_GRAPH_SERVICE_READS:
            rows = call(SERVICE).rows
            if name == "classes_named":  # `name` echoes the caller's own input
                rows = [r["uris"] for r in rows]
            text = repr(rows)
            assert INST_A not in text and INST_B not in text, name


def test_the_empty_argument_reads_refuse_before_reading():
    g = _SchemaGraph()
    with pytest.raises(ValueError):
        g.labels_for(SERVICE, [])
    with pytest.raises(ValueError):
        g.ancestors_batch(SERVICE, [], max_hops=2)


# ── defects: check_offline(service_admitted) ──


class _StillPersonOnly(_SchemaGraph):
    def _schema_gate(self, initiator, op):
        initiator.require_person(op)


class _AdmitsDelegate(_SchemaGraph):
    def _schema_gate(self, initiator, op):
        return None


class _WrongRefusalForDelegate(_SchemaGraph):
    def _schema_gate(self, initiator, op):
        if initiator.kind == "delegate":
            raise ServiceIdentityRefused("wrong condition")


class _EdgeAdmitsService(_SchemaGraph):
    def _person_gate(self, initiator, op):
        initiator.require_person_or_service(op)


class _BareListForService(_SchemaGraph):
    def registry(self, initiator):
        self._schema_gate(initiator, "registry")
        return [{"persona": "engineer"}] if initiator.kind == "service" else super().registry(
            initiator)


def test_defect_1_a_schema_read_that_refuses_a_service_is_caught():
    with pytest.raises(ConformanceFailure, match="listed as service-admitted but refused a service"):
        _run_offline(_StillPersonOnly())


def test_defect_2_a_schema_read_that_admits_a_delegate_is_caught():
    with pytest.raises(ConformanceFailure, match="accepted a DELEGATE"):
        _run_offline(_AdmitsDelegate())


def test_defect_3_refusing_a_delegate_with_the_wrong_exception_is_caught():
    with pytest.raises(ConformanceFailure, match="wrong condition"):
        _run_offline(_WrongRefusalForDelegate())


def test_defect_4_naming_edge_as_service_admitted_is_caught_by_the_name_check():
    g = _EdgeAdmitsService()
    with pytest.raises(ConformanceFailure, match="not a 2026-12-18 schema read"):
        check_offline(g, operations=_all_ops(g),
                      service_admitted=(*MESH_GRAPH_SERVICE_READS, "edge"))


def test_defect_5_a_service_admitted_name_absent_from_operations_is_caught():
    g = _SchemaGraph()
    with pytest.raises(ConformanceFailure, match="not one of the operations"):
        check_offline(g, operations=_all_ops(g), service_admitted=("ancestor",))


def test_defect_6_a_bare_list_for_a_service_is_caught():
    with pytest.raises(ConformanceFailure, match="to a service, not MeshResult"):
        _run_offline(_BareListForService())


def test_the_default_is_unchanged_a_service_refusing_fake_passes_with_no_service_admitted():
    g = _StillPersonOnly()
    check_offline(g, operations=_all_ops(g))


# ── defects: the reveal arm ──


class _LabelsEchoInstances(_SchemaGraph):
    def labels_for(self, initiator, uris):
        self._schema_gate(initiator, "labels_for")
        return MeshResult.answered([{"uri": u, "label": "x"} for u in uris])


class _BatchRowForInstance(_SchemaGraph):
    def ancestors_batch(self, initiator, iris, *, max_hops):
        self._schema_gate(initiator, "ancestors_batch")
        return MeshResult.answered([{"iri": i, "chain": [i]} for i in iris])


EMBEDDED = f"owner of {INST_A}"


class _RegistryHidesIdInLabel(_SchemaGraph):
    def registry(self, initiator):
        self._schema_gate(initiator, "registry")
        return MeshResult.answered([{"persona": EMBEDDED, "domain": "hardware"}])


class _AllEmpty(_SchemaGraph):
    def _schema_gate(self, initiator, op):
        initiator.require_person_or_service(op)

    def registry(self, i):
        self._schema_gate(i, "registry"); return MeshResult.empty()

    def providers_for(self, i, v):
        self._schema_gate(i, "providers_for"); return MeshResult.empty()

    def classes_with_a_verb(self, i, d, *, include_referents=False):
        self._schema_gate(i, "classes_with_a_verb"); return MeshResult.empty()

    def ancestors(self, i, iri, *, max_hops):
        self._schema_gate(i, "ancestors"); return MeshResult.empty()

    def ancestors_batch(self, i, iris, *, max_hops):
        self._schema_gate(i, "ancestors_batch"); return MeshResult.empty()

    def not_offered(self, i):
        self._schema_gate(i, "not_offered"); return MeshResult.empty()

    def labels_for(self, i, uris):
        self._schema_gate(i, "labels_for"); return MeshResult.empty()

    def classes_named(self, i, names):
        self._schema_gate(i, "classes_named"); return MeshResult.empty()


class _NotOfferedRefusesService(_SchemaGraph):
    def not_offered(self, initiator):
        initiator.require_person("not_offered")
        return super().not_offered(initiator)


def test_defect_7_labels_for_echoing_an_instance_is_caught():
    with pytest.raises(ConformanceFailure, match="labels_for: a service read revealed"):
        _run_reveal(_LabelsEchoInstances())


def test_defect_8_ancestors_batch_answering_for_an_instance_is_caught():
    with pytest.raises(ConformanceFailure, match="ancestors_batch: a service read revealed"):
        _run_reveal(_BatchRowForInstance())


def test_defect_9_an_identifier_inside_a_longer_string_is_caught_by_substring():
    assert EMBEDDED != INST_A  # an equality-only scan would miss it
    with pytest.raises(ConformanceFailure, match="registry: a service read revealed"):
        _run_reveal(_RegistryHidesIdInLabel())


class _LabelsKeyedByInstance(_SchemaGraph):
    """The natural shape for labels: the instance identifier is a dict KEY, the label the value."""

    def labels_for(self, initiator, uris):
        self._schema_gate(initiator, "labels_for")
        return MeshResult.answered([{u: "label"} for u in uris])


def test_defect_14_an_instance_identifier_that_is_only_a_dict_key_is_caught():
    with pytest.raises(ConformanceFailure, match="labels_for: a service read revealed"):
        _run_reveal(_LabelsKeyedByInstance())


@pytest.mark.parametrize("container", [tuple, set, frozenset], ids=["tuple", "set", "frozenset"])
def test_defect_15_an_instance_identifier_only_inside_a_tuple_or_a_set_is_caught(container):
    class _ChainInAContainer(_SchemaGraph):
        def ancestors_batch(self, initiator, iris, *, max_hops):
            self._schema_gate(initiator, "ancestors_batch")
            return MeshResult.answered([{"iri": CLS_C, "chain": container([CLS_C, INST_A])}])

    with pytest.raises(ConformanceFailure, match="ancestors_batch: a service read revealed"):
        _run_reveal(_ChainInAContainer())


def test_defect_10_a_store_with_no_instances_fails_the_fixture_check():
    g = _SchemaGraph()
    with pytest.raises(ConformanceFailure, match="does not discriminate"):
        _run_reveal(g, present=lambda: MeshResult.answered([{"urn": "nothing-here"}]))


def test_defect_11_every_service_read_empty_proves_nothing():
    with pytest.raises(ConformanceFailure, match="proved nothing"):
        _run_reveal(_AllEmpty())


def test_defect_12_operations_missing_a_name_is_caught():
    g = _SchemaGraph()
    table = dict(_all_ops(g))
    ops = {n: table[n] for n in MESH_GRAPH_SERVICE_READS if n != "not_offered"}
    with pytest.raises(ConformanceFailure, match=r"missing \['not_offered'\]"):
        _run_reveal(g, ops=ops)


def test_defect_13_not_offered_refusing_a_service_is_caught_by_the_reveal_arm():
    with pytest.raises(ConformanceFailure, match="not_offered: refused a service"):
        _run_reveal(_NotOfferedRefusesService())


def test_the_arm_refuses_no_instance_identifiers_and_a_blank_one():
    g = _SchemaGraph()
    with pytest.raises(ConformanceFailure, match="instance_identifiers is empty"):
        _run_reveal(g, instances=())
    with pytest.raises(ConformanceFailure, match="blank identifier"):
        _run_reveal(g, instances=(INST_A, " "))


# ── defect independence: each arm catches only what it is aimed at ──


@pytest.mark.parametrize("defect", [_LabelsEchoInstances, _BatchRowForInstance,
                                    _RegistryHidesIdInLabel])
def test_the_reveal_defects_pass_check_offline_so_only_the_reveal_arm_catches_them(defect):
    _run_offline(defect())


@pytest.mark.parametrize("defect", [_StillPersonOnly, _AdmitsDelegate])
def test_the_identity_defects_are_not_caught_by_the_reveal_arm_for_the_reason_it_is_not_aimed_at(
    defect,
):
    if defect is _StillPersonOnly:
        with pytest.raises(ConformanceFailure, match="refused a service"):
            _run_reveal(defect())
    else:
        _run_reveal(defect())  # admitting a delegate reveals no instance


class _ClassesNamedReturnsTheInstance(_SchemaGraph):
    def classes_named(self, initiator, names):
        self._schema_gate(initiator, "classes_named")
        return MeshResult.answered([{"name": n, "uris": [INST_C]} for n in names])


def test_defect_16_classes_named_returning_an_instance_uri_is_caught_but_its_echo_is_not():
    with pytest.raises(ConformanceFailure, match="classes_named: a service read revealed"):
        _run_reveal(_ClassesNamedReturnsTheInstance())
    _run_reveal(_SchemaGraph())  # the fake echoes INST_A in `name`; that is the caller's own input
