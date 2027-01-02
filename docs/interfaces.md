# Substrate Interfaces: `iagent_mesh.interfaces`

**Status:** shipped in SDK `0.9.3`. **Both import paths work** — the root one is
new in `0.9.3`, and the sentence here previously said it would fail.

**The write half** ([§4a](#4a-the-write-half)) is ruled and shipped on `lane/ca`,
pending `v0.9.5` — no release without explicit sign-off.

```python
from iagent_mesh import Initiator, MeshGraph, MeshOntology, MeshVectors, MeshResult
```

The module paths keep working and nothing needs to change:

```python
from iagent_mesh.interfaces import Initiator, MeshGraph, MeshOntology, MeshVectors
from iagent_mesh.results import MeshResult
```

Prefer the root. Importing by module path makes the FILE part of the contract, so a
definition cannot move without every consumer seeing a rename — which is the reason
the names were promoted.

> ⚠ **Not everything is at the root, and the omissions are deliberate rather than
> incomplete.** `task_kinds` and `discovery` each export `resolve`, and `task_kinds`
> also collides with `graph_manifest` on `compose`, `json_schema` and `validate_dir`.
> A root carrying both sides of a collision would answer one caller's question with
> the other's function, so those modules are imported by path until the names are
> settled. `tests/test_every_public_name_is_reachable.py` records which modules are
> exported, which are declined, and why.

**What `0.9.3` also carries:** the `[server]` extra (`pip install 'iagent-mesh[server]'`
for the engine host and the auth dependency — the client surface needs neither), the
`mesh:enumerateInstances` request/response shape with `scoped_by`, the edge-type
registries, and the `SOURCE_LEDGER` row vocabulary.

---

## 1. What this is, in one paragraph

An engine sees the substrate through three `Protocol`s — `MeshGraph` (property
graph), `MeshOntology` (RDF store), `MeshVectors` (vector store) — and never
through a query language or a connection string. There is no `run_cypher`, no
`run_sparql`, no driver handle. The operations are **named reads**: each one
carries *who is asking* as its first argument, and each one returns the same
result type that can say *whether the substrate answered at all*.

Two rules fall out of that and are worth reading before the API:

- **A query-language slot is arbitrary code in a query's clothes.** The reason
  there is no `run_any_graph(cypher)` escape hatch is not ergonomics — it is that
  such a slot cannot be authorized, cannot be attributed, and cannot be reasoned
  about. If an operation you need is missing, the fix is a new named operation on
  the Protocol, not a passthrough.
- **The SDK owns the interfaces and imports no implementation and no driver.**
  Nothing in `interfaces.py` imports `neo4j`, `weaviate-client`, `rdflib` or
  `httpx`, so you can depend on this module from anywhere without pulling a
  substrate client into your environment.

There are two audiences below. [§2–§5](#2-who-is-asking-initiator) are for
**consumers** — engine authors calling these. [§6](#6-implementing-an-interface)
is for **implementers** — adapter authors satisfying them.

---

## 2. Who is asking: `Initiator`

Every operation takes an `Initiator` as its first positional argument. Identity is
an **argument, not ambient state**, because reads are visibility-filtered per
caller and are recorded as provenance under that caller.

```python
from iagent_mesh.interfaces import Initiator

who = Initiator(subject="alice@example.com", kind="person")
```

| Field | Type | Meaning |
| --- | --- | --- |
| `subject` | `str` | The authorization identity, **opaque**. Whatever claim your deployment keys on — an email, an employee id, a Keycloak name. The SDK never parses it. |
| `kind` | `"person"` \| `"service"` \| `"delegate"` | **Declared, never sniffed.** |
| `on_behalf_of` | `str \| None` | Who a **delegate** is accountable to. Required (non-blank) when `kind == "delegate"`, refused otherwise. **Provenance, never a gate input** — no guard reads it. |
| `authz_id` | `str \| None` | A second opaque identity claim, for deployments whose authorization decider keys on a different claim than `subject`. Added 2026-10-10 for invincible-agent's `GatewayArtifacts` (owner check on `subject`, delegate map on `authz_id`). Unconstrained by `kind` — no proposal yet says which kinds require or forbid it. |

The model is frozen and forbids extra fields. An empty or whitespace `subject` is
refused at construction: *an anonymous read is not a read with a missing name, it
is a read nobody can be held to.* `authz_id`, when set, is held to the same
non-blank rule; omit the field (leave it `None`) rather than binding it empty.

`"delegate"` (added 2026-09-27) is a non-human session acting under its **own**
entitlements — a lane worktree, a scheduled job — distinct from a `"service"`
(a deployed workload with no one to ask about it) and from a `"person"` (whose
grants it must not silently inherit). `on_behalf_of` names who it acts for, for
the audit trail; it is kept separate from `subject`, the field a gate checks, on
purpose — the two questions happen to share a value today and must stay free to
diverge.

### Why `kind` is declared rather than inferred

The obvious implementation of "refuse service identities" is to look for a `svc:`
prefix or a `service-account-` shape in the subject. That is exactly what this SDK
will not do: subject spellings differ per deployment, so a parser that works in
your sandbox **mislabels silently** at work — both readings produce a plausible
identity. The classification comes from the token's claims at the edge that minted
it and travels here as a declared field.

> This is not in tension with the policy validator refusing a `svc:` prefix in a
> disclosure grant. There the spelling is *ours* — a declaration on the git rail
> that we write and review. Here the subject arrives from someone else's issuer,
> and constraining its format asserts a fact about a system we do not own.
> Same-looking rule, opposite direction of authority.

### Service identities are refused at the boundary

```python
from iagent_mesh.interfaces import ServiceIdentityRefused, DelegateIdentityRefused

try:
    graph.registry(service_initiator)
except ServiceIdentityRefused as exc:
    ...  # names the operation and the subject
except DelegateIdentityRefused as exc:
    ...  # a delegate is refused too, but as a SIBLING condition, not this one
```

`ServiceIdentityRefused` and `DelegateIdentityRefused` both subclass
`PermissionError` and are deliberately *not* one generic authz error: each names
the one condition it means, so reading the raise teaches you the rule rather than
telling you something was denied. `ServiceIdentityRefused` — a read attributed to
a service records provenance no person can be asked about. `DelegateIdentityRefused`
— a delegate acts under its own grants, and this operation is not one of them.

`require_person` is an **allowlist** (`kind == "person"` is admitted; every other
kind is refused), not a check for `"service"` specifically — a comparison the other
way round would silently admit any kind declared after it was written, which is
exactly how `"delegate"` would have slipped through the old body.

Implementations enforce this by calling `initiator.require_person(operation)` as
their first line — see [§6](#6-implementing-an-interface).

**The 2026-12-18 exception: eight schema reads admit a service** (seven ruled 2026-12-18,
`classes_named` added on the architect's order of 2026-12-22). The architect ruled
that `MeshGraph`'s schema-only reads may run under a service identity, through
`initiator.require_person_or_service(operation)`. A person or a service is admitted
and a **delegate is refused** (`DelegateIdentityRefused`): a delegate acts under its own
grants, and a schema read is not among them. The eight are named in
`MESH_GRAPH_SERVICE_READS`: `registry`, `providers_for`, `classes_with_a_verb`,
`ancestors`, `ancestors_batch`, `not_offered`, `labels_for` and `classes_named`.

Why a service may make them: the answer does not depend on who asks. They read
`OntologyClass` nodes and the verb edges between them, never instance data, and the
service-identity callers fill process-wide caches that every caller shares, so a
person argument there would be decorative. **Every other read stays person-only**
(`data_assets_for`, `edge`, `path`, `operable_subjects`, `verbs_for`,
`is_safety_critical`, `class_edges`, and every read on the other interfaces), and writes stay
`require_person_or_delegate`.

---

## 3. What comes back: `MeshResult`

Every read on every interface returns one type. **It has four outcomes, and
collapsing them is the defect this type exists to end.**

```python
OUTCOMES = ("answered", "empty", "failed", "unreachable")
```

| Outcome | Meaning | Class |
| --- | --- | --- |
| `answered` | Asked; rows came back. | success |
| `empty` | Asked; **nothing matched**. A real answer. | success |
| `failed` | Asked; the substrate refused or errored. | failure — a query defect |
| `unreachable` | **Could not ask.** | failure — a deployment defect |

`failed` and `unreachable` are separate because the operator's remedy differs.
`answered` and `empty` are both successes because the substrate replied.

### Fields

| Field | Notes |
| --- | --- |
| `outcome` | one of the four above |
| `rows` | `tuple[T, ...]` — non-empty iff `answered`; empty otherwise (enforced) |
| `mode` | *How* it was answered, where a mode exists (`"hybrid"`/`"bm25"` for vectors); `None` where the interface declares none |
| `completeness` | `"complete"`, `"truncated"` or `"unknown"` (default): whether the reply is all the read could find. Added 2026-12-31; see below |
| `detail` | Why, for a failure. **Required** on `failed` and `unreachable` |

The model validates state coherence at construction, so these are
unrepresentable:

- `answered` with no rows — *that is `empty`*
- a non-`answered` result carrying rows — *the silent-fallback shape*
- `failed`/`unreachable` with no `detail` — *a failure that cannot say why*
- `failed`/`unreachable` with a `completeness` other than `"unknown"` — *a failure found
  nothing to be complete or cut short*

`mode` must arrive already normalised (lowercase, stripped). A non-normalised
spelling is **refused rather than corrected**: silently rewriting `"BM25"` into
`"bm25"` would be a silent correction inside a type built to end silent
corrections, and the typo is the implementer's to find.

### Reading one

```python
r = graph.verbs_for(who, subject="mesh:Document", max_hops=3)

if r.outcome == "unreachable":
    ...                      # deployment problem — page someone
elif r.answered_ok:          # True for BOTH answered and empty
    for row in r.rows:
        ...
else:
    log.error("read failed: %s", r.detail)
```

Or, when a failure should propagate:

```python
rows = r.require("verbs_for")   # () on `empty`; raises ResultNotAnswered on a FAILURE
```

### A read that stopped at its bound: `completeness`, added 2026-12-31

Added at saf's request, for the passage search's round limit, the lineage read's scroll
cap and any other read with a bound. A read that stops at its bound before the store
is exhausted used to give the same value as one that found everything.

| `completeness` | Meaning |
| --- | --- |
| `"complete"` | The read ran to the end. `answered` with rows, or `empty`, means what it says. |
| `"truncated"` | The read stopped at its bound. The rows, which may be none, are what it found first, and there may be more. Applies to `answered` and `empty` alike. |
| `"unknown"` | The provider has not said. **The default, and never read as complete.** |

These are the values and the default of the enumeration envelope's `completeness`, so one rule covers both.
`failed` and `unreachable` stay as they are, with `completeness` left at `"unknown"`, which is enforced.
A cut-short read is a reply, not a failure.

**The marker says only that the list may be short. It never says why:**
- Rows withheld from this initiator, rows that cannot be served and a plain bound all give `"truncated"`, the same value.
- Nothing goes beside it: no count, no ids and no cause.
- The provider sets it from its own bound, never from `len(rows) < limit`.

A caller reads it through `r.may_be_short`:
- `may_be_short` is True unless the provider said `"complete"`.
- It raises `ResultNotAnswered` on a failure, because a failure is not a short list.
- A cut-short `empty` never becomes "Nothing was found". The reply says that nothing was found in what could be searched, and that the list may not be complete.
- A cut-short `answered` shows its rows with the same note. The wording is the caller's.

```python
r = a_bounded_read(who)
if r.answered_ok and r.may_be_short:
    note = "This list may not be complete."
```

An implementation with a bound proves it with
`check_result_completeness_contract(op=..., stopped_empty=..., stopped_short=..., ran_to_end=..., stopped_on_withheld=..., stopped_on_bound=...)`.
Each argument is a read arranged against its fixture:
- The two reads that stop must say `"truncated"`, and carry no `detail`.
- The read that runs to the end must say `"complete"`.
- A read stopped by withheld rows and one stopped by the bound alone must match, byte for byte, in every field but `rows` and `outcome`.

`MeshCatalogue`'s `mode` of `"truncated"` predates this field and is unchanged.

### `if result:` raises — on purpose

```python
if r:            # ← AmbiguousResultTruth
    ...
```

`__bool__` refuses, because a truth value would have to collapse `empty`, `failed`
and `unreachable` into one branch. Use `r.outcome`, `r.answered_ok`, or
`r.require()`. `answered_ok` is a named property rather than `bool()` so a reader
can see *which* question is being asked.

### Constructors (implementer-facing, but they document the states)

```python
MeshResult.answered(rows, mode=None, completeness="unknown")
MeshResult.empty(mode=None, completeness="unknown")
MeshResult.failed(detail, mode=None)
MeshResult.unreachable(detail)
```

### Caching note

`unreachable` **must never be cached.** One blip would silence enumeration for a
whole TTL — which is how a failed provider lookup came to render as "no provider
is registered". `answered` and `empty` are checked answers and are cacheable;
`unreachable` is the absence of an answer.

---

## 4. The three interfaces

All three are `@runtime_checkable` Protocols, and each declares a `MODES` tuple.
`MODES` is declared **even when empty**, so a consumer can tell "no mode exists
here" from "the implementation forgot".

### `MeshGraph` — named reads over the property graph

`MODES = ()` — one way to answer, so its results carry no mode.

**Read-only, and that is ruled rather than an omission.** There are no
property-graph writes to model here: the writer is the registrar, and state writes
go through the mesh writer with `DERIVED_FROM`. A write half added "for symmetry"
would mint a surface whose only caller does not exist.

| Operation | Returns |
| --- | --- |
| `registry(initiator)` † | Which personas and domains are active |
| `providers_for(initiator, verb)` † | Engines registered as providers of `verb` |
| `classes_with_a_verb(initiator, domains, *, include_referents=False)` † | Classes carrying a verb in these domains — the productive-option gate |
| `data_assets_for(initiator, iri)` | Physical dataset URNs behind an ontology IRI |
| `edge(initiator, subject, verb)` | One predicate edge, cheapest by cost class |
| `path(initiator, start, end, *, cost_classes)` | Shortest composition within the allowed cost classes |
| `operable_subjects(initiator, domain)` | Classes with at least one registered verb, domain-scoped and **visibility-filtered for this initiator** |
| `verbs_for(initiator, subject, *, max_hops)` | Predicates that can operate on `subject`, walking the ancestor chain |
| `ancestors(initiator, iri, *, max_hops)` † | The `subClassOf` chain |
| `ancestors_batch(initiator, iris, *, max_hops)` † | The `subClassOf` chain for many IRIs in one read. Rows `{"iri", "chain"}`; a non-class IRI yields no row; empty `iris` is a `ValueError`. Added 2026-12-18 |
| `not_offered(initiator)` † | Verb IRIs registered with `offered = false`, rows `{"verb_iri"}`. `empty` means nothing is withheld; `failed`/`unreachable` means unread and the caller offers everything. Added 2026-12-18 |
| `labels_for(initiator, uris)` † | Labels of `OntologyClass` nodes, rows `{"uri", "label"}`; a non-class URI or an unlabelled class yields no row; empty `uris` is a `ValueError`. Added 2026-12-18 |
| `class_edges(initiator, uris, *, ancestors_of=None, max_hops=8)` | The class map's nodes and edges in one read. **Person only**, not a service read. Rows tagged `kind`: `node` and `edge`; see the subsection below |
| `classes_named(initiator, names)` † | Does a class exist by this exact URI or anchored CURIE suffix? Rows `{"name", "uris"}`, one per distinct name; `uris: []` means none. Classes only; an unlabelled class matches. Empty `names` is a `ValueError`. Added 2026-12-22, see below |
| `shape(initiator, *, within, touching=None)` | The label sets and links the live graph holds inside the label `within`. **Person only.** One row, `{"labels", "links"}`; see below. Added 2026-12-28 |
| `labels_of(initiator, *, within, uri)` | The label sets of the nodes in `within` whose `uri` property is `uri`, one row `{"labels"}` per node. **Person only.** Added 2026-12-28 |
| `is_safety_critical(initiator, *, mpn, domain)` | Is this part number safety-critical in this domain? Added 0.9.13, TYPE-ONLY — no implementation, no producer wired |
| `store_answers()` | Does the store itself answer right now? No `initiator` — a liveness probe of the infrastructure, not a read on anyone's behalf. `answered` with one acknowledgement row, or `unreachable`. Added 0.9.30, corrected 0.9.31 |
| `close()` | Best-effort shutdown of whatever connection this instance holds. No `initiator`, returns `None` — a lifecycle action, not a read. Added 0.9.30 |

**Who may call.** † marks the eight schema reads, named in `MESH_GRAPH_SERVICE_READS`
(ruled 2026-12-18): they call `require_person_or_service`, so a person or a service may
make them and a delegate is refused. The unmarked reads call `require_person` and stay
person-only.

**`classes_named`: does this class exist** (added 2026-12-22, on the architect's order, as a
schema read: class nodes only, never instance data). The mesh registrar asks it twice: to expand
a CURIE `prefix:Local` to the one class uri ending in `/prefix#Local`, and to check that a class
exists before a registration. `labels_for` cannot serve: it takes exact URIs and drops an
unlabelled class.

The matching rule, per name:

- a name containing `://` matches a class whose uri equals it, and nothing else;
- otherwise a name with a colon is split at the FIRST colon into `prefix` and `local`; if both
  are non-blank it matches a class whose uri equals the name, or ends with `/prefix#Local`. The
  suffix is anchored on `/`, so `cost:X` does not match `.../xcost#X`;
- otherwise it matches by equality only;
- only class nodes are candidates, restricted before matching, so an instance whose uri ends in
  the same suffix is never returned; an unlabelled class matches.

Rows are `{"name", "uris"}`, one per distinct name in the order the names first appear, `uris`
sorted and without duplicates. Two or more uris mean the name is ambiguous; the caller decides.
It never cuts: every name gets its row. An empty `names`, a bare `str` or `bytes`, a non-`str`
entry or a blank entry is a `ValueError` after the identity check.

| outcome | when | rows | detail |
|---|---|---|---|
| `answered` | the store was asked | one row per distinct name, `{"name", "uris"}`, `uris` possibly empty | none |
| `failed` | the store was asked and the query raised | none | required |
| `unreachable` | the store could not be asked | none | required |

There is no `empty`: absence is an answer, `uris: []`. Prove an implementation with
`check_mesh_graph_classes_named_contract(graph=impl, fixture=ClassesNamedFixture(...))`.

**`providers_for` row shape:**

| field | meaning |
|---|---|
| `endpoint_url` | where the provider is called |
| `provider` | the registering engine |
| `timeout_s` | its declared timeout, or `None` |
| `domains` | the domains it is scoped to; empty means domain-agnostic |
| `id_namespaces` | the identifier namespaces it resolves, or `None` when it declared none. Added 2026-12-18; the instance-resolver discovery reads it |

Two dispositions worth knowing as a caller:

- **`classes_with_a_verb` degrades open at the *call site*, not in the
  operation.** Its caller treats an empty as *do not filter*, because failing
  closed empties the candidate pool and takes routing down globally. That
  disposition belongs to the caller and is written there; the operation still
  reports `failed` honestly. If you call it, you choose your own disposition — and
  you should write it down at the call site.
- **`ancestors` refuses rather than degrading.** A failed ancestor walk silently
  narrows verb compatibility, and a degraded answer there is indistinguishable
  from a considered one.

#### `class_edges` — the class map in one read

Person only (`initiator.require_person("graph.class_edges")`). It is **not** in `MESH_GRAPH_SERVICE_READS`;
widening that list of eight needs a ruling. Rows are dicts, each with a `kind`:

- `{"kind": "node", "uri", "labels"}` for every `OntologyClass` among `uris`, for `ancestors_of` if it is
  a class, and for every class the ancestor walk reaches. A class with no edges still gets one. `labels`
  are the store labels, sorted.
- `{"kind": "edge", "source", "target", "relationship"}` for every edge between a class in `uris` and an
  `OntologyClass` neighbour, in either direction and of any type, and for every `subClassOf` edge on every
  path of the walk from `ancestors_of` up to `max_hops` (1 to 8). A class with two parents keeps both.

A neighbour outside `uris` gets no node row, only a uri in an edge row. Node rows come first, sorted by uri,
then edge rows, sorted by (source, target, relationship), with no duplicates. A non-class uri is never
echoed, and an edge to a non-class neighbour is not returned. The read applies no per-class view gate; a
caller that shows the rows to a person applies its own. It never cuts: there is no row limit. Empty `uris`,
a bare `str`, a blank entry, a blank `ancestors_of` or a bad `max_hops` is a `ValueError` before any read.
Conformance: `check_mesh_graph_class_edges_contract` with a `ClassEdgesFixture`. It refuses a node row for the
far end of an outgoing one-hop edge as well as an incoming one's.

It refuses rather than degrading, as `ancestors` does:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | at least one row was found | one or more, node rows then edge rows | none |
| `empty` | asked, and nothing in uris or ancestors_of is a class | none | none |
| `failed` | the read was asked and raised | none | required |
| `unreachable` | the store did not answer | none | required |

#### `shape` and `labels_of` — the live graph's picture, joined 2026-12-28

Batch 2 of sdk-linux's missing methods. They replace the graph expert's raw schema reads
(`neo4j_expert/graph_schema.py`), which build the prompt's picture of the graph. Both are person
only (`require_person("graph.shape")`, `require_person("graph.labels_of")`) and neither is in
`MESH_GRAPH_SERVICE_READS`.

`shape` without `touching` answers one row. `labels` is the sorted tuple of the distinct label sets
of the nodes that carry `within`, each set a sorted tuple. `links` is the sorted tuple of the
distinct `(from_labels, verb, to_labels)` of the links whose two ends both carry `within`; a link
with one end outside is not shown. With `touching`, only the links with `touching` in the label set
at either end are kept, and `labels` is the label sets at the ends of those links together with
those of every node in `within` that carries `touching`: a `touching` label that no link touches
answers `answered` with its nodes' label sets and no links, and `empty` only when no node carries it.
Labels come as the store holds them,
`within` included; dropping the domain label or an import label is the caller's rule. A `within`
or `touching` that does not match `LABEL_NAME_PATTERN` is a `ValueError` before any read.

Both keep a time limit in seconds, set when the implementation is built (the reads they replace stop
at 30). A read that passes it answers `unreachable` with a detail and never raises, so the caller
goes on without a picture of the graph instead of hanging.

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | a node carries within (and touching, if given) | exactly one row of ``labels`` and ``links`` | none |
| `empty` | no node carries within (and touching, if given) | none | none |
| `failed` | the store was asked and raised | none | required |
| `unreachable` | the store could not be asked, or the time limit passed | none | required |

`labels_of` reads the labels of the question's resolved subject. A blank `uri` is a `ValueError`,
as is a `within` that does not match `LABEL_NAME_PATTERN`.

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | one or more nodes in within carry that uri | one or more, each `{"labels": <sorted tuple>}`, one per node | none |
| `empty` | the store was asked and no node in within carries that uri | none | none |
| `failed` | the store was asked and raised | none | required |
| `unreachable` | the store could not be asked, or the time limit passed | none | required |

Conformance: `check_graph_shape_contract(graph, ShapeFixture(...), timed_out=None)` proves both;
`timed_out`, when given, is the implementation built with a limit its reads pass. `MeshGraph` is
`runtime_checkable`, so an implementation without them stops passing `isinstance(x, MeshGraph)`.
`MeshGraphRemoteClient` posts them as the ops `shape` and `labels_of`.

#### Worked examples (surveyed 2026-10-07): none exist yet — stated honestly rather than omitted

Every one of the nine methods that existed before 2026-12-18 is implemented, by one class: `Neo4jGraph`
(`agent_fleet/ontology_service/mesh_graph.py`, lines 193-349 — `ancestors` 193,
`verbs_for` 209, `classes_with_a_verb` 237, `operable_subjects` 279, `edge` 287,
`path` 306, `providers_for` 327, `data_assets_for` 339, `registry` 344). But
`Neo4jGraph` is imported in exactly three places in `invincible-agent`, and all
three are tests: `tests/test_mesh_graph_conforms.py`,
`tests/test_mesh_writers_conform.py`, and
`tests/test_the_person_guard_is_an_allowlist_everywhere.py`. No production
module imports it, and no call to any of the 9 methods above was found outside
those same test files.

This is a different state from `MeshOntologyWriter.upsert` below, which has
neither an implementation nor a caller — `MeshGraph` has a real implementation,
proven against by its own conformance arm, that nothing in production has
wired up yet. The three operations added 2026-12-18 (`ancestors_batch`, `not_offered`,
`labels_for`) are **not yet implemented** by `Neo4jGraph`. Whatever engine calls `MeshGraph` in a running deployment, if one
exists, is not in the one sibling repo this survey covers — stated here as a
limit of the survey, not as proof no such caller exists anywhere.

### `MeshOntology` — named reads over the RDF store

`MODES = ()`.

| Operation | Returns |
| --- | --- |
| `ask(initiator, *, iri, graph=None)` | Does this IRI (optionally within this graph) resolve? |
| `construct(initiator, *, subject, graph=None)` | A typed subgraph as Turtle, **term types intact** |
| `construct_where(initiator, *, graphs, of_type=(), with_predicate=())` | Every triple in `graphs` whose subject has a type in `of_type` or a predicate in `with_predicate`, as Turtle. **Person or service.** Added 2026-12-28 |
| `holds_triples(initiator, *, graphs)` | Does any of `graphs` hold any triple? **Person or service.** Added 2026-12-28 |
| `store_answers()` | Does the RDF store itself answer right now? No `initiator`. Added 2026-12-28 |

`ask` is a boolean question that still returns `MeshResult`: `empty` means *asked,
and it does not exist*, which is not *could not ask*. Collapsing those is how a
write came to be guarded by a check that could not fail.

`construct` exists rather than a SELECT because the SELECT executor drops term
types — a typed read has to be a CONSTRUCT and a parse, not a SELECT and a guess.

**What an implementation is held to** ([§6](#ontology-implementations-one-extra-check)):

- `ask` on an IRI that does not exist answers `empty` — never `failed`,
  `unreachable`, or a raised exception, and never `answered`. A caller that gets
  `failed` from a legitimate absence cannot tell *no* from *could not ask*.
- `ask` on an IRI that does exist answers `answered`. Without this, an `ask` that
  is always `empty` would satisfy the rule above.
- `construct` answers with Turtle **text** (`str` rows) that still carries its term
  types: `"42"^^xsd:integer` stays typed, `"hello"@en` keeps its tag.

> **Status, corrected 2026-10-07 — a real implementation exists.** This note
> previously said no `MeshOntology` implementation existed in the fleet. That was
> stale: `JenaMeshOntology` (`agent_fleet/ontology_service/mesh_ontology.py:106`,
> `ask` at line 205, `construct` at line 248) is a real implementation, and
> `construct` has a real production caller — see the worked example below. The
> entry-point group `iagent_mesh.ontology` is still unfilled, and this SDK's own
> `check_ontology_contract` is still proven only against in-memory fakes in
> **this** repo's test suite — `JenaMeshOntology` lives in `invincible-agent`,
> a separate repo, and nothing here claims it is exercised against this arm.

> **The write half now exists — this note is the second correction the same day
> forced.** The route works (`POST update=<sparql>` to `{fusekiUrl}/ds/update`
> returns 200, measured by `doc-tools/lane/7f` against sandbox Fuseki, and no live
> code derives that address by an `endpoint.replace("/sparql", "/update")`
> substitution — removed 2026-09-14 as a latent hazard). What was genuinely
> missing was a ruling on who owns SPARQL `GRAPH` scoping for a write, closed
> 2026-09-27: see [§4a](#4a-the-write-half) below. `MeshOntology` itself is
> **unchanged and stays pure** — the write half is a sibling class, never a new
> method here.

#### Three reads, joined 2026-12-28

Batch 2 of sdk-linux's missing methods. None writes, so `MeshOntology` stays a read Protocol.

`construct_where` replaces the rule-set CONSTRUCT behind the ontology service's `/policy_rules`:
`construct` takes one subject, but a rule set is every subject of a kind. It admits a person or a
service (`require_person_or_service("ontology.construct_where")`) and refuses a delegate, because a
rule set is policy that belongs to no person and the route's one consumer is a service. `graphs` are
full graph IRIs, as `graph` is on `ask`; the caller turns a domain into its graphs. A subject is
selected in the same graph as its triples: a type in graph A brings back its triples in A only.
`ValueError` before any read: `graphs` empty, `of_type` and `with_predicate` both empty, any of the
three a bare `str`, or a blank IRI. Rows are Turtle text with term types intact, as for `construct`.

**A service reads the rule vocabulary only** (saf, 2026-12-31). An implementation is built with its
policy vocabulary, the type and predicate IRIs a service may name; in invincible-agent, the rule
type, `owl:Ontology` and the change-class predicate, from config. When the initiator is a service,
every IRI in `of_type` and `with_predicate` must be in it, or the call raises
`ServiceIdentityRefused` before the store is asked. A person's call is unchanged. The service
initiator is the calling service as verified, never a name from a request body.

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | one or more triples are selected | one or more, Turtle text | none |
| `empty` | the store was asked and no triple is selected | none | none |
| `failed` | the store was asked and raised | none | required |
| `unreachable` | the store could not be asked | none | required |

`holds_triples` serves the same route: it tells a graph that is missing or empty from one that holds
no rules of the kind asked for. Same caller rule, same `graphs`, same `ValueError` cases. It takes no
vocabulary: it tells a service only whether a named graph holds a triple.

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | one or more of graphs holds a triple | exactly one acknowledgement row, `{"holds": True}` | none |
| `empty` | the store was asked and none of graphs holds a triple | none | none |
| `failed` | the store was asked and raised | none | required |
| `unreachable` | the store could not be asked | none | required |

`store_answers` is the liveness read the 2026-12-11 request asked of every protocol, and it replaces
the ontology service's start-up `ASK {}`. It asks the store itself: a client with a local fallback
store must not answer it from the fallback, or it says yes every time and can never fail. It never
raises.

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | the store responded | exactly one acknowledgement row, `{"answers": True}` | none |
| `unreachable` | it did not, for any reason | none | required |

Conformance: `check_ontology_construct_where_contract` (its `service_vocabulary` is the
implementation's, and its `content_type` a type outside it), `check_ontology_holds_triples_contract`, and
`check_store_answers_contract(answering, silent)`, which serves any protocol's `store_answers`.

#### Worked example, the one store actually in production (surveyed 2026-10-07)

```python
# JenaMeshOntology (Fuseki) — agent_fleet/ontology_service/main.py:5452, inside
# _pool_universal_referents()
result = _JENA_ONTOLOGY.construct(_POOL_READ_INITIATOR, subject=candidate)
```

The caller never lets this call raise or propagate a failure outcome — every
non-answer (`unreachable`, a refused read, a candidate Jena does not confirm)
folds into "not confirmed," because the pool this feeds degrades to its other
two legs rather than surfacing a single candidate's failure to the whole
result. This is the `construct`-over-SELECT discipline from above, in its one
real caller: the result rows are typed Turtle text, read for CONFIRMATION
(does this IRI resolve as a class), never parsed for their content.

`ask` has **no production caller** found in `invincible-agent` — every call
site found is in this SDK's own test fixtures. Stated honestly rather than
invented: a worked example needs a real caller, and none exists yet for `ask`.

#### `ResolveInstanceRequest` — the wire shape of a `mesh:resolveInstance` call, added 0.9.10

`identifier` (required), `query`, `user_email`, `entitled_domains`. Frozen,
`extra="forbid"`, same house pattern as `EdgeIdentity`/`EdgeIdentityFilter`.

This is not a `MeshOntology` method and admits no conformance arm — it has no
SDK-side Protocol to implement, because resolving a named entity to a class
instance is a deployment-specific capability (`invincible-agent`'s
`/resolve_instance` providers), not a reader this SDK's own substrate wraps.
The model exists so a deployment has a typed, version-pinned contract for that
call's wire shape instead of re-deriving it ad hoc, generalizing
`invincible-agent/lane/74`'s PR #38 (commit `251f4097`, 2026-10-10): every
provider POST now carries `user_email`/`entitled_domains`, empty when the
caller named nobody, so "no caller" arrives as an explicit value rather than a
field withheld. **This model carries the wire shape only — it does not gate.**
The authorization decision over what a provider returns stays the provider's
own, the same division `MeshOntology`'s own read methods draw by accepting an
`Initiator` without enforcing anything about it themselves.

```python
ResolveInstanceRequest(
    identifier="HAZ-1004", query="who owns this",
    user_email="alice@example.com", entitled_domains=("SUSTAINMENT",),
)
```

### `MeshVectors` — semantic lookup within a declared collection and domain

`MODES = ("hybrid", "bm25")`.

| Member | Notes |
| --- | --- |
| `embedding_model` (property) | The model this implementation embeds with — part of the contract, asserted **at open** |
| `nominate(initiator, *, collection, text, domains=(), limit=10, mode="vector_only", metadata_filters={})` | Candidate rows for a phrase |
| `collection_present(initiator, *, collection)` | Is the collection there at all? |
| `fields(initiator, *, collection)` | What properties does this collection declare, and what type is each? Rows are `VectorField(name, data_type)` |
| `store_answers()` | Does the store itself answer right now? No `initiator` — same contract as `MeshGraph.store_answers`. Added 0.9.30, corrected 0.9.31 |
| `close()` | Best-effort shutdown of whatever connection this instance holds. No `initiator`, returns `None`. Added 0.9.30 |

**`collection_present` is an operation, not an implementation detail**, because a
search alone reports *nothing matched* and *nothing to match against*
identically.

**`fields` (0.9.30) closes the gap that had `weaviate_expert` calling the vendor client
directly** to list a collection's filterable properties for building `nominate`'s
`metadata_filters` (`weaviate_client.collections.get(name).config.get()`, walked by hand).
`VectorField.data_type` is the vendor's own type string, not a normalized enum — `nominate`'s
`metadata_filters` is already untyped, so a caller matches against what the store itself calls
the type, same as reading the vendor's schema page directly would show.

What `fields` returns, corrected in 0.9.31:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | the collection exists and declares properties | one or more `VectorField` | none |
| `empty` | the collection exists and declares no properties | none | none |
| `failed` | there is no such collection | none | required, and it names the collection |
| `failed` | the store was asked and raised | none | required |
| `unreachable` | the store could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

An absent collection is `failed` because `empty` is a successful answer about a collection that
is there. A caller that must branch on absence asks `collection_present`; it does not parse
`detail`.

What `collection_present` returns:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | the collection exists | exactly one acknowledgement row, `{"collection": <name>, "present": True}` | none |
| `empty` | the store was asked, and there is no such collection | none | none |
| `failed` | the store was asked and raised | none | required |
| `unreachable` | the store could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

A gateway in front of the store (a proxy or load balancer) that answers 502, 503 or 504 has not
reached the store, so `fields` and `collection_present` report `unreachable`: the remedy is the
deployment's, not the query's. Only those three statuses move; every other row is unchanged.
Ruled by the architect on 2026-12-15, in 0.9.32; `JenaOntologyWriter` already drew the line here.

**`store_answers` and `close` (0.9.30, on both `MeshGraph` and `MeshVectors`) close the gap
that had `ontology_service` calling `is_ready()` / `verify_connectivity()` / `client.close()` /
`driver.close()` directly against each vendor client** — a bare liveness probe used to gate mesh
registration, and a bare, unguarded shutdown call at app exit. Named by
`invincible-agent/lane/sdk`'s 2026-12-11 packet: "a readiness read and close on both protocols."
Neither takes an `Initiator` — `store_answers` asks the infrastructure, not on anyone's behalf,
and `close` is the first lifecycle method on either Protocol, which is why it returns `None`
rather than `MeshResult`: `MeshResult` is for reads, and shutdown is not one. Both are specified
to **never raise**: an implementation that lets the underlying driver's own exception escape a
liveness probe or a close call has reinvented exactly the thing these methods exist to stop
every caller from having to guard against.

What `store_answers` returns, on both Protocols, corrected in 0.9.31:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| `answered` | the store responded | exactly one acknowledgement row, `{"answers": True}` | none |
| `unreachable` | it did not, for any reason | none | required |

**A successful call with nothing to list returns `answered` with exactly one acknowledgement
row.** `MeshResult` refuses `answered` with no rows, and that rule has no exception for a probe.
The row carries no information; a caller reads `outcome`.

#### `domains` is a sequence, and that is load-bearing

The filter is an OR across the listed domains: the candidate pool spans every
domain the caller is entitled to, and the ranking picks the best **across the
union**. An empty sequence means no domain filter.

Do **not** loop over domains and merge client-side. That is a *ranking* change,
not an ergonomic one: one hybrid search over three domains returns one list scored
against one query, while three searches merged client-side return three
separately-ranked lists whose scores **are not comparable across calls** — and you
have no basis on which to interleave them. It is also N× the embedding cost for
one phrase.

#### `mode` (0.9.8): a request, not the report — don't conflate it with the result's `mode`

```python
r = vectors.nominate(who, collection="verb_iris_pool", text=phrase,
                      mode="hybrid", metadata_filters={"verb_iris": {"a", "b"}})
```

`mode` here is what the CALLER asks for: `"vector_only"` (the default — today's only behaviour,
unchanged for every pre-0.9.8 call) or `"hybrid"` (blend a lexical signal into one ranked list
alongside the vector score). This is a different axis from `r.mode` below, which is what
actually happened. The two share the string `"hybrid"` for unrelated reasons and are **not**
unified by this addition — a caller reading `r.mode == "hybrid"` back is not confirming its
request landed; `r.mode == "bm25"` means the embed call failed, regardless of which `mode` was
requested.

`metadata_filters` closes the gap that kept the compat-scoped predicate pool (`verb_iris`)
incumbent on every version through 0.9.7: a scalar value is exact-match (`{"doc_id": "x"}`), a
`Sequence`/`set` value is membership (`{"verb_iris": {"a", "b"}}`). Filters AND together. An
empty mapping (the default) means no filter, same convention as `domains == ()`.

#### Worked examples, one per store actually in production (surveyed 2026-10-06)

The two examples above are illustrative. These three are not — each is a real caller, cited by
file:line, so the mode/filter combination can be checked against deployed behavior rather than a
hypothetical:

```python
# DocumentChunks (Weaviate) — agent_fleet/weaviate_expert/service.py:259
r = vectors.nominate(who, collection=collection_name, text=phrase,
                      mode="vector_only", metadata_filters=dict(metadata_filters))
```
`mode="vector_only"` is the DEFAULT — named here rather than omitted. This is the one
combination the two illustrative examples above don't show: the default mode paired with a real
`metadata_filters` narrow.

```python
# OntologyClass (Weaviate) — agent_fleet/ontology_service/main.py:1516
r = vectors.nominate(who, collection="OntologyClass", text=phrase, mode="hybrid")
```
```python
# Predicate (Weaviate) — agent_fleet/ontology_service/main.py:2001
r = vectors.nominate(who, collection="Predicate", text=phrase, mode="hybrid")
```
Both name `mode="hybrid"` and pass no `metadata_filters`. Two different collections, the same
call shape — included to show that shape is a CALLER's choice made per collection, not a property
the collection itself forces.

No production caller leaves `mode` unnamed: every one of the three above states it explicitly,
`vector_only` included, rather than relying on the default reading as a silent choice.

#### Always read `mode` on a nominate result

```python
r = vectors.nominate(who, collection="OntologyClass", text=phrase, domains=["legal", "ops"])
if r.mode == "bm25":
    log.warning("retrieval degraded to BM25 — embeddings unavailable")
```

This fleet ran **sixty-seven days** with `LLM_BASE_URL` unset, every search
BM25-only, and nothing in any result said so. A degraded retrieval is a *marked*
success, never an unmarked one — which is why `mode` is on the result type and why
`MODES` is declared per interface.

#### Why `embedding_model` is on the interface at all

The vector is computed by the **caller** — the vector store here is dumb storage
with no vectorizer module on the cluster side. So a bare `nominate(text)` would be
a lie by omission: two implementations handed the same text can embed with two
different models against one stored index, and nothing in the call would say so.

Checked **at open, not per query**: open is the one moment both sides pass
through, and a per-query check costs a round trip on every search *while still
leaving the first write unguarded* — and a write with the wrong model is as much
the failure as a read. Three states:

```
matching      → open
mismatching   → refuse, naming BOTH
absent        → open, and REPORT THE GAP ONCE
```

**Absent must never be silently treated as matching.** Readers land before
writers, so metadata is missing for a while — swallowing that arrives dressed as
tolerance and is exactly the vacuous self-comparison the property exists to
avoid.

### `MeshArtifacts` — named reads over the artifact store, added 2026-10-07

**Not one of the three above — a fourth, added later**, for a gap neither of
the first three closes: cortex and OpenDDIL each need to read an artifact by id
and list artifacts by kind, and each had built its own gateway route to do it,
one route per shape, kept in sync by hand.

**`kind` is opaque to this Protocol — corrected 2026-10-08.** The original
text here claimed `kind` was exactly
`iagent_mesh.ingest.ContentKindRegistration.kind`'s vocabulary. That does not
survive the first real caller: `ContentKindRegistration` is an INGEST door by
construction, and a PRODUCED artifact (an answer, a decision — anything this
fleet emits rather than ingests) cannot honestly register one of its rows.
`kind` here carries the same opaqueness `ContentKindRegistration.kind` itself
already claims, one level up: this Protocol never parses it and does not
mandate where it comes from. Registered `ContentKindRegistration` rows are
*one* valid source (the ingest case); a deployment reading produced artifacts
through this Protocol declares its own stable kind strings for them the same
way it already owns its `ContentKindRegistration` rows — see the ruling at the
end of this section for the first real case this landed against.

`MODES = ()`.

| Operation | Returns |
| --- | --- |
| `get(initiator, *, kind, id)` | One artifact of kind `kind` at `id` |
| `list_by_kind(initiator, *, kind)` | Every artifact of kind `kind` this initiator is entitled to see |
| `list_mine(initiator, *, kind, newest_by, limit, equals={}, present=(), fields=())` | The caller's own artifacts of kind `kind`, newest first; added 2026-12-28 |

**Read-only, the same posture as the three above** — an artifact's own arrival
is the ingest layer's concern (`iagent_mesh.ingest.ArtifactRevision`), not this
one's; this Protocol is the read-back half that model explicitly leaves open.

#### `list_mine`, joined 2026-12-28

For a read of a person's own recent records (sdk-linux's row `gateway.py:10832`). A person only:
a service raises `ServiceIdentityRefused` and a delegate `DelegateIdentityRefused`. "Own" is the
artifacts the store holds as produced for `initiator.subject`; how it holds that is the
implementation's business (in invincible-agent, a `PRODUCED_FOR` link to the caller's actor).
Another person's artifacts never appear.

An artifact is listed when each `equals` property has that value and each `present` name is set.
Rows are ordered by `newest_by`, greatest first, ties by `id` ascending, an artifact without
`newest_by` last, and at most `limit` come back. A row is `id` plus the requested `fields` the
artifact carries; one it lacks is absent, not `None`. `ValueError`, before the store is asked,
for a blank `kind` or `newest_by`, a `limit` that is not an `int` of 1 or more, a blank name, an
`equals` value of `None`, a repeated field or one named `id`, or a bare `str` for `present` or
`fields`.

| outcome | when | rows | detail |
|---|---|---|---|
| `answered` | one or more of the caller's artifacts match | one or more, each a dict of `id` and the requested fields the artifact carries | none |
| `empty` | the store was asked and none of the caller's artifacts match | none | none |
| `failed` | the store was asked and raised or answered with an error | none | required |
| `unreachable` | the store could not be asked | none | required |

Conformance: `check_mesh_artifacts_list_mine_contract(artifacts=..., fixture=ListMineFixture(...))`.
`MeshArtifacts` is `runtime_checkable`, so an implementation without `list_mine` stops passing
`isinstance(x, MeshArtifacts)`.

#### Entitlement collapses into `outcome="empty"` — on purpose, and conformance refuses to prove otherwise

`"WITH ENTITLEMENT" is an obligation on the implementation, not a mechanism
this Protocol carries` — this SDK owns no compartment/`can_view` model of its
own (see `Initiator` on why identity travels opaque). What IS a Protocol-level
requirement: a read for an artifact the initiator is not entitled to see must
come back as `outcome="empty"`, indistinguishable from "no such artifact."
Telling the two apart would let a caller probe an artifact's mere existence
under an entitlement that only covers its *content* — the exact side channel
collapsing them closes.

`check_mesh_artifacts_entitlement_contract` asserts exactly this and
**refuses to go further**: entitled→`answered` with rows, unentitled→`empty`,
absent→`empty`, and the arm's own `assert_fixture_discriminates` call is
between entitled and unentitled only — never between unentitled and absent,
because that distinction is the one this Protocol rules out, not one a
fixture simply failed to supply.

**`check_mesh_artifacts_list_by_kind_contract`, added 2026-10-10** is the
list-route sibling, same binary shape applied to `list_by_kind`: entitled to
the fixture's own artifacts under `kind`→`answered` with rows, entitled to
NONE of them→`empty`, a `kind` never written under at all→`empty`. It does
**not** assert anything about a partially-entitled caller's row count —
`list_by_kind`'s own docstring rules that returning fewer rows than the
kind's full registered set is the correct, intended shape of a scoped list,
not a gap; a caller diffing against the full set to detect what it is
"missing" is misreading entitlement scope as a defect, and this contract does
not reward trying.

#### Worked examples: none exist yet (surveyed 2026-10-07)

`get` and `list_by_kind` have zero occurrences anywhere in `invincible-agent`
as of this survey — expected, since this Protocol opened v0.9.9 scope the same
day. Stated here rather than left silent: cortex and OpenDDIL's own
hand-built gateway routes, the proliferation this Protocol exists to replace,
have not yet been migrated to call it.

**Still true 2026-10-08**, one day later: Lane 1's §8 read is this Protocol's
named first caller, but it does not exist yet either. A shape packet went out
the same day (`invincible-agent/sessions/
2026-10-08-packet-to-lane-01-meshartifacts-shape-for-the-section-8-read.md`) so
§8 can be built against this spec directly — it ships the shape, not an
implementation, so this section's "none exist yet" stays accurate until §8
lands and actually calls `get`/`list_by_kind`.

**Overtaken the same day.** `invincible-agent/lane/01-roll22`'s
`src/iagent/artifact_reads.py::GatewayArtifacts` reached this Protocol first —
not through §8, serving the pre-existing `GET /artifacts/{artifact_id}` route
instead. What it reads is an **answer artifact**, a fleet-produced output, not
an ingested kind, which is what surfaced the `kind`-vocabulary defect
corrected above: no `ContentKindRegistration` row can honestly describe
something that was never ingested. Lane 1 shipped a declared departure,
`ANSWER_ARTIFACT_KIND = "answer-artifact"`, pending this ruling — **ruling:
yes**, `MeshArtifacts` covers produced artifacts; `"answer-artifact"` is a
sanctioned kind string, not a departure to walk back. Their second note, an
extra optional `authz_id` kwarg on `GatewayArtifacts` (their owner check keys
on JWT `sub`, their delegate map on `authz_id`, and `Initiator` only carries
the former) — stays a local, structurally-compatible departure for now.
Widening `Initiator` itself to carry both is a bigger change against this
SDK's own "identity carried opaque, from ONE claim" posture and needs its own
proposal; it is not part of this ruling or this release.

---

### `MeshData` — named resolution of a tabular read, added 2026-11-03, opening v0.9.14 scope

**A fifth named-read Protocol, after `MeshArtifacts`'s own precedent as the
fourth.** Spec'd 2026-11-02
(`sessions/2026-11-02-spec-meshdata-protocol.md`) and deliberately left
unbuilt at that time — the ruling that answered the spec's one blocking
question also named the trigger for building it: *"the doc edit and the
Protocol land only when engine-fin is the second caller... and fin will be
the second this week."* That trigger fired: `invincible-agent` PR #219 is
engine-fin's own hand-built finance-inputs resolver
(`FIN_DATASET_URN`/`FIN_ASSET_MAX_ROWS`), independently implementing a
ticket, a row-count size gate (422 over limit), a timing line, and a typed
403 denial — nearly the exact shape this Protocol formalizes, built a second
time rather than imported once. Fin used its own vocabulary, not this
Protocol's; converging #219 onto `resolve` is a follow-up for fin's own lane,
not a precondition of shipping the Protocol — the same way `MeshArtifacts`
shipped before cortex's and OpenDDIL's own hand-built gateway routes had
migrated to call it.

**`urn` is opaque to this Protocol**, the same posture `MeshArtifacts.get`'s
`kind` already takes: the broker resolves it (`physical_urn_for` in
dag-tools' own terms), this layer never parses it, and a caller never types
one literally — it comes from the catalog (`dag_tools.inventory` today) the
same way a kind string comes from a registration.

`MODES = ()`.

| Operation | Returns |
| --- | --- |
| `resolve(initiator, urn, *, columns=None, predicate=None, period=None)` | A `DataRef` handle the caller materializes with its own client |

**No listing method, and that is deliberate, not an omission.**
`MeshArtifacts` pairs `get` with `list_by_kind` because artifacts are
enumerable by kind; a tabular asset's access is per-dataset (one
`policy/asset_grants.yaml` row per URN), not enumerable by any "kind" a
caller could ask for in bulk. Adding a listing method speculatively, with
nothing to return it against, would be the same unjustified-abstraction
mistake this Protocol's own deferral avoided at the class level, repeated at
the method level.

**Pushdown happens on the resolve, not on a later read.**
`columns`/`predicate`/`period` are declared parameters the broker applies
before the handle is returned — the handle that comes back is already
scoped to them. This is a reversal from the spec's first draft, which
proposed leaving pushdown out of v1 entirely on the theory that a parameter
this SDK cannot honor uniformly across backends would be `MeshResult`'s own
"degrade silently" failure, one level up. The ruling resolves that
differently: there is nothing left to silently degrade, because nothing
optional is promised at read time — the promise is entirely at resolve time,
made by the broker, not by this SDK.

**Never `T = pl.LazyFrame`, on purpose.** `iagent_mesh` carries zero polars
dependency, by deliberate one-way design (`pyproject.toml`'s own comment:
dag-tools imports this SDK; this SDK does not import dag-tools or polars).
`resolve` returns a `DataRef` — a handle, never the data — with five ruled
fields:

| Field | Carries |
| --- | --- |
| `ticket` | Opaque. Signed/scoped by the broker, materialized by the caller's own client (`CortexDataClient` today, something else later). This Protocol never resolves it further. |
| `schema_` (wire key `schema`) | Column names and types as a plain tuple of `(name, type_name)` pairs — never a polars `Schema` object. Named `schema_` with `alias="schema"` to dodge the same `BaseModel`-attribute collision `CaseTransition.frm`'s `alias="from"` dodges elsewhere in this SDK. |
| `row_count_estimate` | A count, not a promise — the materializing read may differ. |
| `as_of` | When the handle's scope was evaluated — not the data's own vintage. |
| `provenance` | Who or what granted the scope, same discipline `GRANTED_BY_SEED` already carries for a declaration row. |

**The size gate is implementation-level, not a Protocol mechanism** — the
same split `MeshArtifacts` draws for entitlement. DA's existing reader has
one; engine-fin's did not, and that absence is what killed a pod once
already (a `GROUP BY` over `p_cage`, OOMKilled at 2Gi). This Protocol does
not know what "too large" means for any given backend, but it does require
that an oversized resolve come back as `outcome="failed"` with a `detail`
naming the gate, never a silent OOM the caller only discovers from the pod's
own death.

**Read-only, the same posture as every other Protocol in this file.**
Nothing here holds a driver, and there is no write half — materializing the
ticket happens entirely outside this SDK, through the caller's own client.

#### Entitlement collapses into `outcome="empty"` — on purpose, and conformance refuses to prove otherwise

Same discipline as `MeshArtifacts`: this SDK owns no compartment/grant model
of its own (see `Initiator` on why identity travels opaque). A resolve for a
`urn` the initiator is not entitled to see must come back as a refusal —
`MeshResult(outcome="empty")` or a raised `PermissionError` the
implementation owns — never `outcome="answered"` over a ticket the initiator
should not have been handed. Conformance can assert the shape of that
refusal; it cannot assert the policy decision behind it.

`check_mesh_data_entitlement_contract` asserts exactly this and **refuses to
go further**: entitled→`answered` with rows, unentitled→`empty`,
absent-urn→`empty`, and its own `assert_fixture_discriminates` call is
between entitled and unentitled only — never between unentitled and absent,
because that distinction is the one this Protocol rules out, not one a
fixture simply failed to supply.

`check_mesh_data_size_gate_contract`, this Protocol's own addition with no
`MeshArtifacts` analog (no other Protocol in this file carries a
Protocol-level size-gate-shape requirement): an oversized resolve must come
back `outcome="failed"` with a non-empty `detail`. It does not assert what
the ceiling IS, only that crossing it is reported, never merely discovered —
the unreported-OOM shape named above.

#### Worked examples: none exist yet (surveyed 2026-11-03)

`resolve` has zero occurrences anywhere in `invincible-agent` as of this
survey — expected, since this Protocol opens v0.9.14 scope the same day.
Stated here rather than left silent: engine-fin's PR #219
(`FIN_DATASET_URN`) is the hand-built resolver this Protocol exists to
replace, not a caller of it — converging #219 onto `resolve` is fin's own
lane's follow-up, not yet scheduled. The EV-fixture read the spec document
illustrates (`urn:li:dataset:(urn:li:dataPlatform:s3,ev_fixture,PROD)`) is
prospective — it depends on the dag-tools fixture pin, the sandbox digest
roll, and the `mesh_demo_customers` grant-row mismatch the fin packets
describe, none of which this section's publication changes.

### `MeshCatalogue` — named reads over the data catalogue, added 2026-12-18

Architect ruling, 2026-12-18: "Catalogue: MeshCatalogue for the 5, declared exceptions for the 3."
The five are the data reads of invincible-agent's Engine D wrapper
(`agent_fleet/datahub_wrapper/main.py`). The wrapper becomes the DataHub implementation, and its
callers use `MeshCatalogueRemoteClient` (`iagent_mesh/catalogue.py`). Converting the wrapper is that
repo's work. Every URN is opaque: carried and compared, never parsed.

| operation | returns |
| --- | --- |
| `resolve_instance(initiator, identifier, *, query="")` | `CatalogueInstance` rows: instances an identifier-shaped token may name (was `/resolve_instance`) |
| `lineage_edges(initiator, urns)` | `LineageEdge` rows: direct edges between the given URNs only (was `/lineage_edges`) |
| `lineage_by_platform(initiator, urn, *, platforms=())` | `LineageNode` rows: upstream nodes of `urn`, optionally only on `platforms` (was `/lineage_by_platform`) |
| `search(initiator, text, *, limit=10, platforms=(), types=())` | `CatalogueAsset` rows, at most `limit` (1 to 100, else `ValueError`), only on `platforms` and only of `types` when given (was `/query_metadata`; filters added 2026-12-31) |
| `tools_for(initiator, class_uri)` | `CatalogueTool` rows: registered tools serving an ontology class (was `/find_tools`) |

**A search row names every owner, added 2027-01-01.** `CatalogueAsset.owners` is every owner of the
asset, in the order the catalogue gives them, and `owner` stays as the first of them, so a reader of
`owner` is unchanged:
- Given `owners` and no `owner`, `owner` is `owners[0]`.
- An `owner` that is not `owners[0]` is refused, as is a blank or repeated name. The client fails a
  reply holding such a row.
- A row with `owner` and no `owners` comes from a producer that named only the first. Its `owners`
  stays `()` and is never filled from `owner`, since one owner is not known to be all of them.

The rules, each an obligation on the implementation:

- **Identity.** Every method takes `initiator` first and calls `Initiator.require_person`, the rule
  the other read Protocols use. A service raises `ServiceIdentityRefused`, a delegate raises
  `DelegateIdentityRefused`.
- **Entitlement collapses into `outcome="empty"`.** An unentitled read is indistinguishable from "no
  such thing". The implementation decides entitlement from the initiator. The Protocol takes no
  grant argument, and in particular no caller-asserted `entitled_domains`: a caller that names its
  own grants has turned the gate into a suggestion.
- **Lineage reveals nothing.** `lineage_edges` returns only edges whose both ends are in `urns`. A
  URN the caller did not send never appears.
- **Modes.** `MODES = ("complete", "truncated")`. On `answered`, `mode` is one of them; on `empty`,
  `failed` and `unreachable` it is None. `"truncated"` means the substrate held more than was
  returned (the search hit `limit`, a resolve page came back full, a lineage walk hit its cap).
  `lineage_edges` and `tools_for` may always answer `"complete"`.

Each method's outcomes:

`resolve_instance`:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| ``answered`` | one or more instances matched | one or more, each a :class:`CatalogueInstance` | none |
| ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
| ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
| ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

`lineage_edges`:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| ``answered`` | one or more edges between the given URNs exist | one or more, each a :class:`LineageEdge` | none |
| ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
| ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
| ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

`lineage_by_platform`:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| ``answered`` | one or more upstream nodes were found | one or more, each a :class:`LineageNode` | none |
| ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
| ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
| ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

`search`:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| ``answered`` | one or more assets matched | one or more, each a :class:`CatalogueAsset` | none |
| ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
| ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
| ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

`tools_for`:

| outcome | when | rows | detail |
| --- | --- | --- | --- |
| ``answered`` | one or more tools serve the class | one or more, each a :class:`CatalogueTool` | none |
| ``empty`` | the catalogue was asked and nothing matched, or nothing matched that this initiator is entitled to see | none | none |
| ``failed`` | the catalogue was asked and raised or answered with an error | none | required |
| ``unreachable`` | the catalogue could not be asked, or a gateway in front of it answered 502, 503 or 504 | none | required |

`MeshCatalogueRemoteClient(base_url, client)` satisfies the Protocol over HTTP. It enforces the
identity rule locally first, so a refused identity never reaches the wire, then POSTs
`{"initiator": ..., <the method's own arguments by name>}` to `{base_url}/catalogue/<method>` and
reads the body as a `MeshResult` of the row type. A 502, 503 or 504 is `unreachable`; any other
non-200 is `failed`; a transport error is `unreachable`; an invalid body is `failed`. The client
also fails an `answered` result whose `mode` is not in `MODES`, a `lineage_edges` edge naming a URN
that was not sent, and a `search` that returns more rows than `limit`.

**Why `/catalogue/` is a new prefix.** The wrapper can serve it beside its old routes while callers
migrate, and a route still answering the old shape cannot be mistaken for one that answers a
`MeshResult`.

**`search`'s filters, added 2026-12-31.** `platforms` are named as the catalogue names them
(DataHub takes a slug or the platform URN); `types` are compared without case. Either one empty
means no filter. A type the catalogue does not know is `failed`, with the catalogue's own message
as the detail, never `empty`. A bare `str`, a blank name or a name given twice is a `ValueError`
before the catalogue is asked. The remote client sends both on the wire and fails an answer that
holds an asset of a type it did not ask for.

Conformance: `check_mesh_catalogue_entitlement_contract` (run once per method),
`check_mesh_catalogue_lineage_edges_contract`, `check_mesh_catalogue_truncation_contract`,
`check_mesh_catalogue_search_filters_contract` and `check_mesh_catalogue_identity_contract`.

### `MeshCatalogueWriter` — a catalogue write for a tool's properties, added 2026-12-22

A sibling of `MeshCatalogue`, not a method on it: the read Protocols stay read-only. The
invincible-agent registrar calls it at registration to write a tool's properties. One method:

    write_tool(initiator, *, urn, description="", properties={}) -> MeshWriteResult

- **Identity.** Person or delegate only. A service raises `ServiceIdentityRefused`.
- **Upsert by URN, and it replaces.** A second write to the same `urn` replaces the description and
  the whole property map. A key present in the first write and absent from the second is gone. It
  never merges. An empty `description` means no description. The DataHub implementation maps this to
  one properties aspect on the tool's model entity.
- **Validation.** `ValueError`, before the store is asked: blank `urn`, a blank property key, or a
  property value that is not a `str` (a bool or an int is refused, not coerced).
- **No lookup.** It does not check that the URN names a known tool or class.

| outcome | when | detail |
| --- | --- | --- |
| `written` | the catalogue accepted the write | none |
| `failed` | the catalogue was asked and raised or answered with an error | required |
| `unreachable` | the catalogue could not be asked, or a gateway answered 502, 503 or 504 | required |

Conformance: `check_mesh_catalogue_writer_contract`. There is no remote client yet.

---

## 4a. The write half

**Status: shipped, unreleased.** Ruled 2026-09-27 on
`invincible-agent/sessions/2026-09-27-proposal-from-ca-a-write-half-for-meshgraph-and-meshvectors.md`,
ships in the SDK's `lane/ca` branch pending `v0.9.5`. **No release of `v0.9.5`
without explicit sign-off** — do not treat this section's presence as a release.

The read Protocols above stay exactly as pure as their own docstrings claim.
Writes are **sibling Protocols**, never new methods bolted onto `MeshGraph`,
`MeshOntology` or `MeshVectors` — a write half added as new methods there would
mean re-reading three "read-only" docstrings and either falsifying or caveating
them, the same failure this file corrected twice in one section above.

```python
from iagent_mesh import (
    Embedder, MeshGraphWriter, MeshVectorsWriter, MeshOntologyWriter,
    EdgeIdentity, EdgeIdentityFilter,
    MeshWriteResult, WriteOutcome, WRITE_OUTCOMES,
    AmbiguousWriteResultTruth, WriteNotApplied,
)
```

### The write boundary is wider than the read boundary

Every read refuses everything but a person: `initiator.require_person(op)`, except
the eight `MeshGraph` schema reads in `MESH_GRAPH_SERVICE_READS`, which also admit a
service (`require_person_or_service`, ruled 2026-12-18; a delegate is still refused). A
write admits a **person or a delegate**, refusing only a bare service:

```python
initiator.require_person_or_delegate("ontology.upsert")
```

A delegate — a lane worktree, a scheduled job, acting under its own entitlements
— is exactly who this boundary exists to admit, and no new exception exists for
it: a delegate never reaches a branch that would raise `DelegateIdentityRefused`
here, only `ServiceIdentityRefused`, the same exception the read side raises for
the same identity.

### `MeshWriteResult` — the write-side sibling of `MeshResult`

```python
WRITE_OUTCOMES = ("written", "written_without_vector", "refused", "failed", "unreachable")
```

| Outcome | Meaning |
| --- | --- |
| `written` | Landed, clean. |
| `written_without_vector` | Landed, **without** a vector — see below. Not a success dressed down; a distinct state. |
| `refused` | Declined before touching the store (a bad input, an identity gate). |
| `failed` | The store was asked and errored. |
| `unreachable` | Could not be asked. |

`written_without_vector` sits apart from `written` in every idiom that would
otherwise fold them together — the same discipline `MeshResult` applies to
`answered`/`empty`, extended here because a degraded landing wearing a plain "it
worked" is the sixty-seven-day silent-BM25 defect replayed at write time.
`detail` is required on every outcome except `written`, `written_without_vector`
included.

**`count` and `watermark`, added 2026-12-28.** Two optional ints, set only on `written` and only
by the writes whose contract reports them: `count` is how many records or links the write touched
(`update_records`, `delete_node_if_unlinked`, `delete_links`), `watermark` the counter value the
write took and stored (`write_record`, and `update_records` when it matched). `count` is 0 or
more, `watermark` 1 or more, and a `bool` is neither. Every other write leaves both unset.
`MeshWriteResult.written(count=..., watermark=...)` builds one.

```python
result.applied     # True for BOTH written and written_without_vector
result.require("vectors.write")   # raises WriteNotApplied, naming outcome + detail
bool(result)        # raises AmbiguousWriteResultTruth — always use .outcome or .applied
```

### `Embedder` — injected, never constructed ad hoc

```python
class Embedder(Protocol):
    def embed(self, text: str) -> Sequence[float]: ...
    def identity(self) -> tuple[str, Optional[str], int]: ...   # (model, version, dimension)
```

A vectors writer is **handed** an `Embedder`, never builds one inside a write
call — one identity probe, one place, so the model/version/dimension a
`CollectionMarker` stamps is the same probe that produced the vector, not a
constant a reader re-derives to compare against.

### The three writer Protocols

| Protocol | Operation(s) | Notes |
| --- | --- | --- |
| `MeshGraphWriter` | `write_edge(initiator, *, identity, payload={})`; `delete_edges(initiator, *, identity_filter)`; `has_edges(initiator, *, identity_filter)`; `edge_payloads(initiator, *, identity_filter, fields)`; `write_node(initiator, *, label, id, payload={})`; `has_node(initiator, *, label, id)`; `delete_node(initiator, *, label, id)`; `write_record(initiator, *, label, id, properties, on_create={}, links=(), sequence)`; `update_records(initiator, *, label, equals, set={}, append={}, only_if_absent=(), only_if_present=(), sequence)`; `delete_node_if_unlinked(initiator, *, label, id)`; `delete_links(initiator, *, verb, source, target)`; `merge_links(initiator, *, verb, source_labels, source_key, target, properties={})`; `linked_sources(initiator, *, verb, source_labels, source_key, target)` | **Amended eight times.** `write_edge`/`delete_edges` ruled 2026-09-29 (see below); `has_edges` joined 2026-09-30; `write_node` opened v0.9.6 scope 2026-10-01; `has_node`/`delete_node` opened v0.9.7 scope the same day, the read/cleanup halves `write_node`'s own docstring left open; `edge_payloads` joined 2026-12-22; the four record writes joined 2026-12-28; `merge_links` joined the same day, in batch 2; `linked_sources` joined 2026-12-31, in batch 3. |
| `MeshVectorsWriter` | `write(initiator, *, collection, id, text, domains=(), vector_required=True)`; `write_with_payload(initiator, *, collection, id, text, payload, domains=(), vector_required=True)`; `relocate(initiator, *, collection, id, vector)`; `delete(initiator, *, collection, id)`; `has(initiator, *, collection, id)` | **Two methods on purpose for `write`/`relocate`.** `write` embeds `text` via the injected `Embedder`; `relocate` takes a precomputed vector for migration/backfill only. One method accepting either would make "supply your own vector" a normal-looking parameter on the everyday path. `write_with_payload` joined 2026-12-14: it stores a payload with the object, and each write replaces the whole object. `delete` joined 2026-09-30; `has` joined 2026-10-07, opening v0.9.9 scope, giving this Protocol write/has/delete parity with `MeshGraphWriter`'s trio **in shape**, not in name — see `MeshVectorsWriter`'s own docstring for why it keeps `has` rather than adopting `has_node`'s `_node` suffix: it has no node/edge distinction on the same class to disambiguate against. |
| `MeshOntologyWriter` | `upsert(initiator, *, graph, iri, triples)`; `append(initiator, *, graph, iri, triples)`; `replace_properties(initiator, *, graph, iri, predicates, triples)` | `graph` is **required**, never optional — the read side's optional `graph` can mean "anywhere within scope"; a write choosing "anywhere" is the unscoped-default-graph defect this Protocol exists to make unrepresentable. `append` and `replace_properties` joined 2026-12-18. |
| `MeshCatalogueWriter` | `write_tool(initiator, *, urn, description="", properties={})` | Joined 2026-12-22. Upsert by URN; a second write **replaces** the description and the whole property map, never merges. Person or delegate only. |

#### `append`, `replace_properties`, and a service that holds a capability, ruled 2026-12-18

| Method | What it does | Outcomes |
| --- | --- | --- |
| `append(initiator, *, graph, iri, triples)` | `INSERT DATA` into `graph`; deletes nothing, so it is the method for append-only records. Empty `triples`, or a bad `graph` or `iri`, is `refused`. | `written`, `refused`, `failed`, `unreachable` |
| `replace_properties(initiator, *, graph, iri, predicates, triples)` | For each predicate, deletes `<iri> <predicate> ?o` within `graph`, then inserts `triples`, in one update request. Other predicates of `iri` are untouched, which `upsert` (it deletes every triple of the IRI) cannot promise. Refused on empty `predicates` or `triples`, an unsafe predicate IRI, or a bad `graph` or `iri`. The caller's obligation, not parsed: every triple's subject is `iri` and its predicate is in `predicates`. | `written`, `refused`, `failed`, `unreachable` |

**Triple rule** (`append` and `replace_properties` only; `upsert` is untouched). Each element of
`triples` must be exactly one statement: subject `<iri>`, predicate an IRI ref or `a`, object an
IRI ref or a quoted literal with optional `^^<datatype>` or `@lang`, then a final `.`. In
`replace_properties` the predicate must also be one of `predicates` (`a` only when `rdf:type` is
named). Anything else is `refused`, naming the triple's 0-based index, before identity is
checked, so a refused input is never recorded. This keeps a triple string such as
`} } ; CLEAR ALL ; INSERT DATA { GRAPH <g> {` from escaping the GRAPH scope. The rule is the
shared function `iagent_mesh.writers.jena.check_triple_shape`. The decider's answer must be
exactly `True`; any other value, including a truthy one, is refused.

**Identity.** `upsert` is unchanged: person or delegate. `append` and `replace_properties` admit a
person or delegate, or a service when the implementation was configured with a capability for that
operation, the deployment's decider grants it to `initiator.authz_id or initiator.subject`, and a
record sink is configured. `JenaOntologyWriter` takes these as `service_capabilities`
(operation to capability; only the two new operations are valid keys), `capability_granted`
and `record_write`. A service is refused when no capability is configured, the decider says no,
the decider raises (fail closed), or there is no sink.

**`WriteRecord`** (`subject`, `kind`, `operation`, `graph`, `iri`, `capability`, `on_behalf_of`) is passed to the
record sink BEFORE the store is written, naming the writer: the service itself when a service
writes. `capability` is set exactly when a service was admitted by holding one; `on_behalf_of` is the initiator's own, so a delegate's write records the person it acted for. If the sink raises,
the call is `refused` and nothing is written. It is an audit record, never part of the result.
`ONTOLOGY_WRITE_OPERATIONS` names the three operations.

#### `MeshGraphWriter` — identity separate from payload, ruled 2026-09-29

The original declaration (`write_edge(initiator, *, subject, verb, object)`) was
minimal on purpose but flattened two different things into one argument list:
what edge this is, and what it carries. The worker's own packet back on the
first conformance arm found the seam. Amended, **in place** — not as a new
method — because nothing tagged has ever carried `MeshGraphWriter`; it exists
only on the uncut `lane/ca`. The "widening is a new method with its own
manifest and seal" rule in this Protocol's docstring applies to *released*
contracts; once `v0.9.5` is tagged, this shape is what it applies to.

```python
class EdgeIdentity(BaseModel):        # frozen, extra="forbid"
    subject: str
    verb: str
    object: str
    key: str   # caller-supplied; the SDK never names one — e.g. this fleet passes `_tool_urn`

class EdgeIdentityFilter(BaseModel):  # frozen, extra="forbid"
    subject: Optional[str] = None
    verb: Optional[str] = None
    object: Optional[str] = None
    key: Optional[str] = None
    # refuses construction if ALL FOUR are None — an unscoped filter would delete every edge

def write_edge(initiator, *, identity: EdgeIdentity, payload: Mapping[str, str] = {}) -> MeshWriteResult: ...
def delete_edges(initiator, *, identity_filter: EdgeIdentityFilter) -> MeshWriteResult: ...
```

The caller-supplied `key` is what makes two writes of the same
`(subject, verb, object)` under two different keys land as **two edges**, not
one overwriting the other — the conformance arm below exists specifically to
catch a writer that collapses `key` out of identity. `delete_edges` was ruled
part of the write half, not a later addition: three of the registrar's four
graph paths delete, and the writer and the cleanup must agree on identity or a
partial adoption of this contract is worse than none — hence `identity_filter`
sharing `EdgeIdentity`'s four fields, each optional, to scope a deletion as
narrowly or as broadly as the caller can name.

**Conformance arm — one verb, two keys, two edges** (`check_graph_writer_contract`,
extended 2026-09-29): writes the same `(subject, verb, object)` twice under two
different keys, then reads back edges for that `(subject, verb)` and requires
**exactly two rows**. A writer that keys storage on `(subject, verb)` alone,
ignoring `key`, returns one row here and the arm fails by name — this is the
defect the worker's packet named, made unable to pass silently.

**Conformance arm — delete by identity** (`check_graph_writer_contract`,
extended 2026-09-29 overnight, closing the gap disclosed the same day): reuses
the two-key state above rather than standing up a third write. Deletes by an
`EdgeIdentityFilter` scoped to the FIRST key only, then reads back and requires
**exactly one row** — the second key's edge, untouched. Two wrong counts are
two different defects, named separately: **zero rows** means the delete
over-matched and removed the second key's edge too, the writer and the cleanup
no longer agreeing on identity; **two rows** means the delete reported
`written` and removed nothing — the same write-side lie this suite refuses to
trust from a reported outcome alone, now caught on the delete path. No gap
remains disclosed here: `delete_edges` now has its own "verify the mutation
applied" arm, the same discipline `write_edge` has above it.

#### `MeshGraphWriter.edge_payloads`, joined 2026-12-22

The registrar reads back the predicate edge it has just written, matching on all four identity
fields, and needs three payload properties (`endpoint_url`, `provider`, `timeout_s`). `has_edges`
rows carry only identity, so this is a new method, not a new argument on `has_edges`. It sits on
the writer so it sees the writer's own writes. Person or delegate only; a service raises
`ServiceIdentityRefused`.

`edge_payloads(initiator, *, identity_filter, fields)`. `fields` must be non-empty, with no blank
entry and no duplicate, and a bare `str` is refused: each is a `ValueError`, raised before the
store is asked. One row per matching edge, ordered by `(subject, verb, object, key)`:
`{"subject", "verb", "object", "key", "payload"}`. `payload` holds only the requested fields the
edge carries, as stored. A requested field the edge lacks is absent, not `None`.

| outcome | when | rows | detail |
|---|---|---|---|
| `answered` | one or more edges match | one or more, each a dict of `subject`, `verb`, `object`, `key` and `payload` | none |
| `empty` | the store was asked and no edge matches | none | none |
| `failed` | the store was asked and raised or answered with an error | none | required |
| `unreachable` | the store could not be asked | none | required |

Conformance: `check_graph_writer_edge_payloads_contract`. An implementation without the method
stops passing `isinstance(x, MeshGraphWriter)`.

#### Record writes, joined 2026-12-28

Four methods from sdk-linux's table of raw writes with no SDK method (batch 1). Each admits a
person or a delegate and refuses a service with `ServiceIdentityRefused`. Each raises
`ValueError` before the store is asked when an argument is malformed; the docstrings list the
cases. A record value (`RecordValue`) is a `str`, `bool`, `int`, `float` or `None`, never coerced.
`id` and `watermark` (`RECORD_RESERVED_PROPERTIES`) are set by the write itself and refused in a
caller's own mappings.

- `write_record(initiator, *, label, id, properties, on_create={}, links=(), sequence)`, in one
  transaction: upserts the node at `(label, id)` as `write_node` does and sets `properties`
  (`None` clears); sets `on_create` only when the node is new; merges each `RecordLink` from the
  record outward, creating its target if absent; moves the counter `sequence` up by one and
  stores the new value as the record's `watermark`. Returns `written(watermark=w)`. On `failed`
  or `unreachable` nothing of the call is kept, a clear included. Two links that reach the same
  target, `(target_label, target_key)`, by different verbs are refused with `ValueError`, before
  the store is asked, when one names in `target_clear` what the other names in
  `target_properties`, with `None` as with a value.
- `update_records(initiator, *, label, equals, set={}, append={}, only_if_absent=(),
  only_if_present=(), sequence)`, in one transaction: every `label` record whose properties equal
  `equals`, with each `only_if_absent` name unset and each `only_if_present` name set, gets `set`
  and has each `append` string added to that list property. When one or more matched, the counter
  moves once and that one value is stored on each. Returns `written(count=n, watermark=w)`, with
  `w` only when `n` is 1 or more; `n` of 0 moves nothing. `equals` may not be empty.
- `delete_node_if_unlinked(initiator, *, label, id)`: deletes the node only if no link touches it,
  in either direction. `written(count=1)` when deleted; `written(count=0)` when absent or still
  linked, which `has_node` tells apart.
- `delete_links(initiator, *, verb, source, target)`: deletes every `verb` link from a node
  matching `source` to one matching `target`, and never a node. Returns `written(count=n)`; `n`
  of 0 is a replay with nothing left to do.

`RecordLink(verb, target_label, target_key, target_properties={}, properties={}, target_clear=())`: the target is
the `target_label` node whose properties equal `target_key` (`{"id": x}` names the node
`write_node` writes at `(target_label, x)`). `target_properties` are set on the target, where
`None` leaves the target's value, because a target is shared by many records. They may also hold
a tuple of strings (`TargetPropertyValue`), such as the domains an actor is entitled to; `properties` are
set on the link, where `None` clears. A link is identified by `(verb, target_label, target_key)`,
so writing it again updates it. An empty tuple in `target_properties` is stored as an empty list,
not as a clear.

`target_clear` (added 2027-01-01) names the properties removed from the target in the same
transaction. Each is absent afterwards, whatever an earlier record stored, and nothing else on the
target changes. Clearing a name the target does not have is not an error, on a target the write
creates too. A clear is named per property, so "leave" stays the default. `RecordLink` refuses a
bare string, a blank name, a name given twice, and a name also in `target_key` or in
`target_properties`, the last even with `None`, because one says clear and the other leave.

`NodeMatch(labels, equals={}, one_of={})`: a node carrying every label, every `equals` value, and
for each `one_of` property one of the values listed (an empty list matches no node). It needs at
least one property constraint, so an end can never mean every node of its labels. Each label must
match `LABEL_NAME_PATTERN`, and `delete_links` checks that again itself, because a label often comes
from a request and a store names it in the query text.

The counter moves first in both `write_record` and `update_records`, before any other write in the
transaction, so two writes at once take it in the same order. A counter that already exists is
continued, never restarted: a reader applies the records with a higher `watermark` than the last it
applied, so a restart from 0 would hide every later record. How a counter is stored is the
implementation's (invincible-agent's keeps `answer_artifact` as a `WatermarkSequence` node's `value`).

| sdk-linux row | method |
|---|---|
| `answer_artifact_writer.py:455` | `write_record` |
| `answer_artifact_writer.py:868`, `gateway.py:20345` | `update_records` |
| `promotion_stores.py:470` | `delete_node_if_unlinked` |
| `promotion_stores.py:498` | `delete_links` |

The stamp at `gateway.py:20345` is service-only today, so it cannot use `update_records` until
its caller calls as a delegate.

Conformance: `check_graph_writer_write_record_contract`, `check_graph_writer_update_records_contract`,
`check_graph_writer_delete_node_if_unlinked_contract`, `check_graph_writer_delete_links_contract`.
Each takes the writer and writes its own records; the first two also take `read_node(label, id)`,
and the first and last `read_links(label, id)`, read-backs on the implementer's store. No check
can make a write fail half-way in a store-neutral way, so the one-transaction promise is proved by
each implementation's own tests. An implementation without the four methods stops passing
`isinstance(x, MeshGraphWriter)`.

#### `merge_links`, joined 2026-12-28

Batch 2, for a steward's part corrections (`promotion_stores.py`), which link a part to the
notices of one ingest. `merge_links(initiator, *, verb, source_labels, source_key, target,
properties={})`: for every node matching `target` (a `NodeMatch`), merge one `verb` link to it from
the node that carries every one of `source_labels` and the `source_key` values, making that node if
none exists, and set `properties` on each link. A person or a delegate; a service raises
`ServiceIdentityRefused`.

- When no node matches `target`, the count is 0 and no source node is made.
- One link per pair: a repeated call sets the link's properties again and never adds a second.
- A `None` property value removes it from the link; every other value is set as given. The source's
  own properties are only `source_key`, set when it is made. Neither mapping may name `watermark`.

Returns `written(count=n)`, `n` the number of targets linked, new or already there. Removing a link
is `delete_links`. Every source label, and every target label, must match `LABEL_NAME_PATTERN`,
checked in the method. The docstring lists the other `ValueError` cases.

Conformance: `check_graph_writer_merge_links_contract(writer=..., read_incoming=...)`, where
`read_incoming(label, id)` reads back the links into a node on the implementer's store.

#### `linked_sources`, joined 2026-12-31

Batch 3, for the notice count and `notice_mpns` (`promotion_stores.py`), which must tell "no such
notice" from "a notice with no parts". `linked_sources(initiator, *, verb, source_labels,
source_key, target)`: count the nodes matching `target` (a `NodeMatch`), linked or not, and list the
distinct `source_key` values of the nodes that carry every one of `source_labels` and have a `verb`
link to one of them. A person or a delegate; a service raises `ServiceIdentityRefused`. Nothing is
withheld.

The answer is always one row, `{"targets": n, "sources": keys}`. `targets=0` is a normal answer,
not `empty`. `sources` lists each value once, in no set order; a source without the key is not
listed. `verb`, `source_key` and every source label must match `LABEL_NAME_PATTERN`, and the
method checks the target's labels itself. The docstring lists the other `ValueError` cases.

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | the store was asked, whether or not a node matches target | exactly one row of ``targets`` and ``sources`` | none |
| ``failed`` | the store was asked and raised or answered with an error | none | required |
| ``unreachable`` | the store could not be asked | none | required |

Conformance: `check_graph_writer_linked_sources_contract(writer=...)`. It writes its own nodes and
links through `write_record` and `merge_links`, so it needs no read-back.

#### Worked examples, the store actually in production (surveyed 2026-10-07)

`MeshGraphWriter`, unlike every read Protocol above, has real production
callers for most of its methods, all in `invincible-agent`:

```python
# write_node — src/iagent/origin_writer.py:93 and src/iagent/promotion_stores.py:272
result = graph_writer.write_node(
    initiator, label=INGEST_FACT_FAMILY["node_label"], id=resolution["artifact_id"],
    payload={"origin_resolved_by": resolved_by},
)
if result.outcome != "written":
    return {"status": "write_refused", "reason": f"graph write outcome={result.outcome!r}: {result.detail}"}
```

```python
# write_edge, has_edges, delete_edges — src/iagent/promotion_stores.py:280, 290, 297
result = self._writer.write_edge(
    self._initiator,
    identity=EdgeIdentity(subject=ingest_id, verb=PROMOTION_VERB, object=ingest_id, key=ingest_id),
    payload=dict(fact))
if not result.applied:
    raise RuntimeError(f"promotion fact for {ingest_id}: {result.outcome}: {result.detail}")

# has_edges answers a COUNT by outcome, never zero-on-failure:
scope = EdgeIdentityFilter(key=ingest_id)
seen = self._writer.has_edges(self._initiator, identity_filter=scope)
if seen.outcome == "empty":
    count = 0
elif seen.outcome == "answered":
    count = len(seen.rows)
else:  # a count nobody could read is not a zero
    raise RuntimeError(f"graph sweep count for {ingest_id}: {seen.outcome}: {seen.detail}")
result = self._writer.delete_edges(self._initiator, identity_filter=scope)
```

This caller treats `has_edges` returning anything other than `answered`/`empty`
as a reason to raise, not as "zero" — the exact `.outcome`-over-`bool()`
discipline the result types exist to enforce, at the one real call site that
needs a count rather than a yes/no.

`write_edge` also has a second production caller family in
`agent_fleet/mesh_registrar/v2_substrate.py` (lines 241, 362 for `write_edge`;
197 for `has_edges`; 341, 400, 426 for `delete_edges`), confirming the shape
above is not `promotion_stores.py`'s own invention.

`has_node` and `delete_node` have **no implementation and no caller** anywhere
in `invincible-agent`, as of this survey — `write_node`'s own docstring left
them as something that "could follow on its own packet back," and as of
v0.9.9 the SDK carries the contract ahead of any store or caller adopting it.

`MeshVectorsWriter.write`'s `vector_required` **defaults `True`**: an embed
failure refuses the write rather than silently landing without a vector.
Passing `vector_required=False` is the caller opting into a degraded write at
*this* call; the writer must never decide that on its own.

#### `MeshVectorsWriter.write_with_payload`, how an id becomes a key, and embed reuse

```python
def write_with_payload(
    self, initiator, *, collection: str, id: str, text: str,
    payload: Mapping[str, PayloadValue], domains: Sequence[str] = (), vector_required: bool = True,
) -> MeshWriteResult
```

It upserts one object as `write` does (same embedding, same `vector_required`, same identity
gate) and stores `payload` with it. It is a new method, not a keyword on `write`, because the
Protocol has shipped since 0.9.5: a keyword would let an implementation without it pass
`isinstance` and then raise `TypeError` at the call. `write` is `write_with_payload` with an empty
payload.

`PayloadValue = Union[str, bool, datetime, tuple[str, ...]]`: a string, a boolean, a
timezone-aware datetime, or a sequence of strings. A list is accepted and reads back as the same
strings. A bare `str` is a string, never a sequence.

**Each write replaces the whole object.** After it, the object holds exactly this write's payload
plus what the writer sets itself. A key an earlier write carried and this one omits is gone. A
caller that omits a key on purpose, meaning "not declared", must not find an older value still
there. A merge would leave it.

**Refused, before the store is touched, with a detail naming the key:** a key the writer sets
itself (its text, domains or id property, or anything else it stamps; each implementation names
its own and documents them), and a value that is not a `PayloadValue` (an int, float, mapping,
None, or a datetime without a timezone). `written_without_vector` (only through
`vector_required=False`) stores the payload too.

**How an id becomes a key.** `id` is the caller's name for the object. When `id` is already a key
the store accepts unchanged (for a store keyed by UUID, a UUID in canonical lower-case form), the
writer stores the object under exactly that key. Otherwise the writer derives the key from
`(collection, id)` by a rule it documents and never changes. `write`, `write_with_payload`,
`relocate`, `delete` and `has` all turn an id into a key the same way. A collection that already
holds rows written under another derivation keeps its keys when the caller passes each row's
existing key as `id`.

**Embed reuse (amended 2026-12-16).** With each object it embeds, the writer stores an *embed key*
computed from everything that feeds the embedding: the text, the embedder's identity (its model,
the model's version and the dimension), and any prefix or instruction the writer adds. Each
implementation documents what its key covers. When `write` or `write_with_payload` finds the
object at that id already holding a vector stored under an equal embed key, it reuses that vector
and does not call the embedder; otherwise it embeds. A reused vector is `written`, even when the
embedder is down. `relocate` removes the stored embed key, because the vector no longer comes
from the embedder, and `written_without_vector` stores none. The embed key is one of the
writer's own properties, so a payload carrying its name is refused.

Three conformance arms check this:

- `check_vectors_writer_payload_contract`: the payload is stored as written, a second write
  replaces rather than merges, refusals name the key and leave the store alone, and a plain
  `write` leaves no payload.
- `check_vectors_writer_key_contract`: a key-shaped id is stored verbatim, a natural id maps to
  one key, and `write`, `write_with_payload`, `relocate`, `has` and `delete` all find it.
- `check_vectors_writer_embed_reuse_contract`: a write whose embed key matches reuses the stored
  vector and keeps it, without calling the embedder, even when the embedder is down. A changed
  text, another embedder, a `relocate` and a vectorless write each lead the next write to embed.

### `JenaOntologyWriter` — the reference implementation

```python
from iagent_mesh.writers.jena import JenaOntologyWriter

writer = JenaOntologyWriter(base_url="http://fuseki:3030", dataset="ds")
result = writer.upsert(who, graph="http://mesh/g", iri="http://mesh/thing",
                        triples=["<http://mesh/thing> a <http://mesh/Class> ."])
```

Not importable from `iagent_mesh` root or from `iagent_mesh.interfaces` — it
lives in `iagent_mesh.writers`, a separate subpackage, so `interfaces.py`'s own
"imports no driver" claim (naming `httpx` specifically) stays literally true.
`httpx` is already a hard SDK dependency; the boundary this split draws is
*which module may import it*, never whether it may be installed.

Closes the exact defect `doc-tools/lane/7f` measured: three of doc-tools' four
SPARQL-emitting plugins insert into Jena's **default** graph, invisible to the
mesh resolver, because nothing at the write call forced scoping.
`upsert()` has no path that skips the `GRAPH` clause — one request, `DELETE
WHERE`/`INSERT DATA` **both** wrapped in `GRAPH <graph> { ... }`, so there is no
window where the graph holds neither the old state nor the new one. `graph` and
`iri` are validated against `<`, `>` and whitespace before being interpolated
into a SPARQL IRI reference; `triples` are trusted as already-formed statements,
the same boundary `MeshOntology.construct` places on a caller reading Turtle
back. A `502`/`503`/`504` reports `unreachable` (a proxy/deployment problem);
any other non-`200` reports `failed`; an `httpx.RequestError` reports
`unreachable`.

#### Worked examples: none exist yet, for either writer (surveyed 2026-10-07)

**`MeshOntologyWriter.upsert`** has no implementation and no caller anywhere in
`invincible-agent`. `JenaOntologyWriter` just above is **this SDK's own**
reference implementation (`iagent_mesh.writers.jena`) — nothing in
`invincible-agent` constructs it or any other `MeshOntologyWriter`. The write
route this Protocol models (`doc-tools/lane/7f`'s own SPARQL `GRAPH`-scoping
fix) was verified against sandbox Fuseki directly, not through this Protocol.

**`MeshVectorsWriter`** fares the same for `write`/`relocate`/`delete`: every
call site found is in `invincible-agent`'s own test suite
(`tests/test_mesh_writers_conform.py`). An implementation exists —
`WeaviateVectorsWriter` (`agent_fleet/utils/mesh_writers/weaviate_vectors.py:162`,
`write` at 203, `relocate` at 269, `delete` at 331) — but it is instantiated
only in that same test file, never from production code. `has`, added this
same survey date, has zero occurrences anywhere yet, as expected for a method
that opened scope the day of this survey.

Three different "no worked example" states appear across this file now, and
they are not interchangeable: `MeshGraph` has an implementation with no
caller; `MeshVectorsWriter`'s `write`/`relocate`/`delete` have an
implementation exercised only by tests; `MeshOntologyWriter.upsert` and
`MeshArtifacts` below have neither. Collapsing these into one "not used yet"
note would lose exactly the distinction a reader deciding whether to build
against one of these Protocols needs.

### Conformance: two new arms

```python
from iagent_mesh.conformance import check_writer_offline, check_ontology_writer_contract

check_writer_offline(
    impl,
    operations=[("upsert", lambda who: impl.upsert(who, graph=G, iri=IRI, triples=T))],
)
```

`check_writer_offline` is `check_offline`'s write-side sibling, drawn **wider on
purpose**: it asserts a service is refused and **both** a person and a delegate
are admitted, each call returning `MeshWriteResult`. Reusing `check_offline`
here would fail every conforming writer, since the read arm's narrower
person-only gate refuses the exact delegate identity a writer must admit.

```python
check_ontology_writer_contract(
    call_upsert=lambda: writer.upsert(who, graph=G, iri=IRI, triples=T),
    call_ask_within_graph=lambda: reader.ask(who, iri=IRI, graph=G),
    call_ask_default_graph=lambda: reader.ask(who, iri=IRI, graph=None),
)
```

This arm proves scoping **took effect** rather than trusting the upsert's own
reported outcome: it asks the same IRI back, once scoped to the graph just
written and once against Jena's default graph, and fails unless the scoped ask
answers while the default-graph ask stays empty. A writer that reported
`written` while landing unscoped cannot pass by reporting alone — the lie does
not survive being asked.

#### A third arm, added 0.9.9: graph A vs a different named graph B

The arm above only proves scoped-vs-**default**-graph isolation. It cannot
catch a writer that scopes correctly against the default graph but still
leaks across two caller-chosen graphs — the document-graph case this SDK
scopes writes by, one graph per document, siblings that must never see each
other's upserts.

```python
from iagent_mesh.conformance import check_ontology_writer_graph_isolation_contract

check_ontology_writer_graph_isolation_contract(
    call_upsert_into_graph_a=lambda: writer.upsert(who, graph=GRAPH_A, iri=IRI, triples=T),
    call_ask_graph_a=lambda: reader.ask(who, iri=IRI, graph=GRAPH_A),
    call_ask_graph_b=lambda: reader.ask(who, iri=IRI, graph=GRAPH_B),
)
```

Same discipline, different pair: the ask scoped to graph A must answer, the
ask scoped to graph B (a different NAMED graph, not `None`) must stay empty.
`JenaOntologyWriter.upsert` already satisfies both arms — its `graph` keyword
has been required since the 2026-09-27 ruling, wrapped around every triple on
both the delete and insert half of the update — so this arm closes a gap in
the *conformance suite's* coverage, not in the reference writer, which
`tests/test_jena_writer.py::test_upserts_into_two_different_graphs_never_cross_reference_each_other`
now also proves directly against the SPARQL body it sends.

#### Three arms, added 2026-12-18: append, replace_properties, service capability

```python
from iagent_mesh.conformance import (
    check_ontology_writer_append_contract,
    check_ontology_writer_replace_properties_contract,
    check_ontology_writer_service_capability_contract,
)
```

- `check_ontology_writer_append_contract`: two appends to one `iri` and graph; after both, the
  read must hold every pair of each, and an append of a triple that is not one statement of the
  `iri` must be refused with the graph unchanged. Fails when an append deleted what was there, or its own pairs
  are missing.
- `check_ontology_writer_replace_properties_contract`: seed an "other" and an "old" pair, replace
  the old predicate; a replace carrying a predicate not in `predicates` must be refused with the
  graph unchanged. Fails when the other pair is gone, the old pair remains, or the new pair is
  absent.
- `check_ontology_writer_service_capability_contract`: the capable service is `written`, adds
  exactly one `WriteRecord` naming the service and the capability, and moves the store write count
  by one. A service without the capability, with a raising decider, with a decider that returns a non-bool, with no sink, with a raising
  sink, or calling `upsert`, is `refused` and writes nothing.

---

## 5. The collection marker

A **marker collection** (`MESH_COLLECTION_META == "MeshCollectionMeta"`) is what a
writer records about a vector collection and what a reader checks at open. It is a
carrier that is ours by construction — the alternative, encoding into the store's
human `description` field, offers three choices and all three are traps: overwrite
loses a sentence with nothing red, refuse turns the check into the thing that gets
muted, and splice is *a parser over a field that was never a format*.

### `CollectionMarker`

| Field | Notes |
| --- | --- |
| `collection` | The collection described |
| `model` | **The SERVED identity** — what the embeddings endpoint *said it used*, not what you asked for and not a constant |
| `version` | `Optional[str]`. **Absent is a state, not a value.** If filled it must be an immutable identity — a digest, never a tag |
| `dimension` | **The observed vector length**, never a constant |
| `written_by` | Which *side* stamped it — the repo or service, not the asset |
| `collection_created_unix_ms` | The collection's creation stamp as the writer observed it |

Frozen, extra fields forbidden, and every string field must be non-empty: *a
marker that cannot discriminate is not a marker*.

**`model` is the served identity for a measured reason.** A constant records what
the code *believes*. `LLM_EMBED_MODEL` overrides the default at runtime on both
sides — so a writer that stamps its constant and a reader that compares its
constant **agree with each other while both disagree with the vectors on disk**.
An OpenAI-compatible embeddings response carries `model` in the same payload as
the vector it describes; reading it is free, provider-neutral, and catches the
case neither constant reaches.

> ⚠ Expect this consequence: a collection written while the endpoint was
> misconfigured records the wrong model **faithfully**. That marker will disagree
> with both constants and will look like a bug — and it will be the only thing in
> the system telling the truth about what produced those vectors.

**`version` is `Optional` rather than a sentinel** because a sentinel is still a
string and `marker.version == mine.version` matches it happily. A comparison runs
only when *both* sides carry one; otherwise the version is reported
**unverified**, never silently agreed. A digest cannot be a contract requirement —
the routes exposing one are provider-specific while the fleet configures an
OpenAI-compatible base URL — so an Ollama-backed writer *may* enrich this field
and a LiteLLM-backed writer honestly reports absence. This is stated, not enforced
in code: rejecting "a tag" would mean parsing a provider-specific string format,
which is the same mistake as sniffing an identity's shape.

### Writing and reading one

```python
from iagent_mesh.interfaces import (
    collection_marker, read_collection_marker, CorruptCollectionMarker,
)

# WRITER — in the SAME ACT that creates the collection
raw = collection_marker(
    collection="OntologyClass",
    model=response.model,                         # the SERVED identity
    dimension=len(response.data[0].embedding),    # the OBSERVED length
    written_by="doc-tools-sync",
    collection_created_unix_ms=now_ms,
    version=None,                                 # or an immutable digest
)

# READER
try:
    marker = read_collection_marker(raw)   # None means ABSENT — never "matches"
except CorruptCollectionMarker:
    ...   # OUR record damaged. NOT the same as absent: nobody-wrote-one is a gap,
          # something-wrote-ours-badly is a failure, and they want opposite behaviours.
```

Write the marker as a **fold, not a hand-run step**. A marker written by a
separate step is a marker that can be forgotten, and a forgotten marker reads as
*absent* while the collection is perfectly real.

> ⚠ **Writer-side requirement, declared rather than discovered:** on re-ingest the
> objects' creation times **must move forward**. The staleness check below has no
> collection-level timestamp and proxies it with the oldest object's. A writer
> that preserves original object timestamps through a re-ingest silently defeats
> the check — it keeps passing and means nothing.

### What a marker check establishes — as data, not prose

```python
from iagent_mesh.interfaces import MARKER_ASSERTS, MARKER_DOES_NOT_ASSERT

MARKER_ASSERTS           # ("model", "dimension")
MARKER_DOES_NOT_ASSERT   # ("currency",)
```

A passing `check_embedding_contract` means the collection's vectors were written
by the declared model and dimension — **two witnesses** — and says **nothing**
about whether they are current. Freshness is **out of scope in the contract**,
declared here rather than implied by a green or corrected in a docstring. A
property that cannot be established must be named as unasserted, or its absence
reads as its presence.

### `marker_predates_collection` — and its live caveat

```python
marker_predates_collection(marker, oldest_object_unix_ms) -> bool
```

Named for what it *can* assert. It computes
*absent-or-older-than-the-oldest-object*, which is not the same claim as "stale".

> ⚠⚠ **This proxy is already defeated in the current fleet — measured, not
> predicted — and must not be relied on until it is replaced.** The writer
> rewrites objects in place on deterministic UUIDs and the store *preserves*
> `creationTimeUnix` across a replace. Measured 2026-09-15: 132 of 132 sampled
> `Predicate` objects carry an update time later than their creation time, widest
> gap 81 days. The oldest object's creation time does not move while the vectors
> underneath are rewritten. **Treat a non-stale verdict from this function as
> UNPROVEN, never as evidence of freshness.**

It ships in this state deliberately and *declared*: a known-broken check that says
so is a gap with an owner; the same check shipped silent is the confident green
the mechanism exists to end. The replacement under ruling makes staleness
*unrepresentable* rather than detectable — refresh the marker in the same act that
writes vectors, not only at creation.

Note also: **an empty collection cannot be dated**, and that returns `True`
(treated as absent) rather than valid — treating an undatable marker as current is
the confident-stale reading the field exists to prevent.

### Deprecated: `marker_is_stale`

`marker_is_stale()` is the old name and delegates to
`marker_predates_collection()`, emitting a `DeprecationWarning`. It is kept for
one dual-key interval because the name is public in `0.9.0`/`0.9.1` — a rename
needs an expand/contract interval, not a clean cut.

**The in-fleet caller has now moved** (engine-o's `mesh_vectors._ensure_opened`, and
its own seal asserts it does not drift back). An audit across every repo checked out
locally finds no remaining importer — only prose mentions in a ruling doc and a
comment. **That audit covers the repos on one machine, not the world:** the name was
the *real* function in `0.9.0`/`0.9.1`, so anyone installing from PyPI on those
versions has a caller nobody here can see, and they get one release of deprecation
warning rather than an interval. **It is removed in a later release, deliberately —
not in `0.9.3`.** Migrate now:

```diff
- from iagent_mesh.interfaces import marker_is_stale
- if marker_is_stale(marker, oldest):
+ from iagent_mesh.interfaces import marker_predates_collection
+ if marker_predates_collection(marker, oldest):
```

---

## 6. Implementing an interface

**An implementation is admitted by passing the conformance suite, never by being
named in the SDK.** Run it in your own CI, pinned to the SDK minor, so the
contract cannot drift silently under you — the suite moves with the SDK and your
build goes red.

### The shape of an implementation

```python
from iagent_mesh.interfaces import Initiator, MeshGraph
from iagent_mesh.results import MeshResult


class Neo4jMeshGraph:                 # no explicit inheritance — it is a Protocol
    MODES: tuple[str, ...] = ()

    def registry(self, initiator: Initiator) -> MeshResult:
        initiator.require_person("registry")     # FIRST LINE. Always.
        try:
            rows = self._driver_call(...)
        except ConnectionError as exc:
            return MeshResult.unreachable(f"graph store unreachable: {exc}")
        except Exception as exc:
            return MeshResult.failed(f"registry query failed: {exc}")
        return MeshResult.answered(rows) if rows else MeshResult.empty()
```

`require_person` is a **method on `Initiator` rather than a note in the Protocol
docstring**, because a rule an implementer has to remember is a rule that holds
until someone is busy. Call it first in every operation.

Four obligations, all of which conformance checks:

1. Every operation takes the initiator and **refuses a service identity**.
2. Every operation returns a `MeshResult` — never a bare list.
3. An operation that emits a `mode` emits only a value its interface **declared**.
4. An operation on a declared interface **answers or refuses, never
   `NotImplementedError`**.

### The offline arm — always run this

```python
from iagent_mesh.conformance import check_offline
from iagent_mesh.interfaces import MESH_GRAPH_SERVICE_READS

check_offline(
    impl,
    operations=[
        ("registry",      lambda who: impl.registry(who)),
        ("providers_for", lambda who: impl.providers_for(who, verb="mesh:startReview")),
        ("ancestors",     lambda who: impl.ancestors(who, iri="mesh:Document", max_hops=3)),
        # ... every operation you implement
    ],
    declared_modes=impl.MODES,
    # MeshGraph only: the eight schema reads admit a service and refuse a delegate
    # (ruled 2026-12-18). Leave it out for every other interface.
    service_admitted=MESH_GRAPH_SERVICE_READS,
)
```

A name in `service_admitted` that is not one of `operations`, or not one of the eight,
fails the arm.

For a `MeshGraph`, also run the reveal arm, which proves a service read answers from
schema only. Pass instance identifiers the fixture store really holds, use some of them
as arguments to `labels_for`, `ancestors_batch` and `classes_named` (an instance uri, and a
CURIE that only an instance's uri ends in), and give it a read that shows they
are in the store:

```python
check_mesh_graph_service_read_reveals_no_instance(
    operations={
        "registry": lambda who: impl.registry(who),
        # ... all eight names in MESH_GRAPH_SERVICE_READS
        "labels_for": lambda who: impl.labels_for(who, ["mesh:Document", "urn:inst:widget-7"]),
    },
    instance_identifiers=["urn:inst:widget-7"],
    call_instances_present=lambda: impl.data_assets_for(person, "mesh:Document"),
)
```

Every string in every row is scanned by substring, so an identifier written inside a label
is caught.

You supply the `(name, call)` pairs because only you know what arguments your
operations need. **A suite over an empty list passes everything** — `check_offline`
refuses an empty `operations`, because that is the likeliest way to satisfy
conformance without conforming.

### The live arm — needs a real substrate

```python
from iagent_mesh.conformance import check_live

check_live(
    impl,
    operation="registry",
    call_reachable_empty=lambda: impl_pointed_at_empty_store.registry(person),
    call_unreachable=lambda: impl_pointed_at_dead_host.registry(person),
    read_provenance=lambda: fetch_provenance_subjects(),   # optional
)
```

This arm exists because **provenance-recorded cannot be faked**: asserting that an
implementation *would* record what it read asserts nothing. An offline-only suite
admits an implementation that records nothing.

`call_reachable_empty` must hit a substrate that **is** reachable and holds
nothing; `call_unreachable` must hit one that cannot be reached. **The two must not
be the same fixture wearing two names** — that is checked, not assumed. A
conformance run that only ever feeds an empty store passes an implementation that
swallows every error.

### The fixture rule

```python
from iagent_mesh.conformance import assert_fixture_discriminates
```

**A fixture is a legal input that happens to make two behaviours identical.** An
alphabetical-order fixture cannot tell *sorted* from *preserved*; an empty-store
fixture cannot tell *answered nothing* from *failed silently*. The suite asserts
its own fixtures discriminate **before** the arm that uses them, rather than
carrying a list of remembered instances — both of its authors shipped an
undiscriminating fixture. Use this helper in your own arms too.

### Ontology implementations: one extra check

```python
from iagent_mesh.conformance import check_ontology_contract, check_offline

person = Initiator(subject="user:someone", kind="person")

check_ontology_contract(
    impl,
    call_ask_present=lambda: impl.ask(person, iri=EXISTING_IRI),
    call_ask_absent=lambda: impl.ask(person, iri=IRI_THAT_EXISTS_NOWHERE),
    call_construct=lambda: impl.construct(person, subject=EXISTING_IRI),
    typed_terms=['"42"^^xsd:integer', '"hello"@en'],   # as YOUR serializer emits them
)
```

You supply the fixture; the SDK ships no RDF dependency. The subject behind
`EXISTING_IRI` must carry **at least one datatype literal and one language-tagged
literal**, and `typed_terms` are the exact substrings your serializer writes for
them. The check is a substring match, so it is a floor: parse the Turtle in your
own test if you want term types compared structurally.

The arm refuses a fixture that cannot discriminate (present and absent must answer
differently; a term with no datatype and no tag cannot tell *typed* from *stripped*),
and refuses `typed_terms=()`. It does **not** assert what `construct` returns for
an absent subject — the Protocol does not say. Run `check_offline` as well, for the
service-identity refusal and the `MeshResult` return type.

### Vector implementations: two extra checks

```python
from iagent_mesh.conformance import check_embedding_contract, check_writer_marker

check_embedding_contract(
    operation="nominate",
    declared_model=impl.embedding_model,
    expected_dimension=768,
    read_stored_dimension=lambda: probe_stored_vector_length(),
    declared_version="",                       # optional
    read_marker=lambda: fetch_marker_raw(),
    read_oldest_object_unix_ms=lambda: oldest_creation_ms(),
    report_gap=lambda msg: log.warning(msg),   # for the ABSENT state
)

# WRITERS are admitted by round-tripping through the contract's own reader
check_writer_marker(
    collection="OntologyClass", model="nomic-embed-text", dimension=768,
    written_by="doc-tools-sync", collection_created_unix_ms=now_ms,
)
```

`read_stored_dimension` returning `None` is a **failure**, not "the collection is
empty": it is the one check available today failing to run, and a skipped check
reads exactly like a passed one.

`check_writer_marker` exists so **neither side writes a parser** — there is one
implementation of the write and an admission check over its output, so writer and
reader cannot drift. That property survived two changes of carrier unchanged,
because it is what made each of them safe.

All failures raise `ConformanceFailure` (an `AssertionError`), and it always names
the operation.

---

## 7. Adding an operation

If you need something the Protocols do not offer, **add a named operation** — do
not add a query passthrough and do not reach around the interface. A new operation
must:

- take `initiator` as its first argument and refuse a service identity, unless the
  architect has ruled it a schema read (only the eight in `MESH_GRAPH_SERVICE_READS`
  today);
- return `MeshResult`, with the four states meaning what they mean here;
- declare any `mode` it can emit in its interface's `MODES`;
- be derived from a real caller. The existing operations are a census of what
  direct substrate accesses were *trying to do*, not a table of what an interface
  ought to offer. An operation whose only caller does not exist is the same
  mistake as a query slot, applied to shape instead of arbitrariness.

---

## 8. Saying how a figure was computed: `MethodBlock`

```python
from iagent_mesh.models import MethodBlock, MethodInput, ToolOutput

class RateOutput(ToolOutput):
    total: float

out = RateOutput(
    total=100.0,
    method=MethodBlock(
        formula="rate * hours",
        inputs=[
            MethodInput(name="rate", value=12.5, unit="USD/h"),
            MethodInput(name="hours", value=8),
        ],
        bound=40.0,
        bound_defaulted=True,          # the producer filled the bound in; the caller did not
        producer_sha="3f2a91c",        # the code that computed it
    ),
)
```

This is not a substrate interface; it lives here because it answers the same question
the result types do — *what should a reader believe about this value* — for a number
instead of a read.

`ToolOutput.method` is **optional and additive**. An output that sets none dumps
exactly what it dumped before, with no `method: null` key, and a subclass that
already declares its own field named `method` keeps it.

| Field | Meaning |
| --- | --- |
| `formula` | How the figure was produced. Required, not blank. |
| `inputs` | `MethodInput(name, value, unit=None)` for each input, with the value it took. The value keeps its type (`12` stays an `int`, `True` a `bool`). `unit=None` means *no unit stated*, not *dimensionless*. |
| `bound` | An optional numeric bound the computation ran under. |
| `bound_defaulted` | `True` if the producer supplied the bound, `False` if the caller did, `None` if the producer did not say. **`None` is not `False`**: an unmade claim is not a claim the caller chose the bound. |
| `producer_sha` | The code that produced the figure. Required, not blank. |

**`bound` and `bound_defaulted` must agree on whether there is a bound** — enforced
at construction (added 2026-09-27, reconciling this model with a fleet producer
that was already checking it): `bound is None` and `bound_defaulted is None` are
the same state or the block is refused. A bound with no word on where it came from,
or a flag on a measure that states no bound, is the half-stated disclosure the pair
exists to end.

`MethodBlock` is `extra="forbid"` and frozen: a misspelt key is refused rather than
dropped. It records what the producer **says** about its method; nothing in the SDK
verifies that the formula is the one that ran or that `producer_sha` is the sha that
was deployed.

> **Shipped in v0.9.4**, cut and published 2026-09-27.

---

## 9. Quick reference

```python
from iagent_mesh.interfaces import (
    Initiator, ServiceIdentityRefused, DelegateIdentityRefused,
    MESH_GRAPH_SERVICE_READS,   # + Initiator.require_person_or_service; MeshGraph's
                                # ancestors_batch, not_offered, labels_for (2026-12-18),
                                # classes_named (2026-12-22)
    MeshGraph, MeshOntology, MeshVectors, MeshArtifacts, MeshData, DataRef,
    MeshCatalogue,
    ResolveInstanceRequest,
    MESH_COLLECTION_META, CollectionMarker, CorruptCollectionMarker,
    collection_marker, read_collection_marker, marker_predates_collection,
    MARKER_ASSERTS, MARKER_DOES_NOT_ASSERT,
)
from iagent_mesh.results import (
    MeshResult, Outcome, OUTCOMES, AmbiguousResultTruth, ResultNotAnswered,
)
from iagent_mesh.conformance import (
    check_offline, check_live, check_mesh_graph_service_read_reveals_no_instance,
    check_embedding_contract, check_writer_marker,
    check_ontology_contract, assert_fixture_discriminates, ConformanceFailure,
    check_writer_offline, check_ontology_writer_contract,
    check_vectors_writer_has_contract, check_mesh_artifacts_entitlement_contract,
    check_mesh_artifacts_list_by_kind_contract, check_system_of_record_query_contract,
    check_system_of_record_query_independence_contract,
    check_mesh_data_entitlement_contract, check_mesh_data_size_gate_contract,
    check_mesh_catalogue_entitlement_contract, check_mesh_catalogue_lineage_edges_contract,
    check_mesh_catalogue_truncation_contract, check_mesh_catalogue_identity_contract,
    check_mesh_catalogue_search_filters_contract,
)
from iagent_mesh.catalogue import (
    CatalogueInstance, LineageEdge, LineageNode, CatalogueAsset, CatalogueTool,
    MeshCatalogueRemoteClient,
)
from iagent_mesh.models import MethodBlock, MethodInput, ToolOutput

# the write half — see §4a. Status: shipped, unreleased (pending v0.9.5).
from iagent_mesh import (
    Embedder, MeshGraphWriter, MeshVectorsWriter, MeshOntologyWriter,
    MeshWriteResult, WriteOutcome, WRITE_OUTCOMES,
    AmbiguousWriteResultTruth, WriteNotApplied,
)
from iagent_mesh.writers.jena import JenaOntologyWriter
```

Deprecated, removed after in-fleet callers move: `marker_is_stale`.

## 10. The governed query path: `MeshGraphExplore` (draft, not built)

Spec: `docs/governed_query_path_spec.md`. A model combines four bounded graph reads at run time,
so no person reviews that combination before it runs. Every combination must be safe by
construction, and the interface rests on three conditions:

1. **C1, gate before the answer is built.** Every entity a response is built from is checked
   against the initiator's need-to-know before it becomes a row, is counted, or is followed.
   A query whose every match is hidden returns exactly what a query matching nothing returns.
2. **C2, audit only.** What was gated out is written as a `RedactionRecord` (subject,
   operation, count) to the implementation's audit sink. It is never on the `MeshResult`: no
   denied list, no count, nothing in `detail`.
3. **C3, the person's identity.** Each method calls `initiator.require_person("graph.explore.<op>")`.
   A service is refused with `ServiceIdentityRefused` and a delegate with
   `DelegateIdentityRefused`.

A delegate stays refused until a verified token exchange exists and the architect rules on it
(ruled 2026-12-14); an asserted on-behalf-of is never enough.

**Result caps** (ruled 2026-12-14). Each implementation declares `RESULT_CAP`; its owner sets the
number. An answered `discover`, `traverse` or `fetch_content` carries one `ExplorePage(items, cap,
cut_short_by)`. `cut_short_by` says how many more entities passed the gate than the page holds,
and counts only entities that passed. `count_accessible` is never cut short: a count that could
not finish is `failed`.

`traverse` takes no depth, so more than one hop cannot be asked for. The conformance check tests
this: `traverse`'s signature must be exactly `initiator`, `from_identity`, `relationship` and
`to_label` (no extra parameter, no `*args` or `**kwargs`), and a walk from `hub_uri` must not
reach `far_uri`, an entity two hops out. Implementations run every read in the driver's
read-only transaction mode; the conformance check tests this through its required
`read_only_transactions` hook (see Conformance below).

`discover(initiator, *, label, name_contains=None)`, identities, gated before row construction:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | at least one match passes the gate | exactly one ``ExplorePage`` of ``EntityIdentity``, one per match that passed, up to the cap | none |
| ``empty`` | no match passes the gate, whether nothing matched or every match was gated out | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

`traverse(initiator, *, from_identity, relationship=None, to_label=None)`, one hop, the start
gated too:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | the start passes the gate and at least one neighbour does | exactly one ``ExplorePage`` of ``EntityIdentity``, one per neighbour that passed, up to the cap | none |
| ``empty`` | the start is absent or gated out, or no neighbour passes the gate | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

`fetch_content(initiator, *, identities)`, gated per identity before content is attached:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | at least one identity passes the gate | exactly one ``ExplorePage`` of ``EntityContent``, one per identity that passed, up to the cap | none |
| ``empty`` | none passes, whether absent or gated out | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

`count_accessible(initiator, *, label, name_contains=None)`, gate then aggregate:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | the store was asked | exactly one row, an ``int`` of zero or more | none |
| ``failed`` | the store was asked and raised, or stopped before counting every match | none | required |
| ``unreachable`` | the store could not be asked | none | required |

Conformance: `check_graph_explore_contract(explore=..., fixture=ExploreFixture(...), read_audit=...,
read_only_transactions=...)`. `read_only_transactions` is required: it returns one bool per transaction
the implementation has opened so far, oldest first, `True` when that transaction ran in the driver's
read-only mode (Neo4j: `default_access_mode=READ` or `execute_read`). A call that adds any entry
that is not exactly `True`, or answers without adding one, or a list that shrinks, fails `read-only:`.
The fixture is the implementer's own: a visible entity, a hidden one, a hub joined to both, an
absent uri, three name filters, two people, a second label holding more readable entities
than `RESULT_CAP`, and `far_uri` (required): an entity one hop from the visible one, not a
neighbour of the hub, readable by both people and under a third label. The check refuses a fixture that cannot tell a
gate from no gate before trusting it.

Code-only reads that route code needs beyond these four are in section 11.


## 11. Route reads: `MeshGraphRouteReads` (code-only, draft, not built)

Ruled 2026-12-18 (gaps G1 to G6 of #29). A sibling of section 10's `MeshGraphExplore`, not a
subclass. Route code calls these reads; they are **never in a model's tool catalogue**. The
model-facing set stays the four operations of section 10, unchanged.

The same three conditions hold for every method, with `graph.route.<op>` as the operation name:
C1 gate before the answer is built (before ordering, before the cap, before a node is followed);
C2 what was gated out is a `RedactionRecord`, never in-band; C3 `initiator.require_person` first,
so a service is refused with `ServiceIdentityRefused` and a delegate with `DelegateIdentityRefused`.

**Declarations**, set by the engine's owner, none defaulted by the SDK (an implementation lacking
one is not a `MeshGraphRouteReads`):

- `RESULT_CAP`: the most items in one page, and the largest `has_neighbours` batch (at least 1; the check needs 2).
- `MATCH_PROPERTIES`: per label, the properties `find` may match on (G1 key lookup, G2 equality).
- `ORDER_PROPERTIES`: per label, the properties `find` may order by (G4).
- `CLOSURE_DEPTHS`: per relationship, the most hops `closure` walks, each at least 1 (G3). The caller never passes a depth.
- `FIELD_PROPERTIES`: per label, the properties `neighbours` may return as fields.

**Cursors (G5).** A cursor is opaque and bound to the initiator and to the exact query (the
operation and every argument other than the cursor). A caller cannot construct, alter or reuse one
for another person or another query: each raises `CursorRefused`, whose message names the
operation. `None` means the first page; an empty string is refused. A cursor carries position,
never permission: each page is gated when it is read, and a cursor never contains an identity the
initiator may not read. `RoutePage(items, cap, cut_short_by, next_cursor)` carries a cursor if and
only if it was cut short.

`find(initiator, *, label, equals={}, absent=(), order_by=None, descending=False, cursor=None)`:
identities whose properties equal every pair in `equals` and have no value for each property
named in `absent` (declared properties only; anything else is a `ValueError`, as is a name in both
`equals` and `absent`, a blank name, or a bare `str` for `absent`; `absent` is `IS NULL`, so a null
property and a missing one are the same; an empty `absent` is no filter), ordered by `order_by` (declared only; ties by uri; entities lacking the property
last), the gate before the ordering and the cap:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | at least one match passes the gate | exactly one ``RoutePage`` of ``EntityIdentity``, one per match that passed, up to the cap | none |
| ``empty`` | no match passes the gate, whether nothing matched or every match was gated out | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

`closure(initiator, *, from_identity, relationship, cursor=None)`: every node reachable along
outgoing `relationship` edges within the declared depth, the gate at every node. A node that fails
the gate is neither returned nor followed. Each node once, the start never a row, ordered by hops
then uri, each with `hops` and `via`:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | the start passes the gate and at least one node is reached | exactly one ``RoutePage`` of ``ClosureStep``, one per node reached, up to the cap | none |
| ``empty`` | the start is absent or gated out, or no neighbour passes the gate | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

`has_neighbours(initiator, *, from_identities, relationship=None, to_label=None)`: one hop out, a
batch of at most `RESULT_CAP` starts (empty or larger is a `ValueError`), each start gated, a
neighbour counting only if it passes the gate:

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | at least one start passes the gate | one ``NeighbourCheck`` per start that passed, in input order | none |
| ``empty`` | no start passes the gate, whether absent or gated out | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

`neighbours(initiator, *, of_identity, relationship, direction, label, order_by=None,
descending=False, offset=0, fields=())`: the entities with `label` one `relationship` hop from `of_identity`,
paged by offset, with a total. `direction="out"` returns the entities `of_identity` has an edge TO;
`direction="in"` returns the entities that have an edge to `of_identity`. Each neighbour once,
however many edges it has. `direction` has no default. The gate (C1) runs at both ends: a start
that fails it answers `empty`, exactly as an absent one does, and each neighbour is gated before
ordering, before the offset and before the cap. Order is as `find`'s (by `order_by`, ties by uri,
an entity lacking the property last in either direction; else uri ascending). **A start that
passes the gate always answers `answered`**, with exactly one `CountedPage(items, cap, offset,
total)` even when it holds no items, so "the start exists for you and has none" is told apart from
"absent or gated out" in one call, with no second read. `total` counts only entities that passed
the gate. A gated-out neighbour is a `RedactionRecord`, never counted and never in `detail`; a
gated-out start is one too, as in `closure`. An offset carries no permission and each page is
gated when read, so two pages read at different times may overlap or skip if the graph changed.
`ValueError` after the identity check and before any read: a blank `of_identity`, `relationship`
or `label`, a `direction` other than `"out"`/`"in"`, an `order_by` not declared for `label`, an
`offset` that is not an int, is a bool or is negative, `fields` given as a `str`, a blank field, a
field named twice, or a field not in `FIELD_PROPERTIES.get(label, ())` (the message names the field
and the label). `CountedPage` refuses any page that is not
`max(0, min(cap, total - offset))` items long. **Fields.** With `fields` empty each item is an `EntityIdentity`. With `fields` given each item is
an `EntityFields(uri, label, fields)` whose `fields` has exactly those keys in that order, `None`
for a property the neighbour lacks. The page, its order and `total` are the same either way, and
the values come from the same read, so no second read can see a different graph (spec, not tested).
**`MeshGraphExplore.traverse` is unchanged**: it
stays outward only and the model-facing set stays as it is.

| outcome | when | rows | detail |
|---|---|---|---|
| ``answered`` | the start passes the gate | exactly one ``CountedPage`` of ``EntityIdentity``, or of ``EntityFields`` when ``fields`` is given, items possibly empty | none |
| ``empty`` | the start is absent or gated out | none | none |
| ``failed`` | the store was asked and raised | none | required |
| ``unreachable`` | the store could not be asked | none | required |

Conformance: `check_graph_route_reads_contract(reads=..., fixture=RouteReadsFixture(...),
read_audit=..., read_only_transactions=...)`. `read_only_transactions` is required: it returns one bool
per transaction the implementation has opened so far, oldest first, `True` when that transaction ran
in the driver's read-only mode (Neo4j: `default_access_mode=READ` or `execute_read`). A call that adds
any entry that is not exactly `True`, or answers without adding one, or a list that shrinks, fails
`read-only:`. The fixture is the implementer's own: two people, a label with a visible and a
hidden entity sharing a filter, a key filter, an undeclared property, an ordered crowd larger than
`RESULT_CAP` with a hidden top entry, a relationship of declared depth 2 or more with a hidden
node, a node reachable only through it and a node one hop past the depth, and a relationship with
a readable start, a start whose only neighbour is hidden and a hidden start. Every failure is
tagged `declarations`, `fixture`, `C1`, `C2`, `C3`, `G1` to `G6` or `caps`.

`neighbours` has its own arm, so existing fixtures keep passing:
`check_graph_route_reads_neighbours_contract(reads=..., fixture=NeighboursFixture(...),
read_audit=..., read_only_transactions=...)`. As in the route check, every call that adds an entry
that is not exactly `True`, answers with no entry, or shrinks the list fails. It proves
direction (both kinds of neighbour on one start and relationship),
that only the relationship and only the label count, that a two-edge neighbour appears once, that
a gated-out neighbour, inward or outward, is absent, uncounted and audited, that a gated-out start reads as an absent
one, that a readable start with no readable neighbour answers an empty page, paging by offset with
a total, order, validation, `fields` (F1 to F5: identities without it, the same page with it, `None`
for a lacking property, the four refusals, and no gated-out row) and the refusal of a service and a
delegate, which comes before the arguments are validated.
