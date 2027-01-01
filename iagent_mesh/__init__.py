# iagent_mesh namespace
from .client import MeshClient, MeshResponse
from .shapes import (
    ARCHETYPE_BAML_NAME,
    VERB_OUTPUT_URI,
    Archetypes,
    InputShapes,
    OutputShapes,
)

# Identity is part of the SDK's public surface, not an internal of transport_auth: a tool
# handler annotates a parameter `CallerIdentity` and a helper below it calls `current_caller()`.
# Importing those from a module named `transport_auth` misfiles them as a transport concern —
# they are the answer to "who is asking", which is the whole per-user read path.
#
# ── EAGER, AND THAT IS NOW CORRECT — THE FIX LIVES IN `transport_auth`, NOT HERE ─────────
# This line once made `import iagent_mesh` require a web framework, because `transport_auth`
# imported fastapi unguarded. It was briefly made lazy (PEP 562 `__getattr__`) to dodge that.
# THAT FIX WAS WRONG, and the reason is worth keeping so nobody re-applies it:
#
# `current_caller` is EXPORTED FROM the fastapi-importing module. Deferring the import does not
# remove the dependency — it moves the failure from `import iagent_mesh` to the first CALL of
# the very function a non-web consumer installed the SDK for. Same outcome, later, and harder
# to diagnose. dag-tools soft-imports this name inside a bare `except`, so under the lazy shape
# the import SUCCEEDS and the call fails somewhere with no handler expecting it.
#
# The real split is inside `transport_auth`: `CallerIdentity` and `current_caller` touch no
# fastapi symbol at all — only the server dependency factory does. Guarding the import THERE
# gives the client surface a framework-free path, so this import is once again free, and the
# `[server]` extra means what an extra should mean: you lose the SERVER helpers, not the
# ability to import.
from .transport_auth import CallerIdentity, current_caller


# A graph's CONTRACT and the helper that makes it a verb. Public surface, not an internal of a
# host engine: a team running their own host (ADR-0046 §8.5 route C) imports exactly these, so
# "plug into our host" vs "run your own" is a deployment choice rather than a second
# implementation. The same `validate_dir` is what the policy repo's PR gate imports and what
# the seed cronjob runs against the composed result — one validator, two rails.
from .graph_manifest import (
    REFUSAL_DISPOSITIONS,
    REF_COSMETIC,
    SLOT_KINDS,
    GraphManifest,
    ManifestError,
    RefusalViolation,
    SlotDecl,
    compose,
    enforce_refusal,
    json_schema,
    load_manifests,
    manifest_ref,
    ref_basis,
    register_graph,
    registration_payload,
    validate_dir,
)

# ── THE INTERFACE SURFACE: reachable from `import iagent_mesh`, not only from submodules ────
# An engine asking for a mesh interface should not have to know which FILE it lives in —
# `from iagent_mesh.interfaces import MeshVectors` makes the module path part of the contract,
# so moving the definition is a rename every consumer sees. R-038 applied to a module name.
#
# SAFE WITH RESPECT TO THE FASTAPI GUARD, checked rather than assumed: these three modules import
# only `typing` and `pydantic`, both already hard dependencies and neither a web framework. If a
# future edit gives one of them a server dependency, `test_the_sdk_imports_without_a_web_framework`
# reds — that seal imports the PACKAGE, so it covers every name added here.
from .catalogue import (
    CatalogueAsset,
    CatalogueInstance,
    CatalogueTool,
    LineageEdge,
    LineageNode,
    MeshCatalogueRemoteClient,
)
from .conformance import (
    ClassEdgesFixture,
    ClassesNamedFixture,
    ConformanceFailure,
    ExploreFixture,
    ListMineFixture,
    NeighboursFixture,
    RouteReadsFixture,
    ShapeFixture,
    assert_fixture_discriminates,
    check_artifact_revision_chain_contract,
    check_embedding_contract,
    check_graph_explore_contract,
    check_mesh_graph_classes_named_contract,
    check_graph_route_reads_contract,
    check_mesh_graph_class_edges_contract,
    check_graph_route_reads_neighbours_contract,
    check_graph_writer_contract,
    check_graph_writer_delete_node_contract,
    check_graph_writer_delete_links_contract,
    check_graph_writer_delete_node_if_unlinked_contract,
    check_graph_writer_update_records_contract,
    check_graph_writer_write_record_contract,
    check_mesh_artifacts_list_mine_contract,
    check_graph_writer_merge_links_contract,
    check_graph_writer_linked_sources_contract,
    check_graph_shape_contract,
    check_ontology_construct_where_contract,
    check_ontology_holds_triples_contract,
    check_store_answers_contract,
    check_result_completeness_contract,
    check_graph_writer_edge_payloads_contract,
    check_graph_writer_has_edges_contract,
    check_graph_writer_has_node_contract,
    check_graph_writer_key_only_delete_contract,
    check_graph_writer_write_node_contract,
    check_live,
    check_mesh_artifacts_entitlement_contract,
    check_mesh_artifacts_list_by_kind_contract,
    check_mesh_data_entitlement_contract,
    check_mesh_data_size_gate_contract,
    check_mesh_catalogue_entitlement_contract,
    check_mesh_catalogue_lineage_edges_contract,
    check_mesh_catalogue_truncation_contract,
    check_mesh_catalogue_search_filters_contract,
    check_mesh_catalogue_identity_contract,
    check_mesh_catalogue_writer_contract,
    check_mesh_graph_service_read_reveals_no_instance,
    check_offline,
    check_ontology_contract,
    check_ontology_writer_contract,
    check_ontology_writer_append_contract,
    check_ontology_writer_graph_isolation_contract,
    check_ontology_writer_replace_properties_contract,
    check_ontology_writer_service_capability_contract,
    check_provenance_floor_contract,
    check_provenance_sources_contract,
    check_refresh_spec_pull_contract,
    check_system_of_record_query_contract,
    check_system_of_record_query_independence_contract,
    check_vectors_writer_contract,
    check_vectors_writer_delete_contract,
    check_vectors_writer_has_contract,
    check_vectors_writer_embed_reuse_contract,
    check_vectors_writer_key_contract,
    check_vectors_writer_payload_contract,
    check_writer_marker,
    check_writer_offline,
)
from .rows import (
    HOLE_DISPOSITIONS,
    NON_HOLE_DISPOSITIONS,
    ROW_DISPOSITIONS,
    VERDICT_KEYS,
    disposition_for,
    fetch_row,
    has_content,
    holes_from,
    reachable_for,
    row,
    verdict_of,
)
from .edge_types import (
    REGISTRAR_EDGE_TYPES,
    TRACE_WRITER_EDGE_TYPES,
    UndeclaredWriteInterface,
    declared_edge_types,
)
from .enumeration import (
    DEFAULT_ENUMERATE_LIMIT,
    EnumerateInstancesRequest,
    EnumerateInstancesResponse,
    InstanceOption,
    over_limit,
    unhonoured_scoping,
)
from .interfaces import (
    MARKER_ASSERTS,
    MARKER_DOES_NOT_ASSERT,
    MESH_COLLECTION_META,
    MESH_GRAPH_SERVICE_READS,
    LABEL_NAME_PATTERN,
    CollectionMarker,
    CorruptCollectionMarker,
    DataRef,
    DelegateIdentityRefused,
    EdgeIdentity,
    EdgeIdentityFilter,
    NodeMatch,
    RECORD_RESERVED_PROPERTIES,
    RecordLink,
    RecordValue,
    TargetPropertyValue,
    Embedder,
    EntityContent,
    EntityIdentity,
    EntityFields,
    EXPLORE_OPERATIONS,
    ExplorePage,
    ClosureStep,
    CursorRefused,
    MeshGraphRouteReads,
    NeighbourCheck,
    ROUTE_READ_OPERATIONS,
    RoutePage,
    CountedPage,
    Initiator,
    MeshArtifacts,
    MeshCatalogue,
    MeshCatalogueWriter,
    MeshData,
    MeshGraph,
    MeshGraphExplore,
    MeshGraphWriter,
    MeshOntology,
    MeshOntologyWriter,
    MeshVectors,
    MeshVectorsWriter,
    ONTOLOGY_WRITE_OPERATIONS,
    PayloadValue,
    WriteRecord,
    RedactionRecord,
    ResolveInstanceRequest,
    ServiceIdentityRefused,
    VectorField,
    collection_marker,
    marker_predates_collection,
    read_collection_marker,
)
from .results import (
    COMPLETENESS,
    OUTCOMES,
    AmbiguousResultTruth,
    Completeness,
    MeshResult,
    Outcome,
    ResultNotAnswered,
)
from .write_results import (
    WRITE_OUTCOMES,
    AmbiguousWriteResultTruth,
    MeshWriteResult,
    WriteNotApplied,
    WriteOutcome,
)

# THE PROVENANCE BLOCK, RE-EXPORTED AT ROOT — ordered 2026-09-30, unlike `delegate_identity` and
# `service_identity` which stay module-qualified. Those two are internal to the SDK's own
# identity machinery; this module is explicitly a cross-repo import surface — "a builder
# doc-tools can import" only reads as one import line (`from iagent_mesh import make_provenance`)
# if it resolves here, at the root, the same reason `EdgeIdentity` and `MeshGraphWriter` do.
from .provenance import (
    AS_OF_UNKNOWN,
    DIRECT,
    ETL,
    MANUAL_EXPORT,
    OBTAINED_VIA,
    PROV_DERIVED_FROM,
    PROV_GENERATED_AT,
    STEWARD_CORRECTED,
    STEWARD_ENTERED,
    USER_DROP,
    WAREHOUSE,
    EvidenceRef,
    ExtractionDefect,
    ObtainedVia,
    ProvenanceBlock,
    ProvenanceIncomplete,
    is_stale,
    make_provenance,
    require_provenance,
    validate_provenance,
)

# THE REFUSAL ENVELOPE, RE-EXPORTED AT ROOT for the same reason `provenance` is — a denied
# authorization decision gov and fin both adopt only resolves to one shape if it comes from one
# import path. Architect directive, 2026-10-24.
from .refusal import PartialRefusal, Refusal

# THE INGEST WIRE SHAPES, RE-EXPORTED AT ROOT for the same reason `provenance` is — `IngestRequest`
# is meant to be one wire shape two repos agree on, which only holds if it resolves from one
# import path. `compose`/`validate_dir` here are NOT promoted bare (they would collide with
# `graph_manifest`'s and `task_kinds`'s own same-named functions — see the 0.9.4 ruling comment
# above); `load_content_kind_registrations` is unambiguous and comes to the root instead.
from .ingest import (
    CONTENT_KIND_BRANCHES,
    EMITTABLE_CODES,
    INGEST_STAGES,
    REASON_CODE_SLUG_RE,
    REASON_CODES,
    RESERVED_TO_LANE_1,
    ArtifactRevision,
    ContentKindBranch,
    ContentKindRegistration,
    ContentKindUnregistered,
    IngestRequest,
    IngestStage,
    IngestStatus,
    OnPromotion,
    RefreshSpec,
    load_content_kind_registrations,
    registered_kinds,
    resolve_content_kind,
)

# ── THE THREE MODULES PROMOTED IN 0.9.4, MINUS FOUR NAMES THAT CANNOT COME ──────────────────
# `declarations`, `discovery` and `task_kinds` were public in their modules and absent from the
# root, and the reason recorded for the omission was never "these are internal" — it was that
# FOUR names are exported by two modules each and a root cannot mean both:
#
#     compose         graph_manifest   task_kinds
#     json_schema     graph_manifest   task_kinds
#     validate_dir    graph_manifest   task_kinds
#     resolve         discovery        task_kinds
#
# RULED (architect, 2026-09-19): those four are NEVER exported bare at the root. They stay
# module-qualified, on BOTH sides — `from iagent_mesh.task_kinds import compose`, and
# `from iagent_mesh.discovery import resolve`. The other sixteen names come to the root.
#
# `compose`, `json_schema` and `validate_dir` ALREADY resolve at this root, and they are
# graph_manifest's — imported above, shipped since 0.7.x, and consumed by
# agent_fleet/graph_host/main.py. Withdrawing them to satisfy the rule literally would be a
# SUBTRACTION from a published surface, which the same ruling forbids in its last line
# (additive only). So the rule binds where it can still bind: no NEW colliding name arrives
# here, and no existing one changes meaning. `resolve` is at the root from neither side,
# because neither side was ever here to be broken.
#
# THIS IS THE ONE PLACE THE SIXTEEN CAN SHADOW SOMETHING, so the seal in
# `test_every_public_name_is_reachable.py` no longer asks `hasattr` — it asks whether the root's
# binding IS the module's object. Under `hasattr`, `task_kinds.compose` reads as "reachable"
# while the root hands the caller graph_manifest's function, which is precisely the silent
# shadowing that file exists to prevent, wearing a green.
from .declarations import (
    GRANTED_BY_SEED,
    DeclarationError,
    compose_rows,
    load_rows,
    read_rows,
)
from .discovery import (
    GROUPS,
    AmbiguousImplementation,
    NoImplementation,
    available,
)
from .task_kinds import (
    ARCHETYPES,
    KIND_PATTERN,
    UNDECLARED,
    RendersAs,
    Resolution,
    TaskKind,
    TaskKindError,
    load_task_kinds,
)

# THE SYSTEMS-OF-RECORD SCHEMA AND `Origin`, 0.9.7 — the architect's "ORIGIN, not audience"
# ruling, item 1. `compose`/`validate_dir` here are NOT promoted bare, for the same reason
# ingest's own aren't — see the 0.9.4 ruling comment above; this is the fifth family to collide
# on those two names, covered by the existing rule rather than a new carve-out.
from .systems_of_record import (
    RECORD,
    RESOLVED_BY,
    STEWARD,
    UNRESOLVED,
    ConnectorLookup,
    IdentityMatch,
    Origin,
    ResolvedBy,
    SystemOfRecord,
    SystemOfRecordConnector,
    SystemOfRecordQuery,
    UnknownConnector,
    load_systems_of_record,
    match_system_of_record,
    validate_connectors_known,
)

# The maintenance bridge wire shapes (0.9.8) — `MaintenanceEvent`/`ActionRecord`/
# `ApprovalChainEntry` and their nested rows, mirroring ADR-0046 §1/§4 per the week-1 contract
# packet. `CaseState` is deliberately absent — see the module docstring for why.
from .maintenance_bridge import (
    ACTION_CONTRACT_VERSION,
    APPROVAL_OUTCOMES,
    EVENT_KINDS,
    EVENT_SOURCES,
    LEAD_TIME_SOURCES,
    STAND_IN,
    SUPPLY_SYSTEM,
    ActionProvenance,
    ActionRecord,
    ApprovalChainEntry,
    ApprovalOutcome,
    BattleCondition,
    BattleConditionBasis,
    EventKind,
    EventProvenanceRow,
    EventSource,
    EventSourceKind,
    Fault,
    LeadTimeSource,
    MaintenanceEvent,
    PartRow,
    Picture,
    ReleasabilityLabel,
    SpareRow,
    TaskRef,
    WorkOrder,
)

# The ADR-0039 case runner record (0.9.9) — `WorkflowCaseRecord` and its nested rows, mirroring
# `workflow_runner.py`'s own `case: dict` field-for-field, per the two-days packet's item 3.
# `CaseState` is deliberately absent here too — see the module docstring for why `state` is a
# different concept from `CaseState`, not just a differently-typed one.
from .workflow_case import (
    INPUT_REVISION_PROVENANCES,
    CaseInputRevision,
    CaseInstanceRef,
    CaseTransition,
    InputRevisionProvenance,
    WorkflowCaseRecord,
)

# The ADR-0029 git-asserted process schema ADR-0039 extends (0.9.9) — `WorkflowDefinition` and its
# eight step kinds, mirroring `workflow_definition.py` field-for-field, per today's packet's item 2.
# Carries no execution state of its own; see the module docstring for why neither `CaseState` nor
# `WorkflowCaseRecord.state`/`.terminal` have any counterpart here.
from .workflow_definition import (
    CompletionPolicy,
    DirectCallStep,
    DispatchFanoutStep,
    EmitStep,
    HumanAwaitStep,
    RenderStep,
    SignalAwaitStep,
    SpoOperationStep,
    Step,
    WaitStep,
    WorkflowDefinition,
    WorkflowDefinitionError,
    WorkflowStart,
    load_workflow_definition,
)

# Generic text normalization for identity comparison — no domain knowledge, see the module
# docstring for why no corporate-suffix/revision-dot handling belongs here.
from .normalize import normalize_mpn

# The shared export-profile header (architect directive, 2026-10-30) — one shape three
# independently-evolved producers each return under their own `header()` method; see the module
# docstring for the field-set history (`scope` vs `granularity`) and the exact field list ruled.
from .export_profile import (
    ExportProfileError,
    ExportProfileHeader,
    ExportProfileSource,
    compose_export_profiles,
)

# AssetContract (ADR-0066, provisional) — the Pydantic mirror of a `contracts/<name>.yaml` file,
# mirroring invincible-agent's ev_fixture.yaml (PR #275, 0ee3c873), the first contract as data.
# dag-tools imports this to validate a materialized asset's schema against a deployment's own
# contract; see the module docstring for what `validate` checks and what it leaves to the reader.
from .asset_contract import (
    AssetContract,
    AssetContractCadence,
    AssetContractColumn,
    AssetContractDataset,
    AssetContractError,
    AssetContractLimits,
    AssetContractPeriod,
    load_asset_contract,
    load_asset_contracts,
)
from .asset_contract import validate as validate_asset_contract

# MeasureSeries / MeasureSeriesReference (Fork A1, ruled 2026-11-05) — the first shared
# render-declaration model for a MULTI_SERIES measure row; fin's loader and cortex-ui's contract
# both converge onto this shape. See the module docstring for why `cumulative` is a fact, never
# an instruction to accumulate.
from .measure_series import MeasureSeries, MeasureSeriesReference

# LifecycleStatus / LtbDecision (ADR-0065 section D) / ImpactRow (ADR-0065 section 4,
# invincible-agent#299) — three row shapes the obsolescence_resolution workflow carries.
# ImpactRow is NOT a rename of LtbDecision -- they are separate shapes from separate sections.
# v0.9.17: ImpactRow reshaped to the architect's 2026-11-07 ruling (nine fields, DataProvenance
# nested) -- supersedes the three-field judgment-call shape v0.9.16 shipped before that ruling
# reached ca. See the module docstring for the absent/null distinction and for how the ruling was
# missed before tagging.
# load_lifecycle_status_vocabulary/validate_status_known (v0.9.16): this module READS the served
# policy/registry/lifecycle_status.yaml file; it does not DEFINE the vocabulary inside it.
from .lifecycle_status import (
    DataProvenance,
    ImpactRow,
    LifecycleStatus,
    LifecycleStatusError,
    LtbDecision,
    UnknownLifecycleStatus,
    load_lifecycle_status_vocabulary,
    validate_status_known,
)

# PagedAnswer — the one envelope for the nine mesh:mfg* verbs, ADR-0070 section 3
# (invincible-agent PR #379). TS mirror is cortex's own generated artifact, not shipped here —
# see the module docstring. Refusals stay out of scope — they go through `refusal` instead.
from .paged_answer import (
    AnswerProvenance,
    Downsample,
    PagedAnswer,
    RowCitation,
    SuppressedStatistic,
)

# ADR-0060 types, UNWIRED — see the module docstring: shapes only, no behavior, pending an
# architect ruling. Re-exported at root for the same reason `refusal` is: a shape two repos
# might eventually agree on only resolves to one thing from one import path.
from .persistence import (
    ArtifactRef,
    BlobRef,
    DocumentManifest,
    PersistedClass,
    PersistenceDescriptor,
)

# The review-coverage record (architect directive, 2026-10-30) and the review-shape registry row
# it is validated against — typed exactly per Lane 1's wire-answer packet to cortex-ui (see the
# module docstring for the packet path). Re-exported at root for the same reason `provenance` is:
# "ca types it, the BFF imports it" only resolves to one shape from one import path.
from .review_coverage import (
    ReviewCoverage,
    ReviewCoverageGroup,
    ReviewCoverageSharedFact,
    ReviewShapeCardOnlyError,
    ReviewShapeRow,
    ReviewShapeRule,
    validate_coverage_against_shape,
)

# The SDK-adoption drift check (2026-10-30) — a reusable, importable version of the 2026-10-17
# hand-copy census (docs/measurements/2026-10-17-sdk-adoption-census.md), meant to be called from
# ANOTHER repo's own CI, e.g. `from iagent_mesh.sdk_adoption import assert_no_hand_copied_types`.
# Deliberately a SEPARATE module from `conformance`, which already owns that name for a different
# meaning (does a given interface IMPLEMENTATION behave per contract) — see sdk_adoption.py's
# module docstring for why the collision matters and why this isn't folded into conformance.py.
from .sdk_adoption import HandCopyFinding, assert_no_hand_copied_types, find_hand_copied_types

# The strict PDP-answer reader (architect ruling 2026-11-02: "yes, the SDK carries the strict
# reader (ca)"), ported verbatim from invincible-agent/agent_fleet/utils/pdp_answer.py (PR #190)
# for the workbench, which cannot import agent_fleet. See pdp_answer.py's module docstring.
from .pdp_answer import MalformedPdpAnswer, check_answer, decision_answer

# `marker_is_stale` IS DELIBERATELY NOT RE-EXPORTED HERE. It is the deprecated alias for
# `marker_predates_collection`, and promoting a deprecated name into a NEW namespace extends its
# life rather than ending it — a caller who finds it at the package root has no reason to think
# it is on its way out. It stays importable from `iagent_mesh.interfaces` for the consumers that
# already use it, which is what the interval owes them, and no wider.

__all__ = [
    # the SOURCE_LEDGER row vocabulary (ADR-0046)
    "HOLE_DISPOSITIONS",
    "NON_HOLE_DISPOSITIONS",
    "ROW_DISPOSITIONS",
    "VERDICT_KEYS",
    "disposition_for",
    "fetch_row",
    "has_content",
    "holes_from",
    "reachable_for",
    "row",
    "verdict_of",
    # the write interfaces' edge-type registries
    "REGISTRAR_EDGE_TYPES",
    "TRACE_WRITER_EDGE_TYPES",
    "UndeclaredWriteInterface",
    "declared_edge_types",
    # the enumerate contract
    "DEFAULT_ENUMERATE_LIMIT",
    "EnumerateInstancesRequest",
    "EnumerateInstancesResponse",
    "InstanceOption",
    "over_limit",
    "unhonoured_scoping",
    # the interface surface (interfaces / results / conformance)
    "ClassEdgesFixture",
    "ClassesNamedFixture",
    "ConformanceFailure",
    "ExploreFixture",
    "ListMineFixture",
    "NeighboursFixture",
    "RouteReadsFixture",
    "ShapeFixture",
    "assert_fixture_discriminates",
    "check_artifact_revision_chain_contract",
    "check_embedding_contract",
    "check_graph_explore_contract",
    "check_mesh_graph_classes_named_contract",
    "check_graph_route_reads_contract",
    "check_mesh_graph_class_edges_contract",
    "check_graph_route_reads_neighbours_contract",
    "check_graph_writer_contract",
    "check_graph_writer_delete_node_contract",
    "check_graph_writer_delete_links_contract",
    "check_graph_writer_delete_node_if_unlinked_contract",
    "check_graph_writer_update_records_contract",
    "check_graph_writer_write_record_contract",
    "check_mesh_artifacts_list_mine_contract",
    "check_graph_writer_merge_links_contract",
    "check_graph_writer_linked_sources_contract",
    "check_graph_shape_contract",
    "check_ontology_construct_where_contract",
    "check_ontology_holds_triples_contract",
    "check_store_answers_contract",
    "check_result_completeness_contract",
    "check_graph_writer_edge_payloads_contract",
    "check_graph_writer_has_edges_contract",
    "check_graph_writer_has_node_contract",
    "check_graph_writer_key_only_delete_contract",
    "check_graph_writer_write_node_contract",
    "check_live",
    "check_mesh_artifacts_entitlement_contract",
    "check_mesh_artifacts_list_by_kind_contract",
    "check_mesh_data_entitlement_contract",
    "check_mesh_data_size_gate_contract",
    "check_mesh_catalogue_entitlement_contract",
    "check_mesh_catalogue_lineage_edges_contract",
    "check_mesh_catalogue_truncation_contract",
    "check_mesh_catalogue_search_filters_contract",
    "check_mesh_catalogue_identity_contract",
    "check_mesh_catalogue_writer_contract",
    "check_mesh_graph_service_read_reveals_no_instance",
    "check_offline",
    "check_ontology_contract",
    "check_ontology_writer_contract",
    "check_ontology_writer_append_contract",
    "check_ontology_writer_graph_isolation_contract",
    "check_ontology_writer_replace_properties_contract",
    "check_ontology_writer_service_capability_contract",
    "check_provenance_floor_contract",
    "check_provenance_sources_contract",
    "check_refresh_spec_pull_contract",
    "check_system_of_record_query_contract",
    "check_system_of_record_query_independence_contract",
    "check_vectors_writer_contract",
    "check_vectors_writer_delete_contract",
    "check_vectors_writer_has_contract",
    "check_vectors_writer_embed_reuse_contract",
    "check_vectors_writer_key_contract",
    "check_vectors_writer_payload_contract",
    "check_writer_marker",
    "check_writer_offline",
    "MARKER_ASSERTS",
    "MARKER_DOES_NOT_ASSERT",
    "MESH_COLLECTION_META",
    "MESH_GRAPH_SERVICE_READS",
    "LABEL_NAME_PATTERN",
    "CollectionMarker",
    "CorruptCollectionMarker",
    "DataRef",
    "DelegateIdentityRefused",
    "EdgeIdentity",
    "EdgeIdentityFilter",
    "NodeMatch",
    "RECORD_RESERVED_PROPERTIES",
    "RecordLink",
    "RecordValue",
    "TargetPropertyValue",
    "Embedder",
    "EntityContent",
    "EntityIdentity",
    "EntityFields",
    "EXPLORE_OPERATIONS",
    "ExplorePage",
    "ClosureStep",
    "CursorRefused",
    "MeshGraphRouteReads",
    "NeighbourCheck",
    "ROUTE_READ_OPERATIONS",
    "RoutePage",
    "CountedPage",
    "Initiator",
    "MeshArtifacts",
    "MeshData",
    "MeshCatalogue",
    "MeshCatalogueWriter",
    "CatalogueInstance",
    "LineageEdge",
    "LineageNode",
    "CatalogueAsset",
    "CatalogueTool",
    "MeshCatalogueRemoteClient",
    "MeshGraph",
    "MeshGraphExplore",
    "MeshGraphWriter",
    "MeshOntology",
    "MeshOntologyWriter",
    "ONTOLOGY_WRITE_OPERATIONS",
    "WriteRecord",
    "MeshVectors",
    "MeshVectorsWriter",
    "PayloadValue",
    "RedactionRecord",
    "ResolveInstanceRequest",
    "ServiceIdentityRefused",
    "VectorField",
    "collection_marker",
    "marker_predates_collection",
    "read_collection_marker",
    "COMPLETENESS",
    "Completeness",
    "OUTCOMES",
    "AmbiguousResultTruth",
    "MeshResult",
    "Outcome",
    "ResultNotAnswered",
    "WRITE_OUTCOMES",
    "AmbiguousWriteResultTruth",
    "MeshWriteResult",
    "WriteNotApplied",
    "WriteOutcome",
    # the provenance block (ADR-0035 / ADR-0041 §2 — `user-drop`, the fifth `obtained_via` rung)
    "AS_OF_UNKNOWN",
    "DIRECT",
    "ETL",
    "MANUAL_EXPORT",
    "OBTAINED_VIA",
    "PROV_DERIVED_FROM",
    "PROV_GENERATED_AT",
    "STEWARD_CORRECTED",
    "STEWARD_ENTERED",
    "USER_DROP",
    "WAREHOUSE",
    "EvidenceRef",
    "ExtractionDefect",
    "ObtainedVia",
    "ProvenanceBlock",
    "ProvenanceIncomplete",
    "is_stale",
    "make_provenance",
    "require_provenance",
    "validate_provenance",
    # the refusal envelope (architect directive, 2026-10-24 — gov and fin both adopt this shape)
    "Refusal",
    "PartialRefusal",
    # the ingest wire shapes (ADR-0021 content-kind selection / ADR-0041 user-drop ingest)
    "CONTENT_KIND_BRANCHES",
    "INGEST_STAGES",
    "ArtifactRevision",
    "ContentKindBranch",
    "ContentKindRegistration",
    "ContentKindUnregistered",
    "IngestRequest",
    "IngestStage",
    "IngestStatus",
    "OnPromotion",
    "RefreshSpec",
    "load_content_kind_registrations",
    "registered_kinds",
    "resolve_content_kind",
    # the ingest reason-code vocabulary, generalized from doc-tools' own documented stopgap
    # (doc_tools/utils/ingest_failure.py) — see iagent_mesh/ingest.py for the quoted exception
    "REASON_CODES",
    "RESERVED_TO_LANE_1",
    "EMITTABLE_CODES",
    "REASON_CODE_SLUG_RE",
    "MeshClient",
    "MeshResponse",
    "CallerIdentity",
    "current_caller",
    "OutputShapes",
    "InputShapes",
    "Archetypes",
    "ARCHETYPE_BAML_NAME",
    "VERB_OUTPUT_URI",
    "GraphManifest",
    "SlotDecl",
    "ManifestError",
    "load_manifests",
    "compose",
    "validate_dir",
    "manifest_ref",
    "json_schema",
    "REFUSAL_DISPOSITIONS",
    "SLOT_KINDS",
    "ref_basis",
    "enforce_refusal",
    "RefusalViolation",
    "REF_COSMETIC",
    "registration_payload",
    "register_graph",
    # ── promoted in 0.9.4 ────────────────────────────────────────────────────────────────
    # Sixteen names, and the four absent ones are absent BY RULE rather than by oversight —
    # see the import block above and the _EXEMPT table in
    # tests/test_every_public_name_is_reachable.py, which names each with its reason.
    "DeclarationError",
    "compose_rows",
    "load_rows",
    "read_rows",
    "GRANTED_BY_SEED",
    "GROUPS",
    "AmbiguousImplementation",
    "NoImplementation",
    "available",
    "ARCHETYPES",
    "KIND_PATTERN",
    "UNDECLARED",
    "RendersAs",
    "Resolution",
    "TaskKind",
    "TaskKindError",
    "load_task_kinds",
    # the systems-of-record schema and `Origin` (0.9.7, "ORIGIN, not audience")
    "RECORD",
    "RESOLVED_BY",
    "STEWARD",
    "UNRESOLVED",
    "ConnectorLookup",
    "IdentityMatch",
    "Origin",
    "ResolvedBy",
    "SystemOfRecord",
    "SystemOfRecordConnector",
    "SystemOfRecordQuery",
    "UnknownConnector",
    "load_systems_of_record",
    "match_system_of_record",
    "validate_connectors_known",
    # the maintenance bridge wire shapes (0.9.8) — ADR-0046 §1/§4 mirror; CaseState deliberately absent
    "ACTION_CONTRACT_VERSION",
    "APPROVAL_OUTCOMES",
    "EVENT_KINDS",
    "EVENT_SOURCES",
    "LEAD_TIME_SOURCES",
    "STAND_IN",
    "SUPPLY_SYSTEM",
    "ActionProvenance",
    "ActionRecord",
    "ApprovalChainEntry",
    "ApprovalOutcome",
    "BattleCondition",
    "BattleConditionBasis",
    "EventKind",
    "EventProvenanceRow",
    "EventSource",
    "EventSourceKind",
    "Fault",
    "LeadTimeSource",
    "MaintenanceEvent",
    "PartRow",
    "Picture",
    "ReleasabilityLabel",
    "SpareRow",
    "TaskRef",
    "WorkOrder",
    # the ADR-0039 case runner record (0.9.9) — workflow_runner.py's case dict mirror; CaseState
    # deliberately absent, and is a different concept from WorkflowCaseRecord.state besides
    "INPUT_REVISION_PROVENANCES",
    "CaseInputRevision",
    "CaseInstanceRef",
    "CaseTransition",
    "InputRevisionProvenance",
    "WorkflowCaseRecord",
    # the ADR-0029 process schema ADR-0039 extends (0.9.9) — workflow_definition.py's
    # WorkflowDefinition and its 8 step kinds mirror, no execution state of its own
    "CompletionPolicy",
    "DirectCallStep",
    "DispatchFanoutStep",
    "EmitStep",
    "HumanAwaitStep",
    "RenderStep",
    "SignalAwaitStep",
    "SpoOperationStep",
    "Step",
    "WaitStep",
    "WorkflowStart",
    "WorkflowDefinition",
    "WorkflowDefinitionError",
    "load_workflow_definition",
    # generic text normalization for identity comparison
    "normalize_mpn",
    # the shared export-profile header (architect directive, 2026-10-30)
    "ExportProfileHeader",
    "ExportProfileError",
    "ExportProfileSource",
    "compose_export_profiles",
    # AssetContract (ADR-0066, provisional) — mirror of contracts/<name>.yaml, dag-tools imports it
    "AssetContract",
    "AssetContractCadence",
    "AssetContractColumn",
    "AssetContractDataset",
    "AssetContractError",
    "AssetContractLimits",
    "AssetContractPeriod",
    "load_asset_contract",
    "load_asset_contracts",
    "validate_asset_contract",
    # MeasureSeries / MeasureSeriesReference (Fork A1, ruled 2026-11-05)
    "MeasureSeries",
    "MeasureSeriesReference",
    # LifecycleStatus / LtbDecision (ADR-0065 section D) / ImpactRow (ADR-0065 section 4, ruled)
    "LifecycleStatus",
    "LtbDecision",
    "ImpactRow",
    "DataProvenance",
    "LifecycleStatusError",
    "UnknownLifecycleStatus",
    "load_lifecycle_status_vocabulary",
    "validate_status_known",
    # PagedAnswer — the one envelope for the nine mesh:mfg* verbs (ADR-0070 section 3)
    "PagedAnswer",
    "RowCitation",
    "SuppressedStatistic",
    "Downsample",
    "AnswerProvenance",
    # ADR-0060 types, UNWIRED — shapes only, no behavior, pending an architect ruling
    "ArtifactRef",
    "BlobRef",
    "DocumentManifest",
    "PersistedClass",
    "PersistenceDescriptor",
    # the review-coverage record and review-shape registry row (architect directive, 2026-10-30)
    "ReviewCoverage",
    "ReviewCoverageGroup",
    "ReviewCoverageSharedFact",
    "ReviewShapeRow",
    "ReviewShapeRule",
    "ReviewShapeCardOnlyError",
    "validate_coverage_against_shape",
    # the SDK-adoption drift check (2026-10-30) — reusable version of the hand-copy census
    "HandCopyFinding",
    "assert_no_hand_copied_types",
    "find_hand_copied_types",
    # the strict PDP-answer reader (architect ruling 2026-11-02), ported for the workbench
    "MalformedPdpAnswer",
    "check_answer",
    "decision_answer",
]
