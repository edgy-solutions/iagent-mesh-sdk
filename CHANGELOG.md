# Changelog

All notable changes to `iagent_mesh` are recorded here, starting with this file's own
introduction at the 0.9.9 cut — earlier releases are not reconstructed retroactively; see `git
log` and `sessions/` for that history. Versions are `pyproject.toml`'s `version` field on
`master` at the tag named below, never a lane branch's own (lane branches do not bump their own
version field — it stays at the value it forked from until a release ceremony runs on `master`).

## Unreleased

- `RecordLink.target_clear`, at sdk-linux's request: the names of properties to remove from the target, in the same transaction as the rest of the record.
  A cleared name is absent afterwards and nothing else on the target changes. Clearing a name the target does not have is fine.
  The default `()` keeps today's behaviour, and `None` in `target_properties` still leaves the target's value.
  `RecordLink` refuses a bare string, a blank or repeated name, and a name also in `target_key` or `target_properties`, even with `None`.
- `write_record` refuses, before the store is asked, two links that reach one target by different verbs when one sets or leaves what the other clears.
- An empty tuple in `target_properties` is stored as an empty list, not as a clear; this is now stated and checked.
- `check_graph_writer_write_record_contract` checks all of the above. An implementation that ignores `target_clear` now fails it.

## 0.9.39 — released 2027-01-02

- `MeshResult.completeness`, at saf's request: `"complete"`, `"truncated"` or `"unknown"`, the default.
  It says whether a reply is all a bounded read could find.
  `"truncated"` applies to `answered` and `empty` alike, and never says why the read stopped.
  `failed` and `unreachable` keep `"unknown"`.
  `MeshResult.may_be_short` is True unless the provider said `"complete"`.
  `answered()` and `empty()` take `completeness`.
  Every existing result reads as `"unknown"`, so nothing changes until a provider says more.
- `check_result_completeness_contract`, the check for a provider with a bound.
  The reads that stop must say `"truncated"` with no detail, and a read that runs to the end must say `"complete"`.
  A read stopped by withheld rows must match one stopped by the bound alone in every field but rows and outcome.
- `CatalogueAsset.owners`, at sdk-linux's request: every owner of a search row, in the catalogue's order.
  `owner` stays as the first of them: it is filled from `owners[0]` when not given, and refused when it differs.
  A blank or repeated owner is refused.
  A row with `owner` and no `owners` keeps `owners == ()`.

## 0.9.38 — released 2026-12-31

### Added
- Batch 1 of sdk-linux's table of raw writes and reads with no SDK method: four `MeshGraphWriter` writes and one `MeshArtifacts` read. Each write admits a person or a delegate and refuses a service.
- `MeshGraphWriter.write_record(initiator, *, label, id, properties, on_create={}, links=(), sequence)` writes one record, its links and its watermark in one transaction. It upserts the node at `(label, id)`, sets `on_create` only when the node is new, merges each `RecordLink` outward, and moves the counter `sequence` by one, storing the value as the record's `watermark`. It returns `written(watermark=w)`.
- `MeshGraphWriter.update_records(initiator, *, label, equals, set={}, append={}, only_if_absent=(), only_if_present=(), sequence)` updates every matching record in one transaction and stores one new counter value on each. It returns `written(count=n, watermark=w)`; with `n` of 0 nothing moves. `equals` may not be empty.
- `MeshGraphWriter.delete_node_if_unlinked(initiator, *, label, id)` deletes a node only if no link touches it, and returns `written(count=1)` or `written(count=0)`.
- `MeshGraphWriter.delete_links(initiator, *, verb, source, target)` deletes the `verb` links between nodes matching two `NodeMatch` ends, never a node, and returns `written(count=n)`.
- `MeshArtifacts.list_mine(initiator, *, kind, newest_by, limit, equals={}, present=(), fields=())` lists the caller's own artifacts of a kind, newest first. It admits a person only: a service raises `ServiceIdentityRefused` and a delegate `DelegateIdentityRefused`.
- `RecordValue` (`str`, `bool`, `int`, `float` or `None`, never coerced), `RECORD_RESERVED_PROPERTIES` (`id`, `watermark`), and the frozen models `RecordLink` and `NodeMatch`. A `NodeMatch` needs at least one property constraint.
- `RecordLink.target_properties` also takes a tuple of strings (`TargetPropertyValue`; a list is kept as the same strings), for a target that holds a list such as entitled domains. Each `NodeMatch` label must match `LABEL_NAME_PATTERN`, and `delete_links` checks again itself. Both writes move their counter first, before any other write, and continue a counter that already exists.
- `MeshWriteResult` gains optional `count` and `watermark` ints, allowed only on `written`, and `MeshWriteResult.written(count=..., watermark=...)`. Every existing write leaves them unset.
- Conformance: `check_graph_writer_write_record_contract`, `check_graph_writer_update_records_contract`, `check_graph_writer_delete_node_if_unlinked_contract`, `check_graph_writer_delete_links_contract`, and `check_mesh_artifacts_list_mine_contract` with its frozen `ListMineFixture`, all exported from the package root.
- `MeshGraphWriter` and `MeshArtifacts` are `runtime_checkable`, so an implementation without the new methods stops passing `isinstance`. A consumer that moves its pin to a release with this change must add them in that same change.
- Batch 2 of the same table: one `MeshGraphWriter` write and five reads.
- `MeshGraphWriter.merge_links(initiator, *, verb, source_labels, source_key, target, properties={})` merges one `verb` link to every node matching `target` from the node carrying `source_labels` and `source_key`, making that node only when a target matched. A `None` property removes it from the link. It returns `written(count=n)`, `n` the targets linked, checks every source and target label against `LABEL_NAME_PATTERN` itself, and admits a person or a delegate.
- `MeshGraph.shape(initiator, *, within, touching=None)` answers one row of the label sets and links inside the label `within`, and `MeshGraph.labels_of(initiator, *, within, uri)` the label sets of the nodes with that `uri`. Both admit a person only, and answer `unreachable`, never raising, past a time limit the implementation is built with. A `touching` label that no link touches answers its label sets and no links. `LABEL_NAME_PATTERN` is the label rule both check before any read. `MeshGraphRemoteClient` posts both.
- `MeshOntology.construct_where(initiator, *, graphs, of_type=(), with_predicate=())` answers, as typed Turtle, every triple whose subject has one of the types or predicates in the same graph, and `MeshOntology.holds_triples(initiator, *, graphs)` says whether any graph holds a triple. Both admit a person or a service and refuse a delegate. `MeshOntology.store_answers()` is its liveness read, with the same two outcomes as `MeshGraph.store_answers`.
- Conformance: `check_graph_writer_merge_links_contract`, `check_graph_shape_contract` with a `ShapeFixture`, `check_ontology_construct_where_contract`, `check_ontology_holds_triples_contract`, and `check_store_answers_contract`, which serves any protocol's `store_answers`.
- `MeshGraph`, `MeshOntology` and `MeshGraphWriter` are `runtime_checkable`, so an implementation without the batch 2 methods stops passing `isinstance` too.
- Batch 3: one `MeshGraphWriter` read and two filters on `MeshCatalogue.search`.
- `MeshGraphWriter.linked_sources(initiator, *, verb, source_labels, source_key, target)` answers one row, `{"targets": n, "sources": keys}`: the count of nodes matching `target`, linked or not, and the distinct `source_key` values of the sources carrying `source_labels` that have a `verb` link to one of them. `targets=0` is `answered`, so "no such notice" and "a notice with no parts" read apart. It admits a person or a delegate, withholds nothing, and checks `verb`, `source_key` and every label against `LABEL_NAME_PATTERN` itself. An implementation without it stops passing `isinstance(x, MeshGraphWriter)`.
- `MeshCatalogue.search` takes `platforms=()` and `types=()`. Types are compared without case; a type the catalogue does not know is `failed` with the catalogue's message, never `empty`. `MeshCatalogueRemoteClient` sends both and fails an answer holding an asset of a type it did not ask for.
- Conformance: `check_graph_writer_linked_sources_contract` and `check_mesh_catalogue_search_filters_contract`.
- `MeshOntology.construct_where` from a service reads the rule vocabulary only (saf, 2026-12-31). An implementation is built with its policy vocabulary; a service naming any other type or predicate raises `ServiceIdentityRefused` before the store is asked. A person's call and `holds_triples` are unchanged. `check_ontology_construct_where_contract` takes `service_vocabulary` and `content_type`.

## 0.9.37 — released 2026-12-25

### Changed

- `check_graph_route_reads_neighbours_contract` now takes the same required `read_only_transactions` hook, so `neighbours` is tested to run read-only too; a caller without it breaks with TypeError.
- `check_mesh_graph_class_edges_contract` now also calls `class_edges` with `uris=[leaving_edge's source]`, and fails if `leaving_edge` is not returned with its direction or if its target gets a node row. Before, only an incoming edge's far end was tested (found by saf-linux on invincible-agent #957).
- The transport check's `caller:` line names a person by `sha8=` and the first 8 hex of the sha256 of their account, the same value invincible-agent's `sha8` gives. A verified `svc:` caller stays in clear, and `none`, the reason, the posture and the path are unchanged, so the migration gauge still counts. An unverified claim is hashed even with a `svc:` prefix, since the caller typed it. New `transport_auth.caller_for_log` holds the rule, and `CallerIdentity`'s repr uses it too.
- The same line's `path=` is the matched route's template (`/items/{item_id}`), or `unmatched`, never the path as sent. Its `claimed:` value is one of `transport_auth.CLAIMED_STATUSES` as sent, else `mint-failed:other` or `other`.
- `JenaOntologyWriter` counts any 2xx answer to an update as written, as the SPARQL 1.1 Protocol defines success. Before, only 200 did, so a store or proxy that answered 204 had made the write while the caller was told it failed and retried. A 3xx, and every other status outside 2xx, is still failed; 502, 503 and 504 are still unreachable.
- `check_triple_shape`, and so `JenaOntologyWriter.append` and `replace_properties`, now uses SPARQL's IRIREF character rule for an address in a triple. It refuses U+0000 to U+0020, DEL and `` <>"{}|^`\ ``, in place of Unicode `\s`. Before, a no-break space, U+3000 or U+2028 in an address was refused although the grammar allows them, and NUL and U+0001 were let through although it forbids them. DEL is refused by choice. The writer's `graph`, `iri` and `predicates` arguments are held to the same rule, in place of a list of six (`<`, `>`, space, tab, CR, LF), so NUL, the other C0 controls and `` "{}|^`\ `` in an argument are now refused before any request.

## 0.9.36 — released 2026-12-24

### Added
- `MeshGraphRouteReads.neighbours` reads one hop in either direction (`direction="out"` or `"in"`, no default), paged by offset, with a total, and the page model `CountedPage(items, cap, offset, total)`. A start that passes the gate always answers `answered` with one `CountedPage`, even an empty one, so "none for you" is told apart from "absent or gated out" (`empty`) in one call. Both ends are gated, a gated-out neighbour is audited and never counted, and `MeshGraphExplore.traverse` is unchanged. `graph.route.neighbours` joins `ROUTE_READ_OPERATIONS`, which is exported and now has a fourth entry, so code that unpacks it into three names breaks.
- `check_graph_route_reads_neighbours_contract` and `NeighboursFixture` test it, apart from `RouteReadsFixture`, so existing fixtures keep passing.
- `MeshGraphRouteReads` is a draft that no engine builds, and it now has a fourth method: an implementation without `neighbours`, or without the new `FIELD_PROPERTIES` declaration, no longer passes `isinstance(x, MeshGraphRouteReads)`.
- `neighbours` takes `fields`, naming declared properties (`FIELD_PROPERTIES`, per label) to return with each neighbour as `EntityFields(uri, label, fields)`, in the same read as the page and its total. `CountedPage` items are all identities or all `EntityFields`.
- `MeshGraph.classes_named(initiator, names)`: does a class exist by this exact URI or this anchored CURIE suffix. A name with `://` matches by equality only; `prefix:Local` matches a class whose uri equals it or ends with `/prefix#Local`; only class nodes are candidates, so an instance with the same suffix is never returned; an unlabelled class matches. Rows are `{"name", "uris"}`, one per distinct name, `uris` sorted and possibly empty; it never cuts. Empty `names`, a bare `str` or `bytes`, a non-`str` entry or a blank entry is a `ValueError`. The deprecated `MeshGraphRemoteClient` passes it through. Asked for by the mesh registrar.
- `classes_named` is admitted for a service, on the architect's order of 2026-12-22, as a schema read: class nodes only, never instance data. `MESH_GRAPH_SERVICE_READS` now names eight reads. `check_mesh_graph_service_read_reveals_no_instance` requires all eight, and scans a `classes_named` row's `uris` but not its `name`, which echoes the caller's own input.
- `check_mesh_graph_classes_named_contract` and `ClassesNamedFixture`, the conformance arm and its frozen fixture, exported from the package root. The fixture holds an instance whose uri ends like a class's, so an implementation that does not restrict to classes fails.
- `MeshGraph` is `runtime_checkable`, so an implementation that lacks `classes_named` stops passing `isinstance(x, MeshGraph)`. A consumer that moves its pin to a release with this change must add the method in that same change.

### Changed

- `check_graph_explore_contract` and `check_graph_route_reads_contract` now take a required `read_only_transactions` hook, so the spec's rule that every method runs in the driver's read-only transaction mode is tested: an implementation that opens any transaction outside that mode, or answers without opening one the hook records, fails, and every caller of either check must now pass the hook.
- `ExploreFixture` takes a required `far_uri`, an entity one hop from `visible_uri` and not a neighbour of `hub_uri`, and `check_graph_explore_contract` now fails a `traverse` whose signature accepts any parameter beyond `initiator`, `from_identity`, `relationship` and `to_label`, or whose walk from `hub_uri` reaches `far_uri`, so the spec's "no depth, one hop" rule is tested and no longer only stated.

## 0.9.35 — released 2026-12-24

### Added
- `iagent_mesh.select_exception` lets a repo declare its SPARQL SELECT exception as data with `declare_select_exception` and check conditions 1 and 2 against its source with `find_select_exception_findings` (or `assert_select_exception_holds`). A gated instance site names its gate as an importable `module:function` reference, the identity it checks (`person` or `declared_delegate`) and, optionally, the flag it depends on; `ungated_instance_sites` lists the sites condition 3 does not cover and `assert_gates_resolve` checks that each gate reference names a callable.
- `iagent_mesh/cypher_read_ratchet.py` lets a package that is converting its raw Cypher reads onto `MeshGraph` declare the sites not yet converted with `declare_cypher_read_ratchet`, write the first list with `survey_cypher_reads`, and fail CI through `find_cypher_read_ratchet_findings` or `assert_cypher_read_ratchet_holds` when a new raw read appears outside the declared adapters or a converted site is still listed, counting each assigned constant as its own site, each site's read strings, and resolving module-level string constants defined in the same file.
- `MeshGraphRouteReads.find` takes `absent`, a sequence of declared property names the match must have no value for (`IS NULL`: null and missing are the same), so a caller can ask for "`rerun_of` equals X and `canvas_id` is absent, newest first". A name that is not declared, is in both `equals` and `absent`, is blank, or an `absent` that is a bare `str`, raises `ValueError`. `RouteReadsFixture` takes four optional `absent_*` fields; `check_graph_route_reads_contract` runs the absent filtering arms when they are given. Its two refusal arms (an undeclared name, and a name in both `equals` and `absent`) run whatever the fixture holds, so an adapter whose `find` has no `absent` now fails conformance. The fixture's four optional fields become five with `absent_outside_uri`, an entity that lacks the property but is outside `absent_equals`.
- `MeshCatalogueWriter`, a sibling Protocol to `MeshCatalogue` with one method, `write_tool(initiator, *, urn, description="", properties={})`, for the registrar to write a tool's properties to the catalogue. It upserts by URN and replaces the description and the whole property map, never merges. Person or delegate only. Exported from the package root.
- `check_mesh_catalogue_writer_contract`, the conformance arm for `MeshCatalogueWriter`, exported from the package root.
- `MeshGraphWriter.edge_payloads(initiator, *, identity_filter, fields)` returns the requested payload fields of each matching edge, one row per edge ordered by `(subject, verb, object, key)`, reading the writer's own writes. A field the edge lacks is absent from `payload`; an empty, blank or duplicated `fields`, or a bare `str`, is a `ValueError`; a service is refused.
- `check_graph_writer_edge_payloads_contract`, the conformance arm for `edge_payloads`, exported from the package root.
- `MeshGraphWriter` is `runtime_checkable`, so an implementation that lacks `edge_payloads` stops passing `isinstance(x, MeshGraphWriter)`. A consumer that moves its pin to a release with this change must add the method in that same change.
- `MeshGraph.class_edges(initiator, uris, *, ancestors_of=None, max_hops=8)` returns the class map's nodes and edges in one read: node rows `{"kind": "node", "uri", "labels"}` and edge rows `{"kind": "edge", "source", "target", "relationship"}`, one-hop neighbours in both directions plus every `subClassOf` edge on every path up from `ancestors_of`, so a class with two parents keeps both. Person only, and deliberately not in `MESH_GRAPH_SERVICE_READS`. It never echoes a non-class URI, never cuts, and refuses rather than degrading. `MeshGraphRemoteClient` passes it through.
- `check_mesh_graph_class_edges_contract` and the frozen `ClassEdgesFixture`, both exported from `iagent_mesh` and `iagent_mesh.conformance`.
- `MeshGraph` is `runtime_checkable`, so an implementation that lacks `class_edges` stops passing `isinstance(x, MeshGraph)`.

## 0.9.34 — released 2026-12-22

### Added
- `MeshOntologyWriter.append` inserts triples into a graph and deletes nothing, for append-only records.
- `MeshOntologyWriter.replace_properties` deletes the IRI's triples for the predicates it is given and inserts new ones in one update, so the IRI's other triples in the graph stay.
- `append` and `replace_properties` refuse any triple that is not one statement with the IRI as subject, and `replace_properties` also refuses a predicate it was not given, so a triple string cannot escape the GRAPH scope; `upsert` is unchanged.
- A service that holds the declared capability may `append` and `replace_properties`, and is recorded as the writer; `upsert` stays closed to services, and a decider must answer exactly `True`. `WriteRecord.on_behalf_of` records the person a delegate acted for. `JenaOntologyWriter` takes `service_capabilities`, `capability_granted` and `record_write` for this.
- `WriteRecord` and `ONTOLOGY_WRITE_OPERATIONS`, exported from the package root: the record a writer passes to its sink before an admitted write, and the three operation names.
- `check_ontology_writer_append_contract`, `check_ontology_writer_replace_properties_contract` and `check_ontology_writer_service_capability_contract`, the conformance arms for the new methods and the service rule, exported from the package root.
- `MeshCatalogue`, the Protocol for the five data reads of Engine D's DataHub wrapper: `resolve_instance`, `lineage_edges`, `lineage_by_platform`, `search` and `tools_for`. It takes no grant argument, an unentitled read is `empty`, and `lineage_edges` returns only edges between the URNs it was given. Per the architect's ruling of 2026-12-18.
- `CatalogueInstance`, `LineageEdge`, `LineageNode`, `CatalogueAsset` and `CatalogueTool`, the row models `MeshCatalogue` returns, exported from the package root.
- `MeshCatalogueRemoteClient`, which reads a `MeshCatalogue` over HTTP at `{base_url}/catalogue/<method>`, refuses a service or delegate before anything is sent, and fails a result that reveals a URN that was not asked for or exceeds `limit`.
- `check_mesh_catalogue_entitlement_contract`, `check_mesh_catalogue_lineage_edges_contract`, `check_mesh_catalogue_truncation_contract` and `check_mesh_catalogue_identity_contract`, the conformance arms for `MeshCatalogue`, exported from the package root.
- `MeshGraph`'s schema reads admit a service identity (ruled 2026-12-18). The new `Initiator.require_person_or_service` admits a person or a service and refuses a delegate. The seven reads are named in `MESH_GRAPH_SERVICE_READS`, exported from the package root: `registry`, `providers_for`, `classes_with_a_verb`, `ancestors`, `ancestors_batch`, `not_offered` and `labels_for`. Every other `MeshGraph` read stays person-only.
- Three new `MeshGraph` operations: `ancestors_batch` (the `subClassOf` chain for many IRIs in one read), `not_offered` (verb IRIs registered with `offered = false`) and `labels_for` (labels of `OntologyClass` nodes). A non-class IRI or URI yields no row and is never echoed. `Neo4jGraph` does not implement them yet. The deprecated `MeshGraphRemoteClient` passes them through.
- `MeshGraph` is `runtime_checkable`, so an implementation that lacks `ancestors_batch`, `not_offered` and `labels_for` stops passing `isinstance(x, MeshGraph)`. A consumer that moves its pin to a release with this change must add the three methods in that same change.
- `id_namespaces` on `providers_for` rows, and the row shape declared in the docstring and `docs/interfaces.md`.
- `check_offline` takes `service_admitted`. Each listed name must answer a service with a `MeshResult` and refuse a delegate with `DelegateIdentityRefused`; a name that is not an operation, or not one of the seven, fails. The default keeps today's behaviour.
- `check_mesh_graph_service_read_reveals_no_instance`, the conformance arm proving a service read returns no instance identifier, by substring over every string in every row. Exported from the package root.
- `MeshGraphExplore` is the draft governed query path: four model-facing graph reads (`discover`, `traverse`, `fetch_content`, `count_accessible`) that gate every entity before the answer is built, a declared `RESULT_CAP` with `ExplorePage` saying when a result was cut short, and `check_graph_explore_contract` to prove an implementation keeps the three conditions.
- `MeshGraphRouteReads` is the code-only sibling for route code, closing gaps G1 to G6: properties to match and order by are declared per label, closure depths are declared per relationship so a caller never passes one, a continuation cursor is opaque and bound to the initiator and the query and is refused with `CursorRefused` otherwise, and `has_neighbours` checks a bounded batch of starts one hop out. It adds `RoutePage`, `ClosureStep`, `NeighbourCheck` and `check_graph_route_reads_contract`.

## 0.9.33 — released 2026-12-18

### Added
- `MeshVectorsWriter.write_with_payload` upserts an object as `write` does and stores a payload with it. Each write replaces the whole object, and a key the writer sets itself or a value outside `PayloadValue` is refused with a detail naming the key.
- `PayloadValue`, the value types a vectors payload carries: a string, a boolean, a timezone-aware datetime, or a sequence of strings. It is exported from the package root.
- `check_vectors_writer_payload_contract` and `check_vectors_writer_key_contract`, the conformance arms for the payload rules and for how an id becomes a key. Both are exported from the package root. Asked for by invincible-agent/lane/sdk.
- Embed reuse for `write` and `write_with_payload`. The writer stores an embed key computed from everything that feeds the embedding: the text, the embedder's model, version and dimension, and any prefix the writer adds. When a later write's key matches, the writer reuses the stored vector and does not call the embedder, so a mark-complete write or an unchanged re-registration does not embed again. Such a write is `written` even when the embedder is down. `relocate` and a vectorless write leave no key, so the next write embeds. Required by the architect before this release.
- `check_vectors_writer_embed_reuse_contract`, the conformance arm for embed reuse, exported from the package root. It checks reuse on a match and a kept vector, an embed after a change of text or embedder, after `relocate` and after a vectorless write, and reuse with the embedder down without a call to that embedder. Its fixture gives a counter for each of the three writers' embedders (`embed_calls`, `other_embed_calls`, `failing_embed_calls`) and reads the stored vector (`stored_vector`). A writer that always embeds is caught.
- `CallerIdentity` (`iagent_mesh/transport_auth.py`) gains `require_bearer_for_relay()` — the
  durable, provider-generic form of a relay mechanism first built Engine-O-specific. A node that
  cannot answer its own request in-process may now relay "the caller's own verified bearer,
  captured from the request it received" to another registered provider endpoint, under the
  proposal's four conditions: relayed only for that one request, never logged, never stored, and
  refused as an expired session (not served as an anonymous answer) if the token has expired
  since verification.
  - New private `_relay_bearer` slot on `CallerIdentity`, populated ONLY on `verify_bearer()`'s
    fully-verified branch — never on an OBSERVE-admitted unverified caller.
  - New `_bearer_is_expired()` helper (`transport_auth.py`) decodes the already-signature-
    verified token without re-verifying it, to re-check `exp` at relay time rather than only at
    mint time.
  - Does NOT build: a registered-provider-endpoints registry (none exists in this SDK yet — the
    predicate graph registers what a tool *offers*, not what it may *call*), the outbound relay
    call itself (stays the calling tool's own code), or a declared relay posture convention (open
    question, not decided here).
- `docs/dashboard_and_api_guide.md` (draft) — the dashboard/API-layer authorization pattern,
  converted from proposal to guide per the architect's 2026-11-21 instruction. Section 3 states
  the architect's 2026-12-12 ruling: a dashboard signs people in through the mesh's own realm,
  keeps the access token on its server side and sends it with each request, under five conditions.
  It records the accepted exposure and what has not been run against a real dashboard. Cross-linked from
  `docs/jupyter_guide.md` §4.

### Changed
- `MeshVectorsWriter`'s text now says how an id becomes a key (an id that is already a key is stored unchanged, any other id is derived the same way by every method) and that `write` is `write_with_payload` with an empty payload. No existing signature changes.
- `check_vectors_writer_payload_contract`: its failing-embedder step now writes a text no earlier step embedded, so a writer that reuses vectors has nothing to reuse there.
- Every sample that builds a `CortexDataClient` for a person now sends that person's own token
  (`jwt_token=caller.require_bearer_for_relay()`) beside the name: both guides, two docstrings and
  two templates. Ruled 2026-12-13: anything acting for a signed-in person sends that person's
  token, and a service that only names the person is refused. Existing handlers that pass the name
  alone still run, and need the same change. `tests/test_samples_send_the_persons_token.py` keeps
  the samples to it.


## 0.9.32 — released 2026-12-16

Text and tests only. No signature, type or runtime behaviour changes.

### Changed
- `MeshVectors.collection_present` and `MeshVectors.fields` (`iagent_mesh/interfaces.py`,
  `docs/interfaces.md`): a gateway in front of the store that answers 502, 503 or 504 is now
  `unreachable`, not `failed`. Such a gateway has not reached the store, so the remedy is the
  deployment's. Only those three statuses move; every other row is unchanged. `JenaOntologyWriter`
  already drew the line here. Ruled by the architect on 2026-12-15, after the review of
  `invincible-agent` #812 asked the question.

### Added
- `tests/test_documented_outcomes.py`: a test that both tables put 502, 503 and 504 under
  `unreachable` and not under `failed`.

## 0.9.31 — released 2026-12-14 (tagged `v0.9.31`, merged to `master` at `0d55c58`)

Text and tests only. No signature, type or runtime behaviour changes.

### Fixed
- `MeshGraph.store_answers`, `MeshVectors.store_answers` and `MeshVectors.fields`
  (`iagent_mesh/interfaces.py`, `docs/interfaces.md`): the 0.9.30 text promised `answered` with no
  rows, which `MeshResult` refuses, so an adapter that followed it raised. Found by
  `invincible-agent/lane/sdk` while implementing it. The contract is now:
  - `store_answers` on a store that responds is `answered` with exactly one acknowledgement row,
    `{"answers": True}`. A caller reads `outcome`, not the row.
  - `fields` on a collection that declares no properties is `empty`.
  - `fields` on a collection that does not exist is `failed`, with a `detail` that names it.
    0.9.30 did not say. A caller that must branch on absence asks `collection_present`.
- `MeshVectors.collection_present`: its outcomes are now written down. Present is `answered` with
  one acknowledgement row, absent is `empty`. The text named no outcomes before.

### Added
- `tests/test_documented_outcomes.py`: reads the outcome tables out of the docstrings and
  `docs/interfaces.md` and builds every row through `MeshResult`, and fails when a read names an
  outcome that no case builds.

## 0.9.30 — released 2026-12-12 (tagged `v0.9.30`, merged to `master` at `c1f73ac`)

### Added
- `MeshVectors.fields` (`iagent_mesh/interfaces.py`): a collection-scoped read returning rows of
  the new `VectorField(name, data_type)` model — what properties a vector collection declares,
  and the vendor's own type string for each. Opens the adoption-to-zero conversion order per the
  architect's ruling: `weaviate_expert` and `ontology_service` are named first in that order
  specifically because both are blocked on this — today the only way either gets a collection's
  filterable properties (to build `nominate`'s `metadata_filters`) is a direct call through the
  Weaviate client (`fetch_weaviate_schema`), which is exactly the direct-store-client pattern the
  conversion order exists to retire. `data_type` is deliberately the vendor's own string, not a
  normalized enum — see `VectorField`'s docstring.
- `MeshGraph.store_answers` / `MeshGraph.close` and `MeshVectors.store_answers` /
  `MeshVectors.close` (`iagent_mesh/interfaces.py`): item 3 of the same ruling, named by
  `invincible-agent/lane/sdk`'s 2026-12-11 packet — "a readiness read and close on both
  protocols." Both take no `Initiator`: `store_answers` is a liveness probe of the
  infrastructure, not a read on anyone's behalf (`outcome` is `answered`/`unreachable` only,
  never `failed`/`empty`), and `close` is the first lifecycle method on either Protocol, typed
  `-> None` rather than `MeshResult` because it is not a read at all. They replace
  `ontology_service/main.py`'s bare, unguarded `verify_connectivity()` / `is_ready()` /
  `driver.close()` / `client.close()` calls against each vendor client directly.

### Changed
- `MeshGraph.verbs_for` (`iagent_mesh/interfaces.py`): the docstring's "Scope of this widening"
  paragraph and `compatibility` field row now declare all three legs ia-74 named, not LEG 1
  (coverage) alone — LEG 2 (`compatibility == "referent"`: a required-slot referent covers
  `subject`'s ancestor chain) and LEG 3 (`compatibility == "universal"`: the universal referent
  set) are no longer reserved-but-unproduced. The signature does not move; this is a contract
  widening on an existing implementation (`invincible-agent/lane/sdk`'s `Neo4jGraph.verbs_for`
  folds the fleet's own three-leg Cypher), reviewed but not written by this lane. The `hops`
  field's row now says a LEG-3 row reports `None`, per the architect's 2026-12-12 ruling: no
  ancestor walk admitted it, and a sentinel is an adapter's internal ordering device that does
  not cross the wire. `invincible-agent`'s adapter still returns `10**6` until its own follow-up.

## 0.9.29 — 2026-12-11 (tagged `v0.9.29`, merged to `master` at `0011a41`)

### Added
- `GraphManifest.capability` (`iagent_mesh/graph_manifest.py`): a required, non-blank field
  declaring which Topaz-decided capability gates a verb, alongside `verb` in the same "mesh
  verb" block. The loader refuses a row without one (`load_manifests` raises `ManifestError`
  via pydantic's own required-field error) — per the architect's ruling that a graph manifest
  declares a capability "the same way as everything else: a capability: field where the action
  is declared, and the loader refuses one without it." Classified `REF_COSMETIC`: it gates who
  may call the verb, same as `domains`, and does not change what the verb accepts or produces.
  Unblocks invincible-agent PR #711 (Lane 1) once tagged and the pin moves — `finProgramBrief`
  and `costLotCostingReview` then declare `program-finance` and `cost-analysis`.

## 0.9.26 — 2026-11-19

### Added
- `DataProvenance` (`iagent_mesh/lifecycle_status.py`) extended per the architect's ruling via
  Chris this morning: "the provenance entry on an impact row must be able to carry what is
  served." Proposed to invincible-agent/lane/74 (who serves the where-used row) for agreement
  before this release.
  - `locator: Optional[str] = None` — pinpoints the specific record within the dataset this
    entry was read from (a row id, document id, or query key), finer-grained than `dataset_urn`.
  - `classification: Optional[str] = None` — this entry's place on the ADR-0064 classification
    hierarchy, open string against `policy/classification/dimensions.yaml`, mirroring
    `AssetContractColumn.level`'s existing convention.
  - `notional: Optional[bool] = None` — `True` for a planned/estimated value, `False` for a
    measured one, `None` when the distinction was never stated.
  - `absent_reason: Optional[dict[str, str]] = None` — keyed by one of this entry's own
    absence-capable field names, valued by a short fixed phrase naming why that field is absent
    on this entry (e.g. `{"as_of": "no source"}`). Refused if empty, if a key names a field that
    is not one of this model's own absence-capable fields, or if a key names a field that is
    actually present on the same entry.
  - `as_of` is now `Optional[str]` — **not defaulted**: the field stays a required key, so a
    caller states absence with `as_of=None` rather than omitting it. Through 0.9.25 this was the
    one field on this entry that could never be absent.
- `ImpactRow` (`iagent_mesh/lifecycle_status.py`) gains the same two things one level up, per
  invincible-agent/lane/74's reply confirming the `DataProvenance` shape above and asking for
  these on the row itself:
  - `as_of` is now `Optional[str]` — not defaulted, same discipline as `DataProvenance.as_of`.
  - `absent_reason: Optional[dict[str, str]] = None` — row-level reasons, keyed by one of this
    row's own absence-capable fields (`population`, `stock`, `as_of`), mirroring the where-used
    card's own envelope/row split (invincible-agent PR #448). Distinct from a reason inside one
    of the row's `data_provenance` entries, which explains why an input lacked something, not
    why the row's own served field is absent.

## 0.9.25 — 2026-11-19

### Deprecated
- `MeshGraphRemoteClient` (`iagent_mesh/remote_clients.py`) — roadmap row 8, architect's ruling
  2026-11-18: retire rather than build a server end. The gateway it posts to has never existed;
  enumeration of the dag-tools repo at a pinned commit found zero graph or vector routes
  anywhere in it. Constructing an instance now emits a `DeprecationWarning` naming the ruling.
  In-process readers (e.g. `invincible-agent/agent_fleet/ontology_service/mesh_graph.py`'s
  `Neo4jGraph`, the SDK's only live `MeshGraph` caller, predating this module) are the supported
  shape. Removal lands in the next minor, not this release.

## 0.9.24 — 2026-11-19

### Added
- `WorkflowStart` (`iagent_mesh/workflow_definition.py`) and `WorkflowDefinition.start` —
  invincible-agent/lane/74's 2026-11-17 amendment to the 0.9.23 packet corrects "the SDK field
  stays `{starts}` only": the architect's 2026-11-16 ruling that a workflow's start mode
  (`start: {from: extraction}`) lives on the workflow's own YAML still needs the SDK to carry
  that field, since `WorkflowDefinition` inherits `_Declared` (`extra="forbid", frozen=True`) —
  an unrecognized `start:` key would refuse the whole definition at load, not drop it. `start` is
  optional, absent by default; `WorkflowStart.from_` (yaml alias `from`) is its one required,
  non-empty field. The SDK checks only that `from` is present and non-blank — it keeps no list of
  start modes; the consumer (the BFF) refuses an unknown mode at load, the same split
  `on_promotion` draws for the workflow id itself. One release carries both fields lane 74 asked
  for (`on_promotion` already shipped 0.9.23); Lane 1 bumps the pin once this is tagged.

## 0.9.23 — 2026-11-17

### Added
- `OnPromotion` (`iagent_mesh/ingest.py`) and `ContentKindRegistration.on_promotion` — a
  document-branch kind can now name the workflow its promotion starts, Chris's ruling
  2026-11-16 answering `invincible-agent`/lane/74's packet
  (`sessions/2026-11-16-packet-to-ca-from-lane-74-a-promotion-can-name-the-workflow-it-starts.md`):
  "Declare it as a row on the content kind … on promotion, start the named workflow. No kind
  is named in code; a kind without the row behaves as today." `None` (the default) is every
  kind before this field existed. One required field, `starts` (a workflow id, non-empty);
  forbidden on `branch="event"` rows (an event kind is never promoted), same shape of refusal
  as `parent_link_field`. The SDK checks only the shape — not that the named workflow exists,
  and not how it starts: the architect ruled 2026-11-16 that the start mode (e.g.
  `start: {from: extraction}`) lives on the workflow's own YAML, lane 74's own recommendation,
  keeping this field at `{starts}` only. For the train after 0.4.90 — Lane 1 bumps the SDK
  pin, then lane 74's PR starts the named workflow on promotion.

## 0.9.22 — 2026-11-15

### Added
- `PagedAnswer` (`iagent_mesh/paged_answer.py`), with `RowCitation`, `SuppressedStatistic`,
  `Downsample`, and `AnswerProvenance` — the one envelope for all nine `mesh:mfg*` verbs,
  ADR-0070 section 3 (`invincible-agent` PR #379, merged 2026-11-15; the ADR's own five open
  questions ruled by the architect 2026-11-14, section 10, but the ADR itself stays "Proposed",
  not ratified). The ADR's own words: "If the SDK has no typed paged answer of this shape, ca
  adds it, with the TS mirror." This release is the Python half; the TS mirror is cortex's own
  generated artifact (`cortex-ui/src/api/generated/bff.ts`, "DO NOT EDIT — run npm run
  gen:api"), produced once `lane/mt` (ADR-0070 section 7, not yet built) types its
  `POST /mfg/{verb}` BFF route against this shape — not something this release ships by hand.
- `PagedAnswer.reason`/`PagedAnswer.withheld` are open strings/dicts, not closed
  `Literal`s/schemas — their real vocabularies are deployment-served (`GET /mfg/declarations`)
  and verb-varying, per generic-at-birth, the same posture `LifecycleStatus.status` already
  takes against its own served registry file.
- `AnswerProvenance.as_of` is `Optional[str] = None` rather than the ADR's literal
  `"as_of_unavailable"` sentinel (section 5's ClickHouse gap) — a deliberate divergence to stay
  consistent with this SDK's own `None`-means-absent convention
  (`DataProvenance`'s v0.9.19 absence-marking); a caller needing the ADR's exact wire string can
  still set it, since the field is open.
- Refusals stay out of this type's scope — "a contract refusal is a refusal, never a 200"
  (ADR-0070 section 3) — those continue to go through `iagent_mesh.refusal`'s existing
  `Refusal`/`PartialRefusal` shapes.

## 0.9.21 — 2026-11-15 (tagged `v0.9.21`, merged to `master` at `8814cb3`)

### Changed
- `ImpactRow.data_provenance` (`iagent_mesh/lifecycle_status.py`) is now a non-empty
  `list[DataProvenance]` instead of a single `DataProvenance` — a row answered from more than
  one input (e.g. `product_structure` and `sustained_under`) can now carry one provenance entry
  per input, instead of forcing a single triple to describe all of them. This is the
  multiplicity half of lane 74's `#337` ask, scoped out of both v0.9.18 and v0.9.19 (which
  shipped only the absence-marking half); ruled by the architect 2026-11-11, timed to start
  after `invincible-agent`'s `0.4.85` train cut (confirmed cut at `4e6e833e`).
- `DataProvenance` gains `name: Optional[str] = None`, identifying which input an entry
  describes (e.g. `"product_structure"`) so entries in a multi-input list can be told apart.
  `None` is fine for a single-entry row with nothing to distinguish it from. Subject to the same
  blank-string rejection as `dataset_urn`/`ticket_id`.
- This is this SDK's own shape for the multiplicity, informed by but not copying lane 74's own
  `{inputs: [...], absent: {...}}` candidate — that packet offered it as "one way to do both...
  yours and the architect's to rule," not a fixed spec. A plain list of the existing
  `DataProvenance` triple was favored over a second, fleet-shaped wrapper type, per
  generic-at-birth.
- `invincible-agent`'s own local `ImpactRow` (`agent_fleet/ontology_service/where_used.py`) and
  its `test_impact_row_is_the_ruled_row.py` tripwire re-export are NOT updated by this release —
  that re-export is lane 74's/gov's own follow-up action once this ships, not part of this SDK
  change.

## 0.9.20 — 2026-11-11 (tagged `v0.9.20`, merged to `master` at `1aa6423`)

### Changed
- `verify_bearer` (`iagent_mesh/transport_auth.py`) is `RS256`-only now — `HS256` is dropped.
  The prior code accepted either algorithm and checked neither `iss` nor `aud`, so a token
  signed with the configured RSA PUBLIC key used as an HMAC secret verified clean; flagged by an
  external audit, ruled by the architect to ship in its own release rather than bundled with
  v0.9.19. See `sessions/2026-11-11-packet-to-ca-from-lane-01-transport-auth-checks-no-audience-
  or-issuer.md`.
- `iss`/`aud` are now checked against configured lists — `MESH_JWT_ACCEPTED_ISSUERS` /
  `MESH_JWT_ACCEPTED_AUDIENCES`, comma-separated, mirroring `mcp_server/bff_tools.py`'s
  `TokenVerifier`. An empty (or unset) list refuses every token — fail closed, never
  "unconfigured means allow".
- New JWKS-based key resolution: when `MESH_JWT_JWKS_URL` is set, the signing key is resolved
  per-token via `jwt.PyJWKClient`, same as `TokenVerifier`'s `PyJWKClientKeySource`. It takes
  precedence over the static key when both are configured.
- The pre-existing static-key path (`MESH_JWT_PUBLIC_KEY` / `KEYCLOAK_PUBLIC_KEY`) stays as the
  fallback for when `MESH_JWT_JWKS_URL` is not set — both paths now get the same three checks
  (RS256-only, issuer list, audience list).
- `pyjwt>=2.0.0` → `pyjwt[crypto]>=2.0.0` (`pyproject.toml`) — RS256 being the only algorithm
  now makes the `cryptography` backend load-bearing rather than incidental, so it is declared.
- Env vars sourced per Lane 1's own proposal (invincible-agent/lane/01, accepted in ca's reply
  packet): `MESH_JWT_ACCEPTED_ISSUERS`, `MESH_JWT_ACCEPTED_AUDIENCES`, `MESH_JWT_JWKS_URL`.
- Lane 1's review of the first cut (`d5ab283e`,
  `sessions/2026-11-11-packet-to-ca-from-lane-01-v0-9-20-review-two-changes-then-ask-chris-to-
  merge-now.md`) found two gaps, both fixed before this tag:
  - **The JWKS signing key was re-fetched over the network on every single request.**
    `verify_bearer` built a fresh `jwt.PyJWKClient` per call, which has an empty cache every
    time — and `transport_auth`'s FastAPI dependency is `async def`, calling `verify_bearer`
    directly on the event loop. Fixed by `_jwks_client_for`: one client per URL, cached for the
    process, so PyJWKClient's own cache (and its refetch-once-on-an-unknown-`kid`) actually has
    something to work with. Seal + control in `tests/test_transport_auth.py`:
    `test_jwks_client_is_reused_across_verifications_one_fetch_per_kid`.
  - **The `pyjwt` floor (`>=2.0.0`) admitted versions that refuse every token outright.**
    `issuer=` only started accepting a list of acceptable issuers in **PyJWT 2.9.0** (PyJWT
    changelog, PR #913, "Update jwt-api to accept either a string or list of strings for issuer
    validation") — below it, `iss` is compared to the whole configured list as a single value,
    so sandbox's two-issuer `MESH_JWT_ACCEPTED_ISSUERS` would refuse every caller. Raised to
    `pyjwt[crypto]>=2.9.0,!=2.10.0`: the excluded release checked `isinstance(issuer, Sequence)`
    rather than `isinstance(issuer, list)`, and a plain string is also a `Sequence`, so a
    single-string `issuer=` (as `mcp_server/bff_tools.py`'s `TokenVerifier` passes it) degraded
    into a substring match instead of equality — **GHSA-75c5-xw7c-p5pm / CVE-2024-53861**, fixed
    in 2.10.1. Seal: `test_two_accepted_issuers_admits_a_token_whose_iss_is_the_second_entry`.
  - Not done: running the cold JWKS fetch off the event loop via `run_in_threadpool`. Lane 1
    offered it as optional; deferred, since the caching fix already turns "every request" into
    "once per JWK-set lifespan, plus a rate-limited refetch on key rotation."

## 0.9.19 — 2026-11-10 (tagged `v0.9.19`, merged to `master` at `ef7a6f3`)

### Added
- `WorkOrder.option` and `WorkOrder.readiness` (`iagent_mesh/maintenance_bridge.py`), and
  `ActionProvenance.case_definition`, `ActionProvenance.case_id`, `ActionProvenance.emitted_by`
  (same file) — the architect's 2026-11-10 ruling via invincible-agent/lane/01 (case `9418f245`).
  All five are `Optional[str] = None`, no `Literal`/`Enum` — the ruling's own words, "optional
  strings, no enum. Values are whatever the workflow definition serves." `extra="forbid"` stays
  on both models; unknown fields are still refused. `TaskRef.graph_uri` and
  `ActionProvenance.manual_nodes_consulted` are unchanged — those are writer-side bugs Lane 1
  fixes on its own 0.4.85 train, out of this SDK's scope.
- `ACTION_CONTRACT_VERSION = "2"` (`iagent_mesh/maintenance_bridge.py`), named per the ruling's
  "bump the action contract version" instruction. No prior named version existed anywhere in this
  SDK or the week-1 contract packet to bump instead — checked both — so `"1"` is assigned
  retroactively to the shape this module shipped from its first OVERNIGHT packet through 0.9.18,
  and `"2"` is this change. Lane 1's seal and the OpenDDIL packet cite this name.
- `DataProvenance.dataset_urn` and `DataProvenance.ticket_id`
  (`iagent_mesh/lifecycle_status.py`) are now `Optional[str] = None`, meaning absent rather than a
  placeholder string — answering lane 74's `#337` packet: a served row with no catalogue entry has
  no dataset URN, and a row with no broker read has no ticket. `DataProvenance.as_of` stays
  required. **Scope note:** this ships absence-marking only. Holding more than one provenance
  entry per `ImpactRow` (lane 74's other `#337` ask, the fleet's own `{inputs: [...], absent:
  {...}}` shape) is a separate, still-unruled question — not part of this release.

## 0.9.18 — 2026-11-10 (tagged `v0.9.18`, merged to `master` at `2f47e9e`)

### Added
- `attestation` on `ContentKindRegistration` (`iagent_mesh/ingest.py`), answering
  invincible-agent/lane/01's 2026-11-10 question of which row carries separation-of-duties for a
  document promotion, ruled by gov the same day: `Optional[Literal["self", "second_party"]] =
  None`. `self` means the kind's own dropper may attest it; `second_party` means promotion
  requires an attester other than whoever dropped it — ADR-0057/ADR-0062 declare
  `second_party`, PCN/PDN review declares `self`. `None` (the default) means undeclared; the
  mapping of undeclared to `self` stays in iagent's own `attestation_for`, not duplicated here.
  Unlike `domain`/`review_shape`/`label`, this is a deliberate exception to generic-at-birth: a
  closed `Literal`, per gov's own reasoning that the Literal is the validator, so a third value
  is a load error rather than an unnoticed typo reaching the act. `extra="forbid"` had been
  refusing any overlay row carrying this key until now. Optional for every branch, no exceptions
  — `_branch_shape_is_consistent` does not reference it.

## 0.9.17 — 2026-11-08

### Fixed
- `ImpactRow` (`iagent_mesh/lifecycle_status.py`) reshaped from v0.9.16's three-field
  `{part_ref, used_by, quantity}` to the architect's 2026-11-07 ruling (via Chris, ruling 4 on
  `invincible-agent#299`, ADR-0065 section 4 — not section E, as v0.9.16 had guessed): `{end_item,
  program, component, qty_per, population, stock, configuration, as_of, data_provenance}`.
  `population`/`stock` are `Optional[int]`, absent-is-not-zero. `configuration` is an open string
  (`as_designed`/`as_built`/`as_maintained`, default `as_designed`), never a `Literal`/`Enum`, per
  generic-at-birth. `data_provenance` is a new nested `DataProvenance` shape
  (`dataset_urn`/`as_of`/`ticket_id`) — no existing shared shape for that triple was found
  anywhere in this SDK. **Why this exists as a separate release**: the ruling's own packets
  (placed in `sessions/` 2026-11-07 16:41 and 17:09, recommending/then ruling the reshape "before
  v0.9.16 is tagged") were sitting unread when v0.9.16 was tagged and published to PyPI. PyPI does
  not allow re-uploading a version, so v0.9.16 stays published with the superseded shape; this
  release is the forward fix.

## 0.9.16 — 2026-11-08 (tagged `v0.9.16`, merged to `master` at `db08aa2`)

### Added
- `options` on `HumanAwaitStep` (`iagent_mesh/workflow_definition.py`) — a decide step's open
  vocabulary of answers (e.g. a disposition list), per the architect's ruling 3 on
  `invincible-agent#276` ("options live on the decide step... `steps[id=…].options`"). A plain
  `tuple[str, ...]`, never `Literal`/`Enum`, per generic-at-birth. Validated non-empty, no
  whitespace/`:`/`.`, and unique within the step — `policy/option_deciders.yaml` keys
  `<workflow_id>.<option>` by splitting on the first `.`. Extends the existing "declarable but
  NOT implemented" refusal on a grouped await to cover `options` too. Relationship to
  `chooses_from` (both/either/replacing) is left open for lane 74, after the Socratic bar work.
- `level` on `AssetContractColumn` and `max_level` on `AssetContractDataset`
  (`iagent_mesh/asset_contract.py`) — ADR-0064's per-column/per-dataset classification, per the
  architect's ruling 4 on `invincible-agent#276`. Both open strings against a deployment's
  `policy/classification/dimensions.yaml`; `None` means unlabelled. The vocabulary and the
  most-restrictive-when-unlabelled ordering check both stay on gov's side, not this SDK's, per
  gov's 2026-11-06 packet to ca.
- `LifecycleStatus`, `LtbDecision`, and `ImpactRow` (`iagent_mesh/lifecycle_status.py`, new
  module) — three row shapes for the `obsolescence_resolution` workflow, split across two
  ADR-0065 sections (provisional number; the ADR is not yet committed anywhere). Section D
  (recovered from a doc-tools packet) names `lifecycle_status {status, source, as_of,
  successor?}` and `ltb_decision {quantity, by, rationale, approved_by}` — both ship unchanged,
  under their own names, as `LifecycleStatus` and `LtbDecision`. `ImpactRow` is a separate shape
  from section E — "the where-used impact-table row" — per the architect's 2026-11-06 correction
  (via Chris) of an earlier draft that had wrongly renamed `ltb_decision` to `ImpactRow`; section
  E has no recovered field-level spec anywhere, so `ImpactRow {part_ref, used_by, quantity?}` is
  this module's own flagged judgment call, not a recovered one. Documents the absent-vs-null
  distinction ("status absent = not assessed, status null = assessed, none known") across the two
  levels it actually applies at. `load_lifecycle_status_vocabulary(path)` reads the served
  `policy/registry/lifecycle_status.yaml` file and returns its vocabulary; `validate_status_known`
  checks a `status` against it (never checking `None`, per the absent/null distinction) — this
  module reads the registry, it does not define the vocabulary inside it. Ships row shapes plus
  that one reader — no emitter or workflow runner.

### Fixed
- CI's `Test` job pinned to Python 3.13 via a new `.python-version` file. With no pin and no
  upper bound on `requires-python` (`>=3.10`), `uv run` silently rode onto Python 3.14 the
  moment it became available on `ubuntu-latest` — a version this SDK has never declared support
  for (classifiers stop at 3.13). Under 3.14, `nest-asyncio`'s event-loop patch hands `anyio`'s
  threadpool wrapper a `None` task from `asyncio.current_task()`, crashing every FastAPI/Starlette
  test that bridges sync-to-async. Pre-existing and repo-wide: `master`'s own CI had already been
  red since the v0.9.15 merge (`5a526b6`), unrelated to anything in this release — surfaced when
  Chris pasted PR #2's failing-checks UI.

## 0.9.15 — 2026-11-05 (tagged v0.9.15 at 5a526b6 via PR #1)

### Added
- `AssetContract` (`iagent_mesh/asset_contract.py`) — the Pydantic mirror of a
  `contracts/<name>.yaml` file (ADR-0066, provisional), mirroring invincible-agent's
  `contracts/ev_fixture.yaml` (PR #275, `0ee3c873`, 2026-11-05) field-for-field: "the first
  contract as data". `load_asset_contract(path)` loads one file; `load_asset_contracts(dir)`
  loads every contract in a directory, built on `declarations.load_rows` (a contract is a
  ratified row — `status: sample|proposed|ratified` — not a seed-plus-overlay composed set, so
  `compose_rows` was not reached for). `validate(dataframe_schema, contract)` checks the
  schema-level subset of the contract's named rules (`missing_column`, `wrong_type`) against a
  `(name, type_name)` tuple shaped like `DataRef.schema_`; the remaining, row/value-level rules
  stay the reader's own job. dag-tools imports this module.
- `MeasureSeries` / `MeasureSeriesReference` (`iagent_mesh/measure_series.py`) — Fork A1, ruled
  2026-11-05 (lane/fin's time-phasing census): the first shared render-declaration model for a
  MULTI_SERIES measure row. A declared series is `{key, label, unit?, cumulative?}`; a reference
  is `{label}` plus exactly one of `value` (a constant) or `series` (a declared key). Fields on
  the existing MULTI_SERIES archetype, not a new archetype; `cumulative` is a fact about served
  values, never a cue for a renderer to accumulate. fin's loader and cortex-ui's
  `multi-series/contract.ts` converge onto this shape instead of staying two hand-rolled copies.
- `WorkflowDefinition.steps` — the `tuple[Step, ...]` field's emptiness check moved from
  `Field(..., min_length=1)` to an `after`-validator (invincible-agent/lane/74, 2026-11-05):
  pydantic 2.12.5 reports a tuple (not list) `min_length` failure alongside a failing element's
  own error, so one bad step read as `steps: []` to any caller of `.errors()`. The validator runs
  only once every step has already validated, so a bad step's error now stands alone.

## 0.9.14 — 2026-11-04

*No `## 0.9.13` entry exists above this one — that tag (`d8165f3`) covers five gating items filed
as reply packets, not a CHANGELOG edit. Not backfilled here; out of this entry's own scope.*

### Added
- `iagent_mesh.pdp_answer` — `check_answer`, `decision_answer`, `MalformedPdpAnswer`
  (`iagent_mesh/pdp_answer.py`), a verbatim port of `agent_fleet/utils/pdp_answer.py` (PR #190)
  for the training-consolidation workbench, which cannot import `agent_fleet`. A non-boolean PDP
  field is the OUTAGE class (`MalformedPdpAnswer`, never coerced with `bool(...)`); an absent
  field reads as `False` (proto3 JSON may omit a false boolean). `MalformedPdpAnswer(httpx.
  DecodingError, ValueError)` — `httpx` is already a base dependency, no base-class judgment call
  needed. Both `check_answer` and `decision_answer` ported, not just the directory-check half the
  workbench calls today, since the two share `_body`/`_strict` in the source and its test matrix.
- `MeshData` / `DataRef` (`iagent_mesh/interfaces.py`) — the fifth named-read Protocol, ruled
  2026-11-02 and built now that invincible-agent PR #219 (engine-fin's hand-built finance-inputs
  resolver) independently reimplements the ticket/size-gate/timing/typed-denial shape this
  Protocol formalizes. `resolve(initiator, urn, *, columns=None, predicate=None, period=None) ->
  MeshResult[DataRef]`; `DataRef` is a handle, never `pl.LazyFrame` (this SDK carries zero polars
  dependency, by deliberate one-way design) — `ticket` / `schema_` (wire key `schema`) /
  `row_count_estimate` / `as_of` / `provenance`. `urn` is opaque to the Protocol, same posture as
  `MeshArtifacts.get`'s `kind`; no listing method (access is per-dataset, not enumerable by kind);
  pushdown (`columns`/`predicate`/`period`) is resolve-time, applied by the broker before the
  handle comes back; entitlement collapses into `outcome="empty"`, same discipline as
  `MeshArtifacts`; the size gate is implementation-level — this Protocol only requires
  `outcome="failed"` with a `detail` naming it, never the unreported-OOM shape a prior incident
  (a `GROUP BY` over `p_cage`, OOMKilled at 2Gi) is named for.
- `check_mesh_data_entitlement_contract`, `check_mesh_data_size_gate_contract`
  (`iagent_mesh/conformance.py`) — the latter has no `MeshArtifacts` analog, the first
  Protocol-level size-gate-shape requirement in this file.

### Not in this cut
- Converging invincible-agent PR #219 onto `MeshData.resolve` — fin's own lane's follow-up, not a
  precondition of this cut, same precedent `MeshArtifacts` set shipping before cortex's and
  OpenDDIL's hand-built routes migrated to call it.
- An adoption-ratchet census of what the BFF still hand-copies instead of importing from this
  SDK — separate report, in progress.

## 0.9.12 — 2026-10-30

### Added
- `WorkflowDefinition` step kinds gain an optional `stage: Optional[str] = None`, plus a
  definition-level validator; `EmitStep.disposes` — both from the architect's 2026-10-30
  "adoption program" directive.
- `normalize_mpn` (new `iagent_mesh/normalize.py` — no existing normalization module to extend).
  Generalizes doc-tools `notice_identity.py:138`'s `normalize_component`, the one correct
  producer; no ambiguity to resolve.
- `Refusal.to_terminal()` / `.from_terminal()` — specced by two already-written stopgaps on
  unmerged invincible-agent PR branches (`agent_fleet/utils/terminal_refusal.py`,
  `src/iagent/authz/refusal.py`), both naming this exact future SDK API: `"refusal:" +
  json.dumps({policy_id, missing_binding, grantable_by, candidates})`, a Restate `TerminalError`
  message payload. Resolves the open ruling-1 question from the 2026-10-25 policy-refusal-rule
  packet.
- The four ADR-0060 shapes as **types only** — `PersistenceDescriptor`/`PersistedClass`,
  `DocumentManifest`, `ArtifactRef`, `BlobRef` (new `iagent_mesh/persistence.py`) — inert,
  unwired, per ADR-0060 draft `11be1ec4` §5, which settles field shapes as this lane's to name
  while §6's behavioral items stay open for the architect.
- `ContentKindRegistration.persists: Optional[PersistenceDescriptor] = None`
  (`iagent_mesh/ingest.py`) — same "optional for every branch" precedent as `domain`/`label`/
  `review_shape`/`arrives_as`; no interaction with the existing `_branch_shape_is_consistent`
  validator.
- `vision_timeout` joins `REASON_CODES` (`iagent_mesh/ingest.py`), alongside new
  `RESERVED_TO_LANE_1`, `EMITTABLE_CODES` and `REASON_CODE_SLUG_RE` — a reason-code slug, not a
  duration constant (that's the pre-existing, explicitly distinct `timeout`, which stays in
  `RESERVED_TO_LANE_1` and out of `EMITTABLE_CODES`). Generalizes doc-tools 7f's
  `ingest_failure.py` `REASON_CODES` stopgap vocabulary.
- `ExportProfileHeader` (new `iagent_mesh/export_profile.py`) — `name`, `format` (open `str`),
  `granularity` (open `str`), `label`, `kinds`. Named by the architect as the SDK's one canonical
  header shape across three existing producers (PR #148; PR #144/#143; lane/01's PR #151/#158)
  that had disagreed on `scope` vs. `granularity` as the axis name — `granularity` wins here;
  `format`/`granularity` stay open strings rather than `Literal`s so naming the canonical shape
  doesn't also close off a future producer's value.
- `MeshGraph.is_safety_critical` (`iagent_mesh/interfaces.py`) — a bare, docstring-only Protocol
  method. **Type now, route later**: the one real decision-maker today is a static, domain-scoped
  list (`agent_fleet/safety_agent/safety_critical.py`, PR #125) whose own test bans a second
  implementation of this decision, so no implementation ships here. Waits on a concrete
  `MeshGraph` client (see "Not in this cut," below) and an explicit producer wiring.
- `ContentKindRegistration.review_shape` widens from `Optional[Literal["notice", "document"]]`
  to `Optional[str]` — **reopened 2026-10-30, reversing 2026-10-21's Q1 ruling on purpose**: a
  registry (`policy/review_shapes/<shape>.yaml`, platform seed + overlay) is now the
  deny-by-default boundary instead of a closed `Literal`, so this SDK's declaration no longer
  needs to enumerate every shape a future registry row might add. The realness-check moves from
  SDK declaration time to whichever layer serves the registry (BFF/leaf-picker).
- `ReviewCoverage`, `ReviewCoverageGroup`, `ReviewCoverageSharedFact`, `ReviewShapeRule`,
  `ReviewShapeRow` (new `iagent_mesh/review_coverage.py`) — typed from invincible-agent/lane/01's
  concrete 0.4.73 wire answer to cortex-ui's five blocking questions on the `parts`→`items`
  rename: `review_shape`/`item_kind` move to the top level (once per record, not per group);
  `groups`/`shared` carry open-`str` `rule` ids resolved against the same shape registry;
  `ReviewCoverageSharedFact.bbox` reuses `EvidenceRef.bbox`'s page-fraction, top-left-origin,
  `0..1` convention (ruled 2026-10-21) via an identical, non-`Optional` validator twin — pydantic
  validators can't be shared across two different `BaseModel` subclasses. `ReviewShapeRow` types
  the registry row itself (`review_shape`, `item_kind`, `rules_version`, `params`, `rules`).

### Not in this cut — spec only
- Concrete remote clients for `MeshGraph`/`MeshVectors`/`MeshOntology` over the invincible-agent
  gateway. Verified the gateway has no generic REST surface for any of the three protocols today
  (`grep -ncE "weaviate|SPARQL|sparql" invincible-agent/src/iagent/gateway.py` → `0`; a raw Neo4j
  driver and 14 bespoke Cypher call sites instead) — cross-repo infrastructure work, not an
  SDK-only task. Spec written and filed instead:
  `sessions/2026-10-30-spec-v0-9-13-concrete-remote-clients.md`. Deferred to 0.9.13.

## 0.9.11 — 2026-10-29

### Added
- `EvidenceRef` (`iagent_mesh/provenance.py`) / `ExtractionDefect.evidence_ref` — a structured
  sibling to `evidence`'s free-form strings: `page` (1-indexed) and `bbox` (`x0,y0,x1,y1`), for a
  source that has pages and coordinates to cite and a caller (e.g. a PDF viewer) that can jump
  straight to the region. `None` by default — `evidence` stays the required, always-present
  citation; this is the optional, additional, machine-locatable one. Tests only this cycle; no
  producer wires it yet.
  - **2026-10-21, `bbox`'s coordinate convention is now RULED, not open**: architect directive to
    doc-tools/7f, cortex-ui/master and this SDK together — `bbox` is a page fraction, `0..1`,
    origin TOP-LEFT (`(x0,y0)` upper-left, `(x1,y1)` lower-right, `y` increasing downward),
    unit-free by construction, the same everywhere `evidence_ref` appears, so no sibling `units`
    key ever rides beside it. `_bbox_is_well_formed` now rejects any coordinate outside `0..1` —
    a producer measuring in layout pixels or word-layer points (e.g. `gateway.py`'s own
    `_evidence_ref` dict, which carries `"units": "pt"|"px"` today) converts to this page-fraction
    space before constructing one. This replaces the original docstring's "points, pixels, or a
    normalized unit square are all legitimate" — that was never shipped to a producer, so nothing
    outside this SDK's own tests observed the prior, unconstrained shape.
  - **2026-10-21, `EvidenceRef.note`** (`Optional[str] = None`, must be non-blank when given) —
    item 4 of the same dry-run decision. invincible-agent/lane/01 found `evidence_ref` carrying
    two shapes under one name: a required free string on its BFF (row/header edits, e.g. `"page 1
    column header 'Customer Part Number'"`) vs. this SDK's `{page, bbox}` struct. The architect
    ruled this SDK's shape wins; the BFF's string becomes `note` here. The BFF (lane/01-202) runs
    its own mirror of this shape, accepting both the struct and the legacy string, until it
    imports this SDK at a version carrying `note`.
  - **2026-10-21, `bbox` is now `Optional[tuple[float, float, float, float]] = None`** (a second,
    later ruling the same day, superseding the line above that had `page`/`bbox` both staying
    required) — `page` may not be null, `bbox` may: a null `bbox` means "stated on this page, no
    box we can draw," for a citation the source only places on a page, not at a drawable region
    of it. A card rendering this jumps to the page with no outline and labels it "on page N, no
    box," rather than fabricating a box or refusing the citation. A derived field still carries no
    `evidence_ref` at all (ruled separately, unaffected) — null `bbox` is for a citation that IS
    page-located but has no finer locus, not for the absence of a citation.
- `ContentKindRegistration.id_namespaces` — generalizes invincible-agent/lane/74's PR #51
  (`register_engine_to_mesh(..., id_namespaces=[...])`, architect-ruled 2026-10-12) to this SDK's
  one registration surface: the ID prefixes a kind's own instances carry (e.g. `("HAZ-", "CSI-")`),
  validated the same way PR #51's registrar does (each entry at least 2 characters, no
  whitespace), plus the uniqueness check `passes`/`outputs` already enforce. Defaults to `()` —
  every kind before this field existed, and any kind whose identifiers carry no stable prefix.
  This module does not match or arbitrate on a contested prefix, same split `identity_field` and
  `parent_link_field` already draw: it declares the prefixes, not how a caller resolves them.
- `ContentKindRegistration.arrives_as` — architect's "leaf rule" ruling, 2026-10-21 (refines the
  Coordination note below): the arrival formats a kind's instances can come in as, e.g.
  `("pdf",)`, `("xml",)`, `("event",)`, a kind may name more than one. Defaults to `()` — every
  kind before this field existed, and an event kind that never arrives from a drop at all (e.g.
  `maintenance-fault-event`). Validated the same shape as `id_namespaces`/`passes`/`outputs`:
  each entry non-blank with no whitespace, no repeats. Combined with `domain`, this is the full
  leaf rule: "the leaves offered for a drop are the domain-declaring kinds whose `arrives_as`
  includes the drop's format" (e.g. a PDF drop offers every kind with `domain` set and `"pdf"`
  in `arrives_as` — `pcn`, `pdn`, `work-instruction`; not `s1000d`, which only arrives as `xml`).
  This module does not offer leaves or select from the registry — same split every field above
  already draws — ca adds the field, 7f fills in `KIND_MAPPING`'s rows with it, after the dry
  run (`pcn|pdn` stands as the literal list through Thursday's freeze).
  - **2026-10-21, invincible-agent/lane/01 asked three questions about this field; answered in a
    reply packet, no code change beyond what already shipped above**: (1) is `"cad"` allowed
    beside the ruling's three examples — yes, this is an open vocabulary, not a closed enum, same
    as `kind` itself; the validator only checks non-blank/no-whitespace. (2) should it be required
    for a domain-declaring kind — no, optional for every kind regardless of `domain`, same ruling
    `domain` itself drew in 0.9.7 ("an earlier draft... required it on every kind, which is
    exactly the hazard... identified"). (3) must a `branch="event"` row say exactly `("event",)` —
    no, this module infers nothing from `branch`, same split already drawn for `id_namespaces` on
    an event row.
  - **2026-10-22, architect confirmed directly, no divergence**: "`arrives_as`: tuple, empty by
    default (empty = offered for no format), and `cad` is a legal value" — matches what shipped
    above exactly. Also: "'Open vocabulary' is fine for now; if a typo'd format ever reaches the
    registry, we close it to an enum then" — a deliberate, acknowledged-provisional choice; the
    trigger for tightening it is a typo reaching the registry, not a design preference.
- `ContentKindRegistration.review_shape` — architect's "Q1" ruling, 2026-10-21, same leaf-rule
  cycle as `arrives_as`: `Literal["notice", "document"] | None`, naming which review card a
  promotion task opens for this kind's instances (`notice` for pcn/pdn's existing card,
  `document` for work-instruction and later kinds; the `document` reader itself is not yet
  built). `None` by default — every kind before this field existed, and any kind that never
  reaches a promotion task. invincible-agent/lane/01 left open whether a `branch="event"` row
  must leave it unset ("your call") — ruled optional for every branch, no exceptions, same
  precedent `domain` and `arrives_as` already drew: an unused declaration on an event row, not a
  forbidden one.
- `ContentKindRegistration.label` — architect ruling, 2026-10-21/22, closing a gap cortex-ui and
  doc-tools/7f both hit building against `arrives_as`: the registry had no human-readable name to
  serve alongside an offered leaf, so a reader fell back to upper-casing `kind` (correct for
  `PCN`, wrong for `work-instruction` → `WORK-INSTRUCTION`). `label: str | None = None` — this
  kind's own display name (e.g. `"Work Instruction"`). `None` by default; a caller with nothing
  to show falls back to `kind` itself, same as today. Optional for every kind, no exceptions, same
  "ruled optional, not required" precedent as `domain`/`arrives_as`/`review_shape` above — a
  display convenience, not a gate. This module does not render anything; it only declares the
  string.
- `STEWARD_ENTERED` (`"steward-entered"`) — the architect's ruling on 208's empty-notice task,
  2026-10-23, the seventh `obtained_via` rung and, per the ruling, the LAST one: a steward
  hand-entering a part no extraction ever produced, farther from truth than `steward-corrected`
  (which still has an extraction underneath it to correct). Appended to `OBTAINED_VIA` /
  `ObtainedVia` at the far end, exported next to `STEWARD_CORRECTED`. Rides through
  `make_provenance`/`ProvenanceBlock`'s existing constructor with no parallel path, per
  invincible-agent/lane/01's 2026-10-23 packet. Has its own paired-field rule — the architect's
  direct 2026-10-23 confirmation: `corrected_by` is REQUIRED (there was a steward, name them)
  and `extracted_value` is FORBIDDEN (there was no extraction for an entered row to differ
  from) — the mirror image of `steward-corrected`'s pairing, not the same one. Enforced on all
  three call sites (`ProvenanceBlock`'s validator, `make_provenance`, `validate_provenance`'s
  dict path). invincible-agent's own graph-write side (208) decides separately what else an
  entered row carries (`evidence_ref`, `extraction_defect`) — that is their shape to fill in,
  not this module's.
- `Refusal` (new module, `iagent_mesh/refusal.py`) — architect directive, 2026-10-24: a typed
  envelope for a denied authorization decision, for gov and fin to adopt. Four fields:
  `policy_id` (which policy refused), `missing_binding` (what grant was absent), `grantable_by`
  (who could grant it), `candidates: tuple[str, ...] = ()` (what else to try — may be empty, a
  dead end is itself informative, not an omission this field refuses). All four are opaque
  tokens — this module validates shape (non-blank, frozen, `extra="forbid"`) and nothing else;
  it does not decide, grant, or resolve anything, the same envelope/resolver split
  `ambiguous_in_class` (Coordination, below) predicted this ask would eventually take. Not wired
  into `MeshResult` — the directive asked for a standalone model, not a new outcome variant; a
  caller that wants one inside `MeshResult.failed(detail=...)` serializes it there itself.
  Exported at root (`from iagent_mesh import Refusal`), same pattern as `ExtractionDefect`.

### Coordination (no code change in this repo)
- **2026-10-21, "leaf types ... registry-driven, never a literal list"** (first of two architect
  directives on this; the second, above, adds `arrives_as`) — invincible-agent's `_review_leaf`
  hand-maintains `_LEAVES = ("pcn", "pdn")`; the ruling asks it to read the allowed leaves from
  the content-kind registry's "domain-declaring kinds" instead, after the dry run (`pcn|pdn`
  stands as-is through Thursday's freeze). This SDK already ships the surface that makes that
  possible: `ContentKindRegistration.domain` (0.9.7) is exactly "the kind's HOME audience" —
  filtering registry rows on `domain is not None` IS "domain-declaring kinds, read from the
  registry." No new field, no change here: this module ships no rows to filter (`docs/outbound`
  disclaimer on `ContentKindRegistration`: "THIS SDK DOES NOT SHIP ANY ROWS... lives in
  doc-tools, not here") — the registry-driven read is doc-tools'/invincible-agent's own code to
  write, against a field this SDK already has.
- `ingest_id`/`notice_id` on "the task payload type" — paused, not enough spec. No generic
  task-payload envelope model exists in this SDK; `TaskKind` (`task_kinds.py`) is a
  vocabulary/declaration row whose own docstring mandates "generic at birth... nothing may name
  a domain," so the fields don't belong there. `ingest_id`/`notice_id` together exist only in
  invincible-agent's own consumer code (`gateway.py`, `decision_record.py`); no packet in either
  repo originates this ask or names what a new envelope model needs beyond these two fields.
  Needs a packet before this repo designs a new model from nothing.
- `ambiguous_in_class` ("refusal shape" ask) — investigated and does not apply here, same shape
  of ruling as `safety:onPlatform` in 0.9.10: how a deployment resolves instances is its own
  business, this SDK models the envelope, not the resolver. `ambiguous_in_domain`, its only
  existing sibling, is purely free-text today — a value of an ad-hoc `instance_match` string
  field in invincible-agent's own provenance dict (`agent_fleet/ontology_service/main.py`), never
  touching any SDK model — and 0.9.10 already ruled that instance-resolution matching admits no
  SDK Protocol or response model at all. `ambiguous_in_class` itself isn't even packeted to this
  repo yet: it's a 2026-10-15 pre-packet from invincible-agent/lane/saf to lane/74 about a
  same-class score tie in `decide()` (`instance_resolution.py`), framed as a test fixture, not a
  proposal here. Nothing to do in this repo for `decide()` itself. **2026-10-24 — the predicted
  envelope field arrived, as a direct ruling rather than a packet**: see the `Refusal` entry
  above. `decide()`'s own matching logic is unaffected; only the envelope moved.
- `extraction_defect` producer/SDK-model mismatch (rev 188, invincible-agent/lane/01) — the
  architect's ruling stands from 0.9.10: Lane 1 aligns `defect_task()`'s payload to this SDK's
  `ExtractionDefect`, this SDK does not widen to the decision-shaped payload Lane 1 recommended in
  their 2026-10-12 contract-fork packet. Recorded here because that packet explicitly asked for
  the widening and this cycle's instruction confirms the ruling held, not because anything changed.
- `header_edits` and `leaf`/`leaf_source` ("the review types" ask, 2026-10-20) — ruled out, same
  shape as `ambiguous_in_class` above: `HumanTaskActRequest`, `header_edits`' decision-gating
  (`promoted`-only, one entry per field) and `leaf`/`leaf_source`'s `_review_leaf` heuristic are
  invincible-agent's own review-task HTTP API (`gateway.py`), not mesh substrate vocabulary — this
  SDK models the envelope, not the resolver, the same line 0.9.10/0.9.11 already drew for
  instance-resolution matching. `HeaderEdit.field` (`mfr`/`notice_id`/`notice_date`) and `leaf`
  (`pcn`/`pdn`) are concrete domain vocabulary besides: generalizing them into this SDK would mean
  inventing a "review types" family from nothing to host values the SDK's own `generic at birth`
  discipline refuses to carry. The provenance is also weaker than every prior drop this cycle: the
  source, invincible-agent's `lane/01-197`, is not yet on that repo's `master`. The SDK's own
  responsibility in this area already ends at `ExtractionDefect`/`EvidenceRef` (this cycle's first
  drop) — each `header_edits`/`row_edits` correction files one of those, independent of the wire
  shape that carries it to the server. Nothing to do in this repo.
- `steward-entered` and `corrected_by` — RESOLVED, moved out of Coordination: this was an open
  question in ca's first reply (the four explicit asks didn't touch the pairing validator, but
  the ruling's own prose implied `corrected_by` should ride). The architect's direct 2026-10-23
  follow-up confirmed reading (b) — `corrected_by` required, `extracted_value` forbidden under
  `steward-entered` — and that is now code, not a flag; see the `STEWARD_ENTERED` entry above.
- `document` in the content-kind vocabulary and `review_shape` enum (2026-10-24 directive) —
  **already shipped, no code change**: `CONTENT_KIND_BRANCHES = ("document", "event")`
  (`ingest.py:136`, `"document"` is even `ContentKindRegistration.branch`'s default) since the
  content-kind-branch work, and `review_shape: Literal["notice", "document"] | None` since
  `149e491` (2026-10-22, the leaf-rule cycle above). Flagging rather than silently treating as
  done, in case the directive meant a third place this repo hasn't found — nothing else in this
  module names a closed `document`/`notice`-shaped vocabulary that's missing the value.

## 0.9.10 — 2026-10-12

**Tag re-pointed.** `v0.9.10` was first cut directly at `lane/ca-0.9.10`'s tip (`c85258f`),
per this cycle's "no tag until Lane 1 asks" governing instruction — but `pyproject.toml` stays
pinned to its fork value on a lane branch by this file's own rule above, so that tag pointed at
a commit still reporting `0.9.9`. invincible-agent/lane/01's rev-188 packet (filed in
`sessions/2026-10-11-packet-to-ca-tag-0-9-10-for-rev-188.md`) named the real consequence: rev
188 pins the SDK by importing it and reading its version string, so a tag whose package still
says `0.9.9` doesn't pin what its name claims. Ran the release ceremony properly instead: folded
`lane/ca-0.9.10` into `master`, bumped `pyproject.toml` here, and moved the `v0.9.10` tag off
`c85258f` onto this cut's own version-bump commit. The two lane commits this brings in
(`b1b7f96`, `c85258f`) are unchanged by the re-point.

### Added
- `Initiator.authz_id` — a second opaque identity claim, for deployments whose authorization
  decider keys on a different claim than `subject` (e.g. invincible-agent's `GatewayArtifacts`:
  owner check on `subject`, delegate map on `authz_id`). Unconstrained by `kind`, unlike
  `on_behalf_of` — no proposal yet says which kinds require or forbid it.
- `check_mesh_artifacts_list_by_kind_contract` — the list-route sibling of
  `check_mesh_artifacts_entitlement_contract`: proves `list_by_kind` scopes by entitlement
  (entitled→rows, entitled-to-none→empty, absent kind→empty) without asserting anything about a
  partially-entitled caller's row count, which the Protocol's own docstring rules is a correctly
  scoped list's intended shape, not a gap.
- `check_system_of_record_query_independence_contract` — proves one `SystemOfRecordQuery`
  connector instance answers two different values independently: querying B must not perturb a
  later re-query of A, and each result stays its own re-iterable collection. `query()` takes no
  `Initiator`, so this is not an entitlement arm — per-caller scoping for this Protocol is the
  caller's own concern (confirmed against lane/saf's FRACAS consumer).

- `OBTAINED_VIA.STEWARD_CORRECTED` (`"steward-corrected"`) — a sixth rung, appended at the same
  far end as `user-drop`: a steward retyping a value automated extraction got wrong is a human
  intermediary correcting a reading, not the authoritative system itself, the same kind of hop
  `manual-export`/`user-drop` already are. Ruled by invincible-agent/lane/01's steward-correction
  packet (2026-10-10), which superseded its own same-night draft asking for a terminal-reject
  retry path instead.
- `ProvenanceBlock.corrected_by` / `ProvenanceBlock.extracted_value` — ride together, and only
  under `obtained_via='steward-corrected'`: who corrected the claim, and what automated
  extraction produced before the correction (the corrected value is just the field's own current
  content, never duplicated). Enforced on both entry points (`make_provenance`,
  `ProvenanceBlock`) and the dict re-check path (`validate_provenance`).
- `ExtractionDefect` — the admin-queue record the same ruling names, filed once per correction
  independent of what rides in the graph row's own `ProvenanceBlock`: `artifact_id`, `pin_digest`,
  `extracted_value`, `corrected_value`, `evidence` (non-empty, same grammar as `Origin.evidence`).
  Generalizes the ruling's own domain field names (`notice`, `extracted`, `corrected`) to this
  SDK's generic vocabulary — no `notice`, no PCN, anywhere in this surface. No `corrected_by`
  here: the review-resolve task that mints one already carries its actor.
- `check_provenance_floor_contract` / `check_provenance_sources_contract` needed no change for
  this growth — both reason over `OBTAINED_VIA` by name (`DIRECT`, `USER_DROP`), not by
  exhaustive position or count.
- `ResolveInstanceRequest` — the wire shape of a `mesh:resolveInstance` provider call:
  `identifier` (required), `query`, `user_email`, `entitled_domains`. Generalizes
  invincible-agent/lane/74's PR #38 (commit `251f4097`, 2026-10-10), which settled these exact
  field names across every call site after gov's origin-at-read report: a provider holding
  origin-scoped instances cannot gate on a caller it was never told. This model carries the wire
  shape only — it does not gate; empty `user_email`/`entitled_domains` is how "no caller" is
  represented, not a validation failure.

### Coordination (no code change in this repo)
- Packet to `invincible-agent/lane/01` naming `frontend_version` as the field `InterviewRequest`
  needs to declare to unblock cortex-ui's `feat/frontend-version-on-ask` worktree — that model is
  owned by `invincible-agent/src/iagent/gateway.py`, not this SDK; nothing here to change.
- `safety:onPlatform` ("ontology bundle" ask) — investigated and does not apply here: this SDK
  has no ontology-bundle concept at all (`schemas/` holds one unrelated JSON schema; nothing else
  ships or bundles an ontology). The property belongs to invincible-agent's own
  `safety_extension.ttl`, and the hazard-shape work that would have declared it was PARKED by an
  architect ruling the same day (2026-10-10) — only the name (`platform`, not `program`) survived.
  Nothing to do in this repo.
- `user_email`/`entitled_domains` on `ResolveInstanceRequest` — PR #38 (above) already closes the
  gap on the invincible-agent side with these exact field names; no residual to packet back to
  lane/74.

## 0.9.9 — 2026-10-09

First tagged cut since v0.9.8; v0.9.7 was requested but never actually tagged, so several items
below reached a tagged `master` for the first time here even though they landed on a lane branch
earlier.

### Added
- `check_ontology_writer_graph_isolation_contract` — the `MeshOntologyWriter` conformance suite's
  second isolation arm: an upsert into graph A must be invisible from a DIFFERENT NAMED graph B,
  not only from Jena's default graph (`check_ontology_writer_contract`'s existing arm).
- `SystemOfRecordQuery` — a many-record sibling to `SystemOfRecordConnector.lookup`, plus
  `check_system_of_record_query_contract` admitting it (lane/saf's proposal 1, ADR-0056).
- `WorkflowDefinition` — the ADR-0029 process schema ADR-0039 extends, validated against the 8
  step kinds.
- `WorkflowCaseRecord` — the ADR-0039 case-runner record (`CaseState` stays off the wire).
- `MeshArtifacts` — a new read-only Protocol for named reads over the artifact store, plus
  `check_mesh_artifacts_entitlement_contract`.
- `MeshVectorsWriter.has()`.
- `ContentKindRegistration.parent_link_field`.
- `check_provenance_floor_contract` / `check_provenance_sources_contract` — generic contracts
  stating the invariants this SDK's own `OBTAINED_VIA` ordering and `promoted` ingest stage force
  on a caller-side "weakest provenance behind an answer" or "per-source provenance list" function;
  neither contract admits an SDK Protocol implementation (there isn't one), both exist so a fleet
  lane can run its own such function against this SDK's vocabulary without this SDK importing or
  knowing about it.

### Changed
- `MeshArtifacts.kind` is now documented as opaque to the Protocol, not required to be
  `ContentKindRegistration.kind`'s vocabulary — `ContentKindRegistration` rows are one valid
  source among possibly others; a deployment may declare its own stable kind strings (e.g.
  `"answer-artifact"`) for fleet-produced artifacts without a second registry construct. Ruled
  against the fleet's first real `MeshArtifacts` consumer, which reads a produced answer artifact
  that no `ContentKindRegistration` row could honestly express. No runtime change — the prior
  text was already unenforced, so this corrects the docstring to match what already type-checked.

### Carried forward (first reaching a tagged master at this cut)
- `MeshGraphWriter.write_node` (opened v0.9.6 scope) and `has_node`/`delete_node` (opened v0.9.7
  scope, never itself tagged), each with their own conformance arm.
- `SystemOfRecord`/`Origin` models.
- `maintenance_bridge` — `ActionRecord`/`MaintenanceEvent`/`ApprovalChainEntry`.
