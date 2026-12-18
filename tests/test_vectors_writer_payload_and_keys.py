"""`MeshVectorsWriter.write_with_payload`, and how an id becomes a key.

A dict-backed reference writer passes both conformance arms. Each defect is a small subclass, and
each must be caught by the arm that exists for it.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

import pytest

from iagent_mesh import MeshVectorsWriter, PayloadValue
from iagent_mesh.conformance import (
    ConformanceFailure,
    check_vectors_writer_embed_reuse_contract,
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
RESERVED = frozenset({"text", "domains", "mesh_id", "embed_key"})
DIM = 3


class _Embedder:
    """Counts every call, including a failing one, before it raises."""

    def __init__(self, *, fail: bool, identity=("test-model", "v1", DIM)) -> None:
        self._fail = fail
        self._identity = identity
        self.calls = 0

    def embed(self, text: str):
        self.calls += 1
        if self._fail:
            raise RuntimeError("embed endpoint down")
        # Depends on the identity and the text, so a vector kept and a vector replaced differ.
        digest = hashlib.sha256(repr((self._identity, text)).encode()).digest()
        return [b / 255 for b in digest[:DIM]]

    def identity(self):
        return self._identity


def _canonical(s: str) -> bool:
    try:
        return str(uuid.UUID(s)) == s
    except ValueError:
        return False


def _derive(collection: str, id: str, ns: str = "") -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ns}{collection}/{id}"))


class _Writer:
    """The reference: keys are canonical lower-case UUID strings, each write replaces the whole
    object, and the writer's own keys are `text`, `domains`, `mesh_id` and `embed_key` (a sha256
    over the embedder's identity and the text; a stored vector with an equal key is reused)."""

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

    # -- embed reuse: one hook each, so a defect can break just one --
    def _embed_key(self, text: str) -> str:
        return hashlib.sha256(repr((self._embedder.identity(), text)).encode()).hexdigest()

    def _reusable(self, existing, embed_key, op: str = "write_with_payload"):
        """The stored vector to reuse, or None."""
        if existing is None or existing["vector"] is None:
            return None
        if existing["own"].get("embed_key") != embed_key:
            return None
        return existing["vector"]

    def _unvectored_embed_key(self, embed_key):
        return None

    def _embed(self, existing, text, op):
        """The vector for this write: reused if the hook allows, else embedded (may raise)."""
        embed_key = self._embed_key(text)
        reused = self._reusable(existing, embed_key, op)
        if reused is not None:
            return reused, embed_key
        return self._embedder.embed(text), embed_key

    def _put(self, collection, key, id, text, domains, vector, payload, embed_key=None) -> None:
        self.store.setdefault(collection, {})[key] = {
            "own": {"text": text, "domains": tuple(domains), "mesh_id": id,
                    "embed_key": embed_key},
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
        existing = self.store.get(collection, {}).get(key)
        try:
            vector, embed_key = self._embed(existing, text, op)
        except Exception as exc:
            if vector_required:
                return MeshWriteResult.refused(f"embed failed: {exc}")
            self._put(collection, key, id, text, domains, None, self._unvectored(payload),
                      self._unvectored_embed_key(self._embed_key(text)))
            return MeshWriteResult.written_without_vector(f"embed failed: {exc}")
        self._put(collection, key, id, text, domains, vector, payload, embed_key)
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
        self._on_relocate(obj)
        return MeshWriteResult.written()

    def _on_relocate(self, obj) -> None:
        obj["own"]["embed_key"] = None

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


def _trio(cls=_Writer):
    store = {}
    good, other, bad = _Embedder(fail=False), _Embedder(fail=False, identity=("other", "v2", DIM)), \
        _Embedder(fail=True)
    return (store, cls(store, good), cls(store, other), cls(store, bad), good, other, bad)


def _run_reuse(cls=_Writer, *, text="hello", changed_text="hello, changed", id=NATURAL,
               prestore=False, one_counter=False) -> None:
    store, writer, other, failing, good, other_e, bad = _trio(cls)

    def shared():  # one counter that both embedders move
        return good.calls + other_e.calls

    if prestore:
        store.setdefault(COLLECTION, {})[writer._key("write", COLLECTION, id)] = {
            "own": {}, "vector": [0.1] * DIM, "payload": {}}
    check_vectors_writer_embed_reuse_contract(
        writer=writer, writer_with_other_embedder=other, writer_with_failing_embedder=failing,
        initiator=PERSON, collection=COLLECTION, id=id, text=text, changed_text=changed_text,
        vector=[0.3] * DIM, embed_calls=shared if one_counter else (lambda: good.calls),
        other_embed_calls=shared if one_counter else (lambda: other_e.calls),
        failing_embed_calls=lambda: bad.calls,
        stored_vector=lambda c, i: (store.get(c, {}).get(writer._key("has", c, i)) or {}).get(
            "vector"),
    )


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
    def _put(self, collection, key, id, text, domains, vector, payload, embed_key=None):
        old = self.store.get(collection, {}).get(key, {}).get("payload", {})
        super()._put(collection, key, id, text, domains, vector, payload, embed_key)
        self.store[collection][key]["payload"] = {**old, **self._normal(payload)}


class _StoresNoPayload(_Writer):
    def _put(self, collection, key, id, text, domains, vector, payload, embed_key=None):
        super()._put(collection, key, id, text, domains, vector, {}, embed_key)


class _AcceptsReserved(_Writer):
    def _validate(self, payload):
        return super()._validate({k: v for k, v in payload.items() if k not in RESERVED})


class _RefusesWithoutNamingKey(_Writer):
    def _refusal_text(self, detail):
        return "the payload is not acceptable"


class _WritesBeforeRefusing(_Writer):
    def _on_refusal(self, collection, key, id, text, domains):
        self._put(collection, key, id, text, domains, [0.1] * DIM, {})


class _WritesBeforeRefusingAFailedEmbed(_Writer):
    """Writes the object without a vector, then reports the failed embed as refused."""
    def _write(self, op, initiator, collection, id, text, payload, domains, vector_required):
        res = super()._write(op, initiator, collection, id, text, payload, domains,
                             vector_required)
        if res.outcome == "refused" and res.detail.startswith("embed failed"):
            self._put(collection, self._key(op, collection, id), id, text, domains, None, payload)
        return res


class _IgnoresVectorRequired(_Writer):
    """Writes without a vector on a failed embed whatever vector_required says."""
    def _write(self, op, initiator, collection, id, text, payload, domains, vector_required):
        return super()._write(op, initiator, collection, id, text, payload, domains, False)


class _KeepsOldValues(_Writer):
    """Drops a key the new write leaves out, but keeps the old value of a key in both."""
    def _put(self, collection, key, id, text, domains, vector, payload, embed_key=None):
        old = self.store.get(collection, {}).get(key, {}).get("payload", {})
        payload = {k: old.get(k, v) for k, v in payload.items()}
        super()._put(collection, key, id, text, domains, vector, payload, embed_key)


class _AcceptsFloat(_Writer):
    def _check_value(self, key, value):
        return isinstance(value, float) or super()._check_value(key, value)


class _AcceptsMapping(_Writer):
    def _check_value(self, key, value):
        return isinstance(value, dict) or super()._check_value(key, value)


class _AcceptsMixedSequence(_Writer):
    def _check_value(self, key, value):
        return isinstance(value, (list, tuple)) or super()._check_value(key, value)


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
        (_WritesBeforeRefusing, r"refusal of .* touched the store"),
        (_WritesBeforeRefusingAFailedEmbed, r"the refusal on a failed embed touched the store"),
        (_IgnoresVectorRequired,
         r"vector_required at its default produced outcome='written_without_vector'"),
        (_KeepsOldValues, r"did not replace the payload"),
        (_AcceptsFloat, r"key 'ratio' holding a float produced outcome='written', not 'refused'"),
        (_AcceptsMapping, r"key 'nested' holding a dict produced outcome='written'"),
        (_AcceptsMixedSequence, r"key 'mixed' holding a tuple produced outcome='written'"),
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


class _HasAnswersForAnyId(_Writer):
    def has(self, initiator, *, collection, id):
        initiator.require_person_or_delegate("vectors.has")
        return MeshResult.answered([{"collection": collection, "id": id}])


class _RelocateCreatesANewObject(_Writer):
    def relocate(self, initiator, *, collection, id, vector):
        key = _derive(collection, id, "other:") if not _canonical(id) else id
        self.store.setdefault(collection, {})[key] = {
            "own": {"embed_key": None}, "vector": list(vector), "payload": {},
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
        (_HasAnswersForAnyId, r"vectors\.has: has of .* after delete produced 'answered', not 'empty'"),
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


# ── embed reuse ──────────────────────────────────────────────────────────────────────────


def test_the_conforming_fake_passes_the_embed_reuse_arm():
    """The reference writer satisfies check_vectors_writer_embed_reuse_contract."""
    _run_reuse()


class _AlwaysEmbeds(_Writer):
    def _reusable(self, existing, embed_key, op="write_with_payload"):
        return None


class _PlainWriteAlwaysEmbeds(_Writer):
    def _reusable(self, existing, embed_key, op="write_with_payload"):
        return None if op == "write" else super()._reusable(existing, embed_key, op)


class _ReusesWhateverIsStored(_Writer):
    def _reusable(self, existing, embed_key, op="write_with_payload"):
        return None if existing is None else existing["vector"]


class _KeysOnTextOnly(_Writer):
    def _embed_key(self, text):
        return hashlib.sha256(repr(text).encode()).hexdigest()


class _RelocateKeepsEmbedKey(_Writer):
    def _on_relocate(self, obj):
        pass


class _UnvectoredStoresEmbedKey(_Writer):
    def _unvectored_embed_key(self, embed_key):
        return embed_key

    def _reusable(self, existing, embed_key, op="write_with_payload"):
        if existing is not None and existing["own"].get("embed_key") == embed_key:
            return existing["vector"] if existing["vector"] is not None else [0.0] * DIM
        return None


class _ReuseStillCallsEmbedder(_Writer):
    def _embed(self, existing, text, op):
        embed_key = self._embed_key(text)
        reused = self._reusable(existing, embed_key, op)
        fresh = self._embedder.embed(text)
        return (reused if reused is not None else fresh), embed_key


class _ReuseDropsVector(_Writer):
    """Skips the embedder on a match, as it should, but stores no vector."""
    def _embed(self, existing, text, op):
        embed_key = self._embed_key(text)
        if self._reusable(existing, embed_key, op) is not None:
            return None, embed_key
        return self._embedder.embed(text), embed_key


class _PlainWriteReuseDropsVector(_Writer):
    """write_with_payload keeps a reused vector; plain write reuses but stores none."""
    def _embed(self, existing, text, op):
        embed_key = self._embed_key(text)
        reused = self._reusable(existing, embed_key, op)
        if reused is not None:
            return (None if op == "write" else reused), embed_key
        return self._embedder.embed(text), embed_key


class _ProbesEmbedderAfterAFailure(_Writer):
    """After an embed fails, calls the embedder again before the next write looks for a reuse."""
    _failed = False

    def _embed(self, existing, text, op):
        if self._failed:
            try:
                self._embedder.embed(text)
                self._failed = False
            except Exception:
                pass
        try:
            return super()._embed(existing, text, op)
        except Exception:
            self._failed = True
            raise


class _BreakerWritesNoVectorAsWritten(_Writer):
    """After an embed fails, skips the embedder and writes without a vector, reporting written."""
    _open = False

    def _write(self, op, initiator, collection, id, text, payload, domains, vector_required):
        if self._open:
            initiator.require_person_or_delegate(f"vectors.{op}")
            self._put(collection, self._key(op, collection, id), id, text, domains, None, payload)
            return MeshWriteResult.written()
        res = super()._write(op, initiator, collection, id, text, payload, domains,
                             vector_required)
        if (res.detail or "").startswith("embed failed"):
            self._open = True
        return res


class _BreakerRefuses(_Writer):
    """After an embed fails, refuses every write without calling the embedder, even a reuse."""
    _open = False

    def _write(self, op, initiator, collection, id, text, payload, domains, vector_required):
        if self._open:
            initiator.require_person_or_delegate(f"vectors.{op}")
            return MeshWriteResult.refused("embedder marked down after a failed embed")
        res = super()._write(op, initiator, collection, id, text, payload, domains,
                             vector_required)
        if (res.detail or "").startswith("embed failed"):
            self._open = True
        return res


@pytest.mark.parametrize(
    "cls,pattern",
    [
        (_ReuseDropsVector, r"step 2.*reused the stored vector but did not keep it"),
        (_AlwaysEmbeds, r"step 2.*embedded again though nothing that feeds the embedding changed"),
        (_PlainWriteAlwaysEmbeds, r"step 3.*a plain write embedded again"),
        (_ReusesWhateverIsStored, r"step 4.*reused a stored vector though the text changed"),
        (_KeysOnTextOnly, r"step [56].*reused a vector made by another embedder"),
        (_RelocateKeepsEmbedKey, r"step 7.*reused a relocated vector"),
        (_UnvectoredStoresEmbedKey, r"step 8.*reused a vector that was never stored"),
        (_ReuseStillCallsEmbedder, r"step 2.*embedded again"),
        (_PlainWriteReuseDropsVector, r"step 3.*reused the stored vector but did not keep it"),
        (_ProbesEmbedderAfterAFailure,
         r"step 9, a reuse with the embedder down: a write that needed no embedding called the "
         r"embedder"),
        (_BreakerRefuses, r"step 9, a reuse with the embedder down: outcome='refused'"),
        (_BreakerWritesNoVectorAsWritten,
         r"step 9, a reuse with the embedder down: the write reused the stored vector but did "
         r"not keep it \(the store now holds no vector\)"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else None,
)
def test_the_embed_reuse_arm_catches_each_defect(cls, pattern):
    """Each defective writer is refused by check_vectors_writer_embed_reuse_contract."""
    with pytest.raises(ConformanceFailure, match=pattern):
        _run_reuse(cls)


def test_the_embed_reuse_arm_refuses_a_fixture_whose_two_texts_are_the_same():
    """text equal to changed_text is a fixture error, not a pass."""
    with pytest.raises(ConformanceFailure, match="fixture error: text and changed_text"):
        _run_reuse(changed_text="hello")


def test_the_embed_reuse_arm_refuses_a_fixture_whose_id_already_exists():
    """An id already in the store before the first write is a fixture error."""
    with pytest.raises(ConformanceFailure, match="fixture error: .* already exists"):
        _run_reuse(prestore=True)


def test_the_embed_reuse_arm_refuses_a_fixture_whose_two_counters_are_one():
    """One counter passed as both embed_calls and other_embed_calls is a fixture error."""
    with pytest.raises(ConformanceFailure, match="fixture error: .*counters are not separate"):
        _run_reuse(one_counter=True)


def test_a_payload_carrying_embed_key_is_refused_by_the_fake():
    """embed_key is one of the writer's own properties, so a payload naming it is refused."""
    _, writer, _ = _pair()
    res = writer.write_with_payload(PERSON, collection=COLLECTION, id=NATURAL, text="t",
                                    payload={"embed_key": "x"})
    assert res.outcome == "refused" and "embed_key" in res.detail
