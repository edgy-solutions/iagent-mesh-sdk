"""`MeshCatalogueWriter` and its conformance arm: a reference in-memory writer that passes, and
one planted defect per obligation, each proven to fail the arm with a distinctive message."""
from __future__ import annotations

import inspect

import pytest

from iagent_mesh import MeshCatalogueWriter, check_mesh_catalogue_writer_contract
from iagent_mesh.conformance import ConformanceFailure
from iagent_mesh.interfaces import Initiator, ServiceIdentityRefused
from iagent_mesh.write_results import MeshWriteResult

PERSON = Initiator(subject="alice", kind="person")
SERVICE = Initiator(subject="svc:registrar", kind="service")
URN = "urn:x:tool-1"
OTHER = "urn:x:tool-2"


class RefWriter:
    """The reference: validates first, replaces, touches only its own URN."""

    def __init__(self):
        self.store: dict[str, tuple[str, dict[str, str]]] = {}

    def _validate(self, urn, properties):
        if not urn.strip():
            raise ValueError("urn is blank")
        for k, v in properties.items():
            if not k.strip():
                raise ValueError("blank property key")
            if not isinstance(v, str):
                raise ValueError(f"property {k!r} value is not a str")

    def _put(self, urn, description, properties):
        self.store[urn] = (description, dict(properties))

    def write_tool(self, initiator, *, urn, description="", properties=None):
        initiator.require_person_or_delegate("catalogue.write_tool")
        properties = properties or {}
        self._validate(urn, properties)
        self._put(urn, description, properties)
        return MeshWriteResult.written()


def run_arm(w, *, service=True):
    check_mesh_catalogue_writer_contract(
        call_write=lambda u, d, p: w.write_tool(PERSON, urn=u, description=d, properties=p),
        read_back=lambda u: w.store.get(u),
        urn=URN,
        other_urn=OTHER,
        call_write_as_service=(
            (lambda: w.write_tool(SERVICE, urn=URN, description="d")) if service else None
        ),
    )


def test_reference_passes_and_satisfies_the_protocol():
    w = RefWriter()
    assert isinstance(w, MeshCatalogueWriter)
    run_arm(w)


def test_protocol_method_set_is_exactly_write_tool():
    names = {n for n, _ in inspect.getmembers(MeshCatalogueWriter, inspect.isfunction)
             if not n.startswith("_")}
    assert names == {"write_tool"}


def test_empty_description_means_no_description_on_the_reference():
    w = RefWriter()
    w.write_tool(PERSON, urn=URN, description="old", properties={"a": "1"})
    w.write_tool(PERSON, urn=URN, properties={"a": "1"})
    assert w.store[URN] == ("", {"a": "1"})


def test_a_writer_that_keeps_the_old_description_when_the_new_one_is_empty_is_caught():
    class Defect(RefWriter):
        def _put(self, urn, description, properties):
            old = self.store.get(urn, ("", {}))[0]
            super()._put(urn, description or old, properties)

    w = Defect()
    run_arm(w)  # the arm's own steps use non-empty descriptions, so it cannot see this
    w.write_tool(PERSON, urn=URN, description="old")
    w.write_tool(PERSON, urn=URN)
    assert w.store[URN][0] != "", "defect planted: old description kept"
    ref = RefWriter()
    ref.write_tool(PERSON, urn=URN, description="old")
    ref.write_tool(PERSON, urn=URN)
    assert ref.store[URN][0] == ""


def test_the_arm_refuses_equal_urns():
    with pytest.raises(ValueError):
        check_mesh_catalogue_writer_contract(
            call_write=lambda u, d, p: MeshWriteResult.written(),
            read_back=lambda u: None, urn="u", other_urn="u",
        )


def test_the_arm_refuses_an_oracle_that_does_not_discriminate():
    with pytest.raises(ConformanceFailure, match="fixture error"):
        check_mesh_catalogue_writer_contract(
            call_write=lambda u, d, p: MeshWriteResult.written(),
            read_back=lambda u: ("", {}), urn=URN, other_urn=OTHER,
        )


class Merges(RefWriter):
    def _put(self, urn, description, properties):
        old = self.store.get(urn, ("", {}))[1]
        self.store[urn] = (description, {**old, **properties})


class Leaks(RefWriter):
    def _put(self, urn, description, properties):
        for u in (URN, OTHER):
            super()._put(u, description, properties)


class BlankUrnOk(RefWriter):
    def _validate(self, urn, properties):
        for k, v in properties.items():
            if not k.strip():
                raise ValueError("blank property key")
            if not isinstance(v, str):
                raise ValueError("not a str")


class CoercesBool(RefWriter):
    def _validate(self, urn, properties):
        super()._validate(urn, {k: v for k, v in properties.items() if v is not True})

    def _put(self, urn, description, properties):
        super()._put(urn, description, {k: str(v) for k, v in properties.items()})


class AdmitsService(RefWriter):
    def write_tool(self, initiator, *, urn, description="", properties=None):
        properties = properties or {}
        self._validate(urn, properties)
        self._put(urn, description, properties)
        return MeshWriteResult.written()


class StoresNothing(RefWriter):
    def _put(self, urn, description, properties):
        pass


class BlankKeyOk(RefWriter):
    def _validate(self, urn, properties):
        if not urn.strip():
            raise ValueError("urn is blank")
        for v in properties.values():
            if not isinstance(v, str):
                raise ValueError("not a str")


class IntOk(RefWriter):
    def _validate(self, urn, properties):
        if not urn.strip():
            raise ValueError("urn is blank")
        for k, v in properties.items():
            if not k.strip():
                raise ValueError("blank key")
            if isinstance(v, bool):
                raise ValueError("bool")


@pytest.mark.parametrize(
    "defect, message",
    [
        (Merges, "REPLACE the description and the whole property map"),
        (Leaks, "a write touches only its own urn"),
        (BlankUrnOk, "a blank urn must raise ValueError"),
        (BlankKeyOk, "a blank property key must raise ValueError"),
        (CoercesBool, "a bool property value must raise ValueError"),
        (IntOk, "an int property value must raise ValueError"),
        (AdmitsService, "admitted a service identity"),
        (StoresNothing, "after the first write read_back returned None"),
    ],
)
def test_each_planted_defect_fails_the_arm(defect, message):
    with pytest.raises(ConformanceFailure, match=message) as ei:
        run_arm(defect())
    assert "catalogue.write_tool" in str(ei.value)


def test_service_check_is_skipped_when_not_supplied():
    run_arm(RefWriter(), service=False)


def test_reference_service_raises_service_identity_refused():
    with pytest.raises(ServiceIdentityRefused):
        RefWriter().write_tool(SERVICE, urn=URN)
