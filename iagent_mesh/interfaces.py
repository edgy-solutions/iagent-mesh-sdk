"""The mesh has one client: named operations that carry the caller and record what they read.

An engine sees the substrate through these Protocols and never through a query language or a
connection string. This is ADR-0049's bypass rule generalised from *"do not read the graph
directly"* to **"do not hold a driver at all"** — and it is ``run_any_graph`` for stores: a
Cypher or SPARQL slot is arbitrary code in a query's clothes.

── THE SDK OWNS INTERFACES AND IMPORTS NO IMPLEMENTATION AND NO DRIVER ─────────────────────
Nothing here imports ``neo4j``, ``weaviate-client``, ``rdflib`` or ``httpx``. A Protocol that
imported its implementation would make the dependency real however the module is named — R-038's
rule, and there is a seal asserting it rather than a comment claiming it.

**Enforcement of the ban is NOT here and is not a name list.** Three findings drove that and each
defeats a name-based instrument on its own — *the import name is not the capability* (``rdflib``
parses local Turtle and is not a driver), *the pyproject is not the import*
(``agent_fleet/utils/`` has no pyproject and three engines import it), and *the import is not the
connection* (Jena is reached by raw ``httpx``; Weaviate by ``urllib.request``, which ships with
Python and can never be banned). Those three stand: a name list cannot enforce this ban.

⚠ **WHAT ENFORCES IT TODAY IS NOT WHAT THIS DOCSTRING USED TO CLAIM.** It said *"It is a
NetworkPolicy"* — present tense, a control that **does not exist**. Measured 2026-09-16: the chart
carries no NetworkPolicy template and the string appears nowhere in it. That is the same absent
control the allowlist seal cited, and a docstring asserting enforcement that is not deployed is
worse than one that asserts nothing: an implementer reads this file and concludes the perimeter
holds, so the claim **removes** the scrutiny the gap needs.

The honest statement:

- a NetworkPolicy is the INTENDED enforcement — a pod that cannot route to the store cannot
  reach it whatever it imports, which is the only instrument the three findings do not defeat;
- **none exists as of 2026-09-16**;
- until one does, the ban rests on the **substrate-address lint** and the **import seal** — both
  real, both weaker than a route-level control, and neither reaching the ``urllib.request`` case
  the third finding names;
- the gap is carried as a **strict xfail**, so the day the policy lands that arm goes XPASS and
  **forces this paragraph to be rewritten** rather than leaving a stale denial behind a shipped
  control.

── THE OPERATIONS ARE DERIVED, NOT DESIGNED ────────────────────────────────────────────────
Every method below comes from the engine-o read inventory — a census of what direct substrate
accesses were TRYING TO DO, not a table of what an interface ought to offer. The inventory's own
count is the authority: nine Neo4j reads and **zero Neo4j writes**, two Weaviate searches and one
existence probe, five Jena operations of which one is the executor rather than an operation on it.

── THREE PROPERTIES EVERY INTERFACE SHARES ─────────────────────────────────────────────────
1. **Identity is an argument.** Every operation takes the :class:`Initiator`. A service identity
   is refused at the boundary.
2. **Every read records what was read** — the dataset URN, the graph IRIs, the collection —
   from the abstraction, not from an engine remembering to.
3. **Named operations only.** New capability is a new operation with a manifest and a seal, the
   same discipline as a verb, never a wider query surface.

Only the first is checkable offline. The second needs a real write and lives in the live arm.
"""

from __future__ import annotations

import re
from datetime import datetime
from types import MappingProxyType
from typing import (
    Literal,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    Union,
    runtime_checkable,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from .results import MeshResult
from .write_results import MeshWriteResult

__all__ = [
    "Initiator",
    "ServiceIdentityRefused",
    "DelegateIdentityRefused",
    "MESH_GRAPH_SERVICE_READS",
    "LABEL_NAME_PATTERN",
    "MeshGraph",
    "MeshOntology",
    "ResolveInstanceRequest",
    "MeshVectors",
    "VectorField",
    "MeshArtifacts",
    "DataRef",
    "MeshData",
    "MeshCatalogue",
    "MESH_COLLECTION_META",
    "CollectionMarker",
    "CorruptCollectionMarker",
    "collection_marker",
    "read_collection_marker",
    "marker_predates_collection",
    "marker_is_stale",  # DEPRECATED alias; removed once in-fleet callers move
    "MARKER_ASSERTS",
    "MARKER_DOES_NOT_ASSERT",
    "Embedder",
    "EdgeIdentity",
    "EdgeIdentityFilter",
    "RecordValue",
    "TargetPropertyValue",
    "RECORD_RESERVED_PROPERTIES",
    "RecordLink",
    "NodeMatch",
    "MeshGraphWriter",
    "MeshVectorsWriter",
    "PayloadValue",
    "MeshOntologyWriter",
    "EntityIdentity",
    "EntityFields",
    "EntityContent",
    "RedactionRecord",
    "ExplorePage",
    "EXPLORE_OPERATIONS",
    "MeshGraphExplore",
    "CursorRefused",
    "ClosureStep",
    "NeighbourCheck",
    "RoutePage",
    "CountedPage",
    "ROUTE_READ_OPERATIONS",
    "MeshGraphRouteReads",
]


class ServiceIdentityRefused(PermissionError):
    """A service identity reached an operation that requires an initiator.

    Not a generic authz error on purpose: this names the ONE condition, so a caller reading the
    raise learns the rule rather than that something was denied.
    """


class DelegateIdentityRefused(PermissionError):
    """A delegate identity reached an operation that requires a person.

    A delegate acts under ITS OWN grants — ``Initiator.on_behalf_of`` names who it is
    accountable to, and is never a gate input (see the field's docstring). This names the
    boundary the same way ``ServiceIdentityRefused`` names its own, rather than making a caller
    catch the older exception and wonder whether "service" now means both.
    """


class CursorRefused(PermissionError):
    """A continuation cursor was not issued to this initiator for this exact query, or was altered.

    Raised by :class:`MeshGraphRouteReads` (G5). The message names the operation, as the identity
    refusals do. It says nothing about who the cursor was issued to or what query it was for.
    """


class Initiator(BaseModel):
    """Who is asking. Carried, never parsed.

    **``kind`` IS DECLARED, NOT SNIFFED, and that is load-bearing.** The rule is "a service
    identity is refused at the boundary", and the obvious implementation — inspect the subject
    for a ``svc:`` prefix or a ``service-account-`` shape — would violate the older and stronger
    rule that **identity is carried opaque and nothing parses its format**. Subject spellings
    differ per deployment (an email in one, an employee id in another, a Keycloak service-account
    name in a third); a parser that works in sandbox mislabels at work, and it mislabels
    SILENTLY because both readings produce a plausible identity.

    So the classification comes from the token's claims at the edge that minted it, and travels
    here as a declared field. ``subject`` is an opaque string this SDK never interprets.

    **NOT A CONTRADICTION WITH THE GRANT RAIL, and this is where the next person will look.**
    The policy validator DOES refuse a ``svc:`` prefix in a disclosure grant, and that is a
    different thing: there the spelling is OURS — a declaration's format on the git rail, written
    by us, reviewed by us, and therefore ours to constrain. Here the subject arrives from a token
    minted elsewhere, and constraining ITS format is asserting a fact about someone else's issuer.
    **Same-looking rule, opposite direction of authority.** Conflating them is how the prefix
    check gets re-implemented on the wrong side.

    **``"delegate"`` (added 2026-09-27) is a THIRD kind, not a spelling of ``"service"``.** It is
    a non-human session (a lane worktree, a scheduled job run under someone's authority) acting
    under its OWN entitlements — distinct from a deployed service, which has none it can be asked
    about, and from a person, whose grants it must not silently inherit. ``on_behalf_of`` carries
    who it is accountable to; that field is provenance, never a gate input, for the same reason
    ``authz_id`` and a provenance actor are kept as separate fields elsewhere in this system.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: str
    """The authorization identity, opaque. Whatever claim the deployment keys on."""

    kind: Literal["person", "service", "delegate"]

    on_behalf_of: Optional[str] = None
    """Who a DELEGATE is accountable to. Opaque, same discipline as ``subject`` — never parsed.

    **PROVENANCE, NOT A GATE INPUT.** No guard in this SDK reads it, and none should: a delegate's
    admission is decided by its OWN grants (``subject``), and letting ``on_behalf_of`` change an
    authorization outcome would be the authz-subject/provenance-actor collapse this field exists
    to avoid — attribution and permission are different questions that happen to share a value.

    Required, non-blank, when ``kind == "delegate"`` — a delegate with nobody accountable is a
    service wearing a different label. Refused (must be ``None``) otherwise: setting it on a
    person or a service asserts a relationship neither kind declares.
    """

    authz_id: Optional[str] = None
    """A second opaque identity claim, present only when the deployment's authorization decider
    keys on a DIFFERENT claim than ``subject`` does. **ADDED 2026-10-10, answering invincible-
    agent/lane/01's 2026-10-08 packet**: their ``GatewayArtifacts`` reader checks ownership against
    the JWT ``sub`` (``subject`` here) but resolves its delegate map against ``authz_id`` — two
    claims off the same token, read for two different purposes, and until now ``Initiator`` could
    only carry one of them, which is why that reader had grown its own extra kwarg instead.

    **SAME DISCIPLINE AS ``subject`` — opaque, never parsed, and this is still ``authz_id`` kept
    distinct from a provenance actor**, not a new kind of field. Nothing in this SDK reads it as a
    gate input on its own; a conforming decider that needs it reads it directly off this object the
    same way it already reads ``subject``. Unconstrained by ``kind`` deliberately: unlike
    ``on_behalf_of``, no proposal yet says which kinds require or forbid it, and inventing that
    constraint here would be this SDK answering a question lane/01 did not ask.
    """

    @field_validator("subject")
    @classmethod
    def _subject_is_present(cls, v: str) -> str:
        if not v.strip():
            raise ValueError(
                "initiator subject is empty — an anonymous read is not a read with a missing "
                "name, it is a read nobody can be held to"
            )
        return v

    @field_validator("authz_id")
    @classmethod
    def _authz_id_is_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError(
                "initiator authz_id='' — omit the field (None) to mean 'this deployment has no "
                "second claim', rather than binding it to an empty one"
            )
        return v

    @model_validator(mode="after")
    def _on_behalf_of_matches_kind(self) -> "Initiator":
        if self.kind == "delegate":
            if self.on_behalf_of is None or not self.on_behalf_of.strip():
                raise ValueError(
                    "a delegate initiator must name who it acts for in on_behalf_of — a "
                    "delegate with nobody accountable is a service under another name"
                )
        elif self.on_behalf_of is not None:
            raise ValueError(
                f"on_behalf_of is set ({self.on_behalf_of!r}) but kind={self.kind!r} is not "
                "'delegate' — the field exists only to name who a delegate acts for, and "
                "setting it on a person or a service asserts a relationship that kind never "
                "declared"
            )
        return self

    def require_person(self, operation: str) -> "Initiator":
        """Refuse anything that is not a person, naming the operation. The boundary check, one call.

        **AN ALLOWLIST, NOT A DENYLIST — ruled 2026-09-27, the day ``kind`` grew a third value.**
        The old body read ``if self.kind == "service": raise`` — a comparison that ADMITS
        anything it does not name. Widening ``kind`` to add ``"delegate"`` without touching that
        line would have let a delegate straight through every operation this check exists to
        gate, silently, which is the one failure a boundary check must never have. ``kind !=
        "person"`` cannot make that mistake again: a fourth kind, whenever one is declared, is
        refused by construction rather than by whoever remembers to update every call site.

        The same comparison was copied into the fleet twice (``ontology_service/mesh_graph.py``,
        ``mesh_vectors.py``) — this is the shared import those two copies should become, so the
        allowlist is written once rather than kept in sync by hand three times.
        """
        if self.kind == "person":
            return self
        if self.kind == "delegate":
            raise DelegateIdentityRefused(
                f"{operation} requires a person and received a delegate identity "
                f"({self.subject!r}, acting for {self.on_behalf_of!r}). A delegate's own grants "
                "govern what it may invoke; this operation is not one of them."
            )
        raise ServiceIdentityRefused(
            f"{operation} requires an initiator and received a service identity "
            f"({self.subject!r}). A read attributed to a service records provenance no "
            f"person can be asked about."
        )

    def require_person_or_delegate(self, operation: str) -> "Initiator":
        """Refuse a bare service; admit a person or a delegate. THE WRITE BOUNDARY, ruled
        2026-09-27 alongside ``kind`` growing its third value — a WIDER allowlist than
        :meth:`require_person`, not a replacement for it.

        Reads keep the narrower gate: `require_person` stays person-only, unchanged. Writes admit
        a delegate too, because the shape ``"delegate"`` was added FOR — a lane worktree, a
        scheduled job run under someone's own authority — legitimately writes on its own
        entitlements. What it may never do is inherit a person's grants silently, and it does
        not: a delegate is admitted here on its OWN ``subject``, exactly as a person is, and
        ``on_behalf_of`` is recorded, never consulted — the same PROVENANCE-NOT-A-GATE-INPUT
        discipline the field's own docstring states, now exercised at a real boundary instead of
        only declared at one.

        A bare SERVICE is refused for the same reason it is refused on the read side, with MORE
        force rather than less: a write attributed to a service records a state change nobody can
        be asked about, where a read attributed to one only records a query nobody can be asked
        about.

        No new exception for "delegate refused" — there is nothing left for a delegate to be
        refused FOR at this boundary. The line this method draws is person-or-delegate versus
        service, so a delegate never reaches the branch that would raise
        ``DelegateIdentityRefused``; that exception stays scoped to `require_person`, where a
        delegate genuinely is the refused case.
        """
        if self.kind in ("person", "delegate"):
            return self
        raise ServiceIdentityRefused(
            f"{operation} requires a person or a delegate and received a service identity "
            f"({self.subject!r}). A write attributed to a service records a state change no "
            f"person can be asked about."
        )

    def require_person_or_service(self, operation: str) -> "Initiator":
        """Admit a person or a service; refuse a delegate. THE SCHEMA-READ BOUNDARY, ruled
        2026-12-18 by the architect.

        It applies ONLY to schema reads whose answer does not depend on who asks: the
        ``MeshGraph`` reads named in :data:`MESH_GRAPH_SERVICE_READS`. They read
        ``OntologyClass`` nodes and the verb edges between them, never instance data. The
        service-identity callers fill process-wide caches that every caller shares, so a person
        argument there would be decorative.

        It is NOT a write boundary. Writes stay :meth:`require_person_or_delegate`, which refuses
        a service; every other read stays :meth:`require_person`.

        A delegate is refused because it acts under its OWN grants. The ruling admits a service
        only because a schema read is person-independent; that is no reason to let a delegate
        in, whose grants govern what it may invoke and do not include a schema read.

        An ALLOWLIST, as :meth:`require_person` is: an unknown kind (the ``Literal`` refuses one
        today) is refused by construction, never admitted by a fall-through.
        """
        if self.kind in ("person", "service"):
            return self
        if self.kind == "delegate":
            raise DelegateIdentityRefused(
                f"{operation} is a schema read and received a delegate identity "
                f"({self.subject!r}, acting for {self.on_behalf_of!r}). A delegate's own grants "
                "govern what it may invoke; a schema read is not among them."
            )
        raise ServiceIdentityRefused(
            f"{operation} received an identity of unknown kind {self.kind!r} "
            f"({self.subject!r}); only a person or a service may make a schema read."
        )


#: The MeshGraph reads that admit a service identity: schema reads only, ruled 2026-12-18.
#: Each answers from OntologyClass nodes and the verb edges between them, never from instance
#: data, so the answer does not depend on who asks. Every other MeshGraph read is person-only.
#: ``classes_named`` was admitted on the architect's order of 2026-12-22, as a schema read: it
#: matches class nodes only and never returns instance data. That makes eight.
MESH_GRAPH_SERVICE_READS: tuple[str, ...] = (
    "registry", "providers_for", "classes_with_a_verb", "ancestors",
    "ancestors_batch", "not_offered", "labels_for", "classes_named",
)


#: What a label must match in full: an identifier, which a store can name without quoting.
#: Added 2026-12-28 for a :class:`NodeMatch` label, and used by :meth:`MeshGraph.shape` and
#: :meth:`MeshGraph.labels_of` for theirs.
LABEL_NAME_PATTERN = r"[A-Za-z_][A-Za-z0-9_]*"


# ── the three interfaces ─────────────────────────────────────────────────────────────────


@runtime_checkable
class MeshGraph(Protocol):
    """Named reads over the property graph. **READ-ONLY, and that is ruled, not an omission.**

    The inventory found **zero Neo4j writes** in engine-o — the engine that holds the driver —
    because the writer is the registrar and state writes go through the mesh writer with
    ``DERIVED_FROM``. A write half added "for symmetry" would mint a surface whose only caller
    does not exist, which is ``run_any_graph`` reasoning applied to shape rather than to
    arbitrariness.

    **WHO MAY CALL, ruled 2026-12-18.** The eight schema reads named in
    :data:`MESH_GRAPH_SERVICE_READS` call :meth:`Initiator.require_person_or_service`: a person
    or a service may make them, a delegate is refused. Their answer does not depend on who
    asks. Every other read here calls :meth:`Initiator.require_person`.
    """

    #: This interface answers one way, so its results carry no mode. Declared rather than
    #: omitted: a consumer can tell "no mode exists here" from "the implementation forgot".
    MODES: tuple[str, ...] = ()

    def registry(self, initiator: Initiator) -> MeshResult:
        """Which personas and domains are active.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).
        """

    def providers_for(self, initiator: Initiator, verb: str) -> MeshResult:
        """Engines registered as providers of ``verb``.

        THREE STATES, OF WHICH ONLY TWO ARE CACHEABLE: registered, none-registered (a checked
        answer) and unknown. **``unreachable`` must never be cached** — one blip would silence
        enumeration for a whole TTL, which is how a failed lookup came to render as "no provider
        is registered".

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).

        **ROW SHAPE:**

        | field | meaning |
        |---|---|
        | ``endpoint_url`` | where the provider is called |
        | ``provider`` | the registering engine |
        | ``timeout_s`` | its declared timeout, or ``None`` |
        | ``domains`` | the domains it is scoped to; empty means domain-agnostic |
        | ``id_namespaces`` | the identifier namespaces it resolves, or ``None`` when it declared none. **Added 2026-12-18.** The instance-resolver discovery reads it |
        """

    def classes_with_a_verb(
        self, initiator: Initiator, domains: Sequence[str], *, include_referents: bool = False
    ) -> MeshResult:
        """Classes carrying a verb in these domains — the productive-option gate.

        ITS CALLER DEGRADES OPEN, DELIBERATELY: an empty means *do not filter*, because failing
        closed empties the candidate pool and takes routing down globally. That disposition is
        the CALLER'S and is written at the call site — this operation still reports ``failed``
        honestly. An exemption from the result type would hide the one decision worth showing.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).
        """

    def data_assets_for(self, initiator: Initiator, iri: str) -> MeshResult:
        """Physical dataset URNs behind an ontology IRI."""

    def edge(self, initiator: Initiator, subject: str, verb: str) -> MeshResult:
        """Resolve one predicate edge, cheapest by cost class."""

    def path(
        self, initiator: Initiator, start: str, end: str, *, cost_classes: Sequence[str]
    ) -> MeshResult:
        """Shortest composition from ``start`` to ``end`` within the allowed cost classes."""

    def operable_subjects(self, initiator: Initiator, domain: str) -> MeshResult:
        """Classes carrying at least one registered verb, domain-scoped and visibility-filtered.

        Filtered for THIS initiator — which is why identity is an argument rather than ambient.
        """

    def verbs_for(self, initiator: Initiator, subject: str, *, max_hops: int) -> MeshResult:
        """Predicates that can operate on ``subject``, walking the ancestor chain.

        **ROW SHAPE WIDENED, 2026-10-02** — closing the gap ia-74 routed: "the Protocol declares
        no row shape... it returns 4 fields, the route returns 14." The richer row
        (``ontology_service``'s ``/find_compatible_verbs`` — "the route") is now this method's
        declared shape, not a narrower one some implementations happen to answer with:

        | field | meaning |
        |---|---|
        | ``verb_iri`` | the predicate's full IRI |
        | ``verb_local`` | the predicate's local name. **Renamed from this SDK's prior ``verb_type``** — one fact, one name; an implementation widening to this shape renames the field, it does not carry both |
        | ``input_uri`` | the class this verb's input must satisfy |
        | ``output_uri`` | the class this verb's output satisfies |
        | ``endpoint_url`` | where the verb is registered to be called, or ``None`` |
        | ``owner_persona`` | the persona that registered it, or ``None`` |
        | ``domains`` | the domains it is scoped to; empty means domain-agnostic |
        | ``cost_class`` | its registered cost class, or ``None`` |
        | ``requires_human_approval`` | declared at registration, never inferred |
        | ``hops`` | ancestor-chain distance from ``subject`` to the class that admitted this verb, or ``None`` for a LEG-3 row (``compatibility == "universal"``): no ancestor walk admitted it, so it has no distance. Never ``0`` and never a sentinel |
        | ``compatibility`` | which rule admitted it — ``"subject"`` (LEG 1: operates on ``subject`` directly), ``"referent"`` (LEG 2: a required-slot referent covers ``subject``'s ancestor chain, not ``subject`` itself), or ``"universal"`` (LEG 3: the verb's required-slot referent is flagged universal — admitted regardless of ``subject``'s ancestor chain). No other value is produced |
        | ``slots`` | the verb's declared slot requirements, as the JSON string the route already carries them in — not decoded here |
        | ``arity`` | declared input cardinality (``"single"``/``"set"``/``"any"``), or ``None`` |
        | ``required_args`` | declared argument keys the verb cannot run without; empty means unconstrained |

        **Scope of this widening, 2026-12-12 — LEGs 2 and 3 land:** ``verbs_for`` now answers all
        three legs ia-74 named: LEG 1 (coverage — the ancestor-chain walk, unchanged), LEG 2 (a
        verb admitted because a *referent* slot covers ``subject``'s ancestor chain, not
        ``subject`` itself), and LEG 3 (the universal referent set, every subject's
        ``mesh:explain``). The signature does not move — no new parameter for either leg, same as
        the row-shape widening before it. This closes the gap the 2026-10-02 widening named as
        future, unscoped work: ia-74's own measurement (LEG 2 adding verbs on 4 of 1070 subjects;
        LEG 3 then judged dead by construction for a service identity) answered the row's shape,
        not the walk's reach — this ruling answers the reach.

        ``MeshGraph`` now has identity arms (:func:`iagent_mesh.conformance.check_offline` with
        ``service_admitted``, and ``check_mesh_graph_service_read_reveals_no_instance``), but
        still no arm for row shape or result content, for this method or any other read.
        Widening the row shape does not open one; that is a separate, larger undertaking this
        order does not ask for.
        """

    def ancestors(self, initiator: Initiator, iri: str, *, max_hops: int) -> MeshResult:
        """The ``subClassOf`` chain.

        REFUSES RATHER THAN DEGRADING: a failed ancestor walk silently narrows verb
        compatibility and returns classification to pre-ADR-0018 behaviour, and a degraded answer
        there is indistinguishable from a considered one.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).
        """

    def ancestors_batch(
        self, initiator: Initiator, iris: Sequence[str], *, max_hops: int
    ) -> MeshResult:
        """The ``subClassOf`` chain for many IRIs in one read.

        Rows are ``{"iri": str, "chain": list[str]}``. ``chain`` is the class itself first, then
        its ancestors up to ``max_hops``. An IRI that is not an ``OntologyClass`` yields no row;
        it is never echoed back, so an instance IRI passed in is never revealed. An empty
        ``iris`` is a ``ValueError`` raised before any read: a caller bug, not an empty answer.

        REFUSES RATHER THAN DEGRADING, as :meth:`ancestors` does. Its caller is the ontology
        service's ``_read_class_chains``, one query per response.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).
        """

    def not_offered(self, initiator: Initiator) -> MeshResult:
        """The verb IRIs registered with ``offered = false``. Rows are ``{"verb_iri": str}``.

        ``empty`` means checked and nothing is withheld. ``failed`` or ``unreachable`` means
        unread, and the caller then offers everything. That disposition belongs to the caller,
        as with :meth:`classes_with_a_verb`. Its caller is ``ontology_service/not_offered.py``.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).
        """

    def labels_for(self, initiator: Initiator, uris: Sequence[str]) -> MeshResult:
        """Labels of ``OntologyClass`` nodes. Rows are ``{"uri": str, "label": str}``.

        A URI that is not a class, or a class with no label, yields no row. It is never echoed
        back, so an instance URI passed in is never revealed. An empty ``uris`` is a
        ``ValueError`` raised before any read. Its caller is the ontology service's
        input-declared label read.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`).
        """

    def class_edges(
        self,
        initiator: Initiator,
        uris: Sequence[str],
        *,
        ancestors_of: Optional[str] = None,
        max_hops: int = 8,
    ) -> MeshResult:
        """The class map's nodes and edges in one read.

        Person only: ``initiator.require_person("graph.class_edges")``. It is not in
        ``MESH_GRAPH_SERVICE_READS``; widening that list of eight needs a ruling.

        Rows are dicts, each with a ``kind``:

        - ``{"kind": "node", "uri": str, "labels": list[str]}`` for every ``OntologyClass`` among
          ``uris``, for ``ancestors_of`` if it is a class, and for every class the ancestor walk
          reaches. A class with no edges, and a subject with no parents, still get a node row.
          ``labels`` are the node's store labels, sorted.
        - ``{"kind": "edge", "source": str, "target": str, "relationship": str}`` for every edge
          between a class in ``uris`` and an ``OntologyClass`` neighbour, in either direction and
          of any relationship type (``source`` and ``target`` give the direction), and for every
          ``subClassOf`` edge on every path of the walk from ``ancestors_of`` up to ``max_hops``.
          A class with two parents keeps both edges.

        A neighbour outside ``uris`` gets no node row; it appears only by uri in an edge row.
        Node rows come first, sorted by uri, then edge rows, sorted by (source, target,
        relationship). A node appears once per uri and an edge once per (source, target,
        relationship).

        A uri in ``uris``, or ``ancestors_of``, that is not an ``OntologyClass`` yields no row,
        and an edge to a non-class neighbour is not returned. So an instance URI passed in is
        never revealed, as with :meth:`labels_for`.

        This read applies no per-class view gate. A caller that shows the rows to a person
        applies its own.

        This read never cuts: every row it finds is returned, with no row limit and no
        truncation, because a missing node row would read as "this class is gone".

        ``ValueError``, raised before any read: empty ``uris``; a bare ``str`` as ``uris``; a
        blank entry in ``uris``; a blank ``ancestors_of``; ``max_hops`` outside 1..8 (a bool is
        refused too).

        REFUSES RATHER THAN DEGRADING, as :meth:`ancestors` does: a partial map presented as the
        live graph is the failure the honesty contract exists to stop.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | at least one row was found | one or more, node rows then edge rows | none |
        | ``empty`` | asked, and nothing in uris or ancestors_of is a class | none | none |
        | ``failed`` | the read was asked and raised | none | required |
        | ``unreachable`` | the store did not answer | none | required |
        """

    def classes_named(self, initiator: Initiator, names: Sequence[str]) -> MeshResult:
        """Does a class exist by this name? Rows are ``{"name": str, "uris": list[str]}``, one per
        DISTINCT name, in the order the names first appear.

        **The matching rule** (the mesh registrar's own):

        - A name containing ``"://"`` matches a class whose uri equals it, and nothing else.
        - Otherwise, if the name contains ``":"``, it is split at the FIRST colon into ``prefix``
          and ``local``. If both are non-blank it matches a class whose uri equals the name, OR
          whose uri ends with ``"/" + prefix + "#" + local``. The suffix is anchored on ``/``, so
          ``cost:X`` never matches a namespace that merely ends in the letters ``cost``
          (``.../xcost#X``).
        - Otherwise (no colon, or a blank side) it matches by equality only.
        - **Classes only, restricted BEFORE matching.** Only ``OntologyClass`` nodes are
          candidates. An instance whose uri equals the name or ends in the same suffix never
          matches and is never returned.
        - **An unlabelled class matches.** The read is about existence, so a class with no
          ``rdfs:label`` is found, unlike :meth:`labels_for`.

        ``uris`` holds the matching class uris, sorted, without duplicates. ``[]`` means no class
        matches; two or more means the name is ambiguous, and the read returns them all for the
        caller to decide. ``name`` echoes only the caller's own input, so a name that names an
        instance gets ``[]``, exactly as a name that names nothing does.

        **NEVER CUTS:** every name gets its row and every match is in it.

        An empty ``names``, a bare ``str`` or bytes as ``names``, a non-str entry or a blank entry
        is a ``ValueError`` raised before any read, after the identity check.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the store was asked | one row per distinct name, ``{"name", "uris"}``, ``uris`` possibly empty | none |
        | ``failed`` | the store was asked and the query raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |

        There is no ``empty``: absence is an answer, ``uris: []``.

        Admits a service identity and refuses a delegate
        (:meth:`Initiator.require_person_or_service`), admitted on the architect's order of
        2026-12-22 as a schema read: class nodes only, never instance data.
        """

    def is_safety_critical(self, initiator: Initiator, *, mpn: str, domain: str) -> MeshResult:
        """True iff ``mpn`` is safety-critical in ``domain``, per the graph.

        **TYPE NOW, ROUTE LATER — architect ruling, 2026-10-30.** This signature exists so the
        interface surface is complete; it ships with NO implementation and no producer wires it
        yet. The one real decision-maker today is a static, domain-scoped list in
        ``agent_fleet/safety_agent/safety_critical.py`` (``safety_critical(mpn, domain) -> bool``,
        merged PR #125), whose own module docstring already calls itself a placeholder for "the
        graph read (a mesh SDK call)" that replaces it — and whose test
        (``tests/safety/test_the_safety_critical_rule_is_the_only_decision.py``) reds on any
        SECOND implementation of this decision. Porting that static list's body here would BE
        that second implementation, which is exactly what this stub must not do. A concrete
        graph-backed answer waits on a concrete ``MeshGraph`` client (v0.9.13) and an explicit
        producer wiring — until then this method exists to be typed against, not called.
        """

    def shape(
        self, initiator: Initiator, *, within: str, touching: Optional[str] = None
    ) -> MeshResult:
        """Which label sets and links the live graph holds inside the label ``within``.

        **ADDED 2026-12-28, batch 2 of sdk-linux's missing methods.** It replaces the graph
        expert's raw schema reads (``neo4j_expert/graph_schema.py``), which build the prompt's
        picture of the graph.

        Person only: ``initiator.require_person("graph.shape")``.

        **Without ``touching``**, the method answers one row, ``{"labels": ..., "links": ...}``.
        ``labels`` is the sorted tuple of the distinct label sets of the nodes that carry
        ``within``, each set given as a sorted tuple. ``links`` is the sorted tuple of the
        distinct ``(from_labels, verb, to_labels)`` of the links whose two ends both carry
        ``within``. A link with one end outside is not shown.

        **With ``touching``**, only the links with ``touching`` in the label set at either end
        are kept. ``labels`` is then the label sets at the ends of the kept links, together with
        those of every node in ``within`` that carries ``touching``. So a ``touching`` label
        whose nodes no link touches answers ``answered`` with those nodes' label sets and no
        links. It answers ``empty`` only when no node in ``within`` carries it.

        The labels are given as the store holds them, ``within`` included. Leaving out the
        domain label or an import label is the caller's own rule.

        A ``within`` or ``touching`` that does not match :data:`LABEL_NAME_PATTERN` raises
        ``ValueError`` before any read.

        **A TIME LIMIT.** A read of every link in a domain can be slow. An implementation holds
        a limit in seconds, set when it is built (the reads this replaces stop at 30), and
        passes it to the store where the store can stop the read itself. A read that passes it
        answers ``unreachable`` with a detail and never raises, so the caller goes on without a
        picture of the graph instead of hanging.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | a node carries within (and touching, if given) | exactly one row of ``labels`` and ``links`` | none |
        | ``empty`` | no node carries within (and touching, if given) | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked, or the time limit passed | none | required |
        """

    def labels_of(self, initiator: Initiator, *, within: str, uri: str) -> MeshResult:
        """The label sets of the nodes in ``within`` whose ``uri`` property is ``uri``.

        **ADDED 2026-12-28**, with :meth:`shape`, for the same caller: the graph expert reads the
        labels of the question's resolved subject.

        Person only: ``initiator.require_person("graph.labels_of")``. A ``within`` that does not
        match :data:`LABEL_NAME_PATTERN`, or a blank ``uri``, raises ``ValueError`` before any
        read. It keeps the same time limit as :meth:`shape`.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more nodes in within carry that uri | one or more, each ``{"labels": <sorted tuple>}``, one per node | none |
        | ``empty`` | the store was asked and no node in within carries that uri | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked, or the time limit passed | none | required |
        """

    def store_answers(self) -> MeshResult:
        """Does the store itself answer right now? No initiator — this is not a read on anyone's
        behalf, it is a liveness probe of the infrastructure, and what it reports has no person
        attached to it.

        **ASKED FOR BY NAME, 2026-12-11** — ``invincible-agent/lane/sdk``'s packet named it this
        way: "I need one read per protocol that answers 'the store itself answers', with no
        initiator." The live call site it replaces is a bare ``verify_connectivity()`` on the
        Neo4j driver (``ontology_service/main.py``), run uncaught at startup and only kept from
        crashing the process by the caller's own surrounding try/except.

        **NEVER RAISES.** An implementation that lets the underlying driver's own exception
        escape has reinvented exactly the thing this method exists to stop asking every caller
        to guard against. ``outcome`` is ``answered`` (the store responded) or ``unreachable``
        (it did not, for any reason — the implementation catches the driver's own exception and
        reports this instead of propagating it). There is no ``failed``: :meth:`MeshResult.failed`
        is for a query that was asked and raised, and a liveness probe that cannot be asked IS
        the ``unreachable`` case, not a distinct one. There is no ``empty``: this is not a search,
        there is nothing to find zero of.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the store responded | exactly one acknowledgement row, ``{"answers": True}`` | none |
        | ``unreachable`` | it did not, for any reason | none | required |

        **CORRECTED IN 0.9.31.** 0.9.30 said ``rows`` is always ``()``, which :class:`MeshResult`
        refuses on ``answered``: an implementation that followed the text raised on every healthy
        store. The acknowledgement row is there because the type requires a row. It carries no
        information, so a caller reads ``outcome`` and never the row.
        """

    def close(self) -> None:
        """Best-effort shutdown of whatever connection this instance holds. No initiator, no
        result — this is a lifecycle action, not a read, and ``MeshResult`` is for reads.

        **ASKED FOR BY NAME, 2026-12-11**, alongside :meth:`store_answers` — the live call site
        it replaces (``ontology_service/main.py``, app shutdown) is a bare, unguarded
        ``driver.close()`` whose caller checks neither a return value nor an exception.

        **NEVER RAISES, AND SAFE TO CALL MORE THAN ONCE.** Shutdown code that can itself fail is
        a second failure mode layered on the first one being handled; an implementation swallows
        the underlying driver's own close-time exception rather than letting shutdown become
        something a caller must also guard. Calling this on an instance that was never opened,
        or more than once, does nothing, not an error.
        """


@runtime_checkable
class MeshOntology(Protocol):
    """Named reads over the RDF store. **NO WRITE HALF TODAY — the earlier blocker stated here was
    FALSE, corrected 2026-09-27.** Measured by ``doc-tools/lane/7f`` against sandbox Fuseki:
    ``doc-tools/sessions/2026-09-27-report-7f-mesh-jena-update-route-and-writer-inventory.md``.

    **The route works.** ``POST update=<sparql>`` to ``{fusekiUrl}/ds/update`` returns 200
    ("Update succeeded"). Both engine-o (reads a declared ``JENA_UPDATE_ENDPOINT``) and doc-tools
    (concatenates ``{base_url}/{dataset}/update``) already reach the identical address by two
    different, non-derived constructions. **No live code performs an ``endpoint.replace("/sparql",
    "/update")`` substitution** — it was removed 2026-09-14 as a latent hazard, never an observed
    failure (``agent_fleet/ontology_service/substrate_posture.py:91-107``, "DECLARED, NEVER
    DERIVED"). This docstring had restated a removed hazard as a present-tense one, which is a
    worse thing for a docstring to do than say nothing: the next reader spends an evening
    re-measuring a bug that was fixed two weeks earlier.

    **THE GET-404 TRAP, named so nobody re-derives the false conclusion.** ``GET /ds/sparql``
    404s while a *posted* query against that same path returns 200 — Fuseki's query endpoint
    answers POST only. A route-existence check done with GET alone concludes the endpoint is
    absent. That is almost certainly how "no configured endpoint contains ``/sparql``" got written
    down here originally.

    **THE WRITE HALF NOW EXISTS — this paragraph is the second correction the same day forced,
    and it is being made the same way the first one was: named, not left standing.** Ruled
    2026-09-27 on
    ``invincible-agent/sessions/2026-09-27-proposal-from-ca-a-write-half-for-meshgraph-and-meshvectors.md``:
    see :class:`MeshOntologyWriter` below, and :mod:`iagent_mesh.writers.jena` for the reference
    implementation that closes the exact defect this docstring used to describe — doc-tools' own
    Jena writer inserting three of its four SPARQL-emitting plugins into Jena's *default* graph,
    invisible to the mesh resolver, because nothing at the write call forced scoping. The read
    Protocol below is UNCHANGED and stays pure: the write half is a sibling class, never a new
    method here, so this Protocol's own "read-only" framing keeps being true rather than needing
    a third correction later.

    **AMENDED 2026-12-28: three READS joined**, all of them reads: :meth:`construct_where`,
    :meth:`holds_triples` and :meth:`store_answers`. They are batch 2 of sdk-linux's missing
    methods. The rule above was that no write may come here, and none has.
    """

    MODES: tuple[str, ...] = ()

    def ask(self, initiator: Initiator, *, iri: str, graph: Optional[str] = None) -> MeshResult:
        """Does this IRI (optionally within this graph) resolve?

        A boolean question, and it still returns the result type: ``empty`` means *asked, and it
        does not exist*, which is not the same as *could not ask*. Collapsing those is how a
        decision-record write came to be guarded by a check that could not fail.
        """

    def construct(self, initiator: Initiator, *, subject: str, graph: Optional[str] = None) -> MeshResult:
        """A typed subgraph as Turtle, term types intact.

        TYPES INTACT IS THE POINT: the SELECT executor drops them, so a typed read has to be a
        CONSTRUCT and parse rather than a SELECT and guess.
        """

    def construct_where(
        self,
        initiator: Initiator,
        *,
        graphs: Sequence[str],
        of_type: Sequence[str] = (),
        with_predicate: Sequence[str] = (),
    ) -> MeshResult:
        """Every triple, in any of ``graphs``, whose subject has an ``rdf:type`` in ``of_type``
        or carries a predicate in ``with_predicate``, as Turtle with term types intact.

        **ADDED 2026-12-28, batch 2 of sdk-linux's missing methods.** It replaces the rule-set
        CONSTRUCT behind the ontology service's ``/policy_rules``. :meth:`construct` takes one
        subject, but a rule set is every subject of a kind.

        Person or service: ``initiator.require_person_or_service("ontology.construct_where")``.
        A rule set is policy and belongs to no person, and the route's one consumer is a service.
        A delegate is refused.

        **AMENDED 2026-12-31, on saf's ruling: a service reads the rule vocabulary only.** An
        implementation is built with its policy vocabulary, the type and predicate IRIs a service
        may name. In invincible-agent that is the rule type, ``owl:Ontology`` and the change-class
        predicate, which ``/policy_rules`` already takes from config. When the initiator is a
        service, every IRI in ``of_type`` and ``with_predicate`` must be in that vocabulary. Any
        other raises :class:`ServiceIdentityRefused` before the store is asked, because it would
        be a content read with nobody behind it. A person's call is unchanged. The service
        initiator is the calling service as verified, never a name from a request body.

        ``graphs`` are full graph IRIs, as ``graph`` is on :meth:`ask`. The caller turns a domain
        into its graphs. **A subject is selected in the same graph as its triples.** A type or
        predicate in graph A selects the subject's triples in A only. Its triples in graph B come
        back only if B selects it too. Each of these raises ``ValueError`` before
        any read: ``graphs`` empty, ``of_type`` and ``with_predicate`` both empty (which would
        read every triple), any of the three a bare ``str``, or a blank IRI in any of them.

        Rows are Turtle text, the same as :meth:`construct`, and held to the same rule: a typed
        literal stays typed.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more triples are selected | one or more, Turtle text | none |
        | ``empty`` | the store was asked and no triple is selected | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """

    def holds_triples(self, initiator: Initiator, *, graphs: Sequence[str]) -> MeshResult:
        """Does any of ``graphs`` hold any triple?

        **ADDED 2026-12-28**, with :meth:`construct_where`, for the same route. A caller uses it
        to tell a graph that is missing or empty from one that holds no rules of the kind it
        asked for.

        Person or service, the same as :meth:`construct_where`, with the same ``graphs`` and the
        same ``ValueError`` cases. It takes no vocabulary: it tells a service only whether a named
        graph holds a triple (saf, 2026-12-31).

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more of graphs holds a triple | exactly one acknowledgement row, ``{"holds": True}`` | none |
        | ``empty`` | the store was asked and none of graphs holds a triple | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """

    def store_answers(self) -> MeshResult:
        """Does the RDF store itself answer right now? No initiator, the same as
        :meth:`MeshGraph.store_answers` and :meth:`MeshVectors.store_answers`.

        **ADDED 2026-12-28.** The 2026-12-11 request asked for one liveness read per protocol,
        and this one was missing. It replaces the ontology service's start-up ``ASK {}``.

        **IT ASKS THE STORE ITSELF.** A client with a local fallback store (an rdflib graph
        answering when Jena does not) must not answer this from the fallback. A probe that the
        fallback answers says yes every time, and so it can never fail.

        **NEVER RAISES**, for the reason given on :meth:`MeshGraph.store_answers`.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the store responded | exactly one acknowledgement row, ``{"answers": True}`` | none |
        | ``unreachable`` | it did not, for any reason | none | required |
        """


class ResolveInstanceRequest(BaseModel):
    """The wire shape of a ``mesh:resolveInstance`` provider call — generalizes
    invincible-agent/lane/74's PR #38 (commit ``251f4097``, 2026-10-10), which settled these exact
    field names across every call site (``_call_resolver``, ``/resolve``, ``/fill_slots``) after
    gov's origin-at-read report: a provider holding origin-scoped instances cannot gate on a
    caller it was never told, so ``user_email``/``entitled_domains`` now ride on every provider
    POST, empty when the asker named nobody — "no caller" arrives as an explicit value, never as a
    field the provider was not sent.

    THIS MODEL DOES NOT GATE. Same division PR #38 itself draws ("RECEIVED, NOT YET GATED ON"):
    this is the wire shape a resolver receives, not the authorization decision over it — that
    decision is the provider's own, the same way :class:`MeshOntology`'s own read methods carry an
    :class:`Initiator` but enforce nothing about it themselves.

    ``entitled_domains`` is the caller's GRANT, never a ranking signal — PR #38's own distinction
    between ``entitled_domains`` (what the caller may see) and an ``asked_domains``-shaped ranking
    hint that a provider may additionally take, which this model does not carry because ranking is
    per-provider, not a wire-identity concern. ``identifier`` is the only required field: the thing
    being resolved. Empty ``user_email`` and empty ``entitled_domains`` are both legal — they are
    how "no caller" is represented, not a validation failure.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    identifier: str
    query: str = ""
    user_email: str = ""
    entitled_domains: tuple[str, ...] = ()

    @field_validator("identifier")
    @classmethod
    def _identifier_is_present(cls, v: str) -> str:
        if not v.strip():
            raise ValueError(
                "ResolveInstanceRequest.identifier='' — required; this is the thing being "
                "resolved, and a request naming nothing to resolve is not a narrower request, it "
                "is a missing one"
            )
        return v


#: THE MARKER COLLECTION. A carrier that is OURS BY CONSTRUCTION, ruled 2026-09-14 over an
#: encoding in ``description``. Every encoding into a human prose field creates the same three
#: choices and all three are traps: overwrite loses a sentence with nothing red, refuse turns a
#: check into the thing that gets muted, and splice is **a parser over a field that was never a
#: format**. A collection of our own has none of them.
MESH_COLLECTION_META = "MeshCollectionMeta"


class CorruptCollectionMarker(ValueError):
    """OUR marker exists and is not readable. NOT the same as absent: nobody-wrote-one is a gap,
    something-wrote-ours-badly is a failure, and they want opposite behaviours."""


class CollectionMarker(BaseModel):
    """What the writer records about a vector collection, and the reader checks at open."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    collection: str

    model: str
    """**THE SERVED IDENTITY — what the endpoint SAID IT USED, not what we asked for and not a
    constant.** Measured in-cluster: an OpenAI-compatible embeddings response carries
    ``model`` in the same payload as the vector it describes, and the writer already makes that
    call and discards the field one line from where it is needed. Free, provider-neutral, and it
    catches the case NEITHER constant reaches — an endpoint quietly serving something other than
    what was requested.

    ⚠ A CONSEQUENCE WORTH EXPECTING: a collection written while the endpoint was misconfigured
    records the wrong model FAITHFULLY. That marker will disagree with both constants and will
    look like a bug — and it will be the only thing in the system telling the truth about what
    produced those vectors.

    The weaker readings, and why each is refused: a constant records what the code believes; ``LLM_EMBED_MODEL`` overrides the default at
    ``LLM_EMBED_MODEL`` overrides the default at runtime on both sides, so a writer that stamps its
    constant and a reader that compares its constant AGREE WITH EACH OTHER WHILE BOTH DISAGREE
    WITH THE VECTORS ON DISK. The resolved request value is better and still records an
    intention; only the response records an outcome."""

    version: Optional[str] = None
    """The model's version, **ABSENT WHERE NONE IS KNOWN — and absent is a STATE, not a value.**

    There is no version source in the writer's repo today: two constants, a model name and a
    dimension, and the embeddings response is never inspected for one. A DECLARED SENTINEL was
    the obvious alternative and is refused: a sentinel is still a string, ``marker.version ==
    mine.version`` matches it happily, and the contract can say a sentinel match is not evidence
    while the TYPE cannot enforce it. ``Optional`` enforces what prose cannot.

    **A comparison runs only when BOTH sides carry one.** Otherwise the version is reported
    UNVERIFIED — never silently agreed.

    **IF IT IS FILLED IT MUST BE AN IMMUTABLE IDENTITY — A DIGEST, NEVER A TAG.** Measured: the
    embeddings response carries no version at all, and the provider's own tag route returns
    ``nomic-embed-text:latest`` alongside a digest. **``:latest`` is a mutable pointer**; stamping
    it records a name that can point at different content tomorrow, which is the
    green-for-the-wrong-reason this field exists to avoid, wearing a version's clothes.

    **AND A DIGEST CANNOT BE A CONTRACT REQUIREMENT**, because the routes that expose one are
    provider-specific while the fleet configures an OpenAI-compatible base URL. Requiring it
    would bind this SDK to one provider — a worse coupling than the one being removed. So: an
    Ollama-backed writer MAY enrich this field, a LiteLLM-backed writer honestly reports absence,
    and **no implementation is ever forced to invent the field the marker exists to compare.**

    NOT ENFORCED IN CODE, DELIBERATELY: rejecting "a tag" would mean parsing a provider-specific
    string format, which is the same mistake as sniffing an identity's shape. The contract states
    it; a validator that guessed would be wrong in a deployment nobody here has seen."""

    dimension: int
    """THE OBSERVED VECTOR LENGTH, never a constant. Same reasoning as ``model``, and it buys a
    second independent witness: a stored vector's own length is checkable without any marker at
    all, so marker-says-N and vectors-are-N are two facts whose disagreement is detectable."""
    written_by: str
    """WHICH SIDE stamped it — the repo or service, not the asset. On a mismatch the reader's
    question is *which side changed*, and an asset name does not answer it."""

    collection_created_unix_ms: int
    """The collection's creation stamp AS THE WRITER OBSERVED IT — the anti-staleness handle.

    A marker in its own collection OUTLIVES the collection it describes, where a description died
    with it. Recreate `OntologyClass`, re-ingest, and a marker from the old one is a confident
    statement about vectors that no longer exist — a stale record reading exactly like a current
    one, which is the failure this whole mechanism exists to end. This field is what lets a
    reader detect that.
    """

    @field_validator("collection", "model", "written_by")
    @classmethod
    def _present(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("a collection marker needs every field; an empty one cannot "
                             "discriminate and a marker that cannot discriminate is not a marker")
        return v


def collection_marker(*, collection: str, model: str, dimension: int,
                      written_by: str, collection_created_unix_ms: int,
                      version: Optional[str] = None) -> dict:
    """What a WRITER stores, in the SAME ACT that creates the collection.

    **FOLD, NOT HAND-RUN** — the way the prime writes its own run row. A marker written by a
    separate step is a marker that can be forgotten, and a forgotten marker reads as ABSENT while
    the collection is perfectly real.

    ⚠ **A WRITER-SIDE REQUIREMENT THAT MUST BE DECLARED RATHER THAN DISCOVERED: on re-ingest the
    objects' creation times MUST move forward.** The staleness check below has no collection-level
    timestamp to use and proxies it with the oldest object's. If a writer ever PRESERVES the
    original object timestamps through a re-ingest, the proxy stops advancing while the vectors
    change underneath, and **the staleness check is silently defeated** — it keeps passing and
    means nothing.

    One implementation, so the writer and reader cannot diverge by agreeing on a shape separately.
    """
    marker = CollectionMarker(
        collection=collection, model=model, version=version, dimension=dimension,
        written_by=written_by, collection_created_unix_ms=collection_created_unix_ms,
    )
    return marker.model_dump()


def read_collection_marker(raw: Optional[dict]) -> Optional[CollectionMarker]:
    """``None`` means ABSENT — never "matches". A malformed marker RAISES."""
    if raw is None:
        return None
    try:
        return CollectionMarker(**raw)
    except Exception as exc:  # noqa: BLE001
        raise CorruptCollectionMarker(
            f"a {MESH_COLLECTION_META} marker exists and is not readable ({exc}). This is OUR "
            f"record damaged, not an absent one — refusing rather than opening"
        ) from exc


def marker_predates_collection(marker: CollectionMarker,
                               oldest_object_unix_ms: Optional[int]) -> bool:
    """Does this marker predate the collection it claims to describe?

    **NAMED FOR WHAT IT CAN ASSERT.** It was `marker_is_stale`, which names a CONCLUSION
    this predicate cannot reach: `stale` implies the marker is out of date with respect to
    the vectors, and what is actually computed is `absent-or-older-than-the-oldest-object`.
    Those differ exactly when the proxy is defeated, which is today (see below). A caveat
    leaves the wrong inference available and asks every reader to remember the correction;
    narrowing the NAME removes it. **A name is read; a docstring is not.**

    **MEASURED CONSTRAINT: a vector store here exposes NO collection-level creation timestamp** —
    the class schema carries nothing time-like. So the collection's age is proxied by its OLDEST
    OBJECT: a recreated-and-re-ingested collection has all-new objects, so its oldest is newer
    than a marker left behind by the old one.

    **AN EMPTY COLLECTION CANNOT BE DATED, AND THAT IS ABSENT RATHER THAN VALID.** With no object
    there is no proxy, and treating an undatable marker as current is exactly the confident-stale
    reading the field exists to prevent.

    ⚠⚠ **THIS PROXY IS ALREADY DEFEATED IN THE CURRENT FLEET — MEASURED, NOT PREDICTED, AND THIS
    FUNCTION MUST NOT BE RELIED ON UNTIL IT IS REPLACED.** The writer rewrites objects IN PLACE on
    deterministic UUIDs, and the store PRESERVES ``creationTimeUnix`` across a replace. Measured
    2026-09-15: 132 of 132 sampled `Predicate` objects carry an update time later than their
    creation time, the widest gap 81 days. So the oldest object's creation time **does not move
    while the vectors underneath are rewritten** — the proxy stops advancing exactly when it
    matters, and the check keeps passing and means nothing.

    It is shipped in this state DELIBERATELY AND DECLARED RATHER THAN QUIETLY: a known-broken
    check that says so is a gap with an owner; the same check shipped silent is the confident
    green this entire mechanism exists to end. **A conformance run may treat a non-stale verdict
    from this function as UNPROVEN, never as evidence of freshness.**

    THE REPLACEMENT UNDER RULING makes staleness UNREPRESENTABLE rather than detectable: refresh
    the marker in the same act that WRITES VECTORS, not only at creation. Then the code path that
    changes the vectors changes the marker, a marker describing vectors that no longer exist
    cannot be produced, and this function, its timestamp field and the empty-collection edge case
    all disappear together. The alternative — forbidding the writer to preserve creation times —
    abandons deterministic-uuid idempotency to keep an external measurement alive, which is the
    data model serving the instrument.
    """
    if oldest_object_unix_ms is None:
        return True
    return marker.collection_created_unix_ms < oldest_object_unix_ms


def marker_is_stale(marker: CollectionMarker, oldest_object_unix_ms: Optional[int]) -> bool:
    """DEPRECATED — the old name for :func:`marker_predates_collection`. Delegates.

    EXPAND/CONTRACT, NOT A CLEAN RENAME, and the reason is a live consumer: this name is public
    in 0.9.0 and 0.9.1 and another lane is building against it right now. Removing it in the same
    act that introduces the new name would break an importer to fix a wording — a rename needs a
    dual interval, the same rule as a grant key.

    The warning is the point: **a DeprecationWarning is READ AT RUNTIME, where a docstring is
    not.** It names the replacement and why the old name was wrong, so a caller who never opens
    this file still learns that `stale` was asserting more than the check can reach.

    CONTRACT: removed in the release AFTER every in-fleet caller moves. It is an interval, not a
    permanent alias — a permanent one would keep the misleading name readable, which is the whole
    thing the rename exists to stop.
    """
    import warnings

    warnings.warn(
        "marker_is_stale() is deprecated: the name asserts STALENESS, which this predicate "
        "cannot determine — it computes absent-or-older-than-the-oldest-object, and that proxy "
        "is currently defeated by the store preserving creationTimeUnix across a replace. Use "
        "marker_predates_collection(), which is named for what it can assert. FRESHNESS IS NOT "
        "ASSERTED BY THIS CONTRACT (see MARKER_DOES_NOT_ASSERT).",
        DeprecationWarning,
        stacklevel=2,
    )
    return marker_predates_collection(marker, oldest_object_unix_ms)


#: WHAT A MARKER CHECK ESTABLISHES, AS DATA RATHER THAN PROSE.
#:
#: The ruling: freshness is declared OUT OF SCOPE **in the contract**, not implied by a green and
#: not corrected in a docstring. These two tuples are that declaration — a reader (and a test)
#: can ask the contract what it asserts instead of inferring it from the absence of a failure.
#:
#: A passing `check_embedding_contract` means the collection's vectors were written by the model
#: and dimension declared — TWO WITNESSES — and says NOTHING about whether they are current.
MARKER_ASSERTS: tuple = ("model", "dimension")

#: Deliberately NOT asserted. `currency` is here because the only available proxy for it is
#: defeated by the substrate rather than by any choice a writer can make: the store preserves
#: `creationTimeUnix` across a replace-on-deterministic-UUID (measured: 132 of 132 Predicate
#: rows, widest gap 81 days). A property that cannot be established must be named as unasserted,
#: or its absence reads as its presence.
MARKER_DOES_NOT_ASSERT: tuple = ("currency",)


class VectorField(BaseModel):
    """One property a collection declares, as the SDK reports it — vendor-neutral, never a
    vendor SDK's own config object handed through.

    **MOTIVATING GAP, MEASURED:** `weaviate_expert`'s `fetch_weaviate_schema` imports the
    Weaviate client directly, calls `collections.get(name).config.get()`, and walks
    `config.properties` for `prop.name` / `prop.data_type.name` — building exactly this list, by
    hand, through the vendor SDK, so an agent can see which metadata keys `nominate`'s
    `metadata_filters` will accept. That is a provider-shaped read reaching around this
    interface for information `MeshVectors` had no way to give it. `VectorField` is that
    information, named once.

    ``data_type`` IS THE VENDOR'S OWN STRING, NOT A NORMALIZED ENUM. Weaviate's `TEXT` and a
    hypothetical other store's `varchar` describe the same filter shape differently, and
    collapsing them into one vocabulary here would require this SDK to maintain a type mapping
    for every provider it never promised to abstract. `metadata_filters` on `nominate` is already
    untyped (`Mapping[str, object]`) — a caller matching a value against a declared type is
    matching against what the store itself calls it, same as reading the vendor's own schema
    page would show. Normalizing is left to a caller who needs it, with the provider name on
    hand to decide how.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    data_type: str

    @field_validator("name", "data_type")
    @classmethod
    def _present(cls, v: str) -> str:
        if not v:
            raise ValueError("must be non-empty")
        return v


@runtime_checkable
class MeshVectors(Protocol):
    """Semantic lookup within a declared collection and domain.

    **THE EMBEDDING CONTRACT BELONGS TO THE IMPLEMENTATION, AND THE INTERFACE SAYS SO.** The
    vector is computed by the CALLER today — ``embed_query()`` to LiteLLM, handed to Weaviate as
    ``vector=`` — because Weaviate here is dumb storage with no text2vec module on the cluster
    side. So a bare ``nominate(text)`` would be a lie by omission: two implementations handed the
    same text can embed with two different models against one stored index, and nothing in the
    call would say so.

    :attr:`embedding_model` is therefore part of the contract, and conformance asserts an
    implementation verifies it against the collection before searching rather than after.
    """

    #: Declared per-interface, not centrally: a closed enum in the SDK would make every new mode
    #: an SDK release and put the vocabulary somewhere other than the interface that owns it.
    #: Conformance asserts an implementation emits ONLY these.
    MODES: tuple[str, ...] = ("hybrid", "bm25")

    @property
    def embedding_model(self) -> str:
        """The model this implementation embeds with. **Declared here; only PARTLY checkable.**

        ⚠ WHAT THE STORE RECORDS, measured against live Weaviate rather than assumed: both
        collections report ``vectorizer: None``, ``moduleConfig: {}`` and **no property recording
        a model**. The stored vector DIMENSION (768) is the only thing derivable. That follows
        from Weaviate being dumb storage here, but the consequence for this contract is the part
        worth stating: **there is nothing on the collection to compare a model name against.**

        So a conformance arm phrased *"verifies its model against the collection's"* would have
        exactly one way to be satisfied — **the implementation comparing its own constant to its
        own constant, and passing.** Green, vacuous, and indistinguishable from a real check: a
        legal input that makes two behaviours identical, arriving on the arm meant to prevent
        exactly that.

        **ASSERTED AT OPEN, NOT PER QUERY** (ruled 2026-09-14). Open is the one moment both
        sides pass through: a per-query check costs a round trip on every search **and still
        leaves the first WRITE unguarded**, and a write with the wrong model is as much the
        failure as a read. A mismatch at open is a REFUSAL NAMING BOTH.

        **THREE STATES, AND THE THIRD IS THE ONE THAT BITES.** The writer records the model's
        name and version as collection metadata at create-or-first-write; readers land before
        writers, so metadata is ABSENT for a while:

            matching      open
            mismatching   refuse, naming both
            absent        open, and REPORT THE GAP ONCE

        **Absent must never be silently treated as matching** — that is precisely the vacuous
        self-comparison this whole property was rewritten to avoid, and it would arrive looking
        like tolerance. A conformance suite exercising only the matching case cannot tell the
        assertion from its absence.

        Until metadata exists the only thing derivable is the stored DIMENSION, and it catches a
        model swap **only when the dimensions differ**: the fleet's own constant warns that
        vectors stored under an old model *"are not numerically compatible with vectors from a
        new model, even if the dimensions match"*. The silent case is the one that matters and
        the dimension does not reach it.

        **THE WRITER-SIDE HALF IS NOT THIS SDK'S TO MAKE** and is named with its owner: the
        collections are written by the doc-tools sync, readers only read, so no reading-side
        implementation can create what it needs to check against. A known gap with an owner
        rather than a vacuous green.

        *(The one-shared-constant framing was considered and rejected: making the two copies
        agree with each other still leaves nobody agreeing with the vectors already stored.)*
        """

    def nominate(
        self,
        initiator: Initiator,
        *,
        collection: str,
        text: str,
        domains: Sequence[str] = (),
        limit: int = 10,
        mode: Literal["vector_only", "hybrid"] = "vector_only",
        metadata_filters: Mapping[str, object] = MappingProxyType({}),
    ) -> MeshResult:
        """Candidate rows for a phrase, within one collection and across the given domains.

        ``domains`` IS A SEQUENCE AND THE SINGULAR FORM WOULD BE A REGRESSION. Both live call
        sites scope by a LIST, and the single-string parameter is the one that was SUPERSEDED
        (2026-06-28) and kept only for backward compatibility. The filter is an OR across the
        listed domains: **the candidate pool spans every domain the caller is entitled to, and
        the ranking picks the best across the union.** An empty sequence means no domain filter,
        which is also where ADR-0009's ``domains == []`` clause lives for the predicate
        collection — expressible here, and not expressible with a singular.

        **THE LOOP-AND-MERGE WORKAROUND IS A RANKING CHANGE, NOT AN ERGONOMIC ONE**, which is why
        this is a Protocol-level decision rather than a caller's convenience. One hybrid search
        over three domains returns ONE list scored against one query. Three searches merged
        client-side return three separately-ranked lists whose scores **are not comparable across
        calls**, and the caller has no basis on which to interleave them — the same
        scores-mean-different-things-at-different-doors defect this fleet has already paid for,
        built into the interface instead of stumbled into. It is also N× the embedding cost for
        one phrase.

        **THE RETURN CARRIES ``mode``, AND THAT IS THE WHOLE POINT OF THIS OPERATION'S SHAPE.**
        Both call sites today wrap the embed in ``try/except`` and fall back to BM25, printing to
        stdout — same fields, same score key, no marker. The fleet ran SIXTY-SEVEN DAYS with
        ``LLM_BASE_URL`` unset, every search BM25-only, and nothing in any result said so. A
        degraded retrieval is a MARKED success, never an unmarked one.

        ``mode`` (THE PARAMETER) IS A DIFFERENT AXIS FROM ``MeshResult.mode`` (THE FIELD), AND
        THE SHARED NAME IS A COLLISION, NOT A UNIFICATION — flagged here rather than silently
        left for a caller to conflate. The parameter is a REQUEST: ``"vector_only"`` (the default,
        and today's only behaviour — embedding similarity alone) or ``"hybrid"`` (blend a lexical
        signal, e.g. BM25, into ONE ranked list alongside the vector score). The result field is a
        REPORT of what actually happened, drawn from this interface's own ``MODES`` tuple
        (``"hybrid"`` / ``"bm25"``), and ``"bm25"`` there means an UNPLANNED degradation — the
        embed call failed and the implementation fell back, which is exactly the silent-for-67-days
        failure the field exists to mark. A caller who passes ``mode="hybrid"`` and reads back
        ``result.mode == "bm25"`` has NOT gotten a degraded version of what it asked for in some
        softened sense — it got the embed-failure fallback, same as a ``mode="vector_only"`` caller
        would. Nothing here unifies the two vocabularies; this paragraph exists so a future reader
        does not assume they already are.

        ``metadata_filters`` ADDS A SET-RESTRICTION THE PREDICATE POOL ALREADY NEEDED. A scalar
        value is an exact-match filter (``{"doc_id": "x"}`` → the field equals ``"x"``); a
        ``Sequence`` or ``set`` value is a membership filter (``{"verb_iris": {"a", "b"}}`` → the
        field is IN that set). Both shapes were missing: one call site needs exact-match
        properties and could not express them, and the compat-scoped predicate pool stays
        incumbent today specifically because ``nominate`` has no way to restrict ``verb_iris`` to
        a set. An empty mapping (the default) means no metadata filter, same convention as
        ``domains == ()``. Filters AND together; there is no OR across filter keys — a caller
        needing OR across two metadata values states that as a set-membership filter on one key,
        not as two calls merged client-side, for the same ranking reason ``domains`` is a sequence
        and not a loop.
        """

    def collection_present(self, initiator: Initiator, *, collection: str) -> MeshResult:
        """Is the collection there at all?

        The guard that separates *nothing matched* from *nothing to match against* — two states
        a search alone reports identically, and the reason this is an operation rather than an
        implementation detail.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the collection exists | exactly one acknowledgement row, ``{"collection": <name>, "present": True}`` | none |
        | ``empty`` | the store was asked, and there is no such collection | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        **AMENDED IN 0.9.32, ARCHITECT RULING 2026-12-15.** A gateway in front of the store (a
        proxy or load balancer) that answers 502, 503 or 504 has not reached the store, so the
        read is ``unreachable``: the remedy is the deployment's, not the query's. Only those three
        statuses move; every other row is unchanged.
        :class:`~iagent_mesh.writers.jena.JenaOntologyWriter` already drew the line here.
        """

    def fields(self, initiator: Initiator, *, collection: str) -> MeshResult:
        """What properties does this collection declare, and what type is each?

        **ADDED 2026-12-11, ARCHITECT RULING, OPENING THE adoption-to-zero CONVERSION ORDER**:
        named first in that order because two conversions (`weaviate_expert`, `ontology_service`)
        are blocked on it specifically — both need a collection's filterable properties to build
        `nominate`'s `metadata_filters`, and today the only way to get that list is a direct
        vendor-client call (see :class:`VectorField`'s docstring for the measured call site).
        Without this method the conversion order itself is unsatisfiable: the gap has to close
        before the engine that depends on it can drop its direct import.

        Rows are :class:`VectorField`. **NOT A SCHEMA EDITOR** — this is the read half only;
        nothing here creates, alters, or drops a property, which stays wherever the collection is
        provisioned. **NOT `collection_present` WITH MORE DETAIL** — a collection can be present
        with zero properties (freshly created, nothing ingested) or absent entirely, and those
        are different `outcome`s a caller needs to tell apart: `collection_present` answers
        *is there something to query*, this answers *what can a query filter on*, and a `nominate`
        caller building `metadata_filters` needs the second question answered even when the first
        is already known to be yes.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the collection exists and declares properties | one or more, each a :class:`VectorField` | none |
        | ``empty`` | the collection exists and declares no properties | none | none |
        | ``failed`` | there is no such collection | none | required, and it names the collection |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        **AN ABSENT COLLECTION IS ``failed``, NOT ``empty``.** ``empty`` is a successful answer
        about a collection that is there. A collection that is not there has no properties to
        report on, so the question itself was wrong, and the remedy is the caller's: correct the
        name, or provision the collection. An implementation checks for existence and returns
        this itself, rather than relying on the vendor client to raise. A caller that must branch
        on absence asks :meth:`collection_present`; it does not parse ``detail``.

        **CORRECTED IN 0.9.31.** 0.9.30 promised ``answered`` with no rows for a collection that
        declares none, which :class:`MeshResult` refuses, and it did not say what an absent
        collection returns.

        **AMENDED IN 0.9.32, ARCHITECT RULING 2026-12-15.** A gateway in front of the store (a
        proxy or load balancer) that answers 502, 503 or 504 has not reached the store, so the
        read is ``unreachable``: the remedy is the deployment's, not the query's. Only those three
        statuses move; every other row is unchanged.
        :class:`~iagent_mesh.writers.jena.JenaOntologyWriter` already drew the line here.
        """

    def store_answers(self) -> MeshResult:
        """Does the store itself answer right now? No initiator — this is not a read on anyone's
        behalf, it is a liveness probe of the infrastructure, and what it reports has no person
        attached to it. Same contract as :meth:`MeshGraph.store_answers`, sibling protocol,
        same ask (``invincible-agent/lane/sdk``'s packet, 2026-12-11).

        The live call site it replaces is a bare ``is_ready()`` on the Weaviate client
        (``ontology_service/main.py``), polled as a gate before mesh registration.

        **NEVER RAISES.** ``outcome`` is ``answered`` or ``unreachable``, never ``failed`` (a
        liveness probe that cannot be asked IS the unreachable case) and never ``empty`` (there
        is nothing to find zero of).

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the store responded | exactly one acknowledgement row, ``{"answers": True}`` | none |
        | ``unreachable`` | it did not, for any reason | none | required |

        **CORRECTED IN 0.9.31**, with :meth:`MeshGraph.store_answers`, for the same reason.

        **NOT A PRECEDENT-FREE ADDITION HERE** — :attr:`embedding_model` already has no
        initiator; this is the second such method on this Protocol, the first on
        :class:`MeshGraph`.
        """

    def close(self) -> None:
        """Best-effort shutdown of whatever connection this instance holds. No initiator, no
        result — a lifecycle action, not a read. Same contract as :meth:`MeshGraph.close`.

        **NEVER RAISES, AND SAFE TO CALL MORE THAN ONCE.** The live call site it replaces is a
        bare, unguarded ``client.close()`` at app shutdown whose caller checks neither a return
        value nor an exception.
        """


@runtime_checkable
class MeshArtifacts(Protocol):
    """Named reads over the artifact store — whatever holds artifacts, read through ONE contract
    instead of a gateway route hand-built per shape.

    **ADDED 2026-10-07, OPENING v0.9.9 SCOPE.** Not one of the three this file's own
    ``## the three interfaces`` section header names above — a fourth, added later, for a gap
    neither of the first three closes: cortex and OpenDDIL each need to read an artifact by id and
    list artifacts by kind, and each had built its own gateway route to do it, one route per
    shape, kept in sync by hand. That is the same proliferation ``run_any_graph`` reasoning
    already refuses for a query language, applied to a gateway instead.

    **``kind`` IS OPAQUE TO THIS PROTOCOL — corrected 2026-10-08, against the first real caller.**
    The original text here claimed ``kind`` was exactly
    :attr:`iagent_mesh.ingest.ContentKindRegistration.kind`'s vocabulary, the legal set of kinds
    being the registered rows and nothing else. That claim does not survive the first consumer:
    :class:`iagent_mesh.ingest.ContentKindRegistration` is an INGEST door by construction — ``kind``
    there is matched against an arriving ``IngestRequest.content_kind``, and every field on that row
    (``passes``, ``outputs``, ``identity_field``) presumes something that arrives and gets
    extracted. A PRODUCED artifact — an answer, a decision, anything this fleet emits rather than
    ingests — cannot honestly register a ``ContentKindRegistration`` row; nothing arrived for it to
    declare a door, a pass or an identity field over. Mandating that registry as the only source of
    ``kind`` values would make this Protocol unable to express the artifacts cortex's own `get`
    route reads today.

    So, the same way :attr:`iagent_mesh.ingest.ContentKindRegistration.kind` is itself "opaque to
    this module — never parsed, only compared for equality" — ``kind`` here carries that same
    opaqueness one level up: THIS Protocol never parses it either, and does not mandate where it
    comes from. Registered ``ContentKindRegistration`` rows are ONE valid source (the ingest case,
    and still the only one this SDK ships anything for); a deployment reading PRODUCED artifacts
    through this Protocol declares its own stable kind strings for them (e.g. an
    ``"answer-artifact"`` kind naming a fleet's answer/decision output) the same way it already
    owns its ``ContentKindRegistration`` rows — this SDK ships no registry for either source, and
    does not need a second one to admit both.

    **READ-ONLY, the same posture as MeshGraph/MeshOntology/MeshVectors** — nothing here holds a
    driver, and this Protocol has no write half. An artifact's own arrival is the ingest layer's
    concern (see :class:`iagent_mesh.ingest.ArtifactRevision`), not this one's: that model is the
    row shape an arrival list builds with, and explicitly does not say who holds the list or how
    it is read back — this Protocol is the read-back half that leaves open.

    **"WITH ENTITLEMENT" IS AN OBLIGATION ON THE IMPLEMENTATION, NOT A MECHANISM THIS PROTOCOL
    CARRIES.** This SDK owns no compartment/``can_view`` model of its own — see :class:`Initiator`
    on why identity travels opaque rather than parsed, the same reason this Protocol does not
    invent a second authorization surface beside whatever decider the deployment already has.
    What IS a Protocol-level requirement: a read for an artifact the initiator is not entitled to
    see must come back as a REFUSAL — ``MeshResult(outcome="empty")`` or a raised
    ``PermissionError`` the implementation owns — never as ``outcome="answered"`` over a
    silently-filtered, incomplete row set standing in for one. Conformance can assert the SHAPE of
    that refusal; it cannot assert the policy decision behind it, the same split this SDK already
    draws between "declares the key" and "performs the check"
    (:attr:`iagent_mesh.ingest.ContentKindRegistration.identity_field`).
    """

    def get(self, initiator: Initiator, *, kind: str, id: str) -> MeshResult:
        """Read one artifact of kind ``kind`` at ``id``.

        ``outcome="empty"`` covers BOTH "no such artifact" and "exists, but this initiator is not
        entitled to see it" — the same ambiguity ``MeshResult`` already carries for every other
        read in this SDK (*asked, and nothing matches* is one fact, *could not ask* is another,
        and collapsing the two is the ambiguity this type exists to refuse — not a THIRD state
        for "refused" to occupy). Telling "absent" apart from "refused" would mean a caller could
        probe an artifact's mere existence under an entitlement that only covers its CONTENT —
        exactly the side channel treating the two outcomes alike exists to close.
        """

    def list_by_kind(self, initiator: Initiator, *, kind: str) -> MeshResult:
        """Every artifact of kind ``kind`` this initiator is entitled to see.

        Fewer rows than the full registered set under ``kind`` is the CORRECT, intended shape of
        an entitlement-scoped list — not a gap to fill. A caller that compares this result against
        the complete set to detect what it is "missing" is reading entitlement scope off the
        comparison, the same misreading a single `get`'s collapsed ``outcome="empty"`` already
        refuses to support.
        """

    def list_mine(
        self,
        initiator: Initiator,
        *,
        kind: str,
        newest_by: str,
        limit: int,
        equals: Mapping[str, RecordValue] = MappingProxyType({}),
        present: Sequence[str] = (),
        fields: Sequence[str] = (),
    ) -> MeshResult:
        """The caller's OWN artifacts of kind ``kind``, newest first. A person only:
        ``initiator.require_person("artifacts.list_mine")`` refuses a service with
        :class:`ServiceIdentityRefused` and a delegate with :class:`DelegateIdentityRefused`.

        **ADDED 2026-12-28**, for a read of a person's own recent records (sdk-linux's table,
        row 3). "Own" is the artifacts the store holds as produced for ``initiator.subject``;
        how it holds that is the implementation's business. Another person's artifacts never
        appear, whatever the caller is otherwise entitled to see.

        An artifact is listed when each property in ``equals`` has that value and each name in
        ``present`` is set on it. Rows are ordered by ``newest_by``, greatest first, ties by
        ``id`` ascending, and an artifact without ``newest_by`` after every one with it. At most
        ``limit`` rows come back. Each row is a dict of ``id`` and the requested ``fields`` the
        artifact carries; a requested field it does not carry is ABSENT from the row, not
        ``None``.

        Raises ``ValueError``, before the store is asked, when ``kind`` or ``newest_by`` is
        blank; when ``limit`` is not an ``int`` of 1 or more (a ``bool`` is not); when a name in
        ``equals``, ``present`` or ``fields`` is blank; when ``equals`` compares with ``None`` or
        a value is not a :data:`RecordValue`; when ``fields`` repeats a name or names ``id``
        (always returned); or when ``present`` or ``fields`` is a bare ``str``.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more of the caller's artifacts match | one or more, each a dict of ``id`` and the requested fields the artifact carries | none |
        | ``empty`` | the store was asked and none of the caller's artifacts match | none | none |
        | ``failed`` | the store was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """


class DataRef(BaseModel):
    """A handle onto a tabular read — never the data. **RULED 2026-11-02** (architect, via Chris,
    on ``sessions/2026-11-02-spec-meshdata-protocol.md``): ``MeshData.resolve`` returns this
    instead of ``pl.LazyFrame`` because this module carries zero polars dependency, by deliberate
    one-way design (``pyproject.toml``'s own comment: dag-tools imports this SDK; this SDK does
    not import dag-tools or polars). A dataframe would have been the first Protocol in this file
    to leak an implementation's own return type into a substrate-agnostic contract — every other
    Protocol here is substrate-agnostic (``MeshGraph`` doesn't import a Cypher driver's row type;
    ``MeshVectors`` doesn't import Weaviate's).

    Materialising is the CALLER's step, through whatever client it already holds
    (``CortexDataClient`` today, something else later) — this Protocol's job ends at the ticket,
    the same "declares vs. performs" split :class:`MeshArtifacts` already draws for entitlement,
    applied here to the read itself rather than to the permission check.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    ticket: str
    """Opaque. Signed/scoped by the broker, handed verbatim to the caller's own client
    (``CortexDataClient.materialize`` or equivalent) to materialize. This Protocol never resolves
    it further — resolving it IS :meth:`MeshData.resolve`."""

    schema_: tuple[tuple[str, str], ...] = Field(alias="schema")
    """Column names and types, substrate-agnostic — a plain tuple of ``(name, type_name)`` pairs,
    never a polars ``Schema`` object, for the same reason ``ticket`` is opaque rather than a live
    connection. Named ``schema_`` with ``alias="schema"`` because the bare name shadows
    ``BaseModel``'s own (deprecated) ``schema()`` method — the same dodge, for the same kind of
    collision, as :attr:`CaseTransition.frm`'s ``alias="from"`` elsewhere in this SDK.

    For a finance read, each column name is (or must be nameable against)
    ``measure_verbs.py``'s closed ``STATE_VOCABULARY`` — the handle's columns are not an arbitrary
    CSV shape; that is what makes "the finance inputs contract names [these columns] in a row",
    the ruling's own phrase, a grounded claim rather than a coincidental one."""

    row_count_estimate: int
    """A count, not a promise — the materializing read may differ. Named ``estimate`` rather than
    ``count`` so no caller mistakes this for a number it can reconcile the materialized read
    against."""

    as_of: str
    """When the handle's SCOPE was evaluated — the same role an as-of plays elsewhere in this
    file for ``MeshGraph``/``MeshOntology``, applied here to "what this ticket was granted
    against" rather than to the data's own vintage, which the materializing read may differ
    from."""

    provenance: str
    """Who or what granted the scope — same discipline :data:`GRANTED_BY_SEED` already carries
    for a ratified row authored by the seed itself, applied here to a resolved read rather than to
    a declaration file."""

    @field_validator("ticket", "as_of", "provenance")
    @classmethod
    def _field_is_present(cls, v: str, info) -> str:
        if not v or not v.strip():
            raise ValueError(
                f"DataRef.{info.field_name}='' — a handle that cannot say {info.field_name} is "
                f"not a resolved handle"
            )
        return v

    @field_validator("row_count_estimate")
    @classmethod
    def _estimate_is_not_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError(
                f"DataRef.row_count_estimate={v} — a negative estimate is not a count of anything"
            )
        return v


@runtime_checkable
class MeshData(Protocol):
    """Named resolution of a tabular read — whatever broker/catalog holds it, resolved through ONE
    contract instead of each caller hand-rolling its own ticket/size-gate/denial shape against the
    same underlying client.

    **ADDED, OPENING v0.9.14 SCOPE.** A fifth named-read Protocol, after :class:`MeshArtifacts`'
    own precedent as the fourth. Spec'd 2026-11-02 (``sessions/2026-11-02-spec-meshdata-
    protocol.md``) and deliberately left unbuilt at that time: the ruling that answered the spec's
    one blocking question also named the trigger for building it — *"the doc edit and the
    Protocol land only when engine-fin is the second caller... and fin will be the second this
    week."* That trigger has fired: ``invincible-agent`` PR #219 is engine-fin's own hand-built
    finance-inputs resolver (``FIN_DATASET_URN``/``FIN_ASSET_MAX_ROWS``), independently
    implementing a ticket, a row-count size gate (422 over limit), a timing line, and a typed
    403 denial — nearly the exact shape this Protocol formalizes, built a second time rather than
    imported once. Fin used its own vocabulary, not this Protocol's; converging #219 onto
    ``resolve`` is a follow-up for fin's own lane, not a precondition of shipping the Protocol —
    the same way ``MeshArtifacts`` shipped before cortex's and OpenDDIL's own hand-built gateway
    routes had migrated to call it.

    **``urn`` IS OPAQUE TO THIS PROTOCOL**, the same posture :attr:`MeshArtifacts.get`'s ``kind``
    already takes: the broker resolves it (``physical_urn_for`` in dag-tools' own terms), this
    layer never parses it, and a caller never types one literally — it comes from the catalog
    (``dag_tools.inventory`` today) the same way a kind string comes from a registration.

    **NO LISTING METHOD, AND THAT IS DELIBERATE, NOT AN OMISSION.** ``MeshArtifacts`` pairs
    ``get`` with ``list_by_kind`` because artifacts are enumerable by kind; a tabular asset's
    access is per-dataset (one ``policy/asset_grants.yaml`` row per URN), not enumerable by any
    "kind" a caller could ask for in bulk. Adding a listing method speculatively, with nothing to
    return it against, would be the same unjustified-abstraction mistake this Protocol's own
    deferral avoided at the class level, repeated at the method level.

    **PUSHDOWN HAPPENS ON THE RESOLVE, NOT ON A LATER READ.** ``columns``/``predicate``/``period``
    are declared parameters the broker applies BEFORE the handle is returned — the handle that
    comes back is already scoped to them. This is a reversal from the spec's first draft, which
    proposed leaving pushdown out of v1 entirely on the theory that a parameter this SDK cannot
    honor uniformly across backends would be :class:`~iagent_mesh.results.MeshResult`'s own
    "degrade silently" failure, one level up. The ruling resolves that differently: there is
    nothing left to silently degrade, because nothing optional is promised at READ time — the
    promise is entirely at resolve time, made by the broker, not by this SDK.

    **THE SIZE GATE IS IMPLEMENTATION-LEVEL, NOT A PROTOCOL MECHANISM** — the same split
    :class:`MeshArtifacts` draws for entitlement. DA's existing reader has one; engine-fin's did
    not, and that absence is what killed a pod once already (a ``GROUP BY`` over ``p_cage``,
    OOMKilled at 2Gi). This Protocol does not know what "too large" means for any given backend,
    but it DOES require that an oversized resolve come back as ``outcome="failed"`` with a
    ``detail`` naming the gate, never a silent OOM the caller only discovers from the pod's own
    death.

    **READ-ONLY, the same posture as every other Protocol in this file.** Nothing here holds a
    driver, and there is no write half — materializing the ticket happens entirely outside this
    SDK, through the caller's own client.

    **ENTITLEMENT COLLAPSES INTO ``outcome="empty"`` — on purpose, same discipline as
    ``MeshArtifacts``.** This SDK owns no compartment/grant model of its own (see
    :class:`Initiator` on why identity travels opaque). A resolve for a ``urn`` the initiator is
    not entitled to see must come back as a REFUSAL — ``MeshResult(outcome="empty")`` or a raised
    ``PermissionError`` the implementation owns — never ``outcome="answered"`` over a ticket the
    initiator should not have been handed. Conformance can assert the SHAPE of that refusal; it
    cannot assert the policy decision behind it.
    """

    MODES: tuple[str, ...] = ()

    def resolve(
        self,
        initiator: Initiator,
        urn: str,
        *,
        columns: Optional[Sequence[str]] = None,
        predicate: Optional[str] = None,
        period: Optional[tuple[str, str]] = None,
    ) -> MeshResult:
        """Resolve ``urn`` into a :class:`DataRef` the caller then materializes with its own
        client.

        ``columns``, when given, restricts the handle's :attr:`DataRef.schema_` to a declared
        subset the broker applies before the handle exists — never a hint this SDK honors on a
        best-effort basis.

        ``predicate`` is an opaque, broker-interpreted filter expression — this Protocol does not
        define its grammar, the same way :attr:`MeshArtifacts.get`'s ``kind`` does not define
        ``ContentKindRegistration``'s. ``period``, when given, is an inclusive ``(start, end)``
        pair over whatever period-key vocabulary the resolved asset declares (for a finance read,
        the engine's own closed ``FISCAL_PERIODS`` list).

        ``outcome="failed"`` with a ``detail`` naming the gate covers an oversized resolve — see
        this Protocol's own docstring on why the gate itself is implementation-level.
        ``outcome="empty"`` covers both "no such urn" and "exists, but this initiator is not
        entitled to resolve it" — the same ambiguity :class:`MeshArtifacts` already carries for
        ``get``, for the same reason: telling the two apart would let a caller probe a dataset's
        mere existence under an entitlement that only covers resolving it.
        """


@runtime_checkable
class MeshCatalogue(Protocol):
    """Named reads over the data catalogue — whatever holds datasets, lineage and registered tools
    (DataHub today), read through ONE contract instead of a route hand-built per shape.

    **ADDED 2026-12-18, ARCHITECT RULING: "Catalogue: MeshCatalogue for the 5, declared exceptions
    for the 3."** The five are the data reads of invincible-agent's Engine D wrapper:
    ``/resolve_instance``, ``/lineage_edges``, ``/lineage_by_platform``, ``/query_metadata``
    (here ``search``) and ``/find_tools`` (here ``tools_for``). The wrapper becomes the DataHub
    implementation; its callers use :class:`iagent_mesh.catalogue.MeshCatalogueRemoteClient`. The
    row types are in :mod:`iagent_mesh.catalogue` (this module cannot import it: it imports this
    one), so every method here is typed ``MeshResult`` and names its row type below.

    Every URN is OPAQUE: carried and compared for equality, never parsed.

    **OBLIGATIONS ON AN IMPLEMENTATION**

    - **Identity.** Every method takes ``initiator`` first and calls
      :meth:`Initiator.require_person`, the rule :class:`MeshGraph` and the other read Protocols
      document. That call refuses a service (:class:`ServiceIdentityRefused`) and a delegate
      (:class:`DelegateIdentityRefused`) by raising.
    - **Entitlement.** An unentitled read is ``empty``, indistinguishable from "no such thing" —
      the same collapse :class:`MeshArtifacts` and :class:`MeshData` make, for the same reason.
      THE IMPLEMENTATION decides entitlement from the initiator. This Protocol carries NO grant
      argument and in particular no caller-asserted ``entitled_domains``: a caller that names its
      own grants has made the gate a suggestion.
    - **Lineage reveals nothing.** :meth:`lineage_edges` returns only edges whose BOTH ends are in
      ``urns``. A URN the caller did not send never appears in a result.
    - **Modes.** On ``answered``, ``mode`` is one of :attr:`MODES`; on ``empty``, ``failed`` and
      ``unreachable`` it is None. ``"truncated"`` means the substrate held more than was returned
      (the search hit ``limit``, a resolve page came back full, a lineage walk hit its cap);
      ``"complete"`` is every other answer. :meth:`lineage_edges` and :meth:`tools_for` may always
      answer ``"complete"``.
    - **Outcomes.** ``answered``, ``empty``, ``failed``, ``unreachable``, as everywhere else; each
      method carries its own table.

    **AMENDED 2026-12-31.** :meth:`search` takes ``platforms`` and ``types``, both keyword
    arguments that default to empty, so every existing caller is unchanged. An implementation
    whose ``search`` does not take them is not this Protocol, although ``isinstance`` cannot see
    a signature: the conformance check
    :func:`~iagent_mesh.conformance.check_mesh_catalogue_search_filters_contract` does.
    """

    MODES: tuple[str, ...] = ("complete", "truncated")

    def resolve_instance(
        self, initiator: Initiator, identifier: str, *, query: str = ""
    ) -> MeshResult:
        """The catalogue instances an identifier-shaped token may name. Rows are
        :class:`~iagent_mesh.catalogue.CatalogueInstance`; ``query`` is optional surrounding text
        that narrows the match.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more instances matched | one or more, each a :class:`CatalogueInstance` | none |
        | ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
        | ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        ``"truncated"`` when a resolve page came back full.
        """

    def lineage_edges(self, initiator: Initiator, urns: Sequence[str]) -> MeshResult:
        """Direct lineage edges BETWEEN THE GIVEN URNS ONLY. Rows are
        :class:`~iagent_mesh.catalogue.LineageEdge`. An edge from a URN in ``urns`` to one that is
        not in it is not returned, and the URN outside never appears.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more edges between the given URNs exist | one or more, each a :class:`LineageEdge` | none |
        | ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
        | ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        May always answer ``"complete"``.
        """

    def lineage_by_platform(
        self, initiator: Initiator, urn: str, *, platforms: Sequence[str] = ()
    ) -> MeshResult:
        """The upstream nodes of ``urn``, optionally only those on ``platforms`` (empty means all
        of them). Rows are :class:`~iagent_mesh.catalogue.LineageNode`; ``degree`` is the hops
        upstream of ``urn``.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more upstream nodes were found | one or more, each a :class:`LineageNode` | none |
        | ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
        | ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        ``"truncated"`` when the walk hit its cap.
        """

    def search(
        self,
        initiator: Initiator,
        text: str,
        *,
        limit: int = 10,
        platforms: Sequence[str] = (),
        types: Sequence[str] = (),
    ) -> MeshResult:
        """Assets matching free text. Rows are :class:`~iagent_mesh.catalogue.CatalogueAsset`, no
        more than ``limit``. ``limit`` from 1 to 100; anything else is a ``ValueError``.

        **AMENDED 2026-12-31, batch 3 of sdk-linux's missing methods: ``platforms`` and
        ``types``**, the two filters the Engine D wrapper's ``/query_metadata`` route applies.
        Without them its caller could not move here without changing what its agent finds.

        - ``platforms``: only assets on one of these platforms. A platform is named as the
          catalogue names it (DataHub takes a bare slug or the platform URN). Empty means every
          platform.
        - ``types``: only assets whose ``type`` is one of these, compared without case. Empty
          means every type. A type the catalogue does not know is ``failed``, with the
          catalogue's own message as the detail, and never ``empty``: "no such type" is not "no
          asset of that type".

        Each is a sequence of names. A bare ``str``, a blank name or a name given twice is a
        ``ValueError``, raised before the catalogue is asked.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more assets matched | one or more, each a :class:`CatalogueAsset` | none |
        | ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
        | ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        ``"truncated"`` when the search hit ``limit`` with more behind it.
        """

    def tools_for(self, initiator: Initiator, class_uri: str) -> MeshResult:
        """The registered tools that serve the ontology class ``class_uri``. Rows are
        :class:`~iagent_mesh.catalogue.CatalogueTool`.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more tools serve the class | one or more, each a :class:`CatalogueTool` | none |
        | ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
        | ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

        May always answer ``"complete"``.
        """


# ── the write half, ruled 2026-09-27 ────────────────────────────────────────────────────────
#
# SIBLING PROTOCOLS, NOT NEW METHODS ON THE READ INTERFACES ABOVE. Every read Protocol in this
# file stays exactly as pure as its own docstring already claims — `MeshGraph` still has zero
# writes, `MeshOntology`'s `ask`/`construct` still only ask, `MeshVectors.nominate` still only
# searches. A write half bolted onto those as new methods would mean re-reading three docstrings
# that currently say "read-only" and either falsifying them or caveating them into meaninglessness
# — the exact failure this file corrected twice in one day for other reasons. A new class per
# store keeps each read Protocol's own claim true without qualification.


@runtime_checkable
class Embedder(Protocol):
    """What a vectors WRITER is handed, never what it constructs. **Embedding is the writer's job,
    ruled 2026-09-27** — injected so there is exactly ONE place in a running system that probes
    what model an endpoint actually served, rather than a writer holding its own embedding call
    and a reader re-deriving an equivalent probe to compare against. The latter is how
    ``MeshVectors.embedding_model``'s own docstring came to describe the vacuous case this
    contract exists to avoid: two constants agreeing with each other while both disagree with the
    vectors already on disk.

    Two methods, not one, because a normal WRITE and a RELOCATION want different inputs at the
    call site — see :meth:`MeshVectorsWriter.write` and :meth:`MeshVectorsWriter.relocate`. A
    conforming ``Embedder`` is constructed once and held by the writer; nothing in this Protocol
    is ever constructed ad hoc inside a write call, which would reopen the one-probe-one-place
    property this exists to guarantee.
    """

    def embed(self, text: str) -> Sequence[float]:
        """The vector for this text, at whatever model/version this Embedder currently serves."""

    def identity(self) -> tuple[str, Optional[str], int]:
        """``(model, version, dimension)`` — THE SERVED IDENTITY, probed fresh from the endpoint,
        never a constant the caller supplies. The single source both :class:`CollectionMarker`
        and any comparison against it draw from, so a constant-stamping writer and a
        constant-trusting reader cannot agree with each other while both disagree with what an
        endpoint actually served — the same reasoning ``CollectionMarker.model``'s own docstring
        states for the reader side, exercised here on the writer side where the value originates.
        """


class EdgeIdentity(BaseModel):
    """What makes one edge a DIFFERENT edge from another. Four fields, all required, all opaque —
    ``subject``, ``verb`` and ``object`` name the triple; ``key`` is the fourth field, **ruled
    2026-09-29**, and it is what lets two writes of the same triple coexist as two edges rather
    than one write silently overwriting the other.

    ``key`` IS CALLER-SUPPLIED AND THIS SDK NEVER NAMES ONE. The fleet that prompted this field
    passes its own tool-invocation URN (``_tool_urn``); a different caller might pass a batch id,
    a provenance hash, or a session id. This module has no opinion on what a key IS, only that one
    IS the fourth axis of identity — the same "opaque, never parsed" discipline
    :class:`Initiator.subject` states, applied here to what distinguishes an edge rather than who
    is asking for one.

    **IDENTITY IS SEPARATE FROM PAYLOAD, and that is the point of this being its own type rather
    than four more keyword arguments on :meth:`MeshGraphWriter.write_edge`.** Everything in this
    object is what the STORE keys on — two writes whose ``EdgeIdentity`` compares equal are the
    same edge; two whose ``key`` differs are two edges, even with an identical subject, verb and
    object. Whatever a write attaches BEYOND identity (see ``payload`` on ``write_edge``) never
    participates in that comparison.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: str
    verb: str
    object: str
    key: str
    """Caller-supplied. Two edges sharing every other field but this one are still two edges —
    this is the field that makes that true, not an incidental tag alongside identity."""

    @field_validator("subject", "verb", "object", "key")
    @classmethod
    def _field_is_present(cls, v: str, info) -> str:
        if not v.strip():
            raise ValueError(
                f"EdgeIdentity.{info.field_name}='' — every field of identity is required; a "
                f"blank one is not a narrower identity, it is a missing one"
            )
        return v


class EdgeIdentityFilter(BaseModel):
    """What :meth:`MeshGraphWriter.delete_edges` scopes a deletion by — the SAME four fields as
    :class:`EdgeIdentity`, **ruled 2026-09-29** alongside it, each one optional here where none
    were on the write side: an unset field is a wildcard, so a caller can delete one exact edge
    (all four fields bound, matching one ``EdgeIdentity``) or a whole family of them (fewer fields
    bound — every edge for a subject regardless of verb, object or key).

    **REFUSES THE EMPTY FILTER, ON CONSTRUCTION, ALWAYS.** All four fields unset would match every
    edge the store holds — "delete everything" wearing the shape of a scoped call. Three of the
    registrar's four graph paths delete (the reason this method exists at all, ruled alongside
    :meth:`MeshGraphWriter.write_edge`'s amended signature), and none of them means "delete the
    graph"; a filter that could accidentally mean that is refused here rather than trusted to a
    caller who never intended it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: Optional[str] = None
    verb: Optional[str] = None
    object: Optional[str] = None
    key: Optional[str] = None

    @field_validator("subject", "verb", "object", "key")
    @classmethod
    def _bound_field_is_not_blank(cls, v: Optional[str], info) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError(
                f"EdgeIdentityFilter.{info.field_name}='' — omit the field to mean 'any', rather "
                f"than binding it to nothing"
            )
        return v

    @model_validator(mode="after")
    def _at_least_one_field_bound(self) -> "EdgeIdentityFilter":
        if self.subject is None and self.verb is None and self.object is None and self.key is None:
            raise ValueError(
                "EdgeIdentityFilter with every field unset matches every edge in the store — "
                "refused rather than honoured, because 'delete everything' should never be "
                "reachable by omission"
            )
        return self


#: A value a record, a record link or a :class:`NodeMatch` carries: a string, a boolean, an int,
#: a float, or ``None``. Nothing is coerced: ``"1"`` stays a string and ``True`` stays a boolean.
#: Where a value is written, ``None`` clears the property, except on
#: :attr:`RecordLink.target_properties`, where it leaves the target's value as it is.
RecordValue = Union[StrictStr, StrictBool, StrictInt, StrictFloat, None]

#: A value :attr:`RecordLink.target_properties` carries: a :data:`RecordValue`, or a tuple of
#: strings (a list is accepted and kept as the same strings). Added 2026-12-28 for a target that
#: holds a list, such as the domains an actor is entitled to.
TargetPropertyValue = Union[StrictStr, StrictBool, StrictInt, StrictFloat, tuple[StrictStr, ...], None]

#: Property names a record write sets itself, refused in a caller's own mappings.
RECORD_RESERVED_PROPERTIES = ("id", "watermark")


def _record_keys_are_named(where: str, values: Mapping[str, object]) -> None:
    for k in values:
        if not isinstance(k, str) or not k.strip():
            raise ValueError(f"{where} has a blank property name {k!r}")


class RecordLink(BaseModel):
    """One link :meth:`MeshGraphWriter.write_record` merges from the record it writes, outward.

    ADDED 2026-12-28. The target is the node of ``target_label`` whose properties equal
    ``target_key``; it is created if absent. ``target_properties`` are then set on the target,
    and a ``None`` among them leaves the target's existing value, because a target (an actor, a
    source) is shared by many records and one write should not erase what another stored.
    ``properties`` are set on the link itself, where ``None`` clears. ``target_key={"id": x}``
    names the node :meth:`MeshGraphWriter.write_node` writes at ``(target_label, x)``.
    ``target_properties`` may also hold a tuple of strings (:data:`TargetPropertyValue`), set on
    the target as a list.

    An empty tuple is a value, not a clear: it is stored as an empty list, which a reader can tell
    from a missing property.

    A link is identified by ``(verb, target_label, target_key)`` from its record: writing the
    same record again with the same link updates that link, never a second one beside it.

    TARGET_CLEAR, ADDED 2027-01-01 at sdk-linux's request. The names of properties to remove
    from the target, in the same transaction as the rest of the record: each is absent
    afterwards, whatever an earlier record stored. Clearing a property the target does not have
    is not an error, nor is clearing one on a target this write creates. Nothing else on the
    target changes. A clear is named per property, so "leave" stays the default and a clear is
    always written out; ``()`` is the behaviour from before the field existed. A bare string,
    a blank name, a name given twice, a name also in ``target_key``, and a name also in
    ``target_properties`` are refused, the last even with ``None``, because one says clear and
    the other says leave.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    verb: str
    target_label: str
    target_key: Mapping[str, RecordValue]
    target_properties: Mapping[str, TargetPropertyValue] = Field(default_factory=dict)
    properties: Mapping[str, RecordValue] = Field(default_factory=dict)
    target_clear: tuple[StrictStr, ...] = ()

    @field_validator("verb", "target_label")
    @classmethod
    def _name_is_not_blank(cls, v: str, info) -> str:
        if not v.strip():
            raise ValueError(f"RecordLink.{info.field_name} is blank")
        return v

    @model_validator(mode="after")
    def _key_is_whole(self) -> "RecordLink":
        if not self.target_key:
            raise ValueError("RecordLink.target_key is empty: a target merged on nothing would "
                             "be every node of its label")
        for where in ("target_key", "target_properties", "properties"):
            _record_keys_are_named(f"RecordLink.{where}", getattr(self, where))
        if any(v is None for v in self.target_key.values()):
            raise ValueError("RecordLink.target_key holds None: a target cannot be merged on a "
                             "missing value")
        both = sorted(set(self.target_key) & set(self.target_properties))
        if both:
            raise ValueError(f"RecordLink names {both} in both target_key and target_properties")
        if any(not n.strip() for n in self.target_clear):
            raise ValueError("RecordLink.target_clear has a blank property name")
        if len(set(self.target_clear)) != len(self.target_clear):
            raise ValueError(f"RecordLink.target_clear repeats a name: {list(self.target_clear)}")
        for where in ("target_key", "target_properties"):
            both = sorted(set(getattr(self, where)) & set(self.target_clear))
            if both:
                raise ValueError(f"RecordLink names {both} in both {where} and target_clear")
        return self


class NodeMatch(BaseModel):
    """Which nodes one end of :meth:`MeshGraphWriter.delete_links` names.

    ADDED 2026-12-28. A node matches when it carries every label in ``labels``, every property in
    ``equals`` has that value, and every property in ``one_of`` has one of the values listed. An
    empty ``one_of`` list matches no node. Each label must match :data:`LABEL_NAME_PATTERN`,
    because a label often comes from a request and a store names it in the query text. At least one property constraint is required, so an
    end can never mean "every node of these labels" by omission, the rule
    :class:`EdgeIdentityFilter` keeps for edges.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    labels: tuple[str, ...]
    equals: Mapping[str, RecordValue] = Field(default_factory=dict)
    one_of: Mapping[str, tuple[RecordValue, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _is_constrained(self) -> "NodeMatch":
        if not self.labels:
            raise ValueError("NodeMatch.labels is empty: name at least one label")
        if any(not l.strip() for l in self.labels):
            raise ValueError("NodeMatch.labels holds a blank label")
        bad = [l for l in self.labels if not re.fullmatch(LABEL_NAME_PATTERN, l)]
        if bad:
            raise ValueError(f"NodeMatch.labels {bad} do not match LABEL_NAME_PATTERN")
        if len(set(self.labels)) != len(self.labels):
            raise ValueError(f"NodeMatch.labels repeats a label: {list(self.labels)}")
        _record_keys_are_named("NodeMatch.equals", self.equals)
        _record_keys_are_named("NodeMatch.one_of", self.one_of)
        if not self.equals and not self.one_of:
            raise ValueError("NodeMatch with no property constraint matches every node of its "
                             "labels; refused, so 'all of them' is never reachable by omission")
        if any(v is None for v in self.equals.values()) or any(
                v is None for vs in self.one_of.values() for v in vs):
            raise ValueError("NodeMatch compares a property with None; a missing value is not a "
                             "value to match")
        both = sorted(set(self.equals) & set(self.one_of))
        if both:
            raise ValueError(f"NodeMatch names {both} in both equals and one_of")
        return self


@runtime_checkable
class MeshGraphWriter(Protocol):
    """Named writes over the property graph. **NO DERIVED INVENTORY EXISTS FOR THIS ONE, and that
    is stated rather than papered over** — the read Protocol's own docstring records "zero Neo4j
    writes" found in the engine-o census that grounded every read operation here; there is no
    equivalent write census this Protocol could derive from, because nothing in the fleet writes
    the property graph today. Declared ahead of a caller anyway, on ruling, matching this file's
    own precedent: `MeshOntology` was declared and later corrected once Jena became a real writer,
    rather than waiting for a caller to justify the shape retroactively.

    **AMENDED IN PLACE, RULED 2026-09-29, ON THE WORKER'S OWN PACKET BACK.** The original ruling
    (2026-09-27) shipped `write_edge(initiator, *, subject, verb, object)` and stated "widening
    this Protocol is a new method with its own manifest and seal." That sentence governs a
    RELEASED contract; nothing tagged has ever carried `MeshGraphWriter` — it has existed only on
    `lane/ca`, uncut — so the correction the worker's packet asked for lands as a signature change
    in place, not a second method beside a wrong first one. Once this Protocol ships in a tagged
    release, the widening-is-a-new-method rule applies again, starting from THIS shape.

    ``write_edge`` now takes **identity separate from payload** — :class:`EdgeIdentity` (subject,
    verb, object, and a caller-supplied ``key``) is what the store keys on; ``payload`` is
    whatever else a write attaches, and never participates in that comparison. The key is what two
    writes of an identical triple need to land as two edges rather than one overwriting the other
    — the defect that sent the worker back with a packet in the first place.

    ``delete_edges`` ships in the SAME ruling, not as a later addition: three of the registrar's
    four graph paths delete, and a writer that cannot express the same identity its own cleanup
    needs would leave the registrar's adoption partial — worse than not adopting the writer at
    all. It is scoped by :class:`EdgeIdentityFilter`, the same four fields, optional, so a caller
    names exactly as much as it means to delete.

    **AMENDED AGAIN, 2026-09-30, ON THE PROMOTION ADAPTER'S OWN REJECTION PACKET BACK**
    (``ia-74/lane/74``, ``IngestGraph``/``IngestIndexes`` in its ``src/iagent/promotion.py``). The
    adapter named three things it lacked; this Protocol gains ``has_edges``, the one of the three
    that is genuinely new here (the other two are satisfied without a new method — see below).
    This still lands IN PLACE rather than as a second ruling, for the same reason the 2026-09-29
    amendment did: nothing tagged has ever carried `MeshGraphWriter`, so the "widening is a new
    method with its own manifest and seal" rule has not started governing it yet — it starts
    the moment v0.9.5 ships this shape.

    ``has_edges`` answers the adapter's "a node-exists read" — reusing :class:`EdgeIdentityFilter`
    rather than inventing a bespoke existence parameter, and :class:`MeshResult` rather than a bare
    ``bool``, the same discipline :meth:`iagent_mesh.interfaces.MeshOntology.ask` already applies:
    ``empty`` means *asked, and nothing matches*, which is a different fact from *could not ask*,
    and collapsing the two into one boolean is exactly the ambiguity this SDK's result types exist
    to refuse.

    The adapter's other two needs are **not** new methods. "A delete-by-block-``ingest_id`` on the
    graph" is already expressible as ``delete_edges(identity_filter=EdgeIdentityFilter(key=
    ingest_id))`` — PROVIDED every fact-triple written for one ingest's provenance shares
    ``EdgeIdentity.key = ingest_id`` as a convention (see
    :attr:`iagent_mesh.provenance.ProvenanceBlock.ingest_id`); ``EdgeIdentity.key``'s own docstring
    already names "a provenance hash" as a legitimate key value, so this is a convention on an
    existing field, not a gap. That a KEY-ONLY filter correctly spans edges differing in subject,
    verb and object was unproven until this same release — see
    ``check_graph_writer_key_only_delete_contract`` in ``iagent_mesh.conformance``, the new arm
    added alongside this amendment. "Any delete on the vectors writer" is answered on
    :class:`MeshVectorsWriter` below, not here.

    **AMENDED AGAIN, 2026-10-01 — OPENS v0.9.6 SCOPE.** v0.9.5 is tagged and this Protocol shipped
    in it, so the "widening is a new method with its own manifest and seal" rule now governs for
    real, for the first time. ``write_node`` lands as exactly that: a NEW method beside the ones
    above, not a signature change to any of them.

    Lane 1 needs it to move the ingest node off ``Neo4jIngestGraph`` — a raw-driver write that
    predates this Protocol existing at all, the same shape of gap ``write_edge`` closed for
    predicate assertions. Everything this Protocol declared until now is EDGE-shaped: subject,
    verb, object. An ingest's own node — the thing whose lifecycle :class:`IngestStatus` tracks
    across ``received`` → ``extracting`` → ``review`` → a terminal stage — is not a
    relationship between two other things, it IS the thing, and nothing here could address it
    without inventing a self-referential triple to stand in for a node that was never an edge.

    ``write_node`` is keyed the same way :meth:`MeshVectorsWriter.write` already keys an object —
    a namespace (``label``, the node's kind) plus a caller-supplied ``id`` unique within it — not
    wrapped in a new identity type the way :class:`EdgeIdentity` wraps four fields, because two
    plain keyword arguments need no validation or optional-filter counterpart a wrapper would
    earn its keep by serving. **No ``delete_node`` or ``has_node`` ships alongside it** — this
    amendment is scoped to exactly what Lane 1 asked for; either could follow on its own packet
    back, the same way ``has_edges`` followed `write_edge`/`delete_edges` rather than shipping
    pre-emptively.

    ``write_node`` IS AN UPSERT, DELIBERATELY UNLIKE ``write_edge``. Two ``write_edge`` calls
    differing only in ``key`` land as two edges — multiplicity is the point, ``key`` is what
    grants it. A node has no such second axis: Lane 1's own use is one ingest, one node, written
    again at every stage transition, and a second write with the SAME ``(label, id)`` must UPDATE
    that node's payload, not mint a second node silently coexisting with the first. A writer that
    treated repeat writes as inserts would leave an ingest with as many phantom nodes as it had
    status transitions — exactly the defect an upsert contract exists to refuse.

    **AMENDED AGAIN, 2026-10-01 — OPENS v0.9.7 SCOPE, ON THE ARCHITECT'S OWN ORDER.** The note just
    above said neither ``delete_node`` nor ``has_node`` ships alongside ``write_node``, and that
    either could follow on its own packet back — this is that packet. Both are genuinely NEW
    methods beside the three ``write_node`` already sits with, not signature changes to any of
    them; v0.9.6 is the release ``write_node`` itself opened scope under, so the same
    widening-is-a-new-method rule already governs this amendment.

    ``has_node`` is ``has_edges`` answered for a node instead of an edge: the same existence-check
    need (idempotency before a write-or-delete decision, not routing), the same reason it lives
    here rather than on the read-only :class:`MeshGraph` (whose reads may be served from a cached
    or derived projection, and would not guarantee read-your-own-write consistency for this
    writer's own prior writes), and the same :class:`MeshResult` return — ``outcome="answered"``
    or ``outcome="empty"``, never a bare ``bool``. It is keyed on plain ``(label, id)``, exactly
    the two arguments ``write_node`` already takes, rather than wrapped in a filter type the way
    ``has_edges`` is scoped by :class:`EdgeIdentityFilter`: a node's identity is already two
    required keyword arguments with no optional/wildcard axis the way an edge's four fields have,
    so there is nothing a filter wrapper would earn its keep by serving here.

    ``delete_node`` mirrors ``delete_edges``'s own idempotency, not its filter shape: deleting a
    ``(label, id)`` that was never written still reports success, the same reasoning
    ``delete_edges``'s own docstring states for a filter matching zero edges — a
    ``DELETE ... WHERE`` with no matching rows still succeeds, and the store now satisfies "this
    node is absent", which may already have been true. It is keyed on ``(label, id)`` for the same
    reason ``has_node`` is: that pair is this Protocol's whole notion of a node's identity, stated
    once by ``write_node`` and reused rather than re-invented by its two siblings.

    **AMENDED AGAIN, 2026-12-22.** ``edge_payloads`` joined as a new method, for the registrar's
    read-back of the predicate edge it has just written. Because this Protocol is
    ``runtime_checkable``, an implementation without ``edge_payloads`` stops passing
    ``isinstance(x, MeshGraphWriter)``.

    **AMENDED AGAIN, 2026-12-28.** ``write_record``, ``update_records``,
    ``delete_node_if_unlinked`` and ``delete_links`` joined, from sdk-linux's table of raw writes
    with no SDK method. The two that report a number use :attr:`MeshWriteResult.count`; the two
    that move a counter use :attr:`MeshWriteResult.watermark`. An implementation without them
    stops passing ``isinstance(x, MeshGraphWriter)``.

    **AMENDED A SEVENTH TIME, 2026-12-28.** ``merge_links`` joined, from batch 2 of the same
    table. It reports a number with :attr:`MeshWriteResult.count`.

    **AMENDED AN EIGHTH TIME, 2026-12-31.** ``linked_sources`` joined, from batch 3: a read beside
    :meth:`has_edges`, for the same reason it sits here (it sees this writer's own writes and
    withholds nothing). An implementation without it stops passing
    ``isinstance(x, MeshGraphWriter)``.
    """

    def write_edge(
        self,
        initiator: Initiator,
        *,
        identity: EdgeIdentity,
        payload: Mapping[str, str] = MappingProxyType({}),
    ) -> MeshWriteResult:
        """Assert one edge at ``identity``. Person or delegate only — see
        :meth:`Initiator.require_person_or_delegate`.

        Two calls whose ``identity`` differs only in ``key`` land as TWO edges, not one write
        overwriting the other — that is the property ``key`` exists to guarantee, and the
        conformance suite proves it (``one verb, two keys, two edges``) rather than trusting it.
        """

    def delete_edges(
        self, initiator: Initiator, *, identity_filter: EdgeIdentityFilter
    ) -> MeshWriteResult:
        """Remove every edge matching ``identity_filter``. Person or delegate only — see
        :meth:`Initiator.require_person_or_delegate`.

        A filter matching zero edges still reports ``written`` — the store now satisfies "no edge
        matches this filter", which may already have been true; deletion is idempotent by the same
        reasoning a ``DELETE ... WHERE`` with no matching rows still succeeds.
        """

    def has_edges(
        self, initiator: Initiator, *, identity_filter: EdgeIdentityFilter
    ) -> MeshResult:
        """Does any edge matching ``identity_filter`` exist? Person or delegate only — see
        :meth:`Initiator.require_person_or_delegate`.

        **ADDED 2026-09-30**, for a caller (the promotion adapter) that needs to check an edge's
        presence before deciding whether to write or delete it — idempotency, not routing, which
        is why this lives here rather than on the read-only :class:`MeshGraph` (whose reads may be
        served from a cached or derived projection, and would not guarantee read-your-own-write
        consistency for this writer's own prior writes).

        Returns ``MeshResult`` with ``outcome="answered"`` and ``rows`` non-empty when at least one
        edge matches, ``outcome="empty"`` when none do — never a bare ``bool``, so "determined
        absent" stays distinguishable from "could not determine" the same way every other read in
        this SDK keeps that distinction.
        """

    def linked_sources(
        self,
        initiator: Initiator,
        *,
        verb: str,
        source_labels: Sequence[str],
        source_key: str,
        target: NodeMatch,
    ) -> MeshResult:
        """How many nodes match ``target``, and the ``source_key`` value of every node carrying
        all of ``source_labels`` that has a ``verb`` link to one of them. Person or delegate only:
        ``initiator.require_person_or_delegate("graph.linked_sources")`` refuses a service.

        **ADDED 2026-12-31, batch 3 of sdk-linux's missing methods**, for the notice count and
        ``notice_mpns`` in ``promotion_stores.py``. Whether a steward's edits can be applied turns
        on whether the notice exists, so the answer must tell "no such notice" from "a notice
        with no parts".

        - **Nothing is withheld.** It sits on the writer, beside :meth:`has_edges`: it reads this
          writer's own writes and leaves nothing out for the caller's grants, because a withheld
          target would read as a missing one.
        - **One row, always.** ``{"targets": n, "sources": keys}``. ``targets`` counts the nodes
          matching ``target``, linked or not, so ``targets == 0`` is the normal answer for "no
          such target" and is ``answered``, never ``empty``. ``sources`` holds each linked
          source's ``source_key`` value once, as stored; its order is not part of the contract.
          A linked source without the property is not listed.
        - Only links from a source to a matched target count; a source that carries only some of
          ``source_labels`` does not.

        Raises ``ValueError`` before the store is asked when any of these holds: ``verb`` or
        ``source_key`` is blank or does not match :data:`LABEL_NAME_PATTERN`; ``source_labels``
        is empty, a bare ``str``, holds a blank label, holds one twice, or holds one that does
        not match :data:`LABEL_NAME_PATTERN`; ``target`` is not a :class:`NodeMatch`. It checks
        ``target``'s labels against :data:`LABEL_NAME_PATTERN` itself too, as
        :meth:`delete_links` does.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the store was asked, whether or not a node matches target | exactly one row of ``targets`` and ``sources`` | none |
        | ``failed`` | the store was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """

    def edge_payloads(
        self,
        initiator: Initiator,
        *,
        identity_filter: EdgeIdentityFilter,
        fields: Sequence[str],
    ) -> MeshResult:
        """The payload of every edge matching ``identity_filter``, limited to ``fields``. Person
        or delegate only: ``initiator.require_person_or_delegate("graph.edge_payloads")`` refuses
        a service by raising :class:`ServiceIdentityRefused`.

        **ADDED 2026-12-22**, for the registrar's read-back of the edge it has just written. It
        reads the writer's own writes (read-your-own-write), the same reason ``has_edges`` lives
        here and not on :class:`MeshGraph`. It is a new method, not a new argument on
        ``has_edges``, because this Protocol has shipped.

        ``fields`` names the payload keys to return. It must be non-empty, every entry non-blank,
        with no duplicates; otherwise ``ValueError`` names the problem, raised BEFORE the store is
        asked. A bare ``str`` is a ``ValueError`` too: it is not a sequence of names.

        One row per matching edge: ``{"subject", "verb", "object", "key", "payload"}``. ``payload``
        is a dict of ONLY the requested fields the edge carries, values as stored (strings, as
        ``write_edge`` takes them). A requested field the edge does not carry is ABSENT from
        ``payload``, not ``None``. A key that was not requested never appears. Rows are ordered by
        ``(subject, verb, object, key)``.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | one or more edges match | one or more, each a dict of ``subject``, ``verb``, ``object``, ``key`` and ``payload`` | none |
        | ``empty`` | the store was asked and no edge matches | none | none |
        | ``failed`` | the store was asked and raised or answered with an error | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """

    def write_node(
        self,
        initiator: Initiator,
        *,
        label: str,
        id: str,
        payload: Mapping[str, str] = MappingProxyType({}),
    ) -> MeshWriteResult:
        """Upsert one node of kind ``label`` at caller-supplied ``id``. Person or delegate only —
        see :meth:`Initiator.require_person_or_delegate`.

        **ADDED 2026-10-01**, opening v0.9.6 scope, for Lane 1 moving the ingest node off
        ``Neo4jIngestGraph``'s own raw driver write. ``(label, id)`` is this method's whole
        identity — the same "namespace plus caller-supplied id" shape
        :meth:`MeshVectorsWriter.write` already uses, not :class:`EdgeIdentity`'s four fields,
        because a node has no (subject, verb, object) to decompose.

        **UPSERT, not append — the opposite of ``write_edge``'s key-grants-multiplicity rule.** A
        second call with the SAME ``(label, id)`` updates that node's ``payload`` in place; it
        never lands as a second node. This is deliberate: Lane 1's ingest node is written once per
        :class:`iagent_mesh.ingest.IngestStatus` stage transition, and every one of those writes
        must reach the SAME node, the way a row update reaches the same row — if it minted a new
        node per write, "the ingest node" would stop meaning any one thing.
        """

    def has_node(self, initiator: Initiator, *, label: str, id: str) -> MeshResult:
        """Does a node of kind ``label`` at ``id`` exist? Person or delegate only — see
        :meth:`Initiator.require_person_or_delegate`.

        **ADDED 2026-10-01**, opening v0.9.7 scope — the read half ``write_node``'s own docstring
        named as something that could follow on its own packet back. Keyed on plain ``(label,
        id)``, the same two arguments ``write_node`` takes, rather than wrapped in a filter type:
        a node's identity has no optional/wildcard axis the way :class:`EdgeIdentityFilter`'s four
        fields do, so a bespoke filter would earn its keep by serving nothing here.

        Lives on the writer rather than the read-only :class:`MeshGraph`, for the SAME reason
        ``has_edges`` does: a caller needing to check a node's presence before deciding whether to
        write or delete it needs read-your-own-write consistency for THIS writer's own prior
        writes, which a `MeshGraph` read — possibly served from a cached or derived projection —
        would not guarantee.

        Returns ``MeshResult`` with ``outcome="answered"`` and ``rows`` non-empty when the node
        exists, ``outcome="empty"`` when it does not — never a bare ``bool``, the same discipline
        ``has_edges`` already applies, so "determined absent" stays distinguishable from "could
        not determine".
        """

    def delete_node(self, initiator: Initiator, *, label: str, id: str) -> MeshWriteResult:
        """Remove the node of kind ``label`` at ``id``, if one exists. Person or delegate only —
        see :meth:`Initiator.require_person_or_delegate`.

        **ADDED 2026-10-01**, opening v0.9.7 scope, alongside ``has_node`` — the cleanup half
        ``write_node``'s own docstring left open. Keyed on the same ``(label, id)`` pair
        ``write_node`` and ``has_node`` use, this Protocol's one notion of a node's identity.

        Idempotent, the SAME reasoning ``delete_edges`` states for its own filter: a ``(label,
        id)`` matching no node still reports ``written``, because the store now satisfies "this
        node is absent", which may already have been true — deletion is idempotent by the same
        reasoning a ``DELETE ... WHERE`` with no matching rows still succeeds. An implementation
        that reported failure for a never-written ``(label, id)`` would be treating "nothing to
        delete" as an error, which is exactly the defect this contract refuses.

        **STATED, 2026-10-02 (closing the gap ia-74 routed: "is it refused, DETACHed, or
        left?"): a node that still has edges naming it is IMPLEMENTATION-DEFINED, not fixed by
        this Protocol — refuse, detach-and-delete, or delete-and-leave-dangling are all
        conforming, and this is a deliberate non-mandate, not an oversight.**

        ``write_node``/``has_node``/``delete_node`` key on ``(label, id)``; ``write_edge``/
        ``has_edges``/``delete_edges`` key on ``EdgeIdentity``'s ``(subject, verb, object, key)``.
        Nothing in this Protocol couples the two spaces — an edge's ``subject``/``object`` are
        opaque strings, never validated against a node's ``(label, id)`` at write time.

        **Why no universal answer: the three choices are not equally available on every
        backend.** A property-graph store (Neo4j and similar) cannot represent a dangling
        relationship at all — every relationship requires two live endpoint nodes, so deleting a
        node that still has edges either fails outright or must ``DETACH``-delete them with it;
        "leave" is not a storage state that backend can be in. A triple store has no such
        constraint — a dangling reference is an ordinary, representable fact there, and "leave"
        costs that implementation nothing. Mandating "leave" at the Protocol level would make it
        unimplementable on the first backend; mandating "refuse" or "DETACH" would force a
        referential-integrity walk the second backend's model does not otherwise require. Each
        implementation picks the one its own backend actually supports and **documents which**,
        on this method, in its own words — the same "a conscious, discoverable choice, not an
        accident of the backend's native constraints" discipline this Protocol already asks of
        every behavioral fork. Conformance can and should assert the implementation DOCUMENTS its
        choice; it cannot assert WHICH one, because there is no universal right answer to assert
        against.

        For a Neo4j-backed implementation specifically: refuse or ``DETACH DELETE`` are the only
        two storage-level options. A caller who wants delete-then-clean-edges can always do that
        itself with an explicit ``delete_edges`` call first, regardless of which choice this
        method's own implementation makes — that composition works under either.
        """

    def write_record(
        self,
        initiator: Initiator,
        *,
        label: str,
        id: str,
        properties: Mapping[str, RecordValue],
        on_create: Mapping[str, RecordValue] = MappingProxyType({}),
        links: Sequence[RecordLink] = (),
        sequence: str,
    ) -> MeshWriteResult:
        """Write one record, its links and its watermark in ONE transaction. Person or delegate
        only: ``initiator.require_person_or_delegate("graph.write_record")`` refuses a service.

        **ADDED 2026-12-28**, for a writer that today keeps a record, the links from it and a
        change counter in step by hand (sdk-linux's table, row 1).

        In one transaction:

        - the node at ``(label, id)`` is upserted, as :meth:`write_node` does, and ``properties``
          are set on it, ``None`` clearing a property. ``on_create`` is set only when the node is
          new, so a value such as a creation time survives every later write;
        - each :class:`RecordLink` is merged from the record outward, and its target is created
          if absent. Its ``target_properties`` are set on the target and its ``target_clear``
          names removed from it. Links the record already has and this call does not name are
          left alone;
        - the counter named ``sequence`` moves up by one, and the new value is stored on the
          record as ``watermark``.

        **THE COUNTER.** It moves FIRST, before any other write in the transaction, here and in
        :meth:`update_records`, so two writes at once take it in the same order and neither can
        hold what the other waits for. Where a counter of that name already exists, the write
        continues it; only a new counter starts at 1. A reader that applies the records with a
        higher ``watermark`` than the last it applied would skip every record written after a
        restart from 0. How a counter is stored is the implementation's; invincible-agent's keeps
        ``answer_artifact`` as the ``value`` of a ``WatermarkSequence`` node.

        It returns ``MeshWriteResult.written(watermark=...)`` with that value. On ``failed`` or
        ``unreachable`` nothing of the call is kept: no node, no link, no counter step.

        Raises ``ValueError``, before the store is asked, when ``label``, ``id`` or ``sequence`` is
        blank; when a property name is blank or one of :data:`RECORD_RESERVED_PROPERTIES`; when
        a value is not a :data:`RecordValue`; when a name is in both ``properties`` and
        ``on_create``; when an entry of ``links`` is not a :class:`RecordLink`; when two links
        share ``(verb, target_label, target_key)``; or when two links reach the same target,
        ``(target_label, target_key)``, by different verbs and one names in ``target_clear`` a
        property the other names in ``target_properties``, with ``None`` as with a value (added
        2027-01-01). A clear is part of the one transaction: on ``failed`` or ``unreachable``
        nothing is cleared.
        """

    def update_records(
        self,
        initiator: Initiator,
        *,
        label: str,
        equals: Mapping[str, RecordValue],
        set: Mapping[str, RecordValue] = MappingProxyType({}),
        append: Mapping[str, str] = MappingProxyType({}),
        only_if_absent: Sequence[str] = (),
        only_if_present: Sequence[str] = (),
        sequence: str,
    ) -> MeshWriteResult:
        """Update every ``label`` record that matches, and move the watermark, in ONE
        transaction. Person or delegate only:
        ``initiator.require_person_or_delegate("graph.update_records")`` refuses a service.

        **ADDED 2026-12-28**, for an archive toggle and a stamp over a case's records (sdk-linux's
        table, row 2).

        A record matches when each property in ``equals`` has that value, each name in
        ``only_if_absent`` is unset on it, and each name in ``only_if_present`` is set. The match
        and the update read the same state: no other write lands between them. On every match:
        ``set`` is set, ``None`` clearing; each ``append`` string is added to the end of that list
        property, which is created when unset. When one or more records matched, the counter
        named ``sequence`` moves up by ONE, before any record is changed (THE COUNTER, on
        :meth:`write_record`), and that one value is stored on each as ``watermark``.

        It returns ``MeshWriteResult.written(count=n, watermark=w)``: ``n`` records matched, and
        ``w`` is set only when ``n`` is 1 or more. With ``n`` of 0 nothing was written and the
        counter did not move; that is how "already in that state" reads. On ``failed`` or
        ``unreachable`` nothing of the call is kept.

        Raises ``ValueError``, before the store is asked, when ``label`` or ``sequence`` is
        blank; when ``equals`` is empty (it would match every record of the label) or compares
        with ``None``; when ``set`` and ``append`` are both empty, or share a name; when ``set``
        or ``append`` names one of :data:`RECORD_RESERVED_PROPERTIES`; when a name is blank or a
        value is not a :data:`RecordValue` (an ``append`` value must be a string); or when a name
        is in both ``only_if_absent`` and ``only_if_present``. A bare ``str`` given for either of
        those two is a ``ValueError`` too: it is not a sequence of names.
        """

    def delete_node_if_unlinked(
        self, initiator: Initiator, *, label: str, id: str
    ) -> MeshWriteResult:
        """Delete the node at ``(label, id)`` only if no link of any type or direction touches
        it. Person or delegate only:
        ``initiator.require_person_or_delegate("graph.delete_node_if_unlinked")`` refuses a
        service.

        **ADDED 2026-12-28**, for a cleanup that must never take a node still in use (sdk-linux's
        table, row 4). It is a new method, not a mode of :meth:`delete_node`, because that
        method's handling of a linked node is the implementation's choice and this one's is
        not.

        It returns ``MeshWriteResult.written(count=1)`` when the node was deleted, and
        ``written(count=0)`` when there is no such node or it is still linked. :meth:`has_node`
        tells those two apart. Raises ``ValueError``, before the store is asked, when ``label``
        or ``id`` is blank.
        """

    def delete_links(
        self, initiator: Initiator, *, verb: str, source: NodeMatch, target: NodeMatch
    ) -> MeshWriteResult:
        """Delete every ``verb`` link from a node matching ``source`` to a node matching
        ``target``. Never deletes a node. Person or delegate only:
        ``initiator.require_person_or_delegate("graph.delete_links")`` refuses a service.

        **ADDED 2026-12-28**, for removing the links one ingest wrote between two kinds of node
        (sdk-linux's table, row 5). It is a new method beside :meth:`delete_edges`, which keys on
        :class:`EdgeIdentity` and cannot name the nodes at either end.

        It returns ``MeshWriteResult.written(count=n)``, ``n`` the links deleted. ``n`` of 0 is
        a replay that found nothing left to do, not a failure. Raises ``ValueError``, before the
        store is asked, when ``verb`` is blank or ``source`` or ``target`` is not a
        :class:`NodeMatch`. It checks each label against :data:`LABEL_NAME_PATTERN` itself too,
        so a ``NodeMatch`` built without validation cannot put a label in the query.
        """

    def merge_links(
        self,
        initiator: Initiator,
        *,
        verb: str,
        source_labels: Sequence[str],
        source_key: Mapping[str, RecordValue],
        target: NodeMatch,
        properties: Mapping[str, RecordValue] = MappingProxyType({}),
    ) -> MeshWriteResult:
        """For every node matching ``target``, merge one ``verb`` link to it from the node that
        carries every one of ``source_labels`` and the ``source_key`` values, making that node if
        none exists, and set ``properties`` on each link. Person or delegate only:
        ``initiator.require_person_or_delegate("graph.merge_links")`` refuses a service.

        **ADDED 2026-12-28, batch 2 of sdk-linux's missing methods**, for a steward's part
        corrections, which link a part to the notices of one ingest (``promotion_stores.py``).
        Removing a link is :meth:`delete_links`.

        - **Nothing matched, nothing made.** When no node matches ``target`` the count is 0 and
          no source node is made. The source exists to be linked.
        - **One link per pair.** A repeated call finds the link and sets its properties again.
          It never adds a second link.
        - **A ``None`` value removes that property from the link.** Every other value is set as
          given, and keeps its type. The source node's own properties are only ``source_key``,
          set when the node is made. Neither ``source_key`` nor ``properties`` may hold
          ``RECORD_RESERVED_PROPERTIES``' ``watermark``.

        It returns ``MeshWriteResult.written(count=n)``, with ``n`` the number of target nodes
        linked, whether each link was new or already there.

        Raises ``ValueError`` before the store is asked when any of these holds: ``verb`` is
        blank; ``source_labels`` is empty, a bare ``str``, holds a blank label, holds one
        twice, or holds one that does not match :data:`LABEL_NAME_PATTERN`; ``source_key`` is empty, has a blank name, holds ``None`` or names
        ``watermark``; ``properties`` has a blank name or names ``watermark``; a value is not a
        :data:`RecordValue`; ``target`` is not a :class:`NodeMatch`. It checks ``target``'s labels
        against :data:`LABEL_NAME_PATTERN` itself too, as :meth:`delete_links` does.
        """


#: The value types a vectors payload carries: a string, a boolean, a timezone-aware datetime, or
#: a sequence of strings (a list is accepted and reads back as the same strings; a bare str is a
#: string, never a sequence). Anything else is refused.
PayloadValue = Union[str, bool, datetime, tuple[str, ...]]


@runtime_checkable
class MeshVectorsWriter(Protocol):
    """Upsert and relocate within a declared collection. **THE EMBEDDING CONTRACT IS SYMMETRIC
    WITH THE READ SIDE**: :class:`MeshVectors` states "the vector is computed by the caller today"
    as the DEFECT — two implementations handed the same text could embed with two different
    models against one stored index, silently. This Protocol is the fix on the write side: the
    writer holds an injected :class:`Embedder`, embeds internally, and stamps
    :class:`CollectionMarker` from the SAME probe — never a constant, never the caller's job.

    **TWO METHODS BECAUSE TWO CALLERS WANT DIFFERENT THINGS, AND CONFLATING THEM IS THE HAZARD
    RULED AGAINST 2026-09-27.** A normal write hands text; `write` embeds it via this writer's own
    `Embedder` and nothing else may supply a vector for that path. A RELOCATION — moving an
    existing object to a vector computed elsewhere, a re-embed migration, a backfill from a batch
    job — is the only legitimate reason a caller ever holds a precomputed vector, and `relocate`
    is the one and only door for it. A single `write(..., vector=None)`-shaped method that accepts
    either would make "supply your own vector" a normal-looking parameter on the everyday path,
    which is exactly the shortcut this split exists to foreclose.

    **AMENDED 2026-09-30, ON THE PROMOTION ADAPTER'S OWN REJECTION PACKET BACK** (``ia-74/lane/74``
    — see :class:`MeshGraphWriter`'s own 2026-09-30 amendment note for the full context). The
    adapter's third need, "any delete on the vectors writer," had no existing path here at all —
    unlike the graph writer's two needs, this one is genuinely new capability, cleanly additive
    because ``id`` is already first-class identity on this Protocol (unlike the graph writer's
    payload/identity split, nothing here is walled off from being addressed directly).

    **AMENDED 2026-10-07 — OPENS v0.9.9 SCOPE, THE WRITE_NODE/HAS_NODE/DELETE_NODE PARITY ASK.**
    :class:`MeshGraphWriter` carries a complete write/has/delete trio for a node's identity
    (``write_node``/``has_node``/``delete_node``, all keyed on ``(label, id)``). This Protocol has
    carried `write`/`delete` since 2026-09-30 but never grew the existence-check sibling — `has`
    closes exactly that gap, keyed on the same ``(collection, id)`` pair `write`/`relocate`/
    `delete` already use. Parity is in SHAPE, not in NAME: this Protocol keeps its own short
    `write`/`relocate`/`delete`/`has` names rather than adopting `write_node`-style suffixes,
    because `MeshVectorsWriter` has no edge/node distinction to disambiguate against — the
    `_node` suffix on the graph writer's trio exists to tell those three apart from
    `write_edge`/`has_edges`/`delete_edges` on the SAME Protocol, a problem this Protocol does
    not have.

    **Amended 2026-12-14: ``write_with_payload``, and how an id becomes a key.** This Protocol has
    shipped in tagged releases since 0.9.5, so carrying properties is a new method rather than a
    new keyword on ``write``. A keyword would let an implementation without it pass ``isinstance``
    and then raise ``TypeError`` at the call.

    ``id`` is the caller's name for the object. When ``id`` is already a key the store accepts
    unchanged (for a store keyed by UUID, a UUID in canonical lower-case form), the writer stores
    the object under exactly that key. Otherwise the writer derives the key from ``(collection,
    id)`` by a rule it documents and never changes. ``write``, ``write_with_payload``,
    ``relocate``, ``delete`` and ``has`` all turn an id into a key the same way. A collection that
    already holds rows written under another derivation keeps its keys when the caller passes each
    row's existing key as ``id``.

    **Amended 2026-12-16: embed reuse.** With each object it embeds, the writer stores an *embed key*
    computed from everything that feeds the embedding: the text, the embedder's identity (its model,
    the model's version and the dimension), and any prefix or instruction the writer adds. Each
    implementation documents what its key covers. When ``write`` or ``write_with_payload`` finds the
    object at that id already holding a vector stored under an equal embed key, it reuses that vector
    and does not call the embedder; otherwise it embeds. A reused vector is ``written``, even when the
    embedder is down. ``relocate`` removes the stored embed key, because the vector no longer comes
    from the embedder, and ``written_without_vector`` stores none. The embed key is one of the
    writer's own properties, so a payload carrying its name is refused.
    """

    def write(
        self,
        initiator: Initiator,
        *,
        collection: str,
        id: str,
        text: str,
        domains: Sequence[str] = (),
        vector_required: bool = True,
    ) -> MeshWriteResult:
        """Upsert one object by a caller-supplied deterministic id, embedding ``text`` via this
        writer's injected :class:`Embedder`.

        ``vector_required`` DEFAULTS ``True``. When the embed fails and the caller has not passed
        ``vector_required=False``, the write is REFUSED — never silently completed without a
        vector, which is the sixty-seven-day silent-BM25 defect replayed at write time. Passing
        ``vector_required=False`` is the caller saying, at this call, that a vectorless write is
        acceptable; the writer must never decide that on its own.

        ``write`` is ``write_with_payload`` with an empty payload: a ``write`` after a
        ``write_with_payload`` leaves the object with no payload.
        """

    def write_with_payload(
        self,
        initiator: Initiator,
        *,
        collection: str,
        id: str,
        text: str,
        payload: Mapping[str, PayloadValue],
        domains: Sequence[str] = (),
        vector_required: bool = True,
    ) -> MeshWriteResult:
        """Upsert one object as ``write`` does, and store ``payload`` with it. The embedding (embed
        reuse included), the meaning of ``vector_required`` and the identity gate are the same as
        ``write``'s.

        Each write replaces the whole object. After it, the object holds exactly this write's
        payload plus what the writer sets itself. A key an earlier write carried and this one
        omits is gone. A caller that omits a key on purpose, meaning "not declared", must not find
        an older value still there.

        Refused before the store is touched, with a detail naming the key:

        - a key the writer sets itself (its text, domains or id property, or anything else it
          stamps; each implementation names its own and documents them);
        - a value that is not a :data:`PayloadValue` (an int, float, mapping, None, or a datetime
          without a timezone).

        ``written_without_vector`` (only through ``vector_required=False``) stores the payload
        too.
        """

    def relocate(
        self, initiator: Initiator, *, collection: str, id: str, vector: Sequence[float]
    ) -> MeshWriteResult:
        """Move an existing object to a PRECOMPUTED vector. RELOCATION ONLY.

        Never a shortcut for `write` — this method does not embed, does not accept ``text``, and
        an implementation must refuse a vector whose length does not match this writer's declared
        dimension rather than storing a vector no query at this dimension could ever retrieve.
        """

    def delete(self, initiator: Initiator, *, collection: str, id: str) -> MeshWriteResult:
        """Remove one object by its caller-supplied ``id`` within ``collection``. Person or
        delegate only — see :meth:`Initiator.require_person_or_delegate`.

        **ADDED 2026-09-30**, symmetric with `write`/`relocate`: ``id`` is the same first-class
        identity those two already address by. Idempotent, the same reasoning
        :meth:`MeshGraphWriter.delete_edges` states for its own filter — an ``id`` that matches
        nothing still reports ``written``, because the store now satisfies "this id is absent",
        which may already have been true.
        """

    def has(self, initiator: Initiator, *, collection: str, id: str) -> MeshResult:
        """Does an object at ``id`` within ``collection`` exist?

        **ADDED 2026-10-07**, opening v0.9.9 scope — the existence-check sibling `write`/
        `relocate`/`delete` never grew, closing the parity gap against
        :meth:`MeshGraphWriter.has_node`/:meth:`MeshGraphWriter.has_edges`. The same idempotency
        need those two serve: a caller deciding whether to `write` or `delete` an ``id`` needs to
        know which one applies first, and a `MeshVectors` read (possibly served from a stale or
        eventually-consistent index) would not guarantee read-your-own-write consistency for THIS
        writer's own prior writes — the identical reasoning :meth:`MeshGraphWriter.has_node`'s own
        docstring states for living on the writer rather than the read-only Protocol.

        Keyed on plain ``(collection, id)``, the same two arguments `write`/`relocate`/`delete`
        already take — no filter wrapper, because this Protocol's identity has no optional or
        wildcard axis a wrapper would earn its keep by serving.

        Returns :class:`MeshResult` with ``outcome="answered"`` and ``rows`` non-empty when the
        object exists, ``outcome="empty"`` when it does not — never a bare ``bool``, the same
        discipline ``has_edges``/``has_node`` already apply, so "determined absent" stays
        distinguishable from "could not determine".
        """


ONTOLOGY_WRITE_OPERATIONS = ("ontology.upsert", "ontology.append", "ontology.replace_properties")
"""The operation names a ``MeshOntologyWriter`` answers to, as they appear in refusal details,
``WriteRecord.operation`` and a writer's ``service_capabilities`` keys (``upsert`` cannot be opened
to a service, so it is never a valid key there)."""


class WriteRecord(BaseModel):
    """What a writer passes to its record sink before an admitted ``append`` or
    ``replace_properties`` runs. It names the writer: the service itself when a service writes.
    ``capability`` is set exactly when a service was admitted by holding one. ``on_behalf_of`` is
    the initiator's own ``on_behalf_of``, so a delegate's write records the person it acted for
    (provenance, never a gate input). It is an audit record, never part of the result.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: str
    kind: Literal["person", "service", "delegate"]
    operation: str
    graph: str
    iri: str
    capability: Optional[str] = None
    on_behalf_of: Optional[str] = None


@runtime_checkable
class MeshOntologyWriter(Protocol):
    """Named writes over the RDF store, GRAPH-scoped by construction. Ruled 2026-09-27 to close
    the defect :class:`MeshOntology`'s own docstring now names: three of doc-tools' four
    SPARQL-emitting plugins insert into Jena's *default* graph, invisible to the mesh resolver,
    because nothing at the write call forces scoping. See
    ``iagent_mesh.writers.jena.JenaOntologyWriter`` for the reference implementation this SDK
    ships.

    ``graph`` is REQUIRED on `upsert`, never optional. The read side's `graph` is optional because
    a read can legitimately mean "anywhere within scope"; a write choosing "anywhere" is precisely
    the unscoped default-graph insert this Protocol exists to make impossible to express, so the
    asymmetry with the read Protocol's optional `graph` is deliberate, not an inconsistency.

    **Identity rule, ruled 2026-12-18.** `upsert`: person or delegate only, unchanged.
    `append` and `replace_properties`: person or delegate, or a service under three conditions:
    (1) the implementation was configured with a capability for that operation; (2) the
    deployment's decider grants that capability to the service's identity, which is
    ``initiator.authz_id or initiator.subject``; (3) a record sink is configured.

    Every admitted call to these two methods is passed to the record sink as a
    :class:`WriteRecord` BEFORE the store is written. If the sink raises, the call is `refused`
    and nothing is written, so no write happens unrecorded. A person's or delegate's call is
    recorded too when a sink is configured; with no sink it proceeds.

    A service is refused, with a detail naming the operation and the capability, when any of
    these holds: no capability is configured for the operation; the decider says no; the decider
    raises (fail closed; the detail names the exception type); there is no sink.
    """

    def upsert(
        self, initiator: Initiator, *, graph: str, iri: str, triples: Sequence[str]
    ) -> MeshWriteResult:
        """Replace every triple this writer previously wrote for ``iri`` within ``graph`` with
        ``triples`` — delete-then-insert, both halves GRAPH-scoped to the same graph, in one
        update so there is no window where the graph holds neither the old state nor the new one.

        Person or delegate only. An implementation must refuse (never silently default) an empty
        ``graph`` — see :meth:`Initiator.require_person_or_delegate` for the identity boundary and
        the reference implementation for the refusal shape on an unscoped request.
        """

    def append(
        self, initiator: Initiator, *, graph: str, iri: str, triples: Sequence[str]
    ) -> MeshWriteResult:
        """Insert ``triples`` into ``graph``, GRAPH-scoped. Deletes nothing, which makes this the
        method for append-only records. Ruled 2026-12-18.

        Identity: person or delegate, or a service that passes the capability rule in the
        class docstring. An empty or malformed ``graph`` or ``iri``, and empty ``triples``, are
        ``refused``.

        Each element of ``triples`` must be exactly ONE statement whose subject is ``<iri>``: a
        predicate that is an IRI ref (or ``a``), an object that is an IRI ref or a quoted literal
        with optional ``^^<datatype>`` or ``@lang``, then a final ``.``. Anything else is
        `refused`, naming the 0-based index of the triple; this is checked before identity, so a
        refused input is never recorded. (`upsert` does not apply this rule.)

        | outcome       | when                                                           |
        |---------------|----------------------------------------------------------------|
        | `written`     | the store accepted the insert                                  |
        | `refused`     | identity not admitted, record sink raised, or input is bad     |
        | `failed`      | the store answered with an error                               |
        | `unreachable` | transport error, or the store answered 502, 503 or 504        |
        """

    def replace_properties(
        self, initiator: Initiator, *, graph: str, iri: str,
        predicates: Sequence[str], triples: Sequence[str],
    ) -> MeshWriteResult:
        """For each predicate in ``predicates``, delete ``<iri> <predicate> ?o`` within
        ``graph``, then insert ``triples`` into ``graph``, both halves in ONE update request.
        Triples of ``iri`` with any other predicate are untouched; that is the difference from
        :meth:`upsert`, which deletes every triple of the IRI. Ruled 2026-12-18.

        The caller's obligation, stated and not parsed: every triple's subject is ``iri`` and its
        predicate is in ``predicates``. Refused when ``predicates`` or ``triples`` is empty, any
        predicate is not a safe absolute IRI, or ``graph`` or ``iri`` is bad. Identity as for
        :meth:`append`.

        Each triple must follow the :meth:`append` shape rule, and its predicate must also be one
        of ``predicates`` (``a`` only when ``rdf:type`` is named); otherwise `refused`.

        | outcome       | when                                                           |
        |---------------|----------------------------------------------------------------|
        | `written`     | the store accepted the update                                  |
        | `refused`     | identity not admitted, record sink raised, or input is bad     |
        | `failed`      | the store answered with an error                               |
        | `unreachable` | transport error, or the store answered 502, 503 or 504        |
        """


@runtime_checkable
class MeshCatalogueWriter(Protocol):
    """A catalogue write for a tool's properties. Added 2026-12-22 for the invincible-agent
    registrar, which writes a tool's properties to the catalogue when the tool registers.

    It is a sibling of :class:`MeshCatalogue`, not a method on it, because the read Protocols stay
    read-only (see "the write half, ruled 2026-09-27"). It has one method, ``write_tool``. URNs
    are opaque: carried and compared, never parsed, as :class:`MeshCatalogue` says.
    """

    def write_tool(
        self,
        initiator: Initiator,
        *,
        urn: str,
        description: str = "",
        properties: Mapping[str, str] = MappingProxyType({}),
    ) -> MeshWriteResult:
        """Write a tool's description and custom properties to the catalogue, keyed by ``urn``.
        The DataHub implementation maps this to one properties aspect on the tool's model entity.

        Person or delegate only: ``initiator.require_person_or_delegate(...)``. A service is
        refused by raising :class:`ServiceIdentityRefused`.

        UPSERT BY URN, AND IT REPLACES. A second write to the same ``urn`` replaces the
        description and the WHOLE property map. A key present in the first write and absent from
        the second is gone afterwards. It never merges, because a tool registered again with
        fewer properties must not keep stale ones. An empty ``description`` means no description.

        ``ValueError`` is raised BEFORE the store is asked when ``urn`` is blank, when any
        property key is blank, or when any property value is not a ``str``. A bool or an int is
        refused, not coerced.

        This does NOT check that ``urn`` names a known tool or class. The catalogue holds what it
        is given.

        | outcome | when | detail |
        |---|---|---|
        | ``written`` | the catalogue accepted the write | none |
        | ``failed`` | the catalogue was asked and raised or answered with an error | required |
        | ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | required |

        ``refused`` is not returned: identity and input failures raise. ``written_without_vector``
        never applies, because nothing here carries a vector.
        """


# ── the governed query path: MeshGraphExplore, DRAFT — docs/governed_query_path_spec.md ────────


class EntityFields(BaseModel):
    """One entity named, with the declared properties a route read was asked for: its ``uri``,
    its ``label`` and ``fields``, keyed by exactly the names asked, in the order asked. A
    property the entity lacks is ``None``. Returned only for an entity that passed the gate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    uri: str
    label: str
    fields: Mapping[str, object]


class EntityIdentity(BaseModel):
    """One graph entity named, and nothing about it read: its ``uri`` and its ``label``.

    An identity is not harmless because it carries no content. That an entity EXISTS, what kind
    it is, and what it is joined to are facts about it, and :class:`MeshGraphExplore` gates them
    exactly as it gates content (spec §1).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    uri: str
    label: str


class EntityContent(BaseModel):
    """One entity's readable properties, returned only for an entity the initiator may read."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    uri: str
    properties: Mapping[str, object]


class RedactionRecord(BaseModel):
    """What one :class:`MeshGraphExplore` call gated out, as written to the audit sink.

    **AUDIT ONLY. Never in-band** (spec §2). It is written by the implementation as a side
    effect, never placed on the :class:`MeshResult` it returns, and never shown to the initiator
    or to the model acting for them. Even a bare count tells the reader that something matched
    and was hidden, and "nothing was hidden" and "N things were hidden" are different answers.
    ``MeshResult`` has no field to carry it (its ``extra`` is ``forbid``), and ``detail`` must
    not mention it either.

    ``operation`` is the name the call passed to :meth:`Initiator.require_person`, for example
    ``graph.explore.discover``. ``subject`` is the initiator's own subject, carried as received.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    subject: str
    operation: str
    redacted_count: int = Field(ge=0)


def _check_page_bounds(n_items: int, cap: int, cut_short_by: int) -> None:
    """The two rules every page shares: it never exceeds its cap, and is cut short only when full."""
    if n_items > cap:
        raise ValueError(f"{n_items} items on a page whose cap is {cap}")
    if cut_short_by and n_items != cap:
        raise ValueError(
            f"cut_short_by={cut_short_by} but the page holds {n_items} of a cap "
            f"of {cap}. A page is cut short only when it is full"
        )


class ExplorePage(BaseModel):
    """The rows of one answered :class:`MeshGraphExplore` read, and whether the cap cut them short.

    An answered ``discover``, ``traverse`` or ``fetch_content`` carries exactly one of these as its
    only row. ``cap`` is the implementation's declared ``RESULT_CAP``. ``cut_short_by`` is how many
    more entities passed the gate than ``items`` holds; ``0`` means the page is complete. Ruled
    2026-12-14: the engine's owner sets the cap, and a result must say when it was cut short and by
    how much.

    **``cut_short_by`` counts only entities that passed the gate.** An entity the initiator may
    not read is never counted here. Counting it would put a redaction count in the answer, which
    condition C2 forbids. What the cap left out the initiator could read by narrowing the query;
    what the gate left out it never learns of.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[Union[EntityIdentity, EntityContent], ...] = Field(min_length=1)
    cap: int = Field(ge=1)
    cut_short_by: int = Field(ge=0)

    @model_validator(mode="after")
    def _within_the_cap(self) -> "ExplorePage":
        _check_page_bounds(len(self.items), self.cap, self.cut_short_by)
        return self


#: The operation names each :class:`MeshGraphExplore` method passes to
#: :meth:`Initiator.require_person`, and writes as ``RedactionRecord.operation``.
EXPLORE_OPERATIONS: tuple[str, ...] = (
    "graph.explore.discover",
    "graph.explore.traverse",
    "graph.explore.fetch_content",
    "graph.explore.count_accessible",
)


@runtime_checkable
class MeshGraphExplore(Protocol):
    """A bounded catalog of graph reads that a model combines at run time. **DRAFT; NOT BUILT
    ANYWHERE.** The spec is ``docs/governed_query_path_spec.md``.

    Separate from :class:`MeshGraph` on purpose. Each ``MeshGraph`` verb was reviewed on its
    own and has one known access shape. Here a model chooses which of four operations to call,
    in what order and with what arguments, and no person reviews that combination before it
    runs. So every combination must be safe by construction, and that rests on three
    conditions, each of which every method keeps:

    1. **Gate before the answer is built** (spec §1). Every entity a response is built from is
       checked against the initiator's need-to-know BEFORE it is placed in ``rows``, counted, or
       followed: identities, counts and content alike. Nothing is assembled and then filtered.
       So a query whose every match is hidden returns exactly what a query that matches nothing
       returns, and an entity's existence, label and neighbours cannot be learned by asking.
    2. **What was gated out is recorded for audit, never returned** (spec §2). See
       :class:`RedactionRecord`. ``rows`` carries only what passed; ``detail`` says nothing
       about what did not; there is no ``denied`` list and no count.
    3. **The person's identity, never the engine's** (spec §3). Every method calls
       ``initiator.require_person("graph.explore.<op>")`` first and gates on that initiator's
       own subject. A service identity is refused with :class:`ServiceIdentityRefused` and a
       delegate with :class:`DelegateIdentityRefused`: these are reads, and reads are person-only.
       The engine's own identity is never the gate input.

    ``iagent_mesh.conformance.check_graph_explore_contract`` tests an implementation against all
    three, from a fixture the implementer builds.

    **Result caps** (spec §4, ruled 2026-12-14). An implementation declares ``RESULT_CAP``, the
    most items one answer holds; the engine's owner sets the number, and this interface sets none.
    An answered ``discover``, ``traverse`` or ``fetch_content`` carries one :class:`ExplorePage`,
    which says whether the cap cut it short and by how much, counting only entities that passed
    the gate. ``count_accessible`` returns one number and is never cut short: a count that could
    not finish is ``failed``, never a smaller number.

    ``traverse`` takes no depth, so a walk of more than one hop cannot be asked for; that check
    tests it, by the signature and by a fixture entity two hops from the hub. Also from the spec:
    every method runs in the driver's read-only transaction mode, which the check tests through
    its ``read_only_transactions`` hook.
    """

    #: This interface answers one way, so its results carry no mode.
    MODES: tuple[str, ...] = ()

    #: The most items one answer holds. Declared by every implementation, with no default here:
    #: an implementation that does not declare it is not a ``MeshGraphExplore``.
    RESULT_CAP: int

    def discover(
        self, initiator: Initiator, *, label: str, name_contains: Optional[str] = None
    ) -> MeshResult:
        """Identities of the entities with ``label`` (and, if given, a name containing
        ``name_contains``) that the initiator may read.

        **Gated before row construction, over identities.** A match the initiator may not read
        is dropped before it becomes a row, and its drop is a :class:`RedactionRecord`.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | at least one match passes the gate | exactly one ``ExplorePage`` of ``EntityIdentity``, one per match that passed, up to the cap | none |
        | ``empty`` | no match passes the gate, whether nothing matched or every match was gated out | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...

    def traverse(
        self,
        initiator: Initiator,
        *,
        from_identity: str,
        relationship: Optional[str] = None,
        to_label: Optional[str] = None,
    ) -> MeshResult:
        """Identities one hop from ``from_identity`` that the initiator may read. One hop only:
        there is no depth argument.

        **Gated before row construction, over identities, at both ends.** ``from_identity`` must
        itself pass the gate; if it does not, the answer is ``empty``, the same as for a uri that
        does not exist. Each neighbour must pass before it becomes a row.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the start passes the gate and at least one neighbour does | exactly one ``ExplorePage`` of ``EntityIdentity``, one per neighbour that passed, up to the cap | none |
        | ``empty`` | the start is absent or gated out, or no neighbour passes the gate | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...

    def fetch_content(self, initiator: Initiator, *, identities: Sequence[str]) -> MeshResult:
        """Content of each of ``identities`` that the initiator may read.

        **Gated per identity before content is attached.** An identity that is absent and one
        that is gated out are both simply missing from ``rows``; the answer never says which.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | at least one identity passes the gate | exactly one ``ExplorePage`` of ``EntityContent``, one per identity that passed, up to the cap | none |
        | ``empty`` | none passes, whether absent or gated out | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...

    def count_accessible(
        self, initiator: Initiator, *, label: str, name_contains: Optional[str] = None
    ) -> MeshResult:
        """How many of the entities ``discover`` would return for the same arguments.

        **Gate, then aggregate.** Only entities that passed the gate are counted. A count is
        always an answer, zero included, so a label whose every match is gated out and a label
        with no matches both answer ``0``.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the store was asked | exactly one row, an ``int`` of zero or more | none |
        | ``failed`` | the store was asked and raised, or stopped before counting every match | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...


# ── route reads: MeshGraphRouteReads, code-only (G1–G6, ruled 2026-12-18) ────────────────────


class ClosureStep(BaseModel):
    """One node reached by :meth:`MeshGraphRouteReads.closure`, and how it was reached.

    ``hops`` is the length of the shortest gated path from the start; ``via`` is the uri of the
    predecessor on one such path (the start itself when ``hops == 1``). Every node on that path
    passed the gate, so ``via`` is never an identity the initiator may not read.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    uri: str
    label: str
    hops: int = Field(ge=1)
    via: str


class NeighbourCheck(BaseModel):
    """Whether one start passed the gate and has at least one neighbour that does too."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    uri: str
    has_neighbour: bool


class RoutePage(BaseModel):
    """The rows of one answered :meth:`~MeshGraphRouteReads.find` or ``closure`` read: one page.

    ``cap`` is the implementation's declared ``RESULT_CAP``. ``cut_short_by`` is how many more
    entities passed the gate than this page holds, and counts only entities that passed (as in
    :class:`ExplorePage`). ``next_cursor`` is the opaque continuation (G5): it is present when,
    and only when, the page was cut short.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[Union[EntityIdentity, ClosureStep], ...] = Field(min_length=1)
    cap: int = Field(ge=1)
    cut_short_by: int = Field(ge=0)
    next_cursor: Optional[str] = None

    @model_validator(mode="after")
    def _within_the_cap(self) -> "RoutePage":
        _check_page_bounds(len(self.items), self.cap, self.cut_short_by)
        if self.next_cursor == "":
            raise ValueError("next_cursor is an empty string. An empty cursor is not 'no cursor'")
        if (self.next_cursor is not None) != (self.cut_short_by > 0):
            raise ValueError(
                f"cut_short_by={self.cut_short_by} with next_cursor={self.next_cursor!r}. A page "
                f"that was cut short must carry a cursor to the rest, and only such a page "
                f"carries one"
            )
        return self


class CountedPage(BaseModel):
    """The rows of one answered :meth:`~MeshGraphRouteReads.neighbours` read: one page by offset.

    ``cap`` is the implementation's declared ``RESULT_CAP``. ``offset`` is where the page starts
    in the ordered, gated neighbours and ``total`` is how many there are in all. ``total`` counts
    only entities that passed the gate (as ``cut_short_by`` does in :class:`ExplorePage`), never
    one gated out. ``items`` may be empty: the start passed the gate and has no neighbour that
    did, or ``offset`` is at or past ``total``. Items are :class:`EntityIdentity` when no
    ``fields`` were asked and :class:`EntityFields` when they were, never a mix. A page is never short except at the end, never
    over the cap, and empty exactly when ``offset >= total``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[Union[EntityIdentity, EntityFields], ...]
    cap: int = Field(ge=1)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)

    @model_validator(mode="after")
    def _the_page_is_what_total_and_offset_say(self) -> "CountedPage":
        kinds = {type(i) for i in self.items}
        if len(kinds) > 1:
            raise ValueError(
                f"items mix {EntityIdentity.__name__} and {EntityFields.__name__}. A page is "
                f"all one or all the other"
            )
        want = max(0, min(self.cap, self.total - self.offset))
        if len(self.items) != want:
            raise ValueError(
                f"{len(self.items)} items on a page with cap={self.cap}, offset={self.offset} "
                f"and total={self.total}. Such a page holds exactly {want}: never short except "
                f"at the end, never over the cap, and empty only when offset >= total"
            )
        return self


#: The operation names each :class:`MeshGraphRouteReads` method passes to
#: :meth:`Initiator.require_person`, and writes as ``RedactionRecord.operation``.
ROUTE_READ_OPERATIONS: tuple[str, ...] = (
    "graph.route.find", "graph.route.closure", "graph.route.has_neighbours",
    "graph.route.neighbours",
)


@runtime_checkable
class MeshGraphRouteReads(Protocol):
    """Graph reads for route CODE: key lookup, equality, ordering, a bounded closure, a batched
    neighbour check, one hop in either direction paged by offset, and a continuation cursor. **DRAFT; NOT BUILT ANYWHERE.** Ruled 2026-12-18
    (gaps G1-G6 of #29); see ``docs/interfaces.md`` section 11.

    **Code-only.** Route code calls these. They are never in a model's tool catalogue: the
    model-facing set stays :class:`MeshGraphExplore`'s four operations. This is a sibling of
    that Protocol, not a subclass, so nothing here widens what a model can ask.

    The same three conditions as :class:`MeshGraphExplore`, each kept by every method:

    1. **C1, gate before the answer is built.** Every entity is checked against the initiator's
       need-to-know before ordering, before the cap, and before a node is followed.
    2. **C2, what was gated out is a** :class:`RedactionRecord` (``operation`` is the
       ``graph.route.*`` name), never in-band: no count, no denied list, nothing in ``detail``.
    3. **C3, the person's identity.** Each method calls
       ``initiator.require_person("graph.route.<op>")`` first; a service is refused with
       :class:`ServiceIdentityRefused` and a delegate with :class:`DelegateIdentityRefused`.

    **Declarations**, set by the engine's owner, none defaulted here: an implementation that lacks
    one is not a ``MeshGraphRouteReads``.

    - ``RESULT_CAP``: the most items in one page, and the largest ``has_neighbours`` batch (>= 1).
    - ``MATCH_PROPERTIES``: per label, the properties ``find`` may match on. A key lookup (G1)
      and an equality filter (G2) both go through it.
    - ``ORDER_PROPERTIES``: per label, the properties ``find`` may order by (G4).
    - ``FIELD_PROPERTIES``: per label, the properties ``neighbours`` may return as fields.
    - ``CLOSURE_DEPTHS``: per relationship, the most hops ``closure`` walks, each >= 1 (G3). The
      caller never passes a depth.

    **Cursors (G5).** A cursor is opaque and bound to the initiator and to the exact query: the
    operation and every argument other than the cursor. A caller cannot construct one, alter one,
    or reuse one for another person or another query; each of those raises
    :class:`CursorRefused`. ``None`` means "first page"; an empty string is not ``None`` and is
    refused. A cursor carries position, never permission: each page is gated when it is read. A
    cursor never contains an identity the initiator may not read.

    ``iagent_mesh.conformance.check_graph_route_reads_contract`` tests an implementation, from a
    fixture the implementer builds.

    Also from the spec: every method runs in the driver's read-only transaction mode. The
    ``read_only_transactions`` hook tests it and covers all four operations: ``find``,
    ``closure`` and ``has_neighbours`` in the route check, and ``neighbours`` in its own. Not
    tested by any check: the ``fields`` of ``neighbours`` come from the same read as the page
    and its total.
    """

    #: This interface answers one way, so its results carry no mode.
    MODES: tuple[str, ...] = ()

    #: The most items in one page, and the largest ``has_neighbours`` batch. Declared, no default.
    RESULT_CAP: int

    #: Per label, the properties ``find`` may match on (G1, G2). Declared, no default.
    MATCH_PROPERTIES: Mapping[str, tuple[str, ...]]

    #: Per label, the properties ``find`` may order by (G4). Declared, no default.
    ORDER_PROPERTIES: Mapping[str, tuple[str, ...]]

    #: Per label, the properties ``neighbours`` may return as fields. Declared, no default.
    FIELD_PROPERTIES: Mapping[str, tuple[str, ...]]

    #: Per relationship, the most hops ``closure`` walks, each at least 1 (G3). Declared, no default.
    CLOSURE_DEPTHS: Mapping[str, int]

    def find(
        self,
        initiator: Initiator,
        *,
        label: str,
        equals: Mapping[str, object] = MappingProxyType({}),
        absent: Sequence[str] = (),
        order_by: Optional[str] = None,
        descending: bool = False,
        cursor: Optional[str] = None,
    ) -> MeshResult:
        """Identities of the entities with ``label`` whose properties equal every pair in
        ``equals`` (exact ``==``, all must match) and that have no value for every property named
        in ``absent``, that the initiator may read. An empty ``equals`` and an empty ``absent``
        are each no filter. In Neo4j terms ``absent`` is ``IS NULL``: a null property and a
        missing one are the same.

        After ``require_person``: a key of ``equals`` or a name in ``absent`` not in
        ``MATCH_PROPERTIES.get(label, ())`` raises ``ValueError`` naming the property and the
        label, and so does an ``order_by`` not in ``ORDER_PROPERTIES.get(label, ())``. A name in
        both ``equals`` and ``absent``, a blank name in ``absent``, and an ``absent`` that is a
        bare ``str`` (so that ``absent="x"`` is never read as a set of characters) each raise
        ``ValueError``. A ``cursor`` is checked as described on the class, and is bound to
        ``absent`` as it is to ``equals``.

        **Order.** With ``order_by``, by that property (descending if asked), ties broken by uri
        ascending; an entity without the property sorts after every entity that has it, in either
        direction. Without it, by uri ascending. **The gate runs before ordering and before the
        cap:** the page is the first ``RESULT_CAP`` of the entities that passed, in order.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | at least one match passes the gate | exactly one ``RoutePage`` of ``EntityIdentity``, one per match that passed, up to the cap | none |
        | ``empty`` | no match passes the gate, whether nothing matched or every match was gated out | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...

    def closure(
        self,
        initiator: Initiator,
        *,
        from_identity: str,
        relationship: str,
        cursor: Optional[str] = None,
    ) -> MeshResult:
        """Every node reachable from ``from_identity`` along outgoing ``relationship`` edges,
        within the depth ``CLOSURE_DEPTHS[relationship]`` declares, that the initiator may read.

        A ``relationship`` not in ``CLOSURE_DEPTHS`` raises ``ValueError`` (after
        ``require_person``). There is no depth argument.

        **The gate is applied at every node.** The start is gated: an absent start and a hidden
        one answer ``empty`` identically. A node is returned if and only if some path of at most
        ``d`` hops from the start has every node on it, the start included, passing the gate. A
        node that fails the gate is neither returned nor followed: it ends that branch, so what
        lies behind it is never reached through it. Each node appears once; cycles are harmless;
        the start is never a row. ``hops`` is the shortest such path's length and ``via`` the
        predecessor on one of them. Order: by ``hops``, then uri; paged as ``find`` is.
        Each node gated out is audited once per call, however many edges lead to it.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the start passes the gate and at least one node is reached | exactly one ``RoutePage`` of ``ClosureStep``, one per node reached, up to the cap | none |
        | ``empty`` | the start is absent or gated out, or no neighbour passes the gate | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...

    def has_neighbours(
        self,
        initiator: Initiator,
        *,
        from_identities: Sequence[str],
        relationship: Optional[str] = None,
        to_label: Optional[str] = None,
    ) -> MeshResult:
        """For each of ``from_identities``, whether it has a neighbour one hop out (as
        :meth:`MeshGraphExplore.traverse`, with the same optional ``relationship`` and
        ``to_label``) that the initiator may read.

        After ``require_person``: an empty ``from_identities``, or more than ``RESULT_CAP``,
        raises ``ValueError``. Duplicates are answered once, at their first position.

        **Each start is gated.** A hidden start and an absent one are simply missing from the
        rows, identically. ``has_neighbour`` is true only if at least one neighbour passes the
        gate: a start whose only neighbours are hidden answers false, as one with none does. The
        batch is bounded by the cap, so this read is never cut short and carries no page.

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | at least one start passes the gate | one ``NeighbourCheck`` per start that passed, in input order | none |
        | ``empty`` | no start passes the gate, whether absent or gated out | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...

    def neighbours(
        self,
        initiator: Initiator,
        *,
        of_identity: str,
        relationship: str,
        direction: Literal["out", "in"],
        label: str,
        order_by: Optional[str] = None,
        descending: bool = False,
        offset: int = 0,
        fields: Sequence[str] = (),
    ) -> MeshResult:
        """The entities with ``label`` one ``relationship`` hop from ``of_identity``, in the
        direction asked, that the initiator may read: one page, by offset, with a total.

        ``initiator.require_person("graph.route.neighbours")`` runs first. ``direction="out"``
        returns the entities that ``of_identity`` has a ``relationship`` edge TO. ``direction="in"``
        returns the entities that have a ``relationship`` edge to ``of_identity``. Each neighbour
        appears once, however many such edges it has. ``direction`` has no default: the caller
        says. :meth:`MeshGraphExplore.traverse` is unchanged and stays outward only.

        **The gate (C1) at both ends.** ``of_identity`` must pass the gate; if it does not, the
        answer is ``empty``, exactly as for an identity that does not exist. Each neighbour is
        gated before ordering, before the offset and before the cap.

        **Order**, as :meth:`find`: by ``order_by`` if given (descending if asked), ties by uri
        ascending, an entity without the property after every entity with it in either direction;
        otherwise by uri ascending. The page is the ordered, gated neighbours from ``offset``, at
        most ``RESULT_CAP`` of them.

        **The start passing the gate is what answers.** The answer is ``answered`` with exactly
        one ``CountedPage`` as its only row, even when it holds no items (no neighbour passed, or
        ``offset >= total``). So "the start exists for you and has none" is told apart from
        "absent or gated out" (``empty``) in one call, and absent and gated out still read the
        same. The caller needs no second read.

        **C2.** A gated-out neighbour is a ``RedactionRecord`` (``operation``
        ``graph.route.neighbours``), never counted in ``total`` and never in ``detail``. A
        gated-out start is a ``RedactionRecord`` too, as :meth:`closure` records its start.

        **Fields.** With ``fields`` empty each item is an ``EntityIdentity``, as before. With
        ``fields`` given each item is an ``EntityFields`` whose ``fields`` has exactly those keys,
        in that order; a property the neighbour lacks is ``None``. The page, its order and
        ``total`` are the same as without ``fields``. The values come from the same read as the
        page and its total, so a caller never needs a second read that could see a different
        graph.

        **Offset, not cursor.** An offset is a position the caller builds. It carries no
        permission, and each page is gated when it is read. Two pages read at different times may
        overlap or skip if the graph changed between them. There is no cursor argument.

        After ``require_person`` and before any read, ``ValueError``: a blank ``of_identity``,
        ``relationship`` or ``label``; a ``direction`` that is not ``"out"`` or ``"in"``; an
        ``order_by`` not in ``ORDER_PROPERTIES.get(label, ())`` (the message names the property
        and the label); an ``offset`` that is not an int, is a bool, or is negative; ``fields`` given as a ``str``;
        a blank field; a field named twice; a field not in ``FIELD_PROPERTIES.get(label, ())``
        (the message names the field and the label).

        | outcome | when | rows | detail |
        |---|---|---|---|
        | ``answered`` | the start passes the gate | exactly one ``CountedPage`` of ``EntityIdentity``, or of ``EntityFields`` when ``fields`` is given, items possibly empty | none |
        | ``empty`` | the start is absent or gated out | none | none |
        | ``failed`` | the store was asked and raised | none | required |
        | ``unreachable`` | the store could not be asked | none | required |
        """
        ...
