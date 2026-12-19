# Governed query path for `neo4j_expert` — spec

Status: **PROPOSAL, not built.** Written before any code per the architect's explicit order
("a real spec before any build, as you said"). Supersedes the sketch in the
2026-12-11 packet to Lane 1 (`invincible-agent/sessions/2026-12-11-packet-to-lane-01-from-ca-exclusion-list-ruling-uncommitted.md`),
which the architect approved in direction but attached four conditions to — this document is
the spec written to those conditions, and corrects one thing the sketch got wrong on measurement
(below).

## 0. What's actually there today — the sketch's premise was wrong

The original sketch assumed `neo4j_expert`'s "whole job is arbitrary Cypher exploration — the
caller authors the query, not the SDK." Reading the live file
(`invincible-agent/agent_fleet/neo4j_expert/service.py`) shows that's not true, and the real
shape is better than assumed:

`query_graph` does not hand the LLM agent a raw-Cypher tool. It hands it a **bounded operation
catalog** — `find_nodes`, `traverse`, `fetch_content`, `count_accessible` — each a fixed Cypher
template with validated, non-content parameters (`service.py:473-474` validates every
interpolated identifier against `^[A-Za-z_][A-Za-z0-9_]*$`; everything else is a bound
parameter). The file's own comment at `service.py:460-469` states the intent plainly: *"Unsafe
queries are INEXPRESSIBLE... Certifiable by reading THIS API surface: no operation projects
ungated content."*

So "a query it didn't write itself" does not mean the SDK must govern arbitrary caller-authored
Cypher text. It means: **an LLM agent, at runtime, decides which bounded operations to call, in
what sequence, with what arguments — a combination no developer reviewed in advance** — and the
SDK's job is to make every reachable combination of that catalog safe by construction, the same
guarantee `service.py`'s comment already claims for its own hand-built version.

**The claim is slightly stronger than the code delivers, measured:**

| Operation | Gates on `_may_read` (need-to-know)? | What it returns if not |
| --- | --- | --- |
| `fetch_content` (`:601-643`) | **Yes**, per-uri (`:626`) | content — correctly gated |
| `count_accessible` (`:645-676`) | **Yes**, gate-then-aggregate (`:670-674`) | a count over the granted set — correctly gated |
| `find_nodes` (`:538-566`) | **No** | an **identity** (`uri`, `label`) for every match, ungated |
| `traverse` (`:568-599`) | **No** | an **identity** for every one-hop neighbor, ungated |

`find_nodes`/`traverse` are scoped to `domain_label` (a coarse, program-level tag), but carry no
per-entity need-to-know check at all. That is a live instance of exactly the leak class the
architect named: *"any value computed over entities the person can't see"* — here the value is
the entity's own existence, not an aggregate over it, but it's the same failure shape. A caller
who cannot read a node's content can still learn it exists, its label, and its one-hop neighbors,
discovered through a path that was built, by its own docstring, to make that inexpressible.

This is not charged against `service.py` as a defect to fix today — it is a hand-built
per-engine mechanism built under time pressure (`ENABLE_AGENTIC_AUTH` is a dark-launch flag, not
yet flipped), and it is exactly the kind of thing [[feedback_platform_fact_embedding_belongs_at_the_gateway]]
says should not be re-invented per engine. It is cited here as the **measured baseline** this
spec's mechanism must do better than, not worse than.

## 1. The mechanism (condition: defend against aggregate/existence leakage)

**Chosen defense: restrict what every operation may return, uniformly, over identities and
counts and content alike — never filter an already-assembled answer.**

Concretely: every operation in the new `MeshGraphExplore` protocol (named below) gates **before**
constructing its response, against the SAME need-to-know check, for **every** entity the
response is built from — not only the entities whose content is projected. `count_accessible`
already does this (`:670-674`); `find_nodes`/`traverse` do not. The fix generalizes the pattern
`count_accessible` already proves works, to the two operations that leak today:

- `discover(initiator, *, label, name_contains=None) -> MeshResult[EntityIdentity]` — gates each
  candidate identity against the initiator's need-to-know **before** it is included in `rows`,
  the same per-entity check `fetch_content` already runs, applied one step earlier in the
  pipeline than `service.py` applies it today.
- `traverse(initiator, *, from_identity, relationship=None, to_label=None) -> MeshResult[EntityIdentity]` —
  same gate, one hop.
- `fetch_content(initiator, *, identities) -> MeshResult[EntityContent]` — same shape as
  `service.py`'s version, generalized to the Protocol.
- `count_accessible(initiator, *, label, name_contains=None) -> MeshResult[int]` — same
  gate-then-aggregate `service.py` already proves.

This answers the architect's menu directly: it is **"restricting what a query may return"**
(option a), made strict enough to cover aggregates and existence by applying the SAME gate to
every operation rather than only to the one that happens to carry content. It is NOT row-level
output filtering on an assembled answer (the thing the architect ruled insufficient) — nothing is
assembled, counted, or returned before the gate runs.

**Why not "limiting the query to what the person may read before it runs" (option b) as the
primary mechanism:** that would mean rewriting the Cypher itself so ungated nodes never
participate in `MATCH`/`WHERE` — the architecturally cleanest answer, and worth building as
defense-in-depth once available, but it depends on one of two things neither of which is
confirmed in this deployment:

1. **Neo4j native fine-grained authorization** (property/label-level RBAC bound to the caller's
   own database role) — this is an **Enterprise-only** feature. Whether this deployment runs
   Enterprise or Community Neo4j is not established by anything read for this spec, and the spec
   must not assume Enterprise licensing as settled fact. **OPEN QUESTION for Lane 1 / whoever
   owns the Neo4j deployment: which edition is running?** If Enterprise, this becomes buildable
   as a second layer; if Community, it is not available at all.
2. A portable alternative — the SDK rewrites every `WHERE` clause to intersect with a
   pre-resolved allow-list (`WHERE n.uri IN $accessible_uris`) — requires resolving "every node
   this caller may read" **before** the query runs. Topaz's `check` API (ADR per
   [[project_topaz_v2_v3_api_split]]) is a **point check** — `(subject, relation, object)` →
   bool — not a bulk "list what this subject may read" endpoint. Resolving an allow-list ahead of
   a `MATCH` would mean enumerating every node that could match the label/domain filter first (an
   unbounded Cypher read with no gate at all, run before the "ungated" one it's trying to avoid)
   and checking each one — which is the SAME per-entity check `discover`/`count_accessible`
   already do, just moved earlier for no safety gain and a real cost one (two Cypher round-trips
   instead of one).

So option (b) is named, not dismissed: it is the stronger guarantee IF Neo4j Enterprise RBAC is
confirmed available, and should be built as additional defense-in-depth at that point, scoped to
the caller's own database session rather than the service account's. Until that's confirmed, the
per-entity gate-before-response in option (a), applied uniformly, is the mechanism this spec
proposes to build now — it is portable, already proven by `count_accessible`, and closes the
measured `find_nodes`/`traverse` gap without waiting on an unconfirmed dependency.

## 2. Redaction count: audit-only, never surfaced (condition, reversing the sketch)

The sketch said a redaction count should be "surfaced... rather than silently shrinking the
result." **The architect ruled the opposite, and this spec adopts the ruling:** a gated-out
identity is dropped with no count in the response at all — not `denied_not_granted` as a list of
URIs (which `service.py:637-639` currently returns to the caller), and not even a bare integer.

Rationale as the architect stated it: a redaction count, even without identities, tells the
caller — and whatever the caller hands to the model — that something matched and was hidden. For
an existence-sensitive need-to-know boundary, "zero things were hidden" and "N things were hidden
but you can't see which" are different information states, and the second one is itself a leak
of the kind option (a)'s whole mechanism exists to prevent. The count is recorded to an audit
sink only — not returned in `MeshResult`, not visible to the initiator, not in anything the LLM
agent's context window can read.

Concretely: `MeshResult.rows` carries only what passed the gate. A `redacted_count` is logged
(structured, server-side) alongside the initiator's subject and the operation, for audit review —
the same place `service.py`'s `[Engine E CALIB]` tag already routes non-content calibration
events (`:483-502`), which is itself evidence this fleet already has a sink for exactly this kind
of signal; this spec reuses that pattern rather than inventing a new one. **Nothing about this
audit record is returned to the caller in-band**, by construction: it is written by the SDK
implementation's own side effect, never placed on the `MeshResult` the Protocol method returns.

## 3. Identity: the person's, carried through, never the engine's (condition)

`service.py:251` already does this correctly: `caller_email = request.get("user_email")`, carried
from the ORIGINAL request through every `_can_read_document` call (`:521`), never the service's
own identity. The new Protocol methods adopt the SDK's own existing discipline for this rather
than inventing a parallel one: every method takes an `Initiator` (per `interfaces.py`'s existing
convention) and the implementation MUST call `initiator.require_person("graph.explore.<op>")` —
the same gate `MeshGraph`'s other read verbs that need a person already use — refusing a
`service`-kind initiator the same way, with the same exception
(`ServiceIdentityRefused`/`DelegateIdentityRefused`), rather than accepting `neo4j_expert`'s own
service identity as a stand-in for the human who asked it a question. **A delegate is refused**,
with `DelegateIdentityRefused`: the write boundary's `require_person_or_delegate` is the wrong
gate here, because this is a read and `MeshGraph`'s read boundary is person-only.

**Ruled 2026-12-14 by the architect:** `require_person` stands, and a delegate is refused on the
governed query path. An earlier draft of this section also said "a delegate is admitted"; that
sentence is struck. Delegate access can return only once a verified token exchange exists and the
architect rules on it. An asserted on-behalf-of is never enough.

## 4. Read-only transaction mode and result/complexity caps (unchanged from the sketch)

**Result caps, ruled 2026-12-14 by the architect:** the interface sets no number; the engine's
owner does. It does require that an implementation declares its cap (`RESULT_CAP`) and that a
result says when it was cut short and by how much (`ExplorePage.cut_short_by`).

Carried forward as approved:

- Every operation executes under the driver's real read-only transaction mode
  (`session.execute_read`, as `service.py:476-481`'s `_run_read` already does) — never a text
  filter on the Cypher string, which is checkable by grep and not by a database-enforced
  guarantee.
- A result cap per call (the existing `LIMIT 50` / `LIMIT 500` discipline in `find_nodes`,
  `traverse`, `count_accessible` is the precedent; the Protocol should state the cap as part of
  the contract rather than leaving it to each implementation's own literal).
- A complexity cap at the SDK layer: `traverse` stays bounded to one hop by construction (no
  variable-length path operator), matching `service.py:572`'s existing design — a Protocol-level
  method signature that only accepts `from_identity` + one `relationship`/`to_label` pair makes a
  multi-hop request inexpressible, the same "safe by construction, not by review" property the
  rest of this spec relies on.

## 5. Protocol shape

A new, separately-named Protocol — `MeshGraphExplore` — not methods bolted onto `MeshGraph`'s
fixed-verb surface, because its verbs are genuinely different in kind: `MeshGraph`'s existing
methods (`edge`, `path`, `ancestors`, ...) are each individually reviewed and have a fixed,
known access shape; `MeshGraphExplore`'s four methods are a composable catalog an LLM agent
assembles at runtime, and conflating the two would make `MeshGraph`'s "every verb is reviewed"
property stop being true the moment the first `MeshGraphExplore` method landed on it.

```python
class EntityIdentity(BaseModel):
    uri: str
    label: str

class EntityContent(BaseModel):
    uri: str
    properties: Mapping[str, object]

@runtime_checkable
class MeshGraphExplore(Protocol):
    def discover(self, initiator: Initiator, *, label: str,
                 name_contains: Optional[str] = None) -> MeshResult: ...
    def traverse(self, initiator: Initiator, *, from_identity: str,
                 relationship: Optional[str] = None,
                 to_label: Optional[str] = None) -> MeshResult: ...
    def fetch_content(self, initiator: Initiator, *,
                       identities: Sequence[str]) -> MeshResult: ...
    def count_accessible(self, initiator: Initiator, *, label: str,
                          name_contains: Optional[str] = None) -> MeshResult: ...
```

Each method's docstring, when built, must state its own gate point explicitly — "gated before
row construction, over identities" for `discover`/`traverse`, "gated per-identity before content
is attached" for `fetch_content`, "gate-then-aggregate" for `count_accessible` — the same
discipline `MeshVectors.fields`' docstring (this session's other change) states for why its
`data_type` is vendor-native rather than normalized: a reader should not have to infer the
guarantee from the implementation.

## 6. What this spec does not decide

- Which store `MeshGraphExplore` targets besides Neo4j — `traverse`'s one-hop shape and
  `discover`'s label-scoped identity read are graph-general, but this spec is written against
  the one measured implementation and should not be assumed portable to a second graph store
  without checking its own query surface the same way `service.py` was checked here.
- The Neo4j-edition question in §1 — blocking on an answer, not assumed either way.
- Whether `bff-orchestrator`'s ad-hoc Cypher reads (noted in the per-engine gap table) are also a
  `MeshGraphExplore` consumer or need their own path — out of scope for `neo4j_expert`'s
  conversion, named so it isn't lost.

## 7. Route reads (G1–G6), ruled 2026-12-18

The architect ruled #29 with gaps G1 to G6 closed on a code-only sibling Protocol,
`MeshGraphRouteReads`: G3 depth declared per relationship, branches ending at gated nodes; G5 the
cursor opaque and bound to the initiator; G6 each start gated; and a conformance defect per gap.
#29's four model-facing operations stay as they are, and the sibling is never in a model's
catalogue. See `iagent_mesh.interfaces.MeshGraphRouteReads` and `docs/interfaces.md` section 11.
