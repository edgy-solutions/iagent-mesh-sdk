"""`MeshVectorsWriter.write_with_payload`, and how an id becomes a key.

A dict-backed reference writer passes both conformance arms. Each defect is a small subclass, and
each must be caught by the arm that exists for it.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from iagent_mesh import MeshVectorsWriter, PayloadValue
from iagent_mesh.conformance import (
    ConformanceFailure,
    check_vectors_writer_key_contract,
    check_vectors_writer_payload_contract,
)
from iagent_mesh.interfaces import Initiator
from iagent_mesh.results import MeshResult
from iagent_mesh.write_results import MeshWriteResult

PERSON = Initiator(subject="alice", kind="person")
COLLECTION = "docs"
KEY_SHAPED = "11111111-1111-4111-8111-111111111111"
NATURAL = "doc/alpha"
RESERVED = frozenset({"text", "domains", "mesh_id"})
DIM = 3


class _Embedder:
    def __init__(self, *, fail: bool) -> None:
        self._fail = fail

    def embed(self, text: str):
        if self._fail:
            raise RuntimeError("embed endpoint down")
        return [0.1] * DIM

    def identity(self):
        return ("test-model", "v1", DIM)


def _canonical(s: str) -> bool:
    try:
        return str(uuid.UUID(s)) == s
    except ValueError:
        return False


def _derive(collection: str, id: str, ns: str = "") -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ns}{collection}/{id}"))


class _Writer:
    """The reference: keys are canonical lower-case UUID strings, each write replaces the whole
    object, and the writer's own keys are `text`, `domains` and `mesh_id`."""

    def __init__(self, store: dict, embedder: _Embedder) -> None:
        self.store = store  # {collection: {key: object}}
        self._embedder = embedder

    # -- the key rule, one hook per method so a defect can break just one --
    def _key(self, op: str, collection: str, id: str) -> str:
        if _canonical(id):
            return id
        return _derive(collection, id)

    # -- validation: returns a refusal detail, or None --
    def _check_value(self, key: str, value: object) -> bool:
        if isinstance(value, bool):
            return True
        if isinstance(value, str):
            return True
        if isinstance(value, datetime):
            return value.tzinfo is not None
        if isinstance(value, (list, tuple)):
            return all(isinstance(v, str) for v in value)
        return False

    def _validate(self, payload) -> "str | None":
        for key, value in payload.items():
            if key in RESERVED:
                return f"payload key {key!r} is set by the writer itself"
            if not self._check_value(key, value):
                return f"payload key {key!r} holds a {type(value).__name__}, not a PayloadValue"
        return None

    def _normal(self, payload) -> dict:
        return {k: tuple(v) if isinstance(v, list) else v for k, v in payload.items()}

    def _put(self, collection, key, id, text, domains, vector, payload) -> None:
        self.store.setdefault(collection, {})[key] = {
            "own": {"text": text, "domains": tuple(domains), "mesh_id": id},
            "vector": vector,
            "payload": self._normal(payload),
        }

    def _on_refusal(self, collection, key, id, text, domains) -> None:
        """Nothing: a refusal does not touch the store."""

    def write(self, initiator, *, collection, id, text, domains=(), vector_required=True):
        return self._write("write", initiator, collection, id, text, {}, domains, vector_required)

    def write_with_payload(self, initiator, *, collection, id, text, payload, domains=(),
                           vector_required=True):
        return self._write("write_with_payload", initiator, collection, id, text, payload,
                           domains, vector_required)

    def _write(self, op, initiator, collection, id, text, payload, domains, vector_required):
        initiator.require_person_or_delegate(f"vectors.{op}")
        key = self._key(op, collection, id)
        detail = self._validate(payload)
        if detail is not None:
            self._on_refusal(collection, key, id, text, domains)
            return MeshWriteResult.refused(self._refusal_text(detail))
        try:
            vector = self._embedder.embed(text)
        except Exception as exc:
            if vector_required:
                return MeshWriteResult.refused(f"embed failed: {exc}")
            self._put(collection, key, id, text, domains, None, self._unvectored(payload))
            return MeshWriteResult.written_without_vector(f"embed failed: {exc}")
        self._put(collection, key, id, text, domains, vector, payload)
        return MeshWriteResult.written()

    def _refusal_text(self, detail: str) -> str:
        return detail

    def _unvectored(self, payload):
        return payload

    def relocate(self, initiator, *, collection, id, vector):
        initiator.require_person_or_delegate("vectors.relocate")
        if len(vector) != DIM:
            return MeshWriteResult.refused(f"vector has {len(vector)} dims, writer is {DIM}")
        key = self._key("relocate", collection, id)
        obj = self.store.get(collection, {}).get(key)
        if obj is None:
            return MeshWriteResult.refused(f"no object at id {id!r} to relocate")
        obj["vector"] = list(vector)
        return MeshWriteResult.written()

    def delete(self, initiator, *, collection, id):
        initiator.require_person_or_delegate("vectors.delete")
        self.store.get(collection, {}).pop(self._key("delete", collection, id), None)
        return MeshWriteResult.written()

    def has(self, initiator, *, collection, id):
        initiator.require_person_or_delegate("vectors.has")
        if self._key("has", collection, id) in self.store.get(collection, {}):
            return MeshResult.answered([{"collection": collection, "id": id}])
        return MeshResult.empty()


def _pair(cls=_Writer):
    store: dict = {}
    return store, cls(store, _Embedder(fail=False)), cls(store, _Embedder(fail=True))


def _run_payload(cls=_Writer) -> None:
    store, writer, failing = _pair(cls)

    def stored(collection, id):
        key = writer._key("write", collection, id)
        obj = store.get(collection, {}).get(key)
        return None if obj is None else dict(obj["payload"])

    check_vectors_writer_payload_contract(
        writer=writer, writer_with_failing_embedder=failing, initiator=PERSON,
        collection=COLLECTION, id=NATURAL, text="hello", reserved_key="text",
        stored_payload=stored,
    )


def _run_key(cls=_Writer, *, key_shaped_id=KEY_SHAPED, natural_id=NATURAL) -> None:
    store, writer, _ = _pair(cls)
    check_vectors_writer_key_contract(
        writer=writer, initiator=PERSON, collection=COLLECTION, text="hello",
        key_shaped_id=key_shaped_id, natural_id=natural_id, vector=[0.3] * DIM,
        stored_keys=lambda c: set(store.get(c, {})),
    )


# ── the conforming fake ──────────────────────────────────────────────────────────────────


def test_the_conforming_fake_passes_the_payload_arm():
    """The reference writer satisfies check_vectors_writer_payload_contract."""
    _run_payload()


def test_the_conforming_fake_passes_the_key_arm():
    """The reference writer satisfies check_vectors_writer_key_contract."""
    _run_key()


def test_the_fake_is_a_MeshVectorsWriter():
    """A writer with all five methods is an instance of the runtime-checkable Protocol."""
    _, writer, _ = _pair()
    assert isinstance(writer, MeshVectorsWriter)


def test_a_writer_without_write_with_payload_is_not_a_MeshVectorsWriter():
    """The new method is part of the Protocol, so a four-method class no longer passes isinstance."""
    methods = {n: getattr(_Writer, n) for n in ("write", "relocate", "delete", "has")}
    fresh = type("FourMethodWriter", (), methods)  # fresh class: runtime_checkable caches per class
    assert not isinstance(fresh(), MeshVectorsWriter)


def test_PayloadValue_is_exported_from_the_package_root():
    """PayloadValue is importable from the package root and names the four value types."""
    assert PayloadValue is not None
    import iagent_mesh
    assert "PayloadValue" in iagent_mesh.__all__


# ── payload-arm defects ──────────────────────────────────────────────────────────────────


class _Merges(_Writer):
    def _put(self, collection, key, id, text, domains, vector, payload):
        old = self.store.get(collection, {}).get(key, {}).get("payload", {})
        super()._put(collection, key, id, text, domains, vector, payload)
        self.store[collection][key]["payload"] = {**old, **self._normal(payload)}


class _StoresNoPayload(_Writer):
    def _put(self, collection, key, id, text, domains, vector, payload):
        super()._put(collection, key, id, text, domains, vector, {})


class _AcceptsReserved(_Writer):
    def _validate(self, payload):
        return super()._validate({k: v for k, v in payload.items() if k not in RESERVED})


class _RefusesWithoutNamingKey(_Writer):
    def _refusal_text(self, detail):
        return "the payload is not acceptable"


class _WritesBeforeRefusing(_Writer):
    def _on_refusal(self, collection, key, id, text, domains):
        self._put(collection, key, id, text, domains, [0.1] * DIM, {})


class _AcceptsInt(_Writer):
    def _check_value(self, key, value):
        return isinstance(value, int) and not isinstance(value, bool) or super()._check_value(key, value)


class _AcceptsNaiveDatetime(_Writer):
    def _check_value(self, key, value):
        return isinstance(value, datetime) or super()._check_value(key, value)


class _AcceptsNone(_Writer):
    def _check_value(self, key, value):
        return value is None or super()._check_value(key, value)


class _RefusesBool(_Writer):
    def _check_value(self, key, value):
        return not isinstance(value, bool) and super()._check_value(key, value)


class _WithoutVectorDropsPayload(_Writer):
    def _unvectored(self, payload):
        return {}


class _PlainWriteKeepsPayload(_Writer):
    def write(self, initiator, *, collection, id, text, domains=(), vector_required=True):
        key = self._key("write", collection, id)
        old = dict(self.store.get(collection, {}).get(key, {}).get("payload", {}))
        result = super().write(initiator, collection=collection, id=id, text=text,
                               domains=domains, vector_required=vector_required)
        self.store[collection][key]["payload"] = old
        return result


@pytest.mark.parametrize(
    "cls, pattern",
    [
        (_Merges, r"merged the payload"),
        (_StoresNoPayload, r"payload was not stored as written"),
        (_AcceptsReserved, r"the writer's own key 'text' produced outcome='written', not 'refused'"),
        (_RefusesWithoutNamingKey, r"did not name the key 'text'.*must name the key"),
        (_WritesBeforeRefusing, r"touched the store"),
        (_AcceptsInt, r"key 'count' holding a int produced outcome='written', not 'refused'"),
        (_AcceptsNaiveDatetime, r"key 'naive' holding a datetime produced outcome='written'"),
        (_AcceptsNone, r"key 'missing' holding a NoneType produced outcome='written'"),
        (_RefusesBool, r"first write did not apply"),
        (_WithoutVectorDropsPayload, r"without a vector dropped or changed the payload"),
        (_PlainWriteKeepsPayload, r"a plain write left"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else None,
)
def test_the_payload_arm_catches_each_defect(cls, pattern):
    """Each defective writer is refused by check_vectors_writer_payload_contract, for its own reason."""
    with pytest.raises(ConformanceFailure, match=pattern):
        _run_payload(cls)


# ── key-arm defects ──────────────────────────────────────────────────────────────────────


class _AlwaysDerives(_Writer):
    def _key(self, op, collection, id):
        return _derive(collection, id)


class _NonDeterministic(_Writer):
    def _key(self, op, collection, id):
        return id if _canonical(id) else str(uuid.uuid4())


class _PayloadWriteDerivesElsewhere(_Writer):
    def _key(self, op, collection, id):
        if op == "write_with_payload" and not _canonical(id):
            return _derive(collection, id, "other:")
        return super()._key(op, collection, id)


class _HasDerivesElsewhere(_Writer):
    def _key(self, op, collection, id):
        if op == "has" and not _canonical(id):
            return _derive(collection, id, "other:")
        return super()._key(op, collection, id)


class _DeleteDerivesElsewhere(_Writer):
    def _key(self, op, collection, id):
        if op == "delete" and not _canonical(id):
            return _derive(collection, id, "other:")
        return super()._key(op, collection, id)


class _RelocateCreatesANewObject(_Writer):
    def relocate(self, initiator, *, collection, id, vector):
        key = _derive(collection, id, "other:") if not _canonical(id) else id
        self.store.setdefault(collection, {})[key] = {
            "own": {}, "vector": list(vector), "payload": {},
        }
        return MeshWriteResult.written()


@pytest.mark.parametrize(
    "cls, pattern",
    [
        (_AlwaysDerives, r"already a key, but the writer did not store it under that key"),
        (_NonDeterministic, r"same key must be used"),
        (_PayloadWriteDerivesElsewhere, r"same key must be used"),
        (_HasDerivesElsewhere, r"vectors\.has: has of 'doc/alpha' produced 'empty'"),
        (_DeleteDerivesElsewhere, r"vectors\.delete: the key .* is still stored after delete"),
        (_RelocateCreatesANewObject, r"vectors\.relocate: relocate of 'doc/alpha' added keys"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else None,
)
def test_the_key_arm_catches_each_defect(cls, pattern):
    """Each defective writer is refused by check_vectors_writer_key_contract, for its own reason."""
    with pytest.raises(ConformanceFailure, match=pattern):
        _run_key(cls)


def test_the_key_arm_refuses_a_fixture_whose_two_ids_are_the_same():
    """key_shaped_id equal to natural_id is a fixture error, not a pass."""
    with pytest.raises(ConformanceFailure, match="fixture"):
        _run_key(key_shaped_id=KEY_SHAPED, natural_id=KEY_SHAPED)


def test_the_key_arm_refuses_a_fixture_whose_key_shaped_id_is_already_stored():
    """A key-shaped id already in the store before the first write is a fixture error: the arm
    could not tell whether the write stored it verbatim."""
    store, writer, _ = _pair(_Writer)
    store.setdefault(COLLECTION, {})[KEY_SHAPED] = {"payload": {}}
    with pytest.raises(ConformanceFailure, match="fixture error: .* already stored"):
        check_vectors_writer_key_contract(
            writer=writer, initiator=PERSON, collection=COLLECTION, text="hello",
            key_shaped_id=KEY_SHAPED, natural_id=NATURAL, vector=[0.3] * DIM,
            stored_keys=lambda c: set(store.get(c, {})),
        )
