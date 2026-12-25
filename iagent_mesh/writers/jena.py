"""``JenaOntologyWriter`` — the reference implementation of ``MeshOntologyWriter``, ruled 2026-09-27.

Fixes the defect ``doc-tools/lane/7f`` measured against sandbox Fuseki: three of its four
SPARQL-emitting plugins (``compliance.py``, ``maintenance.py``, ``manufacturing.py``) insert into
Jena's DEFAULT graph, invisible to the mesh resolver, because nothing at the write call forces
scoping (``doc-tools/sessions/2026-09-27-report-7f-mesh-jena-update-route-and-writer-inventory.md``,
Part 2). ``upsert()`` here has no path that skips the ``GRAPH`` clause: ``graph`` is a required
keyword, wrapped around every triple this writer emits, on BOTH the delete and the insert half of
the update. There is no second method, no optional graph, no raw-SPARQL passthrough — an unscoped
write is not a mistake a caller of this class could make, it is a call this class's surface cannot
express.

── THE ROUTE ────────────────────────────────────────────────────────────────────────────────
``POST update=<sparql>`` to ``{base_url}/{dataset}/update`` — measured live by ``doc-tools/lane/7f``
against sandbox Fuseki: 200, "Update succeeded". ``base_url``/``dataset`` are DECLARED to this
class's constructor, never derived by string substitution from a query endpoint: the
``endpoint.replace("/sparql", "/update")`` hazard was removed 2026-09-14 as a latent one, never an
observed failure (``agent_fleet/ontology_service/substrate_posture.py``, "DECLARED, NEVER
DERIVED"), and this writer does not reintroduce it.

── UPSERT IS DELETE-THEN-INSERT, ONE REQUEST, BOTH HALVES GRAPH-SCOPED ─────────────────────
A subject is identified by ``iri``; ``upsert()`` replaces every triple this writer previously put
there for that ``iri`` within ``graph`` with the newly supplied ``triples`` — one SPARQL Update
request carrying both a ``DELETE WHERE`` and an ``INSERT DATA``, not two round trips, so there is
no window in which the graph holds neither the old state nor the new one if the process dies
between them.

── WHY `graph` AND `iri` ARE VALIDATED RATHER THAN TRUSTED ─────────────────────────────────
Both are interpolated directly into a SPARQL IRI reference (``<...>``). A value containing ``<``,
``>`` or whitespace could close that reference early and inject additional triple patterns or
update clauses — the same class of defect as building SQL by string concatenation. ``triples`` is
NOT similarly escaped: the caller supplies already-formed triple statements (the same trust
boundary ``MeshOntology.construct`` already places on a caller reading Turtle text back), and this
writer's job is GRAPH-scoping, not becoming a second RDF serializer.

── AUTH, ADDED 0.9.7 — #28's 401 was this class shipping with nowhere to put a credential ──
This class REPLACED an older client that read ``user:pass@host`` userinfo straight out of its
endpoint URL. That worked for building the request, and is exactly why it is refused here instead
of carried forward: ``httpx``, and any proxy or access log between this process and Fuseki, prints
the full request URL it handled — userinfo embedded in ``base_url`` prints the password into every
one of those logs. ``__init__`` now takes ``auth`` as a separate keyword (a ``(username,
password)`` pair, sourced from config BY THE CALLER — this module does not read a config file any
more than it derives ``base_url`` from a query endpoint) and refuses construction outright if
``base_url`` carries userinfo rather than silently stripping it, so the hazard cannot arrive by a
caller's old habit. ``auth=None`` (the default) means an unauthenticated Fuseki — unchanged
behaviour for every caller that doesn't need this.
"""

from __future__ import annotations

import re
from typing import Callable, Mapping, Optional, Sequence
from urllib.parse import urlsplit

import httpx

from ..interfaces import Initiator, ServiceIdentityRefused, WriteRecord
from ..write_results import MeshWriteResult

__all__ = ["JenaOntologyWriter", "check_triple_shape"]

_SERVICE_OPENABLE = ("ontology.append", "ontology.replace_properties")
# The one rule for an address, used for a triple's terms and for the graph, iri and predicate
# arguments alike. SPARQL's IRIREF forbids <>"{}|^`\ and U+0000-U+0020, spelled out here, not as
# `\s`: in a str pattern `\s` is Unicode, so it refused U+00A0, U+3000 and U+2028, which the grammar
# allows, and it let NUL and U+0001 through, which it forbids. DEL is refused too: the grammar
# allows it, but no address a writer is given needs a control character.
_IRI_FORBIDDEN = r'<>"{}|^`\\\x00-\x20\x7f'
_IRI_FORBIDDEN_CHAR = re.compile(rf'[{_IRI_FORBIDDEN}]')


def _reject_unsafe_iri_ref(label: str, value: str) -> str | None:
    """``None`` if ``value`` is safe to interpolate into ``<...>``; otherwise the refusal detail."""
    if not value.strip():
        return f"{label} is empty"
    bad = _IRI_FORBIDDEN_CHAR.search(value)
    if bad is not None:
        return (
            f"{label} contains {bad.group()!r}, which is not a legal character inside a SPARQL IRI "
            f"reference — refusing rather than interpolating it, since such an IRI could close the "
            f"reference early, inject additional SPARQL, or be read by the store as something else"
        )
    return None


_IRI = rf'<[^{_IRI_FORBIDDEN}]*>'
# A backslash escape is legitimate (`\"` among them) EXCEPT a quote spelled as a unicode escape.
_LIT = r'"(?:[^"\\\r\n]|\\(?!u0022|U00000022).)*"'
_LANG = r'@[A-Za-z]+(?:-[A-Za-z0-9]+)*'
_STATEMENT = re.compile(
    rf'\s*(?P<s>{_IRI})\s*(?P<p>{_IRI}|a)\s*(?P<o>{_IRI}|{_LIT}(?:\^\^{_IRI}|{_LANG})?)\s*\.\s*'
)
_RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"


def check_triple_shape(
    iri: str, triples: Sequence[str], predicates: Optional[Sequence[str]] = None
) -> str | None:
    """``None`` if every triple is ONE statement with subject ``<iri>``; otherwise the refusal
    detail, naming the 0-based index. With ``predicates``, each predicate must be one of them
    (``a`` only when ``rdf:type`` is named). Used by ``append`` and ``replace_properties``, so a
    triple string cannot close the GRAPH scope and smuggle in another update clause."""
    for n, t in enumerate(triples):
        m = _STATEMENT.fullmatch(t)
        if m is None:
            return f"triples[{n}] is not one statement of the form <s> <p> <o> ."
        if m["s"] != f"<{iri}>":
            return f"triples[{n}] has the wrong subject {m['s']}, not <{iri}>"
        if predicates is not None:
            p = m["p"]
            named = _RDF_TYPE if p == "a" else p[1:-1]
            if named not in predicates:
                return f"triples[{n}] predicate {p} is not named in predicates"
    return None


class JenaOntologyWriter:
    """Concrete ``MeshOntologyWriter`` over a Fuseki ``/update`` endpoint. GRAPH-wrapped, always.

    Structurally satisfies ``iagent_mesh.interfaces.MeshOntologyWriter`` (a ``runtime_checkable``
    Protocol) by matching its method — there is no inheritance here on purpose, the same
    structural-typing posture the read Protocols already use throughout this SDK.

    **EXPERIMENTAL, AS OF v0.9.5.** This is a reference implementation written and conformance-
    tested against the Protocol it satisfies; it has no caller in this fleet yet. The three writer
    Protocols it ships alongside (``MeshGraphWriter``, ``MeshVectorsWriter``, ``MeshOntologyWriter``
    itself) are stable contracts — this class is one implementation of one of them, not yet proven
    against a live Fuseki outside sandbox measurement. **First caller lands in 0.9.6.** Treat this
    class as a worked example of what satisfying ``MeshOntologyWriter`` looks like, not yet as a
    production dependency.
    """

    def __init__(
        self, *, base_url: str, dataset: str, timeout: float = 10.0,
        auth: Optional[tuple[str, str]] = None,
        service_capabilities: Optional[Mapping[str, str]] = None,
        capability_granted: Optional[Callable[[str, str], bool]] = None,
        record_write: Optional[Callable[[WriteRecord], None]] = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("base_url is empty — a writer with nowhere to post is not a writer")
        if not dataset.strip():
            raise ValueError("dataset is empty")
        parsed = urlsplit(base_url)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError(
                f"base_url={base_url!r} carries userinfo — refused. httpx, and any proxy or "
                f"access log between here and Fuseki, prints the full request URL it handled; "
                f"userinfo embedded there prints the password into every one of those run logs. "
                f"Pass the credential through auth=(username, password) instead, read from your "
                f"own config, never embedded in the URL."
            )
        if auth is not None and (not auth[0].strip() or not auth[1].strip()):
            raise ValueError(
                "auth carries a blank username or password — omit auth (None) for an "
                "unauthenticated Fuseki rather than binding it to nothing"
            )
        caps = dict(service_capabilities or {})
        for op, cap in caps.items():
            if op not in _SERVICE_OPENABLE:
                raise ValueError(
                    f"service_capabilities key {op!r} is not one of {_SERVICE_OPENABLE} — "
                    f"upsert cannot be opened to a service"
                )
            if not isinstance(cap, str) or not cap.strip():
                raise ValueError(f"service_capabilities[{op!r}] is blank")
        self._service_capabilities = caps
        self._capability_granted = capability_granted
        self._record_write = record_write
        self._update_url = f"{base_url.rstrip('/')}/{dataset}/update"
        self._timeout = timeout
        self._auth = httpx.BasicAuth(*auth) if auth is not None else None

    def upsert(
        self, initiator: Initiator, *, graph: str, iri: str, triples: Sequence[str]
    ) -> MeshWriteResult:
        try:
            initiator.require_person_or_delegate("ontology.upsert")
        except ServiceIdentityRefused as exc:
            return MeshWriteResult.refused(str(exc))

        graph_problem = _reject_unsafe_iri_ref("graph", graph)
        if graph_problem is not None:
            return MeshWriteResult.refused(
                f"{graph_problem} — upsert() refuses an unscoped or malformed write rather than "
                f"defaulting to Jena's default graph, which is the exact defect this class "
                f"exists to make structurally impossible"
            )
        iri_problem = _reject_unsafe_iri_ref("iri", iri)
        if iri_problem is not None:
            return MeshWriteResult.refused(iri_problem)
        if not triples:
            return MeshWriteResult.refused(
                "no triples supplied — an upsert with nothing to insert is a delete wearing "
                "another name; this method does not perform deletes on its own"
            )

        sparql = (
            f"DELETE WHERE {{ GRAPH <{graph}> {{ <{iri}> ?mesh_p ?mesh_o }} }} ;\n"
            f"INSERT DATA {{ GRAPH <{graph}> {{ {' '.join(triples)} }} }}"
        )

        return self._post_update(sparql)

    def append(
        self, initiator: Initiator, *, graph: str, iri: str, triples: Sequence[str]
    ) -> MeshWriteResult:
        op = "ontology.append"
        problem = self._check_input(op, graph, iri)
        if problem is None and not triples:
            problem = f"{op}: no triples supplied — nothing to insert"
        if problem is None:
            shape = check_triple_shape(iri, triples)
            problem = f"{op}: {shape}" if shape else None
        if problem is not None:
            return MeshWriteResult.refused(problem)
        refused = self._admit(initiator, op, graph, iri)
        if refused is not None:
            return refused
        sparql = f"INSERT DATA {{ GRAPH <{graph}> {{ {' '.join(triples)} }} }}"
        return self._post_update(sparql)

    def replace_properties(
        self, initiator: Initiator, *, graph: str, iri: str,
        predicates: Sequence[str], triples: Sequence[str],
    ) -> MeshWriteResult:
        op = "ontology.replace_properties"
        problem = self._check_input(op, graph, iri)
        if problem is None and not predicates:
            problem = f"{op}: no predicates supplied — nothing to replace"
        if problem is None:
            for p in predicates:
                bad = _reject_unsafe_iri_ref("predicate", p)
                if bad is not None:
                    problem = f"{op}: {bad}"
                    break
        if problem is None and not triples:
            problem = f"{op}: no triples supplied — a replace with nothing to insert is a delete"
        if problem is None:
            shape = check_triple_shape(iri, triples, predicates)
            problem = f"{op}: {shape}" if shape else None
        if problem is not None:
            return MeshWriteResult.refused(problem)
        refused = self._admit(initiator, op, graph, iri)
        if refused is not None:
            return refused
        deletes = "".join(
            f"DELETE WHERE {{ GRAPH <{graph}> {{ <{iri}> <{p}> ?mesh_o{n} }} }} ;\n"
            for n, p in enumerate(predicates)
        )
        sparql = deletes + f"INSERT DATA {{ GRAPH <{graph}> {{ {' '.join(triples)} }} }}"
        return self._post_update(sparql)

    @staticmethod
    def _check_input(op: str, graph: str, iri: str) -> str | None:
        graph_problem = _reject_unsafe_iri_ref("graph", graph)
        if graph_problem is not None:
            return (
                f"{op}: {graph_problem} — refusing an unscoped or malformed write rather than "
                f"defaulting to Jena's default graph"
            )
        iri_problem = _reject_unsafe_iri_ref("iri", iri)
        if iri_problem is not None:
            return f"{op}: {iri_problem}"
        return None

    def _admit(
        self, initiator: Initiator, op: str, graph: str, iri: str
    ) -> MeshWriteResult | None:
        """The identity rule for ``append`` and ``replace_properties``. ``None`` means admitted,
        and the write has already been passed to the record sink; otherwise the refusal."""
        # An ALLOWLIST, as in ``Initiator.require_person``: person and delegate are admitted by
        # name, a service only through the capability path, and any other kind (one a later
        # release adds, or one built with ``model_construct``) is refused, never admitted by
        # default. gov, 2026-12-18.
        if initiator.kind not in ("person", "delegate", "service"):
            return MeshWriteResult.refused(
                f"{op} refused for initiator {initiator.subject!r}: kind {initiator.kind!r} is "
                f"not person, delegate or service"
            )
        capability: Optional[str] = None
        if initiator.kind == "service":
            capability = self._service_capabilities.get(op)
            if capability is None:
                return MeshWriteResult.refused(
                    f"{op} refused for service {initiator.subject!r}: no capability is "
                    f"configured for {op}"
                )
            if self._capability_granted is None:
                return MeshWriteResult.refused(
                    f"{op} refused for service {initiator.subject!r}: no decider is configured "
                    f"to grant capability {capability!r}"
                )
            identity = initiator.authz_id or initiator.subject
            try:
                granted = self._capability_granted(identity, capability)
            except Exception as exc:  # fail closed
                return MeshWriteResult.refused(
                    f"{op} refused for service {initiator.subject!r}: the decider raised "
                    f"{type(exc).__name__} checking capability {capability!r}"
                )
            if granted is not True:
                return MeshWriteResult.refused(
                    f"{op} refused for service {initiator.subject!r}: capability "
                    f"{capability!r} is not granted"
                )
            if self._record_write is None:
                return MeshWriteResult.refused(
                    f"{op} refused for service {initiator.subject!r}: no record sink is "
                    f"configured, so capability {capability!r} cannot be recorded"
                )
        if self._record_write is not None:
            try:
                self._record_write(WriteRecord(
                    subject=initiator.subject, kind=initiator.kind, operation=op,
                    graph=graph, iri=iri, capability=capability,
                    on_behalf_of=initiator.on_behalf_of,
                ))
            except Exception as exc:
                return MeshWriteResult.refused(
                    f"{op} refused: the record sink raised {type(exc).__name__}, and a write "
                    f"is never made unrecorded"
                )
        return None

    def _post_update(self, sparql: str) -> MeshWriteResult:
        try:
            response = httpx.post(
                self._update_url, data={"update": sparql}, timeout=self._timeout,
                auth=self._auth,
            )
        except httpx.RequestError as exc:
            return MeshWriteResult.unreachable(f"could not reach {self._update_url}: {exc}")

        # 502/503/504 are the substrate being unreachable through a proxy, not the update being
        # rejected — the same failed/unreachable split the read side draws, carried over here so
        # an operator sees a deployment problem as a deployment problem, not a query defect.
        if response.status_code in (502, 503, 504):
            return MeshWriteResult.unreachable(
                f"{self._update_url} returned {response.status_code}: {response.text[:500]}"
            )
        # SPARQL 1.1 Protocol: an update succeeds with any 2xx. Fuseki answers 200, but a store or
        # a proxy that answers 204 has made the write, and calling that "failed" sends the caller
        # into a retry. httpx does not follow redirects here, so a 3xx stays failed.
        if not (200 <= response.status_code < 300):
            return MeshWriteResult.failed(
                f"{self._update_url} returned {response.status_code}: {response.text[:500]}"
            )
        return MeshWriteResult.written()
