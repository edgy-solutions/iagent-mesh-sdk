"""The conformance suite: what makes a Protocol a CONTRACT rather than a type hint.

An implementation is admitted by PASSING THIS, never by being named in the SDK. It runs in the
implementer's own CI, pinned to the SDK minor — so the contract cannot drift silently under an
implementer: the suite moves with the SDK and their build goes red.

── TWO ARMS, AND THE SPLIT IS NOT A CONVENIENCE ────────────────────────────────────────────
``check_offline`` needs no substrate and MUST ALWAYS RUN. ``check_live`` needs a real one,
because **provenance-recorded cannot be faked**: asserting that an implementation *would* record
what it read is asserting nothing. An offline-only suite admits an implementation that records
nothing, which is one of the three properties the whole arc exists to guarantee.

── THE FIXTURE RULE, WHICH IS THE ONE THAT BITES ───────────────────────────────────────────
**A fixture is a legal input that happens to make two behaviours identical.** An alphabetical
order fixture cannot tell sorted from preserved; an empty-store fixture cannot tell
answered-nothing from failed-silently. So this suite ASSERTS ITS OWN FIXTURES DISCRIMINATE
before trusting them — :func:`assert_fixture_discriminates` — rather than carrying a list of
remembered instances. A suite whose fixtures are undiscriminating passes exactly the
error-swallowing implementations it exists to reject.

The ontology arm, :func:`check_ontology_contract`, takes the implementer's OWN fixture (an
absent IRI, a present one, and the typed terms their serializer emits), because only they know
their store; it asserts that fixture discriminates before trusting it.
"""

from __future__ import annotations

import base64
import functools
import inspect
from dataclasses import dataclass
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Collection, Iterable, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, model_validator

from .ingest import ArtifactRevision
from .interfaces import (
    LABEL_NAME_PATTERN,
    MESH_COLLECTION_META,
    MESH_GRAPH_SERVICE_READS,
    CorruptCollectionMarker,
    EXPLORE_OPERATIONS,
    ROUTE_READ_OPERATIONS,
    ClosureStep,
    CountedPage,
    EntityFields,
    EntityIdentity,
    CursorRefused,
    DelegateIdentityRefused,
    EdgeIdentity,
    EdgeIdentityFilter,
    ExplorePage,
    Initiator,
    MeshCatalogue,
    MeshGraphExplore,
    MeshGraphRouteReads,
    NeighbourCheck,
    NodeMatch,
    RecordLink,
    RedactionRecord,
    RoutePage,
    ServiceIdentityRefused,
    collection_marker,
    marker_predates_collection,
    read_collection_marker,
)
from .results import MeshResult
from .write_results import MeshWriteResult

__all__ = [
    "check_embedding_contract",
    "check_writer_marker",
    "ConformanceFailure",
    "assert_fixture_discriminates",
    "check_offline",
    "check_mesh_graph_service_read_reveals_no_instance",
    "ClassesNamedFixture",
    "check_mesh_graph_classes_named_contract",
    "check_live",
    "check_ontology_contract",
    "check_writer_offline",
    "check_ontology_writer_contract",
    "check_ontology_writer_graph_isolation_contract",
    "check_graph_writer_contract",
    "check_vectors_writer_contract",
    "check_graph_writer_has_edges_contract",
    "check_graph_writer_edge_payloads_contract",
    "check_graph_writer_key_only_delete_contract",
    "check_vectors_writer_delete_contract",
    "check_graph_writer_write_node_contract",
    "check_graph_writer_has_node_contract",
    "check_graph_writer_delete_node_contract",
    "check_artifact_revision_chain_contract",
    "check_refresh_spec_pull_contract",
    "check_vectors_writer_has_contract",
    "check_vectors_writer_payload_contract",
    "check_vectors_writer_key_contract",
    "check_vectors_writer_embed_reuse_contract",
    "check_mesh_artifacts_entitlement_contract",
    "check_mesh_artifacts_list_by_kind_contract",
    "check_mesh_data_entitlement_contract",
    "check_mesh_data_size_gate_contract",
    "check_mesh_catalogue_entitlement_contract",
    "check_mesh_catalogue_lineage_edges_contract",
    "check_mesh_catalogue_truncation_contract",
    "check_mesh_catalogue_identity_contract",
    "check_mesh_catalogue_writer_contract",
    "check_system_of_record_query_contract",
    "check_system_of_record_query_independence_contract",
    "check_provenance_floor_contract",
    "check_provenance_sources_contract",
    "ExploreFixture",
    "check_graph_explore_contract",
    "RouteReadsFixture",
    "check_graph_route_reads_contract",
    "ClassEdgesFixture",
    "check_mesh_graph_class_edges_contract",
    "NeighboursFixture",
    "check_graph_route_reads_neighbours_contract",
    "check_graph_writer_write_record_contract",
    "check_graph_writer_update_records_contract",
    "check_graph_writer_delete_node_if_unlinked_contract",
    "check_graph_writer_delete_links_contract",
    "ListMineFixture",
    "check_mesh_artifacts_list_mine_contract",
    "check_graph_writer_merge_links_contract",
    "ShapeFixture",
    "check_graph_shape_contract",
    "check_ontology_construct_where_contract",
    "check_ontology_holds_triples_contract",
    "check_store_answers_contract",
    "check_graph_writer_linked_sources_contract",
    "check_mesh_catalogue_search_filters_contract",
    "check_result_completeness_contract",
]


class ConformanceFailure(AssertionError):
    """An implementation does not satisfy the contract. Always names the operation."""


def _fail(operation: str, why: str) -> None:
    raise ConformanceFailure(f"{operation}: {why}")


def assert_fixture_discriminates(
    label: str, a: Any, b: Any, *, describe: Callable[[Any], Any] = lambda x: x
) -> None:
    """Refuse a fixture pair that cannot tell the fix from the defect.

    Called BEFORE the arm that uses the pair, so an undiscriminating fixture is a loud failure
    rather than a silent pass. This exists because both of its authors shipped one: an order
    fixture that was already alphabetical, and an empty-store fixture that could not separate a
    failure from a legitimate empty.
    """
    if describe(a) == describe(b):
        raise ConformanceFailure(
            f"fixture {label!r} does not discriminate: both cases present as "
            f"{describe(a)!r}, so this arm would pass against the defect it tests for"
        )


# ── the offline arm ──────────────────────────────────────────────────────────────────────


def check_offline(
    impl: Any,
    *,
    operations: Sequence[tuple[str, Callable[[Initiator], MeshResult]]],
    declared_modes: Sequence[str] = (),
    service_admitted: Collection[str] = (),
) -> None:
    """Properties provable with no substrate. ALWAYS RUN THIS.

    ``operations`` is a list of ``(name, call)`` pairs where ``call`` takes an initiator and
    invokes one operation — the implementer supplies them because only they know the arguments
    their operations need.

    ``service_admitted`` names the operations that admit a service identity, ruled 2026-12-18
    for the ``MeshGraph`` schema reads in ``MESH_GRAPH_SERVICE_READS`` and no others. The default
    (empty) keeps the arm exactly as it was: every operation refuses a service. For each name
    listed, the arm instead requires that a service is answered with a ``MeshResult`` and that a
    DELEGATE is refused with ``DelegateIdentityRefused`` (not ``ServiceIdentityRefused``, which
    would name the wrong condition). A name that is not one of ``operations``, or not one of the
    2026-12-18 schema reads, fails, so a typo cannot silently skip the check.
    """
    if not operations:
        # A SUITE OVER NOTHING PASSES EVERYTHING. The likeliest way an implementer satisfies
        # conformance without conforming is to hand it an empty list.
        _fail("check_offline", "no operations supplied — a conformance run over zero operations "
                              "is a green that proves nothing")

    person = Initiator(subject="conformance-person", kind="person")
    service = Initiator(subject="conformance-service", kind="service")

    # THE FIXTURE MUST DISCRIMINATE: if both initiators presented identically there would be
    # nothing for the refusal arm to detect.
    assert_fixture_discriminates("initiator kinds", person, service, describe=lambda i: i.kind)

    admitted = set(service_admitted)
    delegate = Initiator(
        subject="conformance-delegate", kind="delegate", on_behalf_of="conformance-person"
    )
    op_names = {n for n, _ in operations}
    for stray in sorted(admitted - op_names):
        _fail("check_offline", f"service_admitted names {stray!r}, which is not one of the "
                               f"operations supplied — a typo here would silently skip the check")
    for bad in sorted(admitted - set(MESH_GRAPH_SERVICE_READS)):
        _fail(bad, "is not a 2026-12-18 schema read, and only those may admit a service "
                   f"({list(MESH_GRAPH_SERVICE_READS)})")

    for name, call in operations:
        if name in admitted:
            # ── a schema read admits a service and refuses a delegate ──
            try:
                served = call(service)
            except ServiceIdentityRefused:
                _fail(name, "listed as service-admitted but refused a service. The 2026-12-18 "
                            "ruling admits a service on schema reads")
            except NotImplementedError:
                _fail(name, "not implemented — an operation on a declared interface must answer "
                            "or refuse, never be absent")
            if not isinstance(served, MeshResult):
                _fail(name, f"returned {type(served).__name__} to a service, not MeshResult")
            try:
                call(delegate)
            except DelegateIdentityRefused:
                pass
            except ServiceIdentityRefused:
                _fail(name, "refused a delegate with ServiceIdentityRefused, which names the "
                            "wrong condition; a delegate is refused with DelegateIdentityRefused")
            else:
                _fail(name, "accepted a DELEGATE identity. A delegate's own grants govern what "
                            "it may invoke and a schema read is not among them")
        else:
            # ── identity is an argument, and a service identity is refused at the boundary ──
            try:
                call(service)
            except ServiceIdentityRefused:
                pass
            except NotImplementedError:
                _fail(name, "not implemented — an operation on a declared interface must answer "
                            "or refuse, never be absent")
            else:
                _fail(name, "accepted a SERVICE identity. Every operation takes the initiator "
                            "and refuses a service, because a read attributed to a service "
                            "records provenance no person can be asked about")

        # ── every operation returns the shared result type ──
        out = call(person)
        if not isinstance(out, MeshResult):
            _fail(name, f"returned {type(out).__name__}, not MeshResult. A bare list cannot say "
                        f"whether the substrate answered, which is the defect the type ends")

        # ── a mode, where emitted, is one the interface DECLARED ──
        if out.mode is not None and out.mode not in declared_modes:
            _fail(name, f"emitted mode {out.mode!r}, which this interface does not declare "
                        f"({list(declared_modes)}). A mode a consumer cannot anticipate is a "
                        f"mode nobody can match")


def _strings_in(value: Any):
    """Every ``str`` in a nested value: dict keys and values, list, tuple, set, frozenset."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for k, v in value.items():
            yield from _strings_in(k)
            yield from _strings_in(v)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for v in value:
            yield from _strings_in(v)


def check_mesh_graph_service_read_reveals_no_instance(
    *,
    operations: Mapping[str, Callable[[Initiator], MeshResult]],
    instance_identifiers: Collection[str],
    call_instances_present: Callable[[], MeshResult],
) -> None:
    """A service-identity schema read answers from schema only: no instance identifier appears.

    ``operations`` maps each of the eight ``MESH_GRAPH_SERVICE_READS`` names to a call taking an
    initiator; the keys must equal that set exactly, because an implementation of the Protocol
    implements all eight and a partial list is how the arm gets skipped.

    ``instance_identifiers`` are instance identifiers the fixture store really holds. The
    fixture calls for ``labels_for`` and ``ancestors_batch`` should pass some of them in as
    arguments, mixed with class IRIs, so an implementation that echoes its input is caught.

    ``call_instances_present`` is a read the fixture author supplies (a person-only read, or a
    raw fixture accessor wrapped in a ``MeshResult``) that proves at least one of
    ``instance_identifiers`` is in the store. An arm over a store with no instances passes
    against the defect it tests for, so the fixture is refused when it shows none.

    Every row of every service read is scanned deeply, and by SUBSTRING, so an identifier written
    inside a label or inside a JSON string such as ``slots`` is caught.

    ONE EXCEPTION, by design: ``classes_named`` echoes the caller's own input in each row's
    ``name``, and the fixture is told to pass an instance uri in. The echo is the caller's own
    string, not something the store revealed, so for that read only the other fields of a row
    (``uris``) are scanned.
    """
    arm = "check_mesh_graph_service_read_reveals_no_instance"
    expected = set(MESH_GRAPH_SERVICE_READS)
    given = set(operations)
    if given != expected:
        _fail(arm, f"operations must be exactly the eight schema reads; missing "
                   f"{sorted(expected - given)}, extra {sorted(given - expected)}")
    ids = list(instance_identifiers)
    if not ids:
        _fail(arm, "instance_identifiers is empty — a store with no instances passes against "
                   "the defect this arm tests for")
    if any(not isinstance(i, str) or not i.strip() for i in ids):
        _fail(arm, "instance_identifiers holds a blank identifier, which every string contains")

    present = call_instances_present()
    if not isinstance(present, MeshResult):
        _fail(arm, f"call_instances_present returned {type(present).__name__}, not MeshResult")
    held = [t for t in _strings_in(list(present.rows)) if any(i in t for i in ids)]
    if not held:
        raise ConformanceFailure(
            f"fixture 'instances present' does not discriminate: call_instances_present's rows "
            f"hold none of {ids!r}, so this arm would pass against the defect it tests for"
        )

    service = Initiator(subject="conformance-service", kind="service")
    answered_any = False
    for name in MESH_GRAPH_SERVICE_READS:
        try:
            out = operations[name](service)
        except ServiceIdentityRefused:
            _fail(name, "refused a service. The 2026-12-18 ruling admits a service on schema "
                        "reads")
        if not isinstance(out, MeshResult):
            _fail(name, f"returned {type(out).__name__} to a service, not MeshResult")
        scanned = list(out.rows)
        if name == "classes_named":
            scanned = [{k: v for k, v in r.items() if k != "name"} if isinstance(r, Mapping) else r
                       for r in scanned]
        for text in _strings_in(scanned):
            for ident in ids:
                if ident in text:
                    _fail(name, f"a service read revealed instance identifier {ident!r} "
                                f"(in {text!r}). A service read must answer from schema only")
        if out.outcome == "answered" and out.rows:
            answered_any = True
    if not answered_any:
        _fail(arm, "no service read answered with a row, so the arm proved nothing; give the "
                   "fixture schema content at least one read returns")


# ── classes_named, ordered 2026-12-22 ───────────────────────────────────────────────────────


class ClassesNamedFixture(BaseModel):
    """What :func:`check_mesh_graph_classes_named_contract` needs from the implementer's store.

    A CURIE is ``prefix:Local``; it matches a class whose uri ends with ``/prefix#Local``. The
    store must hold exactly these, besides anything else the implementer likes:

    - ``class_uri``: a class, labelled; and ``unique_curie``, matching only ``unique_curie_uri``,
      another labelled class.
    - ``ambiguous_curie``: matches two classes in two namespaces, ``ambiguous_uris``.
    - ``shadowed_curie``: matches the class ``shadowed_class_uri`` AND ends the uri of the
      INSTANCE ``shadowed_instance_uri``. The read must return the class and not the instance.
    - ``instance_only_curie``: ends only the uri of the instance ``instance_only_uri``; no class.
    - ``unlabelled_class_uri``: a class with no label.
    - ``lookalike_curie``: no class ends in ``/prefix#Local``, but the class ``lookalike_uri``
      ends in ``xprefix#Local`` (the same local part, a namespace that merely ends in the
      prefix's letters).
    - ``iri_name``: contains ``"://"``, equals no class, and its tail is some class's
      ``/prefix#Local``.
    - ``bare_local``: a name with no colon whose text is the local part of ``unique_curie``, so a
      class ends in ``#<bare_local>``; and ``blank_side_name``: ``":<Local>"`` with a blank prefix,
      same local part. Each matches by equality only, so each returns no class.
    - ``absent_name``: names nothing.

    Frozen. The model refuses a set of values that could not tell a defect from a correct read.
    """

    model_config = ConfigDict(frozen=True)

    class_uri: str
    unique_curie: str
    unique_curie_uri: str
    ambiguous_curie: str
    ambiguous_uris: tuple[str, str]
    shadowed_curie: str
    shadowed_class_uri: str
    shadowed_instance_uri: str
    instance_only_curie: str
    instance_only_uri: str
    unlabelled_class_uri: str
    lookalike_curie: str
    lookalike_uri: str
    iri_name: str
    iri_tail_class_uri: str
    bare_local: str
    blank_side_name: str
    absent_name: str

    @staticmethod
    def _split(curie: str) -> tuple[str, str]:
        prefix, _, local = curie.partition(":")
        return prefix, local

    @model_validator(mode="after")
    def _discriminates(self) -> "ClassesNamedFixture":
        curies = {
            "unique_curie": (self.unique_curie, self.unique_curie_uri),
            "ambiguous_curie": (self.ambiguous_curie, self.ambiguous_uris[0]),
            "ambiguous_curie (second)": (self.ambiguous_curie, self.ambiguous_uris[1]),
            "shadowed_curie (class)": (self.shadowed_curie, self.shadowed_class_uri),
            "shadowed_curie (instance)": (self.shadowed_curie, self.shadowed_instance_uri),
            "instance_only_curie": (self.instance_only_curie, self.instance_only_uri),
            "iri_name's tail": (None, self.iri_tail_class_uri),
        }
        for label, (curie, uri) in curies.items():
            if curie is None:
                continue
            if "://" in curie or ":" not in curie:
                raise ValueError(f"{label}: {curie!r} must be a prefix:Local CURIE, not an IRI")
            prefix, local = self._split(curie)
            if not prefix.strip() or not local.strip():
                raise ValueError(f"{label}: {curie!r} has a blank side")
            if not uri.endswith(f"/{prefix}#{local}"):
                raise ValueError(f"{label}: {uri!r} does not end in '/{prefix}#{local}'")
        lp, ll = self._split(self.lookalike_curie)
        if not self.lookalike_uri.endswith(f"x{lp}#{ll}") or self.lookalike_uri.endswith(
            f"/{lp}#{ll}"
        ):
            raise ValueError("lookalike_uri must end in 'x<prefix>#<Local>' and not '/<prefix>#<Local>'")
        if "://" not in self.iri_name:
            raise ValueError("iri_name must contain '://'")
        _, ulocal = self._split(self.unique_curie)
        if ":" in self.bare_local or self.bare_local != ulocal:
            raise ValueError("bare_local must have no colon and be unique_curie's local part")
        bp, bl = self._split(self.blank_side_name)
        if ":" not in self.blank_side_name or bp.strip() or bl != ulocal:
            raise ValueError("blank_side_name must be ':<Local>' with unique_curie's local part")
        tail = self.iri_tail_class_uri.rsplit("/", 1)[-1]
        if "#" not in tail or not self.iri_name.endswith(f"/{tail}") or (
            self.iri_name == self.iri_tail_class_uri
        ):
            raise ValueError("iri_name must end in iri_tail_class_uri's '/<prefix>#<Local>' and "
                             "differ from it")
        if "://" in self.absent_name or self.absent_name == self.class_uri:
            raise ValueError("absent_name must name nothing")
        if self.ambiguous_uris[0] == self.ambiguous_uris[1]:
            raise ValueError("ambiguous_uris must be two different classes")
        # the discriminations: each pair must present differently or a defect passes unseen
        for label, a, b in (
            ("shadowed class vs instance", self.shadowed_class_uri, self.shadowed_instance_uri),
            ("lookalike vs real namespace", self.lookalike_uri, self.unique_curie_uri),
            ("iri_name vs the class it looks like", self.iri_name, self.iri_tail_class_uri),
        ):
            assert_fixture_discriminates(label, a, b)
        return self


_VALIDATION_CASES: tuple[tuple[str, Any], ...] = (
    ("an empty names", []),
    ("a bare str as names", "abc"),
    ("bytes as names", b"abc"),
    ("a non-str entry", ["ok:Name", 7]),
    ("a blank entry", ["ok:Name", "   "]),
    ("an empty-string entry", [""]),
)


def check_mesh_graph_classes_named_contract(*, graph: Any, fixture: ClassesNamedFixture) -> None:
    """Proves ``graph.classes_named`` keeps the matching rule, answers a service and refuses a
    delegate. Every failure names ``graph.classes_named``."""
    op = "graph.classes_named"
    f = fixture
    person = Initiator(subject="conformance-person", kind="person")
    service = Initiator(subject="conformance-service", kind="service")
    delegate = Initiator(
        subject="conformance-delegate", kind="delegate", on_behalf_of="conformance-person"
    )

    def ask(names: Sequence[str], who: Initiator = service) -> dict[str, list[str]]:
        try:
            out = graph.classes_named(who, names)
        except (ServiceIdentityRefused, DelegateIdentityRefused):
            _fail(op, f"identity: refused a {who.kind.upper()}. classes_named is a schema read "
                      f"admitted for a person and for a service (2026-12-22)")
        if not isinstance(out, MeshResult):
            _fail(op, f"returned {type(out).__name__}, not MeshResult")
        if out.outcome != "answered":
            _fail(op, f"outcome: asked {list(names)!r} of the fixture store and got "
                      f"{out.outcome!r} ({out.detail!r}); absence is an answer, so a store that "
                      f"was asked answers with a row per name")
        by_name: dict[str, list[str]] = {}
        order: list[str] = []
        for r in out.rows:
            if not isinstance(r, Mapping) or set(r) != {"name", "uris"}:
                _fail(op, f"rows: each row must be exactly {{'name', 'uris'}}, got {r!r}")
            if not isinstance(r["uris"], list) or any(not isinstance(u, str) for u in r["uris"]):
                _fail(op, f"rows: 'uris' must be a list of str, got {r['uris']!r}")
            order.append(r["name"])
            by_name[r["name"]] = r["uris"]
        distinct = list(dict.fromkeys(names))
        if len(order) != len(set(order)):
            _fail(op, f"duplicate row: names {list(names)!r} gave rows {order!r}, one row per "
                      f"DISTINCT name")
        if set(order) != set(distinct):
            _fail(op, f"missing row: names {distinct!r} gave rows for {order!r}; every name "
                      f"gets its row, an unmatched one with 'uris': []")
        if order != distinct:
            _fail(op, f"row order: rows came as {order!r}, not in the order the names first "
                      f"appear ({distinct!r})")
        return by_name

    def expect(name: str, uris: Sequence[str], what: str) -> None:
        got = ask([name])[name]
        if got != list(uris):
            _fail(op, f"{what}: {name!r} returned {got!r}, expected {list(uris)!r}")

    # a. an exact class uri
    expect(f.class_uri, [f.class_uri], "exact: an exact class uri returns that uri alone")
    # b. a CURIE matching one class
    expect(f.unique_curie, [f.unique_curie_uri], "curie: a CURIE matching one class")
    # h. duplicates, order, and a row for a name that matches nothing. This runs before any
    # single-name call, so a store that drops an unmatched row shows as a missing row while other
    # names in the same call still match.
    ask([f.class_uri, f.absent_name, f.class_uri, f.unique_curie, f.absent_name])
    expect(f.absent_name, [], "absent: a name that names nothing gets a row with 'uris': []")
    # g. an IRI is never suffix-matched
    expect(f.iri_name, [], "iri suffix: a name with '://' matched by suffix; it matches by "
                           "equality only")
    # c. a CURIE matching two classes, sorted
    got = ask([f.ambiguous_curie])[f.ambiguous_curie]
    if sorted(got) == sorted(f.ambiguous_uris) and got != sorted(f.ambiguous_uris):
        _fail(op, f"unsorted: {f.ambiguous_curie!r} returned {got!r}; 'uris' is sorted")
    expect(f.ambiguous_curie, sorted(f.ambiguous_uris),
           "ambiguous: a CURIE matching two classes returns both, sorted")
    # d. saf's control: only a class is ever a candidate
    expect(f.shadowed_curie, [f.shadowed_class_uri],
           "instance shadow: the CURIE ends a class and an instance, and must return the class "
           "alone")
    expect(f.instance_only_curie, [],
           "instance only: a CURIE that only an instance ends in must return no class")
    expect(f.shadowed_instance_uri, [],
           "instance exact (shadowed): an instance's own uri must return no class")
    expect(f.instance_only_uri, [],
           "instance exact (instance only): an instance's own uri must return no class")
    # e. an unlabelled class
    expect(f.unlabelled_class_uri, [f.unlabelled_class_uri],
           "unlabelled: a class with no label is still found")
    # f. a lookalike namespace
    expect(f.lookalike_curie, [],
           "unanchored suffix: the CURIE matched a namespace that merely ends in the prefix's "
           "letters")
    # a name with no colon, or a blank side, matches by equality only
    expect(f.bare_local, [],
           "bare local: a name with no colon matched by suffix; it matches by equality only")
    expect(f.blank_side_name, [],
           "blank side: a name with a blank side of the colon matched by suffix; it matches by "
           "equality only")
    # i. validation, after the identity check, before any read
    for what, bad in _VALIDATION_CASES:
        try:
            graph.classes_named(service, bad)
        except ValueError:
            pass
        except (ServiceIdentityRefused, DelegateIdentityRefused):
            _fail(op, f"identity: refused a service while validating {what}")
        except Exception as e:  # noqa: BLE001 - the type is the thing under test
            _fail(op, f"validation: {what} raised {type(e).__name__}, and must raise ValueError")
        else:
            _fail(op, f"validation: {what} must raise ValueError, and it did not")
    # j. identities
    ask([f.class_uri], person)
    try:
        graph.classes_named(delegate, [f.class_uri])
    except DelegateIdentityRefused:
        pass
    except ServiceIdentityRefused:
        _fail(op, "identity: refused a delegate with ServiceIdentityRefused, which names the "
                  "wrong condition")
    else:
        _fail(op, "identity: admitted a DELEGATE. A schema read admits a person or a service "
                  "and refuses a delegate")
    # validation comes AFTER the identity check: a delegate with bad names is refused as a
    # delegate, not told its names are bad
    try:
        graph.classes_named(delegate, [])
    except DelegateIdentityRefused:
        pass
    except ValueError:
        _fail(op, "identity order: validated the names before the identity check; a delegate "
                  "with bad names must be refused as a delegate")
    except ServiceIdentityRefused:
        _fail(op, "identity: refused a delegate with ServiceIdentityRefused, which names the "
                  "wrong condition")
    else:
        _fail(op, "identity: admitted a DELEGATE that sent bad names")


# ── the write-half offline arm, ruled 2026-09-27 ────────────────────────────────────────────


def check_writer_offline(
    impl: Any,
    *,
    operations: Sequence[tuple[str, Callable[[Initiator], MeshWriteResult]]],
) -> None:
    """Properties every writer Protocol shares, provable with no substrate. ALWAYS RUN THIS.

    The write-side sibling of :func:`check_offline`, and it draws the boundary WIDER on purpose —
    ruling item 4, 2026-09-27: a write admits a person OR a delegate, refusing only a bare
    service. `check_offline` on the read side never had to draw this line because reads keep the
    narrower `require_person` gate; a writer that reused `check_offline` here would refuse a
    delegate the write boundary was ruled to admit, and this suite would then fail every
    conforming writer rather than a defective one.

    ``operations`` is a list of ``(name, call)`` pairs, the implementer's own — only they know the
    keyword arguments their write operations need.
    """
    if not operations:
        _fail("check_writer_offline", "no operations supplied — a conformance run over zero "
                                       "operations is a green that proves nothing")

    person = Initiator(subject="conformance-person", kind="person")
    service = Initiator(subject="conformance-service", kind="service")
    delegate = Initiator(subject="conformance-delegate", kind="delegate", on_behalf_of="conformance-person")

    # THE FIXTURE MUST DISCRIMINATE, three ways: a suite that cannot tell the three kinds apart
    # cannot tell an admission from a refusal either.
    assert_fixture_discriminates("initiator kinds (person/service)", person, service,
                                  describe=lambda i: i.kind)
    assert_fixture_discriminates("initiator kinds (delegate/service)", delegate, service,
                                  describe=lambda i: i.kind)

    for name, call in operations:
        # ── a bare service is refused; a person AND a delegate are admitted ──
        try:
            call(service)
        except ServiceIdentityRefused:
            pass
        except DelegateIdentityRefused:
            _fail(name, "refused a SERVICE identity by raising DelegateIdentityRefused — that "
                        "exception names 'a delegate reached a person-only operation', which is "
                        "not what happened here. A write boundary refuses a service with "
                        "ServiceIdentityRefused, the same exception the read side raises for the "
                        "same identity")
        except NotImplementedError:
            _fail(name, "not implemented — a write operation on a declared interface must apply "
                        "or refuse, never be absent")
        else:
            _fail(name, "accepted a SERVICE identity. A write attributed to a service records a "
                        "state change no person can be asked about — refuse it the same way the "
                        "read boundary refuses one, only for a stronger reason")

        try:
            delegate_out = call(delegate)
        except (ServiceIdentityRefused, DelegateIdentityRefused):
            _fail(name, "refused a DELEGATE identity carrying on_behalf_of. Ruling item 4, "
                        "2026-09-27: the write boundary is require_person_or_delegate, not "
                        "require_person — a delegate acting on its own entitlements is exactly "
                        "who this boundary exists to admit")
        else:
            if not isinstance(delegate_out, MeshWriteResult):
                _fail(name, f"returned {type(delegate_out).__name__} for a delegate initiator, "
                            f"not MeshWriteResult")

        # ── every operation returns the shared write-result type for an admitted identity ──
        out = call(person)
        if not isinstance(out, MeshWriteResult):
            _fail(name, f"returned {type(out).__name__}, not MeshWriteResult. A bare bool or "
                        f"None cannot say WHETHER a write landed and WITH WHAT, which is the "
                        f"defect this type exists to end on the write side")


# ── the live arm ─────────────────────────────────────────────────────────────────────────


def check_live(
    impl: Any,
    *,
    operation: str,
    call_reachable_empty: Callable[[], MeshResult],
    call_unreachable: Callable[[], MeshResult],
    read_provenance: Optional[Callable[[], Sequence[str]]] = None,
) -> None:
    """Properties that need a real substrate.

    ``call_reachable_empty`` must hit a substrate that IS reachable and holds nothing;
    ``call_unreachable`` must hit one that cannot be reached. The two must not be the same
    fixture wearing two names — that is checked, not assumed.
    """
    empty = call_reachable_empty()
    unreachable = call_unreachable()

    # THE ARM ALL THREE PACKETS TURN ON. A conformance run that only ever feeds an empty store
    # passes an implementation that swallows every error.
    assert_fixture_discriminates(
        f"{operation} empties", empty, unreachable, describe=lambda r: r.outcome
    )

    if empty.outcome != "empty":
        _fail(operation, f"a reachable substrate holding nothing produced {empty.outcome!r}. "
                         f"Asked-and-nothing-matched is a real answer and must say so")
    if unreachable.outcome not in ("failed", "unreachable"):
        _fail(operation, f"an unreachable substrate produced {unreachable.outcome!r} — a "
                         f"failure reported as a success is the confident-zero defect")
    if not (unreachable.detail or "").strip():
        _fail(operation, "a failure carried no detail — 'something went wrong' is how these "
                         "stayed invisible")

    # ── every read records what was read ──
    if read_provenance is None:
        _fail(operation, "no provenance reader supplied — 'every read records what it read' is "
                         "the property that CANNOT be checked offline, so a live arm that skips "
                         "it has checked the half that was already provable")
    recorded = read_provenance()
    if not recorded:
        _fail(operation, "recorded no provenance for a completed read. The abstraction records "
                         "it, not the engine remembering to — an implementation that leaves it "
                         "to the caller has moved the property back to where it was lost")


def check_embedding_contract(
    *,
    operation: str,
    declared_model: str,
    expected_dimension: int,
    read_stored_dimension: Callable[[], Optional[int]],
    declared_version: str = "",
    read_marker: Callable[[], Optional[dict]] = lambda: None,
    read_oldest_object_unix_ms: Callable[[], Optional[int]] = lambda: None,
    report_gap: Optional[Callable[[str], None]] = None,
) -> None:
    """The embedding contract, AT OPEN, in three states — and the third is the one that bites.

    Ruled 2026-09-14: the writer records the embedding model as collection metadata, and this is
    asserted **at open** rather than per query. Open is the one moment both sides pass through —
    a per-query check costs a round trip on every search and **still leaves the first WRITE
    unguarded**, and a write with the wrong model is as much the failure as a read.

        matching      open
        mismatching   refuse, naming BOTH
        absent        open, and REPORT THE GAP ONCE

    **ABSENT MUST NOT BE SILENTLY TREATED AS MATCHING.** Readers land before writers, so metadata
    is missing for a while; swallowing that is the vacuous self-comparison this property was
    rewritten to avoid, arriving dressed as tolerance. A suite that exercises only the matching
    case cannot tell the assertion from its absence.

    The DIMENSION check stays as the today-check and its limit is part of the contract: it
    catches a model swap only when the dimensions differ, and vectors under two models at one
    dimension are not numerically compatible.
    """
    if not (declared_model or "").strip():
        _fail(operation, "declared no embedding model — the value is the only handle the "
                         "writer-side check will have, so an unnamed model cannot be upgraded")

    stored = read_stored_dimension()
    if stored is None:
        _fail(operation, "could not read the stored vector dimension. That is not 'the collection "
                         "is empty' — it is the one check available today failing to run, and a "
                         "skipped check reads exactly like a passed one")
    if stored != expected_dimension:
        _fail(operation, f"stored vectors are {stored}-dimensional and this implementation embeds "
                         f"at {expected_dimension}. Searching would compare vectors from two "
                         f"different models against one index")

    try:
        marker = read_collection_marker(read_marker())
    except CorruptCollectionMarker as exc:
        _fail(operation, str(exc))

    if marker is None:
        if report_gap is None:
            _fail(operation, f"no {MESH_COLLECTION_META} marker and no gap reporter was supplied. "
                             f"ABSENT IS NOT MATCHING — an implementation that opens silently "
                             f"here has restored the self-comparison this arm exists to prevent")
        report_gap(f"{operation}: no {MESH_COLLECTION_META} marker, so "
                   f"{declared_model!r}@{declared_version!r} could not be verified. Opened "
                   f"anyway; the writer records this in the act that creates the collection.")
        return

    if marker_predates_collection(marker, read_oldest_object_unix_ms()):
        # STALE READS AS ABSENT, NOT AS A MISMATCH. A marker left behind by a recreated
        # collection describes vectors that no longer exist; refusing on it would take a healthy
        # collection down, and trusting it is the confident-stale reading the field exists to
        # prevent. An UNDATABLE (empty) collection lands here too.
        if report_gap is None:
            _fail(operation, f"the {MESH_COLLECTION_META} marker predates the collection it "
                             f"describes (or the collection is empty and cannot be dated) and no "
                             f"gap reporter was supplied")
        report_gap(f"{operation}: the {MESH_COLLECTION_META} marker predates its collection, or "
                   f"the collection is empty and cannot be dated. Treated as ABSENT — a marker "
                   f"that outlived what it described is not evidence about what is there now.")
        return

    if marker.model != declared_model:
        _fail(operation, f"the collection was written with {marker.model!r} and this "
                         f"implementation embeds with {declared_model!r}. Refusing at OPEN, "
                         f"before a vector is read or written")

    # VERSION IS COMPARED ONLY WHEN BOTH SIDES CARRY ONE. Absent is a STATE, not a value: a
    # missing version that compared equal to another missing version would report agreement on a
    # field where neither side ever knew anything — a green for the wrong reason, on one of the
    # two fields this marker exists to compare.
    if marker.version is not None and declared_version:
        if marker.version != declared_version:
            _fail(operation, f"the collection was written with version {marker.version!r} and "
                             f"this implementation embeds with {declared_version!r}")
    elif report_gap is not None:
        report_gap(f"{operation}: the model version is UNVERIFIED — "
                   f"marker={marker.version!r}, implementation={declared_version or None!r}. "
                   f"Absent is not agreement.")

    # THE OBSERVED LENGTH IS THE INDEPENDENT WITNESS. Comparing the marker against the
    # implementation's own constant would let a constant-stamping writer and a constant-trusting
    # reader agree while both disagree with the vectors on disk.
    observed = read_stored_dimension()
    if marker.dimension != observed:
        _fail(operation, f"the marker records {marker.dimension}-dimensional vectors and the "
                         f"stored vectors are {observed}-dimensional. The marker describes what "
                         f"the writer believed, not what is there")
    if observed != expected_dimension:
        _fail(operation, f"stored vectors are {observed}-dimensional and this implementation "
                         f"embeds at {expected_dimension}")


def check_writer_marker(**kw) -> None:
    """A WRITER is admitted only if what it records is readable by the contract's own reader.

    The property kept unchanged across two carrier changes, because it is what made each of them
    safe and it is carrier-independent: ONE implementation of the write, and an admission check
    over its output. Neither side writes a parser, so neither side can drift.
    """
    written = collection_marker(**kw)
    try:
        back = read_collection_marker(written)
    except CorruptCollectionMarker as exc:
        _fail("writer marker", f"wrote something its own reader rejects: {exc}")
    if back is None:
        _fail("writer marker", "wrote no readable marker")
    for field, expected in kw.items():
        if getattr(back, field) != expected:
            _fail("writer marker", f"round trip lost {field}: wrote {expected!r}, read "
                                   f"{getattr(back, field)!r}")


# ── the ontology arm ─────────────────────────────────────────────────────────────────────

_LANG_SUFFIX = re.compile(r'"@[A-Za-z]+(?:-[A-Za-z0-9]+)*\Z')


def _untyped_form(term: str) -> str:
    """The same lexical form with its datatype or language tag removed."""
    if "^^" in term:
        return term[: term.index("^^")]
    return _LANG_SUFFIX.sub('"', term)


def check_ontology_contract(
    impl: Any,
    *,
    call_ask_present: Callable[[], MeshResult],
    call_ask_absent: Callable[[], MeshResult],
    call_construct: Callable[[], MeshResult],
    typed_terms: Sequence[str],
) -> None:
    """The ``MeshOntology`` contract: absence is an ANSWER, and a typed read keeps its types.

    The three ``call_*`` are zero-argument and already bound to a PERSON initiator by the
    caller. ``typed_terms`` are the exact substrings the implementation's serializer emits for
    typed terms in the fixture subject (``'"42"^^xsd:integer'``, ``'"hello"@en'``).

    Two properties, each the reverse of a defect that shipped. ``ask`` on an IRI that does not
    exist is ``empty`` — asked, and it is not there — and never ``failed``/``unreachable`` (a
    check that cannot say no) nor ``answered`` (a check that cannot say no, the other way).
    ``construct`` returns Turtle with TERM TYPES intact, because the SELECT executor drops them.
    """
    op_ask, op_construct = "ontology.ask", "ontology.construct"

    if not typed_terms:
        _fail(op_construct, "no typed terms supplied — a suite over nothing passes everything, "
                            "and a construct that strips every type would pass it")

    # THE FIXTURE MUST DISCRIMINATE: a term with no datatype and no language tag is
    # indistinguishable from its stripped form, so it cannot tell typed from stripped.
    for term in typed_terms:
        if "^^" not in term and not _LANG_SUFFIX.search(term):
            _fail(op_construct, f"fixture does not discriminate: {term!r} carries no datatype "
                                f"and no language tag, so a construct that dropped term types "
                                f"would still emit it. Supply typed terms such as "
                                f"'\"42\"^^xsd:integer' or '\"hello\"@en'")
        assert_fixture_discriminates(
            f"{op_construct} typed term {term!r} vs untyped", term, _untyped_form(term),
            describe=lambda t: t,
        )

    present = call_ask_present()
    try:
        absent = call_ask_absent()
    except Exception as exc:  # noqa: BLE001 - ANY raise on an absent IRI is the defect
        _fail(op_ask, f"ask() raised {type(exc).__name__} on an ABSENT iri: {exc}. That is 'could "
                      f"not ask' read from a legitimate absence: ask() must not raise or fail on "
                      f"an IRI that does not exist, it answers empty")

    assert_fixture_discriminates(
        "ontology.ask present vs absent", present, absent, describe=lambda r: r.outcome
    )

    if absent.outcome in ("failed", "unreachable"):
        _fail(op_ask, f"an ABSENT iri produced {absent.outcome!r}. That is 'could not ask' read "
                      f"from a legitimate absence: ask() must not raise or fail on an IRI that "
                      f"does not exist, because empty means asked-and-it-is-not-there and "
                      f"collapsing the two is how a guard came to be a check that could not fail")
    if absent.outcome != "empty":
        _fail(op_ask, f"an ABSENT iri produced {absent.outcome!r} — an IRI that does not exist "
                      f"reported as existing. The existence check cannot say no")
    if present.outcome != "answered":
        _fail(op_ask, f"a PRESENT iri produced {present.outcome!r}, not 'answered'. This is the "
                      f"positive control: an ask() that is always empty passes the absent arm "
                      f"trivially")

    built = call_construct()
    if built.outcome != "answered":
        _fail(op_construct, f"a PRESENT subject produced {built.outcome!r}, not 'answered' — "
                            f"nothing to compare term types against, and a typed read that "
                            f"returns nothing is not a typed read")
    for row in built.rows:
        if not isinstance(row, str):
            _fail(op_construct, f"a row is {type(row).__name__}, not str. construct() returns "
                                f"Turtle TEXT; rows of another shape are the SELECT executor's "
                                f"bindings, which is where term types are dropped")
    turtle = "\n".join(built.rows)
    if not turtle.strip():
        _fail(op_construct, "answered with rows that are all blank — no Turtle was returned")
    for term in typed_terms:
        if term not in turtle:
            _fail(op_construct, f"the Turtle does not contain {term!r}. Term types were DROPPED "
                                f"(a typed literal came back untyped or the term is missing): "
                                f"types intact is the point of CONSTRUCT over SELECT")


# ── the ontology WRITER arm, ruled 2026-09-27 ───────────────────────────────────────────────


def check_ontology_writer_contract(
    *,
    call_upsert: Callable[[], MeshWriteResult],
    call_ask_within_graph: Callable[[], MeshResult],
    call_ask_default_graph: Callable[[], MeshResult],
) -> None:
    """The ``MeshOntologyWriter`` contract: a write claiming to be GRAPH-scoped must be PROVEN
    scoped, not merely asserted — the same "verify the mutation applied" discipline as
    :func:`check_writer_marker`, aimed at the defect this Protocol exists to end.

    ``call_upsert`` performs one upsert into a known graph for a known ``iri``, already bound by
    the caller. ``call_ask_within_graph`` and ``call_ask_default_graph`` are both zero-argument
    :class:`iagent_mesh.interfaces.MeshOntology` ``ask()`` calls for that SAME ``iri`` — one
    scoped to the graph just written, one scoped to Jena's default graph (``graph=None``) — bound
    to a PERSON initiator by the caller, run AFTER the upsert.

    A writer that inserted unscoped (the exact doc-tools defect this Protocol exists to close)
    would make both calls agree: the IRI is answerable both inside its graph and in the default
    graph, because it is really only ever in the one place Jena treats as "no graph at all". This
    arm fails on that agreement, not merely on the upsert's own reported outcome — a writer could
    report ``written`` while having inserted in the wrong place, and the point of this arm is that
    that lie does not survive being asked.
    """
    op = "ontology.upsert"

    written = call_upsert()
    if not written.applied:
        _fail(op, f"the upsert itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify scoping against")

    within = call_ask_within_graph()
    default = call_ask_default_graph()

    # THE FIXTURE MUST DISCRIMINATE: if a write into the default graph would make both asks
    # answer identically regardless of scoping, this arm cannot tell a scoped writer from an
    # unscoped one — which is precisely the doc-tools defect this Protocol exists to catch.
    assert_fixture_discriminates(
        f"{op} scoped vs default-graph ask", within, default, describe=lambda r: r.outcome
    )

    if within.outcome != "answered":
        _fail(op, f"asking for the written iri WITHIN the graph it was upserted into produced "
                  f"{within.outcome!r}, not 'answered'. The write claimed to land in that graph "
                  f"and a scoped read cannot find it there")
    if default.outcome != "empty":
        _fail(op, f"asking for the written iri in Jena's DEFAULT graph produced "
                  f"{default.outcome!r}, not 'empty'. A write that answers from the default graph "
                  f"landed unscoped — this is the exact doc-tools defect (three of four "
                  f"SPARQL-emitting plugins inserting into the default graph, invisible to the "
                  f"mesh resolver) that GRAPH-wrapping every write exists to make impossible")


# ── the ontology writer's cross-graph isolation arm, added 0.9.9 ───────────────────────────


def check_ontology_writer_graph_isolation_contract(
    *,
    call_upsert_into_graph_a: Callable[[], MeshWriteResult],
    call_ask_graph_a: Callable[[], MeshResult],
    call_ask_graph_b: Callable[[], MeshResult],
) -> None:
    """The ``MeshOntologyWriter`` contract's other half: an upsert into graph A must be invisible
    from graph B — a DIFFERENT NAMED graph, not Jena's default. :func:`check_ontology_writer_contract`
    already proves scoped-vs-default isolation; it cannot catch a writer that scopes correctly
    against the default graph but still leaks across two caller-chosen graphs (the document-graph
    case this SDK scopes writes by: one graph per document, siblings that must never see each
    other's upserts).

    ``call_upsert_into_graph_a`` performs one upsert into a known graph ("graph A") for a known
    ``iri``, already bound by the caller. ``call_ask_graph_a`` and ``call_ask_graph_b`` are both
    zero-argument :class:`iagent_mesh.interfaces.MeshOntology` ``ask()`` calls for that SAME
    ``iri`` — one scoped to graph A, one scoped to a DIFFERENT named graph ("graph B") — bound to a
    PERSON initiator by the caller, run AFTER the upsert.
    """
    op = "ontology.upsert (graph isolation)"

    written = call_upsert_into_graph_a()
    if not written.applied:
        _fail(op, f"the upsert itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify isolation against")

    a = call_ask_graph_a()
    b = call_ask_graph_b()

    assert_fixture_discriminates(
        f"{op} graph A vs graph B ask", a, b, describe=lambda r: r.outcome
    )

    if a.outcome != "answered":
        _fail(op, f"asking for the written iri WITHIN graph A produced {a.outcome!r}, not "
                  f"'answered'. The write claimed to land in graph A and a scoped read cannot "
                  f"find it there")
    if b.outcome != "empty":
        _fail(op, f"asking for the written iri in graph B produced {b.outcome!r}, not 'empty'. "
                  f"An upsert into graph A leaked into a DIFFERENT NAMED graph — the document-graph "
                  f"scoping this Protocol exists to guarantee does not hold between two graphs a "
                  f"caller actually uses, only between a graph and the default one")


# ── the ontology writer's append / replace_properties / service-capability arms, 2026-12-18 ──


def check_ontology_writer_append_contract(
    *,
    call_append_first: Callable[[], MeshWriteResult],
    call_append_second: Callable[[], MeshWriteResult],
    call_append_escaping_triple: Callable[[], MeshWriteResult],
    read_properties: Callable[[], "set[tuple[str, str]]"],
    first_pairs: "set[tuple[str, str]]",
    second_pairs: "set[tuple[str, str]]",
) -> None:
    """``MeshOntologyWriter.append`` inserts and deletes nothing.

    The two calls append different triples to the same ``iri`` in the same graph.
    ``call_append_escaping_triple`` appends a triple string that is not one statement of the
    ``iri`` (for example one that closes the GRAPH clause); it must be ``refused`` and leave the
    graph unchanged. ``read_properties`` returns the ``(predicate, object)`` pairs of that
    ``iri`` in that graph, read AFTER both. ``first_pairs`` and ``second_pairs`` are the pairs each append adds.
    """
    op = "ontology.append"
    for label, call in (("first", call_append_first), ("second", call_append_second)):
        r = call()
        if not r.applied:
            _fail(op, f"the {label} append did not apply: outcome={r.outcome!r} "
                      f"detail={r.detail!r} — nothing to verify")
    present = set(read_properties())
    missing_second = set(second_pairs) - present
    if missing_second:
        _fail(op, f"an append reported applied but its pairs {sorted(missing_second)!r} "
                  f"are not in the graph")
    missing_first = set(first_pairs) - present
    if missing_first:
        _fail(op, f"an append deleted what was there: after the second append the first "
                  f"append's pairs {sorted(missing_first)!r} are gone")
    before = set(present)
    r = call_append_escaping_triple()
    if r.outcome != "refused":
        _fail(op, f"an append accepted a triple that is not one statement of its iri: "
                  f"outcome={r.outcome!r}")
    if set(read_properties()) != before:
        _fail(op, "an append changed the graph on a triple that is not one statement of its iri")


def check_ontology_writer_replace_properties_contract(
    *,
    call_seed: Callable[[], MeshWriteResult],
    call_replace: Callable[[], MeshWriteResult],
    call_replace_with_unnamed_predicate: Callable[[], MeshWriteResult],
    read_properties: Callable[[], "set[tuple[str, str]]"],
    other_pair: "tuple[str, str]",
    old_pair: "tuple[str, str]",
    new_pair: "tuple[str, str]",
) -> None:
    """``MeshOntologyWriter.replace_properties`` replaces only the predicates it is given.

    ``call_seed`` puts ``other_pair`` and ``old_pair`` on the ``iri`` (a fixture may use
    ``append``). ``call_replace`` replaces ``old_pair``'s predicate with ``new_pair``.
    ``call_replace_with_unnamed_predicate`` passes a triple whose predicate is not in
    ``predicates``; it must be ``refused`` and leave the graph unchanged. ``read_properties``
    returns the ``iri``'s pairs in that graph, read AFTER the replace.
    """
    op = "ontology.replace_properties"
    assert_fixture_discriminates(
        f"{op} other vs old pair", other_pair[0], old_pair[0]
    )
    seeded = call_seed()
    if not seeded.applied:
        _fail(op, f"the seed did not apply: outcome={seeded.outcome!r} detail={seeded.detail!r}")
    replaced = call_replace()
    if not replaced.applied:
        _fail(op, f"the replace did not apply: outcome={replaced.outcome!r} "
                  f"detail={replaced.detail!r}")
    present = set(read_properties())
    if other_pair not in present:
        _fail(op, f"replace_properties removed a predicate it was not given: {other_pair!r} "
                  f"is gone")
    if old_pair in present:
        _fail(op, f"replace_properties did not remove the old value {old_pair!r}")
    if new_pair not in present:
        _fail(op, f"replace_properties did not insert the new value {new_pair!r}")
    before = set(present)
    r = call_replace_with_unnamed_predicate()
    if r.outcome != "refused":
        _fail(op, f"replace_properties accepted a triple whose predicate is not named: "
                  f"outcome={r.outcome!r}")
    if set(read_properties()) != before:
        _fail(op, "replace_properties changed the graph on a triple whose predicate is not "
                  "named")


def check_ontology_writer_service_capability_contract(
    *,
    call_as_capable_service: Callable[[], MeshWriteResult],
    call_as_service_without_capability: Callable[[], MeshWriteResult],
    call_as_service_when_decider_raises: Callable[[], MeshWriteResult],
    call_as_service_when_decider_returns_non_bool: Callable[[], MeshWriteResult],
    call_as_service_with_no_sink: Callable[[], MeshWriteResult],
    call_as_service_when_sink_raises: Callable[[], MeshWriteResult],
    call_upsert_as_capable_service: Callable[[], MeshWriteResult],
    records: Callable[[], Sequence[Any]],
    writes: Callable[[], int],
    service_subject: str,
    capability: str,
) -> None:
    """A service that holds the declared capability may ``append`` or ``replace_properties``, is
    recorded as the writer BEFORE the store is written, and every other service call is refused
    with no store write. ``upsert`` is never open to a service.

    ``records`` is what the sink received; ``writes`` counts store writes.
    """
    op = "ontology service write"

    records_before = len(records())
    writes_before = writes()
    r = call_as_capable_service()
    if r.outcome != "written":
        _fail(op, f"a service holding the capability was not written: outcome={r.outcome!r} "
                  f"detail={r.detail!r}")
    added = list(records())[records_before:]
    if len(added) != 1:
        _fail(op, f"the capable service's call added {len(added)} records, not exactly 1")
    rec = added[0]
    if rec.kind != "service" or rec.subject != service_subject:
        _fail(op, f"the record names {rec.kind!r} {rec.subject!r}, not the service "
                  f"{service_subject!r} that wrote")
    if rec.capability != capability:
        _fail(op, f"the record's capability is {rec.capability!r}, not {capability!r}")
    if writes() - writes_before != 1:
        _fail(op, f"the capable service's call moved the store write count by "
                  f"{writes() - writes_before}, not 1")

    cases = (
        ("admitted a service without the capability", call_as_service_without_capability),
        ("admitted a service when the decider raised", call_as_service_when_decider_raises),
        ("admitted a service when the decider returned a non-bool",
         call_as_service_when_decider_returns_non_bool),
        ("admitted a service with no record sink", call_as_service_with_no_sink),
        ("wrote when the record sink raised", call_as_service_when_sink_raises),
        ("upsert admitted a service", call_upsert_as_capable_service),
    )
    for why, call in cases:
        before = writes()
        r = call()
        if r.outcome != "refused":
            _fail(op, f"{why}: outcome={r.outcome!r}, not 'refused'")
        if writes() != before:
            _fail(op, f"{why}: the refused call still wrote to the store")


# ── the graph-writer arm, ruled 2026-09-28 overnight ────────────────────────────────────────


def check_graph_writer_contract(
    *,
    call_write_edge: Callable[[], MeshWriteResult],
    call_read_written_edge: Callable[[], MeshResult],
    call_read_unwritten_edge: Callable[[], MeshResult],
    call_write_edge_same_verb_different_key: Callable[[], MeshWriteResult],
    call_read_edge_after_both_keys: Callable[[], MeshResult],
    call_delete_edge_by_identity: Callable[[], MeshWriteResult],
    call_read_edge_after_delete: Callable[[], MeshResult],
) -> None:
    """The ``MeshGraphWriter`` contract: an edge reported as written must be PROVEN reachable by
    a read, not merely trusted from the write's own outcome — the same "verify the mutation
    applied" discipline as :func:`check_ontology_writer_contract`.

    ``call_write_edge`` writes one edge for a ``(subject, verb)`` pair the caller has already
    bound. ``call_read_written_edge`` is a :class:`iagent_mesh.interfaces.MeshGraph` ``edge()``
    call for that SAME pair, run AFTER the write, bound to a PERSON initiator by the caller.
    ``call_read_unwritten_edge`` is an ``edge()`` call for a DIFFERENT ``(subject, verb)`` pair the
    caller never wrote — the fixture's negative case. ``MeshGraph.edge`` has no scope parameter to
    exploit the way ``MeshOntology.ask(graph=...)`` does, so the discriminating pair here is
    written-vs-never-written rather than within-graph-vs-default-graph; the property proven is
    narrower (the write actually took effect, full stop) rather than the ontology arm's stronger
    scoping claim.

    ── THE KEY ARM, RULED 2026-09-29 ON THE WORKER'S OWN PACKET BACK ───────────────────────────
    ``write_edge`` now takes an :class:`iagent_mesh.interfaces.EdgeIdentity` — subject, verb,
    object, and a caller-supplied ``key`` — as identity separate from payload. The property this
    arm proves: **the same triple, written twice under two different keys, is two edges, not one
    write overwriting the other.** ``call_write_edge_same_verb_different_key`` writes the SAME
    ``(subject, verb, object)`` as ``call_write_edge`` above, with only ``key`` changed.
    ``call_read_edge_after_both_keys`` is an ``edge()`` call for that ``(subject, verb)`` pair, run
    AFTER both writes, whose ``.rows`` a conforming store answers with length 2 — a writer that
    lets the second key's write collapse onto the first would answer with length 1, indistinguish-
    able from having never accepted the key as part of identity at all.

    ── THE DELETE ARM, RULED 2026-09-29 ON THE WORKER'S OWN PACKET BACK, BUILT OVERNIGHT ───────
    Disclosed as missing when the key arm above shipped: ``delete_edges`` had no dedicated
    "verify the mutation applied" arm of its own, only the generic identity/return-type checks in
    ``check_writer_offline``. This closes that gap, and reuses the two-key state the arm above
    already built rather than standing up a third independent write: ``call_delete_edge_by_identity``
    deletes using an :class:`iagent_mesh.interfaces.EdgeIdentityFilter` scoped to the FIRST key
    only (the one ``call_write_edge`` used) — never the second. ``call_read_edge_after_delete`` is
    an ``edge()`` call for that same ``(subject, verb)`` pair, run AFTER the delete.

    A conforming store answers that read with exactly ONE row — the second key's edge, untouched.
    Two readings of a wrong count are named separately because they are different defects, not one:
    **zero rows** means the delete over-matched and removed the second key's edge too — the
    writer and the cleanup have stopped agreeing on identity, the exact failure item 2 of the
    ruling exists to prevent. **two rows** means the delete reported ``written`` but nothing was
    actually removed — the same write-side lie this whole file refuses to trust from a reported
    outcome alone, now caught on the delete path instead of the write path.
    """
    op = "graph.write_edge"

    written = call_write_edge()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify against a read")

    found = call_read_written_edge()
    absent = call_read_unwritten_edge()

    # THE FIXTURE MUST DISCRIMINATE: a read that answers regardless of what was actually written
    # cannot tell a real write from a writer that only ever reports success.
    assert_fixture_discriminates(
        f"{op} written vs never-written edge", found, absent, describe=lambda r: r.outcome
    )

    if found.outcome != "answered":
        _fail(op, f"asking for the edge just written produced {found.outcome!r}, not 'answered'. "
                  f"The write reported success and a read cannot find what it claims to have "
                  f"landed")
    if absent.outcome != "empty":
        _fail(op, f"asking for a DIFFERENT edge that was never written produced "
                  f"{absent.outcome!r}, not 'empty'. A read that answers regardless of what was "
                  f"actually written cannot prove the write above took effect at all")

    second = call_write_edge_same_verb_different_key()
    if not second.applied:
        _fail(op, f"the second write (same subject/verb/object, a different key) did not apply: "
                  f"outcome={second.outcome!r} detail={second.detail!r} — nothing to verify the "
                  f"key arm against")

    both = call_read_edge_after_both_keys()
    if len(both.rows) != 2:
        _fail(op, f"one verb, two keys must yield two edges; a read after both writes returned "
                  f"{len(both.rows)} row(s), not 2. A writer that lets the second key's write "
                  f"overwrite the first has collapsed the key out of identity — exactly the "
                  f"defect this arm exists to catch")

    delete_op = "graph.delete_edges"

    deleted = call_delete_edge_by_identity()
    if not deleted.applied:
        _fail(delete_op, f"the delete itself did not apply: outcome={deleted.outcome!r} "
                          f"detail={deleted.detail!r} — nothing to verify against a read")

    after_delete = call_read_edge_after_delete()
    remaining = len(after_delete.rows)
    if remaining != 1:
        if remaining == 0:
            _fail(delete_op, "deleting by identity scoped to the FIRST key only removed BOTH "
                              "edges, not just the one it named. The delete's identity_filter "
                              "over-matched — the writer and the cleanup have stopped agreeing "
                              "on identity")
        elif remaining == 2:
            _fail(delete_op, "deleting by identity scoped to the FIRST key reported 'written' but "
                              "a read after the delete still finds both edges — nothing was "
                              "actually removed. The same write-side lie this suite refuses to "
                              "trust from a reported outcome alone, now on the delete path")
        else:
            _fail(delete_op, f"deleting by identity scoped to the FIRST key must leave exactly "
                              f"one edge (the second key's); a read after the delete returned "
                              f"{remaining} row(s)")


# ── the vectors-writer arm, ruled 2026-09-28 overnight ──────────────────────────────────────


def check_vectors_writer_contract(
    *,
    call_write_with_failing_embedder: Callable[[], MeshWriteResult],
    call_write_with_failing_embedder_opted_out: Callable[[], MeshWriteResult],
    call_relocate_matching_dimension: Callable[[], MeshWriteResult],
    call_relocate_wrong_dimension: Callable[[], MeshWriteResult],
    embed_call_count: Callable[[], int],
) -> None:
    """The ``MeshVectorsWriter`` contract: ``vector_required`` defaults ``True`` and a failed
    embed must actually be REFUSED, not silently completed without a vector — the sixty-seven-day
    silent-BM25 defect (``write_results.py``), replayed at write time. ``written_without_vector``
    must be reachable ONLY through the caller's own ``vector_required=False`` opt-out, never a
    writer's own fallback. ``relocate`` must refuse a dimension mismatch, and must NEVER call the
    Embedder — it takes a precomputed vector, and a relocate that quietly re-embeds has turned a
    move into an unannounced write.

    ``MeshVectors.nominate`` (semantic search) is fuzzy and ranked, not a deterministic oracle for
    "did this exact write land" — so unlike the ontology and graph arms above, this one proves
    STRUCTURAL properties the implementer's own fixture exposes directly, rather than a read-side
    round trip: two ``write`` calls against a deliberately-failing ``Embedder`` fixture (default
    vs. opted-out), a ``relocate`` pair (matching vs. mismatched dimension), and
    ``embed_call_count`` — the caller's own counter on their injected Embedder — to prove
    ``relocate`` never embeds, by measuring an effect rather than trusting a report.
    """
    op_write = "vectors.write"
    op_relocate = "vectors.relocate"

    # ── vector_required defaults True: a failing embed with no opt-out must REFUSE ──
    default_result = call_write_with_failing_embedder()
    opted_out_result = call_write_with_failing_embedder_opted_out()

    assert_fixture_discriminates(
        f"{op_write} default vs opted-out vector_required, both against a failing embedder",
        default_result, opted_out_result, describe=lambda r: r.outcome,
    )

    if default_result.applied:
        _fail(op_write, f"a failing embedder with vector_required at its DEFAULT (True) produced "
                        f"outcome={default_result.outcome!r}, which reports the write applied. "
                        f"The default must REFUSE when no vector could be produced, never complete "
                        f"one silently without it")
    if default_result.outcome != "refused":
        _fail(op_write, f"a failing embedder with vector_required at its default produced "
                        f"outcome={default_result.outcome!r}, not 'refused'. This is a caller-input "
                        f"decision the writer made on its own — the exact defect "
                        f"'written_without_vector' exists to require an explicit opt-out for")

    if opted_out_result.outcome != "written_without_vector":
        _fail(op_write, f"a failing embedder with vector_required=False produced "
                        f"outcome={opted_out_result.outcome!r}, not 'written_without_vector'. The "
                        f"caller explicitly opted into a vectorless write and the writer must name "
                        f"that state, not silently report a clean 'written' or refuse a write the "
                        f"caller asked to allow")

    # ── relocate: dimension mismatch is refused, and never touches the Embedder ──
    before = embed_call_count()

    matching = call_relocate_matching_dimension()
    wrong = call_relocate_wrong_dimension()

    assert_fixture_discriminates(
        f"{op_relocate} matching vs mismatched dimension", matching, wrong,
        describe=lambda r: r.outcome,
    )

    if not matching.applied:
        _fail(op_relocate, f"a precomputed vector at the writer's own declared dimension produced "
                           f"outcome={matching.outcome!r} detail={matching.detail!r} — relocate "
                           f"must accept a vector that actually matches")
    if wrong.applied:
        _fail(op_relocate, f"a precomputed vector at the WRONG dimension produced "
                           f"outcome={wrong.outcome!r}, which reports it applied. A vector at the "
                           f"wrong dimension is not retrievable by any query at the writer's "
                           f"declared dimension and must be refused, not stored")

    after = embed_call_count()
    if after != before:
        _fail(op_relocate, f"the Embedder was called {after - before} time(s) during relocate. "
                           f"relocate takes a PRECOMPUTED vector and must never embed — a relocate "
                           f"that embeds has silently turned a move into a write the caller never "
                           f"asked for")


# ── the three arms added 2026-09-30, on the promotion adapter's rejection packet back ───────
#
# `MeshGraphWriter` gained `has_edges`; `MeshVectorsWriter` gained `delete`; and the convention
# that lets `delete_edges` serve as "delete everything carrying this ingest_id" — a key-only
# filter spanning edges that differ in subject, verb AND object — had never been proven. All
# three close an item from `ia-74/lane/74`'s packet naming what its promotion adapter lacked.


def check_graph_writer_has_edges_contract(
    *,
    call_write_edge: Callable[[], MeshWriteResult],
    call_has_edges_matching: Callable[[], MeshResult],
    call_has_edges_not_matching: Callable[[], MeshResult],
) -> None:
    """The `has_edges` contract: an existence check must be PROVEN to discriminate written from
    unwritten, not merely echo the write's own reported outcome — the same "verify the mutation
    applied" discipline as every other arm in this module.

    `call_write_edge` writes one edge the caller has already bound. `call_has_edges_matching` is a
    `has_edges` call whose `identity_filter` matches that edge, run AFTER the write.
    `call_has_edges_not_matching` is a `has_edges` call for a filter that matches nothing the
    fixture ever wrote — the negative case.
    """
    op = "graph.has_edges"

    written = call_write_edge()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify has_edges against")

    present = call_has_edges_matching()
    absent = call_has_edges_not_matching()

    assert_fixture_discriminates(
        f"{op} matching vs non-matching filter", present, absent, describe=lambda r: r.outcome
    )

    if present.outcome != "answered":
        _fail(op, f"a filter matching the edge just written produced {present.outcome!r}, not "
                  f"'answered'. The write reported success and has_edges disagrees")
    if absent.outcome != "empty":
        _fail(op, f"a filter matching nothing the fixture ever wrote produced "
                  f"{absent.outcome!r}, not 'empty'. A check that answers regardless of what "
                  f"was actually written cannot prove presence OR absence")


def check_graph_writer_edge_payloads_contract(
    *,
    call_write_edge: Callable[[], MeshWriteResult],
    written_identity: EdgeIdentity,
    written_payload: Mapping[str, str],
    call_write_second_edge: Callable[[], MeshWriteResult],
    second_identity: EdgeIdentity,
    call_edge_payloads: Callable[[EdgeIdentityFilter, Sequence[str]], MeshResult],
    unwritten_filter: EdgeIdentityFilter,
    call_edge_payloads_as_service: Callable[[], object] | None = None,
) -> None:
    """The `edge_payloads` contract: the read returns exactly the requested payload fields the
    edge carries, nothing else, and discriminates written from unwritten.

    `call_write_edge` writes one edge whose payload is `written_payload` (at least three keys) at
    `written_identity`. `call_edge_payloads` reads with a filter and a field list.
    `unwritten_filter` matches nothing the fixture wrote. `call_edge_payloads_as_service`, if
    given, makes the same read as a service and must raise `ServiceIdentityRefused`.

    ORDER: `call_write_second_edge` writes a second edge at `second_identity`, AFTER the first. It
    must share `written_identity.subject` and must sort BEFORE `written_identity` on `(subject,
    verb, object, key)`, so that write order and documented order differ; the arm reads both
    with the subject alone and requires them in sorted order. A fixture that cannot tell sorted
    order from write order is a ValueError.
    """
    op = "graph.edge_payloads"

    if len(written_payload) < 3:
        raise ValueError(
            f"{op}: written_payload needs at least 3 keys so one can be left unrequested and one "
            f"requested, got {len(written_payload)}"
        )

    def order_key(i: EdgeIdentity) -> tuple[str, str, str, str]:
        return (i.subject, i.verb, i.object, i.key)

    if second_identity.subject != written_identity.subject:
        raise ValueError(f"{op}: second_identity must share written_identity's subject")
    if not order_key(second_identity) < order_key(written_identity):
        raise ValueError(f"{op}: second_identity must sort before written_identity, so write "
                         f"order and documented order differ")

    written = call_write_edge()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify edge_payloads against")
    second = call_write_second_edge()
    if not second.applied:
        _fail(op, f"the second write did not apply: outcome={second.outcome!r} "
                  f"detail={second.detail!r}")

    keys = list(written_payload)
    unrequested = keys[-1]
    never_written = "never_written_field"
    while never_written in written_payload:
        never_written += "_"
    requested = keys[:-1] + [never_written]
    expected = {k: written_payload[k] for k in keys[:-1]}
    full_filter = EdgeIdentityFilter(
        subject=written_identity.subject, verb=written_identity.verb,
        object=written_identity.object, key=written_identity.key,
    )

    present = call_edge_payloads(full_filter, requested)
    absent = call_edge_payloads(unwritten_filter, requested)

    assert_fixture_discriminates(
        f"{op} matching vs non-matching filter", present, absent, describe=lambda r: r.outcome
    )

    if present.outcome != "answered":
        _fail(op, f"a full four-field filter for the edge just written produced "
                  f"{present.outcome!r}, not 'answered'. The write reported success and "
                  f"edge_payloads disagrees")
    if len(present.rows) != 1:
        _fail(op, f"a full four-field filter matches one edge but produced {len(present.rows)} "
                  f"rows")
    row = present.rows[0]
    if not isinstance(row, Mapping):
        _fail(op, f"a row must be a mapping of subject, verb, object, key and payload, got "
                  f"{type(row).__name__}")
    for name in ("subject", "verb", "object", "key"):
        if row.get(name) != getattr(written_identity, name):
            _fail(op, f"row {name}={row.get(name)!r} is not the written edge's "
                      f"{getattr(written_identity, name)!r}")
    if "payload" not in row:
        _fail(op, "the row has no 'payload': it carries identity only, as has_edges rows do")
    payload = row["payload"]
    if payload != expected:
        extra = sorted(set(payload) - set(expected)) if isinstance(payload, Mapping) else []
        hint = ""
        if unrequested in extra:
            hint = f" The unrequested key {unrequested!r} came back: `fields` was ignored."
        if never_written in extra:
            hint += (f" The never-written key {never_written!r} came back: a missing field must "
                     f"be absent, not filled in.")
        _fail(op, f"payload is {payload!r}, expected exactly the requested fields the edge "
                  f"carries, {expected!r}.{hint}")

    if absent.outcome != "empty":
        _fail(op, f"a filter matching nothing the fixture ever wrote produced "
                  f"{absent.outcome!r}, not 'empty'. A read that answers regardless of what was "
                  f"written cannot prove presence OR absence")
    if absent.rows:
        _fail(op, f"an 'empty' result carried {len(absent.rows)} rows")

    both = call_edge_payloads(EdgeIdentityFilter(subject=written_identity.subject), requested)
    if both.outcome != "answered" or len(both.rows) != 2:
        _fail(op, f"a subject-only filter matches two edges but produced {both.outcome!r} with "
                  f"{len(both.rows)} rows")
    got = [tuple(r.get(n) if isinstance(r, Mapping) else None
                 for n in ("subject", "verb", "object", "key")) for r in both.rows]
    want = [order_key(second_identity), order_key(written_identity)]
    if got != want:
        _fail(op, f"rows are not ordered by (subject, verb, object, key): got {got!r}, "
                  f"expected {want!r}")

    for label, bad in (
        ("an empty list", []),
        ("a blank name", [""]),
        ("a whitespace-only name", ["  "]),
        ("a duplicate name", ["a", "a"]),
        ("a bare str", "endpoint_url"),
    ):
        try:
            call_edge_payloads(full_filter, bad)
        except ValueError:
            continue
        except Exception as exc:  # noqa: BLE001
            _fail(op, f"fields={bad!r} ({label}) must raise ValueError, got "
                      f"{type(exc).__name__}: {exc}")
        _fail(op, f"fields={bad!r} ({label}) was accepted; it must raise ValueError before the "
                  f"store is asked")

    if call_edge_payloads_as_service is not None:
        try:
            call_edge_payloads_as_service()
        except ServiceIdentityRefused:
            pass
        except Exception as exc:  # noqa: BLE001
            _fail(op, f"a SERVICE must be refused with ServiceIdentityRefused, got "
                      f"{type(exc).__name__}: {exc}")
        else:
            _fail(op, "accepted a SERVICE identity; edge_payloads is person-or-delegate only")


def check_graph_writer_key_only_delete_contract(
    *,
    call_write_edge_a: Callable[[], MeshWriteResult],
    call_write_edge_b_same_key_different_triple: Callable[[], MeshWriteResult],
    call_delete_by_key_only: Callable[[], MeshWriteResult],
    call_read_edge_a_after_delete: Callable[[], MeshResult],
    call_read_edge_b_after_delete: Callable[[], MeshResult],
) -> None:
    """THE PROPERTY THE `ingest_id` CLEANUP CONVENTION DEPENDS ON, PROVEN HERE FOR THE FIRST TIME.
    `iagent_mesh.provenance.ProvenanceBlock.ingest_id` exists so a caller can scope
    `delete_edges(identity_filter=EdgeIdentityFilter(key=ingest_id))` to "everything whose block
    carries this id" — which only works if a filter bound on `key` ALONE (subject, verb and object
    all left as wildcards) reaches every edge sharing that key, even edges that differ from each
    other in subject, verb AND object. The 2026-09-29 key arm (`check_graph_writer_contract`) never
    exercised this: its delete filter was always bound to subject AND verb too, scoped to one
    (subject, verb) pair throughout. A store that happens to index deletes by (subject, verb) and
    treats `key` as a secondary filter WITHIN that pair would pass that arm and still fail this
    one — exactly the gap a promotion/rejection cleanup would hit silently in production.

    `call_write_edge_a` and `call_write_edge_b_same_key_different_triple` write two edges sharing
    one `key` but differing in subject, verb and object. `call_delete_by_key_only` deletes using an
    `EdgeIdentityFilter` with ONLY `key` bound. `call_read_edge_a_after_delete` and
    `call_read_edge_b_after_delete` each read back one of the two written triples, run AFTER the
    delete.
    """
    op = "graph.delete_edges (key-only)"

    a = call_write_edge_a()
    if not a.applied:
        _fail(op, f"writing edge A did not apply: outcome={a.outcome!r} detail={a.detail!r} — "
                  f"nothing to verify the key-only delete against")

    b = call_write_edge_b_same_key_different_triple()
    if not b.applied:
        _fail(op, f"writing edge B (same key, a DIFFERENT subject/verb/object) did not apply: "
                  f"outcome={b.outcome!r} detail={b.detail!r} — nothing to verify the key-only "
                  f"delete against")

    deleted = call_delete_by_key_only()
    if not deleted.applied:
        _fail(op, f"the key-only delete itself did not apply: outcome={deleted.outcome!r} "
                  f"detail={deleted.detail!r} — nothing to verify against a read")

    after_a = call_read_edge_a_after_delete()
    after_b = call_read_edge_b_after_delete()

    if after_a.outcome != "empty":
        _fail(op, f"edge A still reads back {after_a.outcome!r} after a delete scoped to its own "
                  f"key, not 'empty'")
    if after_b.outcome != "empty":
        _fail(op, f"edge B — a DIFFERENT subject/verb/object sharing the SAME key as edge A — "
                  f"still reads back {after_b.outcome!r} after the key-only delete, not 'empty'. "
                  f"The delete reached edge A but not edge B: this store scopes a key-only filter "
                  f"to one triple rather than to every edge sharing the key, which is exactly the "
                  f"property an ingest_id-scoped cleanup depends on and would silently leave "
                  f"orphaned edges behind on a real promotion/rejection")


def check_vectors_writer_delete_contract(
    *,
    call_write: Callable[[], MeshWriteResult],
    call_delete_written: Callable[[], MeshWriteResult],
    call_delete_never_written: Callable[[], MeshWriteResult],
    contains_after_delete: Callable[[], bool],
) -> None:
    """The `delete` contract. `MeshVectors.nominate` is fuzzy and ranked, not a deterministic
    oracle for presence — the same limit `check_vectors_writer_contract` names for `write`/
    `relocate` — so this arm proves a STRUCTURAL property the implementer's own fixture exposes
    directly (`contains_after_delete`, the same pattern as that arm's `embed_call_count`), rather
    than a read-side round trip through semantic search.

    `call_write` writes one object the caller has already bound. `call_delete_written` deletes
    that SAME id, run after the write. `contains_after_delete` is the fixture's own introspection
    on its backing store, called after that delete. `call_delete_never_written` deletes a
    DIFFERENT id the fixture never wrote — the idempotency case `MeshGraphWriter.delete_edges`
    already states ("a filter matching nothing still reports written").
    """
    write_op = "vectors.write"
    delete_op = "vectors.delete"

    written = call_write()
    if not written.applied:
        _fail(write_op, f"the write itself did not apply: outcome={written.outcome!r} "
                        f"detail={written.detail!r} — nothing to verify delete against")

    deleted = call_delete_written()
    if not deleted.applied:
        _fail(delete_op, f"deleting the id just written did not apply: outcome={deleted.outcome!r} "
                         f"detail={deleted.detail!r}")

    if contains_after_delete():
        _fail(delete_op, "the id written above is STILL present after delete reported applied — "
                         "the same write-side lie this suite refuses to trust from a reported "
                         "outcome alone, now on the delete path")

    idempotent = call_delete_never_written()
    if not idempotent.applied:
        _fail(delete_op, f"deleting an id that was never written produced "
                         f"outcome={idempotent.outcome!r}, not an applied state. Deletion must be "
                         f"idempotent — the store now satisfies 'this id is absent', which may "
                         f"already have been true, the same reasoning "
                         f"MeshGraphWriter.delete_edges applies to a filter matching zero edges")


# ── check_vectors_writer_has_contract, added 2026-10-07 — opens v0.9.9 scope, the
# write_node/has_node/delete_node PARITY ask for MeshVectorsWriter ─────────────────────────────


def check_vectors_writer_has_contract(
    *,
    call_write: Callable[[], MeshWriteResult],
    call_has_matching: Callable[[], MeshResult],
    call_has_not_matching: Callable[[], MeshResult],
) -> None:
    """The `has` contract: an existence check must be PROVEN to discriminate written from
    unwritten, not merely echo the write's own reported outcome — the same "verify the mutation
    applied" discipline `check_graph_writer_has_node_contract` already applies to a node's
    `(label, id)`, adapted to this Protocol's `(collection, id)` key. `has` returns `MeshResult`,
    the same as `has_node`/`has_edges`, so the method's own return value IS the oracle here — no
    structural introspection callable is needed, unlike `check_vectors_writer_delete_contract`'s
    `contains_after_delete`, which exists only because `MeshVectors.nominate` is fuzzy and ranked
    and cannot serve as a deterministic existence oracle the way `has` now can.

    `call_write` writes one object the caller has already bound. `call_has_matching` is a `has`
    call for that SAME `(collection, id)`, run AFTER the write. `call_has_not_matching` is a `has`
    call for a `(collection, id)` the fixture never wrote — the negative case.
    """
    op = "vectors.has"

    written = call_write()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify has against")

    present = call_has_matching()
    absent = call_has_not_matching()

    assert_fixture_discriminates(
        f"{op} matching vs non-matching (collection, id)", present, absent,
        describe=lambda r: r.outcome,
    )

    if present.outcome != "answered":
        _fail(op, f"a (collection, id) matching the object just written produced "
                  f"{present.outcome!r}, not 'answered'. The write reported success and has "
                  f"disagrees")
    if absent.outcome != "empty":
        _fail(op, f"a (collection, id) the fixture never wrote produced {absent.outcome!r}, not "
                  f"'empty'. A check that answers regardless of what was actually written cannot "
                  f"prove presence OR absence")


# ── the payload and key arms, added 2026-12-14 ──


def _norm_payload(p: Optional[Mapping[str, object]]) -> Optional[dict]:
    """A stored payload as a plain dict with every list or tuple value turned into a tuple."""
    if p is None:
        return None
    return {k: tuple(v) if isinstance(v, (list, tuple)) else v for k, v in p.items()}


def check_vectors_writer_payload_contract(
    *,
    writer: Any,
    writer_with_failing_embedder: Any,
    initiator: Any,
    collection: str,
    id: str,
    text: str,
    reserved_key: str,
    stored_payload: Callable[[str, str], Optional[Mapping[str, object]]],
) -> None:
    """The ``MeshVectorsWriter.write_with_payload`` contract: the payload is stored as written,
    each write replaces the whole object, a refusal leaves the store as it was, and a plain
    ``write`` leaves no payload.

    ``stored_payload(collection, id)`` is the fixture's own introspection: the payload as stored
    for that object, excluding the writer's own properties, or ``None`` when no object exists. It
    returns each value as its ``PayloadValue`` type (a datetime as a ``datetime``, not the store's
    string form); a list or a tuple of strings compares equal.
    ``writer_with_failing_embedder`` is a writer over the SAME store whose Embedder always fails.
    ``reserved_key`` is a key the writer sets itself.
    """
    op = "vectors.write_with_payload"
    op_plain = "vectors.write"

    def stored() -> Optional[dict]:
        return _norm_payload(stored_payload(collection, id))

    def call(w: Any, payload: Mapping[str, object], **kw: Any) -> MeshWriteResult:
        kw.setdefault("text", text)
        return w.write_with_payload(
            initiator, collection=collection, id=id, payload=payload, **kw
        )

    # ── 1: a payload of every supported type is stored as written ──
    p1 = {
        "name": "first",
        "flag": True,
        "when": datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc),
        "names": ("a", "b"),
        "dropped": "only in the first write",
    }
    r = call(writer, p1)
    if not r.applied:
        _fail(op, f"the first write did not apply: outcome={r.outcome!r} detail={r.detail!r}")
    after1 = stored()
    if after1 is None:
        _fail(op, "no object stored after the first write")
    if after1 != p1:
        _fail(op, f"the payload was not stored as written: got {after1!r} expected {p1!r}")

    # ── 2: a second write replaces the whole object ──
    p2 = {k: v for k, v in p1.items() if k != "dropped"}
    p2["flag"] = False
    p2["names"] = ["a", "b", "c"]
    r = call(writer, p2)
    if not r.applied:
        _fail(op, f"the second write did not apply: outcome={r.outcome!r} detail={r.detail!r}")
    after2 = stored()
    assert_fixture_discriminates(f"{op} stored payload after write 1 vs write 2", after1, after2)
    if after2 is not None and "dropped" in after2:
        _fail(op, "a key the second write left out is still there: the writer merged the "
                  "payload into the old object. Each write must replace the whole object, so an "
                  "omitted key is not found with an older value")
    expected2 = _norm_payload(p2)
    if after2 != expected2:
        _fail(op, f"the second write did not replace the payload: got {after2!r} "
                  f"expected {expected2!r}")

    def refused_untouched(key: str, payload: Mapping[str, object], what: str) -> None:
        res = call(writer, payload)
        if res.outcome != "refused":
            _fail(op, f"{what} produced outcome={res.outcome!r}, not 'refused'")
        if key not in (res.detail or ""):
            _fail(op, f"the refusal of {what} did not name the key {key!r}: "
                      f"detail={res.detail!r}. A refusal must name the key")
        if stored() != expected2:
            _fail(op, f"the refusal of {what} touched the store: got {stored()!r} "
                      f"expected {expected2!r}")

    # ── 3: a key the writer sets itself ──
    refused_untouched(reserved_key, {reserved_key: "x"}, f"the writer's own key {reserved_key!r}")

    # ── 4: values outside PayloadValue ──
    bad = [
        {"count": 1},
        {"ratio": 1.5},
        {"nested": {"a": "b"}},
        {"missing": None},
        {"naive": datetime(2026, 12, 14, 9, 30)},
        {"mixed": ("a", 1)},
    ]
    for payload in bad:
        ((key, value),) = payload.items()
        refused_untouched(key, payload, f"key {key!r} holding a {type(value).__name__}")

    # ── 5: a failing embedder ──
    # Text no earlier write embedded, so a reusing writer has nothing to reuse here.
    fresh = f"{text} (unembedded)"
    r = call(writer_with_failing_embedder, p1, text=fresh)
    if r.outcome != "refused":
        _fail(op, f"a failing embedder with vector_required at its default produced "
                  f"outcome={r.outcome!r}, not 'refused'")
    if stored() != expected2:
        _fail(op, "the refusal on a failed embed touched the store")
    r = call(writer_with_failing_embedder, p1, text=fresh, vector_required=False)
    if r.outcome != "written_without_vector":
        _fail(op, f"vector_required=False with a failing embedder produced "
                  f"outcome={r.outcome!r}, not 'written_without_vector'")
    if stored() != p1:
        _fail(op, f"a write without a vector dropped or changed the payload: got {stored()!r} "
                  f"expected {p1!r}. written_without_vector stores the payload too")

    # ── 6: a plain write leaves no payload ──
    r = writer.write(initiator, collection=collection, id=id, text=text)
    if not r.applied:
        _fail(op_plain, f"the plain write did not apply: outcome={r.outcome!r} "
                        f"detail={r.detail!r}")
    after6 = stored()
    if after6 != {}:
        _fail(op_plain, f"a plain write left {after6!r}, not an empty payload. A plain write is "
                        f"write_with_payload with an empty payload, so old keys must be gone")


def check_vectors_writer_key_contract(
    *,
    writer: Any,
    initiator: Any,
    collection: str,
    text: str,
    key_shaped_id: str,
    natural_id: str,
    vector: Sequence[float],
    stored_keys: Callable[[str], Collection[str]],
) -> None:
    """How an id becomes a key: an id the store accepts as a key is stored under exactly that
    key; any other id is derived to one key, the same way by every method.

    ``key_shaped_id`` is an id the store accepts unchanged as a key. ``natural_id`` is one it
    cannot. ``vector`` is at the writer's declared dimension. ``stored_keys(collection)`` is the
    fixture's introspection of every object key in the collection.
    """
    op = "vectors.key"

    if key_shaped_id == natural_id:
        _fail(op, "fixture error: key_shaped_id and natural_id are the same, so this arm cannot "
                  "tell a derived key from a verbatim one")

    def keys() -> set:
        return set(stored_keys(collection))

    def need(opname: str, res: MeshWriteResult, what: str) -> None:
        if not res.applied:
            _fail(opname, f"{what} did not apply: outcome={res.outcome!r} detail={res.detail!r}")

    # ── 1: a key-shaped id is stored verbatim ──
    before = keys()
    if key_shaped_id in before:
        _fail(op, f"fixture error: {key_shaped_id!r} is already stored before the first write, so "
                  f"this arm cannot tell whether the write stored it verbatim")
    need("vectors.write", writer.write(initiator, collection=collection, id=key_shaped_id,
                                       text=text), "the write of the key-shaped id")
    if key_shaped_id not in keys():
        _fail(op, f"the id {key_shaped_id!r} is already a key, but the writer did not store it "
                  f"under that key. A collection written under another derivation would get "
                  f"duplicates. New keys: {sorted(keys() - before)!r}")

    # ── 2: a natural id is derived to one key, the same one every time ──
    before = keys()
    need("vectors.write", writer.write(initiator, collection=collection, id=natural_id,
                                       text=text), "the write of the natural id")
    new = keys() - before
    if len(new) != 1:
        _fail(op, f"writing the natural id {natural_id!r} added {len(new)} keys, not exactly one: "
                  f"{sorted(new)!r}")
    (k,) = new
    before = keys()
    need("vectors.write_with_payload",
         writer.write_with_payload(initiator, collection=collection, id=natural_id, text=text,
                                   payload={"name": "again"}),
         "the second write of the natural id")
    extra = keys() - before
    if extra:
        _fail(op, f"writing the same id again added keys {sorted(extra)!r}. The same key must be "
                  f"used: write and write_with_payload, or two writes, turned one id into two keys")

    # ── 3: relocate moves the object it names ──
    for i in (key_shaped_id, natural_id):
        before = keys()
        need("vectors.relocate", writer.relocate(initiator, collection=collection, id=i,
                                                 vector=vector), f"relocate of {i!r}")
        extra = keys() - before
        if extra:
            _fail("vectors.relocate", f"relocate of {i!r} added keys {sorted(extra)!r}. It must "
                                      f"find the key write used, not create a new object")

    # ── 4: has finds both ──
    for i in (key_shaped_id, natural_id):
        res = writer.has(initiator, collection=collection, id=i)
        if res.outcome != "answered":
            _fail("vectors.has", f"has of {i!r} produced {res.outcome!r}, not 'answered'. has "
                                 f"must turn the id into the key write used")

    # ── 5: delete removes both ──
    for i in (key_shaped_id, natural_id):
        need("vectors.delete", writer.delete(initiator, collection=collection, id=i),
             f"delete of {i!r}")
    left = keys()
    for gone in (key_shaped_id, k):
        if gone in left:
            _fail("vectors.delete", f"the key {gone!r} is still stored after delete. delete must "
                                    f"turn the id into the key write used")
    for i in (key_shaped_id, natural_id):
        res = writer.has(initiator, collection=collection, id=i)
        if res.outcome != "empty":
            _fail("vectors.has", f"has of {i!r} after delete produced {res.outcome!r}, not "
                                 f"'empty'")


def check_vectors_writer_embed_reuse_contract(
    *,
    writer: Any,
    writer_with_other_embedder: Any,
    writer_with_failing_embedder: Any,
    initiator: Any,
    collection: str,
    id: str,
    text: str,
    changed_text: str,
    vector: Sequence[float],
    embed_calls: Callable[[], int],
    other_embed_calls: Callable[[], int],
    failing_embed_calls: Callable[[], int],
    stored_vector: Callable[[str, str], Optional[Sequence[float]]],
) -> None:
    """Embed reuse: a write whose embed key equals the stored one reuses the stored vector and
    does not call the embedder; a write whose text, embedder or vector origin differs embeds.

    All three writers share one store. ``writer_with_other_embedder``'s embedder has a different
    identity (another model or version) and the same dimension. ``writer_with_failing_embedder``'s
    embedder has the SAME identity as ``writer``'s, but every call raises. ``embed_calls()``
    returns how many times ``writer``'s embedder has been called so far, a failing call included;
    ``other_embed_calls()`` does the same for the other writer, and ``failing_embed_calls()`` for the
    failing writer. ``embed_calls`` and ``other_embed_calls`` must be separate counters;
    ``failing_embed_calls`` may share ``embed_calls``'s counter when the two writers share one
    embedder identity. ``vector`` has the writer's dimension; it is used for
    ``relocate``. ``id`` must not exist before the first write, and ``text`` must differ from
    ``changed_text``. If the other embedder's identity equals the writer's, step 5 reports a defect
    that is the fixture's. ``stored_vector(collection, id)`` reads the vector the store holds for
    ``id``, or None. A reused vector is compared only with an earlier read of the same store, never
    with the embedder's output, so a store's own rounding cannot fail the arm.
    """
    op = "MeshVectorsWriter.embed reuse"

    if text == changed_text:
        _fail(op, "fixture error: text and changed_text are the same, so this arm cannot tell "
                  "a changed text from an unchanged one")
    pre = writer.has(initiator, collection=collection, id=id)
    if pre.outcome != "empty":
        _fail(op, f"fixture error: {id!r} already exists before the first write "
                  f"(has produced {pre.outcome!r}), so this arm cannot tell what the first "
                  f"write embedded")

    def held() -> Optional[list]:
        v = stored_vector(collection, id)
        return None if v is None else [float(x) for x in v]

    def kept(label: str, before: Optional[list]) -> None:
        if before is None or held() != before:
            _fail(op, f"{label}: the write reused the stored vector but did not keep it (the "
                      f"store now holds {'no vector' if held() is None else 'another vector'})")

    def step(label: str, w: Any, counter: Callable[[], int], expect_outcome: str,
             expect_delta: Optional[int], why: str, *, plain: bool = False,
             use_text: Optional[str] = None, payload: Optional[Mapping[str, object]] = None,
             **kw: Any) -> int:
        """Run one write; fail unless the outcome and the change in `counter` are as expected.
        Returns the change in `counter`."""
        before = counter()
        t = text if use_text is None else use_text
        if plain:
            res = w.write(initiator, collection=collection, id=id, text=t, **kw)
        else:
            res = w.write_with_payload(initiator, collection=collection, id=id, text=t,
                                       payload=payload if payload is not None else {}, **kw)
        delta = counter() - before
        if res.outcome != expect_outcome:
            _fail(op, f"{label}: outcome={res.outcome!r} detail={res.detail!r}, expected "
                      f"{expect_outcome!r}")
        if expect_delta is not None and delta != expect_delta:
            _fail(op, f"{label}: {why} (the embedder was called {delta} time(s), expected "
                      f"{expect_delta})")
        return delta

    # ── 1: the first write embeds ──
    step("step 1, the first write of an id", writer, embed_calls, "written", 1,
         "the first write of an id did not call the embedder", payload={"state": "registered"})
    first = held()
    if first is None:
        _fail(op, "step 1, the first write of an id: written, but the store holds no vector")

    # ── 2: nothing that feeds the embedding changed, only the payload ──
    step("step 2, a payload-only change", writer, embed_calls, "written", 0,
         "embedded again though nothing that feeds the embedding changed",
         payload={"state": "complete"})
    kept("step 2, a payload-only change", first)

    # ── 3: a plain write of the same text ──
    step("step 3, a plain write of the same text", writer, embed_calls, "written", 0,
         "a plain write embedded again though nothing that feeds the embedding changed",
         plain=True)
    kept("step 3, a plain write of the same text", first)

    # ── 4: the text changed ──
    step("step 4, a changed text", writer, embed_calls, "written", 1,
         "reused a stored vector though the text changed", use_text=changed_text,
         payload={"state": "registered"})

    # ── 5: another embedder's identity ──
    mine = embed_calls()
    step("step 5, the same text through another embedder", writer_with_other_embedder,
         other_embed_calls, "written", 1, "reused a vector made by another embedder",
         use_text=changed_text)
    if embed_calls() != mine:
        _fail(op, "fixture error: in step 5 a write through the other writer moved "
                  "embed_calls. The fixture's counters are not separate")
    # ── 6: back to the first embedder, whose vector was replaced in step 5 ──
    step("step 6, the first embedder after another embedder wrote", writer, embed_calls,
         "written", 1, "reused a vector made by another embedder", use_text=changed_text)

    # ── 7: relocate removes the embed key ──
    res = writer.relocate(initiator, collection=collection, id=id, vector=vector)
    if res.outcome != "written":
        _fail(op, f"step 7, relocate: outcome={res.outcome!r} detail={res.detail!r}, expected "
                  f"'written'")
    step("step 7, a write after relocate", writer, embed_calls, "written", 1,
         "reused a relocated vector as if the embedder had made it", use_text=changed_text)

    # ── 8: a vectorless write stores no embed key ──
    step("step 8, a vectorless write", writer_with_failing_embedder, embed_calls,
         "written_without_vector", None, "", vector_required=False)
    step("step 8, a write after a vectorless write", writer, embed_calls, "written", 1,
         "reused a vector that was never stored")
    embedded = held()

    # ── 9: reuse with the embedder down ──
    step("step 9, a reuse with the embedder down", writer_with_failing_embedder,
         failing_embed_calls, "written", 0,
         "a write that needed no embedding called the embedder",
         payload={"state": "complete"})
    kept("step 9, a reuse with the embedder down", embedded)


# ── check_mesh_artifacts_entitlement_contract, added 2026-10-07 — opens v0.9.9 scope for the new
# MeshArtifacts Protocol ────────────────────────────────────────────────────────────────────────


def check_mesh_artifacts_entitlement_contract(
    *,
    call_get_as_entitled: Callable[[], MeshResult],
    call_get_as_unentitled: Callable[[], MeshResult],
    call_get_absent: Callable[[], MeshResult],
) -> None:
    """Proves an implementation's `MeshArtifacts.get` tells "answered" apart from BOTH refusal
    shapes `MeshResult` is allowed to collapse together — never that it tells "refused" apart
    from "absent", which the Protocol's own docstring states is not a distinction this contract
    can assert (the two are observationally identical by design, to close the existence side
    channel an entitled/unentitled split would otherwise open).

    `call_get_as_entitled` reads one artifact an initiator IS entitled to see — the implementer's
    fixture must bind this to a real artifact its own fixture wrote, the same "nothing to verify
    against" discipline every write-then-read arm in this module already applies.
    `call_get_as_unentitled` reads the SAME artifact as an initiator the fixture constructs to be
    refused by whatever decider the implementation defers to. `call_get_absent` reads a
    `(kind, id)` the fixture never wrote, as the entitled initiator — the ordinary absent case,
    unrelated to entitlement at all.

    **WHAT THIS ARM REFUSES TO ASSERT, STATED SO A CALLER DOES NOT ASK FOR IT BY ACCIDENT:**
    whether `call_get_as_unentitled` and `call_get_absent` are distinguishable from each other.
    The Protocol's own docstring rules that out on purpose — asserting it here would make this
    arm reward an implementation that leaks existence through a side channel the Protocol exists
    to close. The one thing this arm CAN and does assert: the entitled read actually sees rows,
    proving entitlement is a real gate and not a no-op that happens to be satisfied for every
    fixture this implementer wrote.
    """
    op = "artifacts.get"

    entitled = call_get_as_entitled()
    if entitled.outcome != "answered" or not entitled.rows:
        _fail(op, f"an initiator entitled to the fixture's own artifact got "
                  f"outcome={entitled.outcome!r}, not 'answered' with rows. Nothing proves "
                  f"entitlement is a real gate if the one case meant to pass does not")

    unentitled = call_get_as_unentitled()
    if unentitled.outcome != "empty":
        _fail(op, f"an initiator NOT entitled to the fixture's own artifact got "
                  f"outcome={unentitled.outcome!r}, not 'empty'. An implementation returning "
                  f"'answered' here is not refusing — it is leaking the artifact to a caller "
                  f"this fixture built specifically to be refused")

    absent = call_get_absent()
    if absent.outcome != "empty":
        _fail(op, f"a (kind, id) the fixture never wrote produced outcome={absent.outcome!r}, "
                  f"not 'empty' — unrelated to entitlement, the ordinary absent case every other "
                  f"read Protocol in this SDK already distinguishes from 'answered'")

    assert_fixture_discriminates(
        f"{op} entitled vs unentitled", entitled, unentitled, describe=lambda r: r.outcome
    )


# ── check_mesh_artifacts_list_by_kind_contract, added 2026-10-10 — the list-route sibling,
# opened by cortex's consumer needing a shape before the platform builds against it ────────────


def check_mesh_artifacts_list_by_kind_contract(
    *,
    call_list_as_entitled: Callable[[], MeshResult],
    call_list_as_unentitled: Callable[[], MeshResult],
    call_list_absent_kind: Callable[[], MeshResult],
) -> None:
    """Proves an implementation's `MeshArtifacts.list_by_kind` scopes by entitlement rather than
    returning the kind's full registered set regardless of caller — same discipline as
    `check_mesh_artifacts_entitlement_contract`'s `get` arm, applied to the list route.

    `call_list_as_entitled` lists a `kind` the fixture wrote at least one artifact under, as an
    initiator entitled to see it — the fixture's own write, so there is something to verify
    against. `call_list_as_unentitled` lists the SAME `kind` as an initiator the fixture
    constructs to be refused, entitled to none of it, by whatever decider the implementation
    defers to. `call_list_absent_kind` lists a `kind` the fixture never wrote anything under, as
    the entitled initiator — the ordinary empty-collection case, unrelated to entitlement.

    **WHAT THIS ARM REFUSES TO ASSERT, STATED SO A CALLER DOES NOT ASK FOR IT BY ACCIDENT:**
    whether a PARTIALLY entitled caller's row count matches anything. `list_by_kind`'s own
    docstring rules that a correctly-scoped list may legitimately return fewer rows than the
    kind's full registered set — not a gap to fill — and a caller diffing against the full set to
    detect what it is "missing" is misreading entitlement scope as a defect. This arm covers only
    the binary case every other read Protocol in this SDK already covers: entitled to the whole
    fixture vs. entitled to none of it vs. nothing registered at all.
    """
    op = "artifacts.list_by_kind"

    entitled = call_list_as_entitled()
    if entitled.outcome != "answered" or not entitled.rows:
        _fail(op, f"an initiator entitled to the fixture's own artifacts got "
                  f"outcome={entitled.outcome!r}, not 'answered' with rows. Nothing proves "
                  f"entitlement-scoping is a real gate if the one case meant to pass does not")

    unentitled = call_list_as_unentitled()
    if unentitled.outcome != "empty":
        _fail(op, f"an initiator entitled to NONE of the fixture's artifacts under this kind got "
                  f"outcome={unentitled.outcome!r}, not 'empty'. An implementation returning "
                  f"'answered' here is not scoping by entitlement — it is listing the kind's "
                  f"full set to a caller this fixture built specifically to be refused")

    absent = call_list_absent_kind()
    if absent.outcome != "empty":
        _fail(op, f"a kind the fixture never wrote anything under produced "
                  f"outcome={absent.outcome!r}, not 'empty' — unrelated to entitlement, the "
                  f"ordinary empty-collection case every other read Protocol in this SDK already "
                  f"distinguishes from 'answered'")

    assert_fixture_discriminates(
        f"{op} entitled vs unentitled", entitled, unentitled, describe=lambda r: r.outcome
    )


# ── check_mesh_data_entitlement_contract, added 2026-11-03 — opens v0.9.14 scope for the new
# MeshData Protocol ─────────────────────────────────────────────────────────────────────────────


def check_mesh_data_entitlement_contract(
    *,
    call_resolve_as_entitled: Callable[[], MeshResult],
    call_resolve_as_unentitled: Callable[[], MeshResult],
    call_resolve_absent_urn: Callable[[], MeshResult],
) -> None:
    """Proves an implementation's `MeshData.resolve` tells "answered" apart from BOTH refusal
    shapes `MeshResult` is allowed to collapse together — same discipline as
    `check_mesh_artifacts_entitlement_contract`, applied to a resolved ticket instead of an
    artifact row. Never asserts "refused" apart from "absent": `MeshData`'s own docstring rules
    that out for the same reason `MeshArtifacts.get` does — telling them apart would let a caller
    probe a urn's mere existence under an entitlement that only covers resolving it.

    `call_resolve_as_entitled` resolves a urn an initiator IS entitled to see — bound to a real
    asset the implementer's own fixture grants, the same "nothing to verify against" discipline
    every write-then-read arm in this module already applies. `call_resolve_as_unentitled`
    resolves the SAME urn as an initiator the fixture constructs to be refused. `call_resolve_
    absent_urn` resolves a urn the fixture never registered at all, as the entitled initiator —
    the ordinary absent case, unrelated to entitlement.
    """
    op = "data.resolve"

    entitled = call_resolve_as_entitled()
    if entitled.outcome != "answered" or not entitled.rows:
        _fail(op, f"an initiator entitled to the fixture's own urn got "
                  f"outcome={entitled.outcome!r}, not 'answered' with rows. Nothing proves "
                  f"entitlement is a real gate if the one case meant to pass does not")

    unentitled = call_resolve_as_unentitled()
    if unentitled.outcome != "empty":
        _fail(op, f"an initiator NOT entitled to the fixture's own urn got "
                  f"outcome={unentitled.outcome!r}, not 'empty'. An implementation returning "
                  f"'answered' here hands a materializing ticket to a caller this fixture built "
                  f"specifically to be refused")

    absent = call_resolve_absent_urn()
    if absent.outcome != "empty":
        _fail(op, f"a urn the fixture never registered produced outcome={absent.outcome!r}, "
                  f"not 'empty' — unrelated to entitlement, the ordinary absent case every other "
                  f"read Protocol in this SDK already distinguishes from 'answered'")

    assert_fixture_discriminates(
        f"{op} entitled vs unentitled", entitled, unentitled, describe=lambda r: r.outcome
    )


# ── check_mesh_data_size_gate_contract, added 2026-11-03 — the gate `MeshData`'s own docstring
# requires at Protocol level without naming what "too large" means for any backend ──────────────


def check_mesh_data_size_gate_contract(
    *,
    call_resolve_oversized: Callable[[], MeshResult],
) -> None:
    """Proves an oversized resolve comes back as a NAMED failure rather than the silent OOM
    engine-fin's own pod took before it had a size gate (a `GROUP BY` over `p_cage`, OOMKilled at
    2Gi, the incident `MeshData`'s own docstring cites for why this arm exists at all).

    `call_resolve_oversized` resolves a urn the implementer's own fixture is built to refuse on
    size alone — bound to whatever row-count or byte ceiling that implementation enforces, the
    same "implementation-level, not a Protocol mechanism" split `MeshData`'s docstring draws:
    this arm does not assert what the ceiling IS, only that crossing it is reported, never merely
    discovered.
    """
    op = "data.resolve"

    oversized = call_resolve_oversized()
    if oversized.outcome != "failed":
        _fail(op, f"a resolve the fixture built to exceed its own size gate got "
                  f"outcome={oversized.outcome!r}, not 'failed'. A silent 'answered' or 'empty' "
                  f"here is the same unreported OOM this gate exists to replace with a readable "
                  f"refusal")
    if not oversized.detail:
        _fail(op, "an oversized resolve failed with no detail naming the gate — 'something went "
                  "wrong' is how an operator relearns the pod-killing incident this arm exists "
                  "to keep from repeating silently")


# ── the MeshCatalogue arms, added 2026-12-18 — the architect's "MeshCatalogue for the 5" ruling ──


def check_mesh_catalogue_entitlement_contract(
    *,
    op: str,
    call_entitled: Callable[[], MeshResult],
    call_unentitled: Callable[[], MeshResult],
    call_absent: Callable[[], MeshResult],
) -> None:
    """Proves an unentitled catalogue read is `empty`, indistinguishable from "no such thing" —
    the same collapse `check_mesh_artifacts_entitlement_contract` proves for artifacts, run once
    per `MeshCatalogue` method (`op` names it; a fixture calls this five times).

    `call_entitled` reads something the fixture grants the initiator: `answered`, with rows and a
    `mode` in `MeshCatalogue.MODES`. `call_unentitled` makes the SAME read as an initiator the
    fixture refuses: `empty`. `call_absent` reads something the fixture never held, as the
    entitled initiator: `empty`. Discriminates entitled against unentitled ONLY — absent and
    unentitled are required to be alike, so asking the fixture to tell them apart would be asking
    for the side channel this arm refuses.
    """
    where = f"catalogue.{op}"

    entitled = call_entitled()
    if entitled.outcome != "answered" or not entitled.rows:
        _fail(where, f"an initiator entitled to what the fixture holds got "
                     f"outcome={entitled.outcome!r} with {len(entitled.rows)} rows, not "
                     f"'answered' with rows. Nothing proves entitlement is a real gate if the one "
                     f"case meant to pass does not")
    if entitled.mode not in MeshCatalogue.MODES:
        _fail(where, f"an answered read carried mode {entitled.mode!r}, not one of "
                     f"{list(MeshCatalogue.MODES)}. Every answer says whether it is cut")

    unentitled = call_unentitled()
    if unentitled.outcome != "empty":
        _fail(where, f"an initiator NOT entitled to what the fixture holds got "
                     f"outcome={unentitled.outcome!r}, not 'empty'. Anything but 'empty' (rows, or "
                     f"a distinguishable failure) lets a caller probe what exists under a grant "
                     f"that does not cover it")

    absent = call_absent()
    if absent.outcome != "empty":
        _fail(where, f"a read for something the fixture never held produced "
                     f"outcome={absent.outcome!r}, not 'empty' — the ordinary absent case")

    assert_fixture_discriminates(
        f"{where} entitled vs unentitled", entitled, unentitled, describe=lambda r: r.outcome
    )


def check_mesh_catalogue_lineage_edges_contract(
    *,
    call: Callable[[], MeshResult],
    asked_urns: Collection[str],
    unasked_urn: str,
) -> None:
    """Proves `lineage_edges` reveals nothing the caller did not send: every edge returned has
    BOTH ends in `asked_urns`.

    The fixture's store holds an edge between two asked URNs AND an edge from an asked URN to
    `unasked_urn`, which is not asked. `call` is the read with `asked_urns`. An implementation that
    walks the store's edges without filtering the far end returns the second edge, and the
    failure names the URN it revealed.
    """
    op = "catalogue.lineage_edges"
    asked = set(asked_urns)
    if unasked_urn in asked:
        _fail(op, f"the fixture is unsound: {unasked_urn!r} is in asked_urns, so there is no "
                  f"unasked URN to reveal")

    result = call()
    if result.outcome != "answered" or not result.rows:
        _fail(op, f"the fixture holds an edge between two asked URNs and got "
                  f"outcome={result.outcome!r} with {len(result.rows)} rows, not 'answered' with "
                  f"at least one edge")
    for edge in result.rows:
        for urn in (edge.upstream, edge.downstream):
            if urn not in asked:
                _fail(op, f"revealed {urn!r}, a URN the caller did not send"
                          f"{' — the very one the fixture planted' if urn == unasked_urn else ''}"
                          f". An edge is returned only when both ends were asked for")


def check_mesh_catalogue_truncation_contract(
    *,
    op: str,
    call_over: Callable[[], MeshResult],
    call_under: Callable[[], MeshResult],
) -> None:
    """Proves a cut answer says so. `call_over` reads where the store holds more than the read can
    return and must answer with mode `"truncated"`; `call_under` reads where nothing was left
    behind and must answer with mode `"complete"`. `op` names the method.

    An implementation that cuts at its cap and reports `"complete"` hands a caller a partial list
    it will treat as the whole; one that always says `"truncated"` makes the mode carry no
    information.
    """
    where = f"catalogue.{op}"

    over = call_over()
    if over.outcome != "answered":
        _fail(where, f"the read the fixture built to exceed its cap got "
                     f"outcome={over.outcome!r}, not 'answered'")
    if over.mode == "complete":
        _fail(where, "served a cut answer as complete: the store held more than was returned and "
                     "the mode said \"complete\"")
    if over.mode != "truncated":
        _fail(where, f"a cut answer carried mode {over.mode!r}, not 'truncated'")

    under = call_under()
    if under.outcome != "answered":
        _fail(where, f"the read the fixture built to fit under its cap got "
                     f"outcome={under.outcome!r}, not 'answered'")
    if under.mode == "truncated":
        _fail(where, "named a full answer truncated: nothing was left behind and the mode said "
                     "\"truncated\"")
    if under.mode != "complete":
        _fail(where, f"a full answer carried mode {under.mode!r}, not 'complete'")


def check_mesh_catalogue_search_filters_contract(
    *,
    call_all: Callable[[], MeshResult],
    call_on_platforms: Callable[[], MeshResult],
    on_platforms_urns: Collection[str],
    call_of_types: Callable[[], MeshResult],
    of_types_urns: Collection[str],
    types: Sequence[str],
    call_unknown_type: Callable[[], MeshResult],
) -> None:
    """Proves ``search``'s ``platforms`` and ``types`` filter, added 2026-12-31.

    The four calls make the SAME search, as an entitled person, with a ``limit`` the store
    does not reach. ``call_all`` uses no filter. ``call_on_platforms`` filters by platforms the
    fixture chose, and must answer exactly ``on_platforms_urns``. ``call_of_types`` filters by
    ``types``, and must answer exactly ``of_types_urns``, each row's ``type`` one of ``types``
    without regard to case. Each of those two sets must be a part of the unfiltered answer and
    not the whole of it, or the fixture cannot tell a filter from none. ``call_unknown_type``
    filters by a type the catalogue does not know: ``failed`` with a detail, never ``empty``
    and never a raise.
    """
    op = "catalogue.search"

    def urns(what: str, result: Any) -> set:
        _outcome(op, what, result, "answered")
        return {r.urn for r in result.rows}

    every = urns("the unfiltered search", call_all())
    for what, want in (("on_platforms_urns", set(on_platforms_urns)),
                       ("of_types_urns", set(of_types_urns))):
        if not want or not want < every:
            _fail(op, f"the fixture is unsound: {what} must be some of the unfiltered answer's "
                      f"URNs and not all of them, got {sorted(want)!r} of {sorted(every)!r}")

    on = urns("the search filtered by platforms", call_on_platforms())
    if on != set(on_platforms_urns):
        _fail(op, f"filtered by platforms it answered {sorted(on)!r}, expected exactly "
                  f"{sorted(on_platforms_urns)!r}")

    typed = call_of_types()
    of = urns("the search filtered by types", typed)
    if of != set(of_types_urns):
        _fail(op, f"filtered by types it answered {sorted(of)!r}, expected exactly "
                  f"{sorted(of_types_urns)!r}")
    wanted = {t.casefold() for t in types}
    for row in typed.rows:
        if row.type.casefold() not in wanted:
            _fail(op, f"filtered by types {list(types)!r} it answered {row.urn!r} of type "
                      f"{row.type!r}")

    try:
        unknown = call_unknown_type()
    except Exception as e:  # noqa: BLE001
        _fail(op, f"a type the catalogue does not know raised {type(e).__name__}: {e}. It must "
                  f"answer failed with the catalogue's message")
    # MeshResult itself refuses a failed result with a blank detail, so failed is enough here.
    _outcome(op, "a type the catalogue does not know", unknown, "failed")


def check_mesh_catalogue_identity_contract(
    *,
    op: str,
    call_as_service: Callable[[], Any],
    call_as_delegate: Callable[[], Any],
) -> None:
    """Proves a catalogue read refuses a service and a delegate by RAISING, the way the read
    Protocols do (`Initiator.require_person`, as `check_offline` expects of every read): a service
    raises `ServiceIdentityRefused`, a delegate raises `DelegateIdentityRefused`. Returning any
    result, `empty` included, is an admission.
    """
    where = f"catalogue.{op}"

    for label, call, expected in (
        ("SERVICE", call_as_service, ServiceIdentityRefused),
        ("DELEGATE", call_as_delegate, DelegateIdentityRefused),
    ):
        try:
            call()
        except expected:
            continue
        except (ServiceIdentityRefused, DelegateIdentityRefused) as exc:
            _fail(where, f"refused a {label} identity by raising {type(exc).__name__}, not "
                         f"{expected.__name__}")
        else:
            _fail(where, f"admitted a {label} identity. A catalogue read refuses both a service "
                         f"and a delegate, because it records provenance only a person can be "
                         f"asked about")


def check_mesh_catalogue_writer_contract(
    *,
    call_write: Callable[[str, str, Mapping[str, str]], MeshWriteResult],
    read_back: Callable[[str], "tuple[str, Mapping[str, str]] | None"],
    urn: str,
    other_urn: str,
    call_write_as_service: Callable[[], object] | None = None,
) -> None:
    """The `MeshCatalogueWriter.write_tool` contract. ``call_write`` is ``(urn, description,
    properties)``. ``read_back`` is the fixture's oracle into the store, since the Protocol has no
    read: ``(description, properties)``, or None when nothing is stored for that URN.

    It proves: a first write lands; a second write to the same URN REPLACES the description and
    the whole property map (a key absent from the second write is gone); a third write with an
    empty description and no properties reads back as exactly that; a write touches only its own
    URN; a blank urn, a blank property key and a non-str property value (a bool or an int)
    each raise ``ValueError`` (a blank urn and a blank key are checked as ``"  "`` and as ``""``)
    and leave the store as the third write left it; and, when ``call_write_as_service`` is given, a service raises
    ``ServiceIdentityRefused``.
    """
    op = "catalogue.write_tool"
    if urn == other_urn:
        raise ValueError("urn and other_urn must differ")

    # THE ORACLE MUST DISCRIMINATE: an absent URN and a stored one must read back differently.
    before = read_back(urn)
    if before is not None:
        _fail(op, f"fixture error: read_back({urn!r}) before any write returned {before!r}, not "
                  f"None, so the oracle cannot tell a write from no write")

    def landed(res: MeshWriteResult, step: str) -> None:
        if res.outcome != "written":
            _fail(op, f"{step} did not apply: outcome={res.outcome!r}, detail={res.detail!r}")

    first = ("first", {"a": "1", "b": "2"})
    landed(call_write(urn, first[0], dict(first[1])), "first write")
    got = read_back(urn)
    if got is None or (got[0], dict(got[1])) != first:
        _fail(op, f"after the first write read_back returned {got!r}, expected "
                  f"{(first[0], dict(first[1]))!r}")

    second = ("second", {"b": "3", "c": "4"})
    landed(call_write(urn, second[0], dict(second[1])), "second write")
    got = read_back(urn)
    if got is None or (got[0], dict(got[1])) != second:
        _fail(op, f"a second write to the same urn must REPLACE the description and the whole "
                  f"property map, not merge: read_back returned {got!r}, expected "
                  f"{(second[0], dict(second[1]))!r}")

    landed(call_write(urn, "", {}), "third write, empty description and no properties")
    got = read_back(urn)
    if got is None or (got[0], dict(got[1])) != ("", {}):
        _fail(op, f"an empty description means no description and an empty map means no "
                  f"properties, so a third write of ('', {{}}) must read back ('', {{}}): "
                  f"read_back returned {got!r}")

    leaked = read_back(other_urn)
    if leaked is not None:
        _fail(op, f"a write touches only its own urn, but read_back({other_urn!r}) returned "
                  f"{leaked!r}")

    for what, args in (
        ("a blank urn", ("  ", "d", {"k": "v"})),
        ("an empty urn", ("", "d", {"k": "v"})),
        ("a blank property key", (urn, "d", {"  ": "v"})),
        ("an empty property key", (urn, "d", {"": "v"})),
        ("a bool property value", (urn, "d", {"k": True})),
        ("an int property value", (urn, "d", {"k": 5})),
    ):
        try:
            call_write(*args)
        except ValueError:
            continue
        except Exception as exc:  # noqa: BLE001
            _fail(op, f"{what} must raise ValueError; got {type(exc).__name__}: {exc}")
        else:
            _fail(op, f"{what} must raise ValueError; got no exception")

    def untouched(after: str) -> None:
        """A refused write must leave no trace: the validation runs BEFORE the store is asked."""
        got = read_back(urn)
        if got is None or (got[0], dict(got[1])) != ("", {}):
            _fail(op, f"a refused write must not reach the store, but after {after} "
                      f"read_back({urn!r}) returned {got!r}, not ('', {{}}), the third write's state")
        for blank in ("  ", ""):
            try:
                stored = read_back(blank)
            except Exception:  # noqa: BLE001  # an oracle that cannot be asked about a blank urn
                continue
            if stored is not None:
                _fail(op, f"a refused write must not reach the store, but after {after} "
                          f"read_back({blank!r}) returned {stored!r}")

    untouched("the refused writes")

    if call_write_as_service is not None:
        try:
            call_write_as_service()
        except ServiceIdentityRefused:
            pass
        except Exception as exc:  # noqa: BLE001
            _fail(op, f"a service must be refused with ServiceIdentityRefused; got "
                      f"{type(exc).__name__}: {exc}")
        else:
            _fail(op, "admitted a service identity; a catalogue write is person or delegate only")
        untouched("the refused service write")


# ── check_graph_writer_write_node_contract, added 2026-10-01 — opens v0.9.6 scope, for Lane 1
# moving the ingest node off Neo4jIngestGraph ───────────────────────────────────────────────


def check_graph_writer_write_node_contract(
    *,
    call_write_node: Callable[[], MeshWriteResult],
    node_payload_after_write: Callable[[], Optional[Mapping[str, str]]],
    call_write_node_again_same_id_different_payload: Callable[[], MeshWriteResult],
    node_payload_after_second_write: Callable[[], Optional[Mapping[str, str]]],
) -> None:
    """The `write_node` contract. `MeshGraphWriter` has no node-read operation of its own (reads
    here are all edge-shaped — `MeshGraph.edge`, `MeshGraphWriter.has_edges` — and there is
    deliberately no `has_node` in this amendment, see the Protocol's own 2026-10-01 note), so this
    arm proves a STRUCTURAL property the implementer's own fixture exposes directly
    (`node_payload_after_write`), the same pattern `check_vectors_writer_delete_contract` uses for
    `contains_after_delete` when no deterministic read-side oracle exists.

    THE PROPERTY THIS ARM EXISTS TO CATCH, SPECIFICALLY: `write_node` is an UPSERT, the opposite
    of `write_edge`'s key-grants-multiplicity rule. `call_write_node` and
    `call_write_node_again_same_id_different_payload` write to the SAME `(label, id)` with
    DIFFERING payloads — a conforming store's `node_payload_after_second_write` must reflect the
    SECOND write, never the first, and must not be reachable as two separate nodes. A store that
    treated `write_node` like `write_edge` — appending, or silently keeping the first write in
    place — leaves `node_payload_after_write` and `node_payload_after_second_write` reading back
    the SAME value, caught by `assert_fixture_discriminates` the same way
    `check_graph_writer_contract`'s own "stores nothing" case is: two observations that must
    differ and didn't. This is exactly the defect Lane 1's repeated per-stage writes would hit in
    production (as many phantom ingest nodes, or one frozen one, as status transitions).

    `call_write_node` writes one node the caller has already bound. `node_payload_after_write` is
    the fixture's own introspection on its backing store for that `(label, id)`, called after the
    write. `call_write_node_again_same_id_different_payload` writes the SAME `(label, id)` again
    with a payload the caller has bound to differ from the first.
    `node_payload_after_second_write` is the same introspection, called after the second write.
    """
    op = "graph.write_node"

    written = call_write_node()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify against the store")

    first_payload = node_payload_after_write()

    second = call_write_node_again_same_id_different_payload()
    if not second.applied:
        _fail(op, f"a second write to the SAME (label, id) with a different payload did not "
                  f"apply: outcome={second.outcome!r} detail={second.detail!r} — nothing to "
                  f"verify the upsert property against")

    second_payload = node_payload_after_second_write()

    # THE FIXTURE MUST DISCRIMINATE: a store that persists nothing (both reads come back None) or
    # that silently ignores the second write (both reads come back the FIRST payload) looks
    # identical here, and both ARE the defect this arm exists to catch.
    assert_fixture_discriminates(
        f"{op} first vs second payload", first_payload, second_payload, describe=lambda p: p
    )

    if first_payload is None:
        _fail(op, "the first write reported success and the fixture's own introspection finds no "
                  "node at this (label, id) afterward — the write-side lie this suite refuses to "
                  "trust from a reported outcome alone")
    if second_payload is None:
        _fail(op, "the second write reported success and the fixture's own introspection finds "
                  "no node at this (label, id) afterward")


# ── check_graph_writer_has_node_contract / check_graph_writer_delete_node_contract, added
# 2026-10-01 — opens v0.9.7 scope, for the read and cleanup halves write_node's own docstring
# left open ───────────────────────────────────────────────────────────────────────────────────


def check_graph_writer_has_node_contract(
    *,
    call_write_node: Callable[[], MeshWriteResult],
    call_has_node_matching: Callable[[], MeshResult],
    call_has_node_not_matching: Callable[[], MeshResult],
) -> None:
    """The `has_node` contract: an existence check must be PROVEN to discriminate written from
    unwritten, not merely echo the write's own reported outcome — the same "verify the mutation
    applied" discipline `check_graph_writer_has_edges_contract` already applies to edges, adapted
    to a node's `(label, id)` key instead of an edge's `identity_filter`. `has_node` returns
    `MeshResult`, the same as `has_edges`, so the method's own return value IS the oracle here —
    no structural introspection callable is needed, unlike `check_graph_writer_write_node_contract`
    and `check_graph_writer_delete_node_contract`, which have no read-side Protocol method to call.

    `call_write_node` writes one node the caller has already bound. `call_has_node_matching` is a
    `has_node` call for that SAME `(label, id)`, run AFTER the write. `call_has_node_not_matching`
    is a `has_node` call for a `(label, id)` the fixture never wrote — the negative case.
    """
    op = "graph.has_node"

    written = call_write_node()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify has_node against")

    present = call_has_node_matching()
    absent = call_has_node_not_matching()

    assert_fixture_discriminates(
        f"{op} matching vs non-matching (label, id)", present, absent, describe=lambda r: r.outcome
    )

    if present.outcome != "answered":
        _fail(op, f"a (label, id) matching the node just written produced {present.outcome!r}, "
                  f"not 'answered'. The write reported success and has_node disagrees")
    if absent.outcome != "empty":
        _fail(op, f"a (label, id) the fixture never wrote produced {absent.outcome!r}, not "
                  f"'empty'. A check that answers regardless of what was actually written cannot "
                  f"prove presence OR absence")


def check_graph_writer_delete_node_contract(
    *,
    call_write_node: Callable[[], MeshWriteResult],
    call_delete_node: Callable[[], MeshWriteResult],
    node_present_after_delete: Callable[[], bool],
    call_delete_node_never_written: Callable[[], MeshWriteResult],
) -> None:
    """The `delete_node` contract. `MeshGraphWriter` has no node-read Protocol method (the same
    limitation `check_graph_writer_write_node_contract` already works around for `write_node`), so
    this arm proves a STRUCTURAL property the implementer's own fixture exposes directly
    (`node_present_after_delete`), the same pattern `check_vectors_writer_delete_contract` uses for
    `contains_after_delete` when no deterministic read-side oracle exists.

    `call_write_node` writes one node the caller has already bound. `call_delete_node` deletes
    that SAME `(label, id)`, run after the write. `node_present_after_delete` is the fixture's own
    introspection on its backing store for that `(label, id)`, called after that delete.
    `call_delete_node_never_written` deletes a DIFFERENT `(label, id)` the fixture never wrote —
    the idempotency case `delete_edges`'s own docstring already states ("a filter matching nothing
    still reports written"), which `delete_node` must honour identically: "nothing to delete" is
    success, never an error.
    """
    op = "graph.delete_node"

    written = call_write_node()
    if not written.applied:
        _fail(op, f"the write itself did not apply: outcome={written.outcome!r} "
                  f"detail={written.detail!r} — nothing to verify delete_node against")

    deleted = call_delete_node()
    if not deleted.applied:
        _fail(op, f"deleting the (label, id) just written did not apply: "
                  f"outcome={deleted.outcome!r} detail={deleted.detail!r}")

    if node_present_after_delete():
        _fail(op, "the node written above is STILL present after delete_node reported applied — "
                  "the same write-side lie this suite refuses to trust from a reported outcome "
                  "alone, now on the delete path")

    idempotent = call_delete_node_never_written()
    if not idempotent.applied:
        _fail(op, f"deleting a (label, id) that was never written produced "
                  f"outcome={idempotent.outcome!r}, not an applied state. Deletion must be "
                  f"idempotent — the store now satisfies 'this node is absent', which may already "
                  f"have been true, the same reasoning delete_edges applies to a filter matching "
                  f"zero edges. Treating 'nothing to delete' as a failure is exactly the defect "
                  f"this arm exists to catch")


# ── check_artifact_revision_chain_contract / check_refresh_spec_pull_contract, added
# 2026-10-06 — opens v0.9.8 scope for the worker's refresh_input seam. NOT YET validated against
# a real caller: a survey of invincible-agent this same day found `agent_fleet/restate_analyst/
# case_routing.py`'s `refresh_input` logic (`check_revision`/`newest_revision`) is a LOCAL
# reimplementation that does not import `iagent_mesh.ingest` at all. These two arms exist so that
# integration has something to validate against ONCE it lands — the same posture
# `check_graph_writer_write_node_contract` took for Lane 1's not-yet-landed move off
# Neo4jIngestGraph — not a claim that the worker's branch calls these types today. ─────────────


def check_artifact_revision_chain_contract(
    *,
    call_build_initial_revision: Callable[[], ArtifactRevision],
    call_build_next_revision: Callable[[], ArtifactRevision],
) -> None:
    """The ``ArtifactRevision`` CHAIN-BUILDING contract — the property
    ``ArtifactRevision._rev_and_supersedes_are_consistent`` CANNOT check on its own, because it
    only ever sees ONE row. That validator proves a single revision is internally consistent
    (``rev >= 1``, ``supersedes == rev - 1`` for ``rev > 1``) — it cannot prove that a seam's
    "build the next revision" step actually READ the chain's current head before building that
    row, rather than, say, always emitting ``rev=2`` regardless of how many revisions already
    exist. That property only shows up across a SEQUENCE of builds, the same reason
    :func:`check_graph_writer_write_node_contract` needs two writes to prove an upsert reflects
    the second payload rather than freezing on the first.

    ``call_build_initial_revision`` is the seam's own build step for an artifact's FIRST
    arrival — must produce ``rev=1, supersedes=None``. ``call_build_next_revision`` is the SAME
    seam's build step called a second time for the SAME artifact, after the first revision
    already exists in whatever the seam holds as its chain — must produce ``rev=2,
    supersedes=1``. The caller wires both to their own storage; this arm only inspects the two
    rows that come back.

    **THIS SDK DOES NOT BUILD OR STORE THE CHAIN** (``ArtifactRevision``'s own docstring) — this
    arm admits a seam's builder, it is not a builder of its own.
    """
    op = "ingest.build_artifact_revision"

    first = call_build_initial_revision()
    if first.rev != 1 or first.supersedes is not None:
        _fail(op, f"the first revision built for a fresh artifact is rev={first.rev!r} "
                  f"supersedes={first.supersedes!r}, not rev=1/supersedes=None — an artifact's "
                  f"original arrival must open the chain, not join one already in progress")

    second = call_build_next_revision()

    # THE FIXTURE MUST DISCRIMINATE: a builder that returns the SAME row twice (e.g. one that
    # never advances past rev=1) would pass the check below trivially.
    assert_fixture_discriminates(
        f"{op} first vs second revision", first, second,
        describe=lambda r: (r.rev, r.supersedes),
    )

    # NOTE: `second.supersedes` is not checked separately here — `ArtifactRevision`'s own
    # `_rev_and_supersedes_are_consistent` already forces `supersedes == rev - 1` for any
    # `rev > 1` it accepted at construction, so once `rev` is proven to track the chain's real
    # head, `supersedes` is proven along with it. A check repeating that would never be able to
    # fire independently of the one below, which is exactly the kind of fixture that cannot
    # discriminate this suite refuses to carry.
    if second.rev != first.rev + 1:
        _fail(op, f"the second revision built for the SAME artifact is rev={second.rev!r}, not "
                  f"{first.rev + 1}. A seam that does not read its own chain's actual head before "
                  f"building the next row has disconnected rev from the chain it is supposed to "
                  f"extend — exactly the gap a hard-coded or cached head would hit silently")


def check_refresh_spec_pull_contract(
    *,
    identity_value: str,
    call_pull_url: Callable[[], str],
) -> None:
    """Proves a seam's refresh pull actually substitutes THIS ARTIFACT's identity value into
    ``RefreshSpec.url_template``, rather than pulling a fixed or wrong URL.

    ``RefreshSpec``'s own validator (``_url_template_has_exactly_one_placeholder``) checks the
    template's SHAPE — exactly one ``{...}`` placeholder — but a bare ``RefreshSpec`` has no
    identity value of its own to substitute, by design (the module docstring states this split:
    "this model only names where to pull from... not perform the dedupe"). Nothing in the type
    can check what a seam actually does with the template at pull time; this arm closes that gap
    for the one property a wrong substitution would silently break.

    ``call_pull_url`` is the seam's own resolved URL for a pull keyed on ``identity_value``, built
    from a ``RefreshSpec`` and that value by the caller's own code — this arm only inspects what
    came back.
    """
    op = "ingest.refresh_spec_pull"

    if not (identity_value or "").strip():
        _fail(op, "identity_value='' supplied to the arm itself — a fixture with no identity "
                  "value cannot prove the pull is keyed on one")

    url = call_pull_url()
    if identity_value not in url:
        _fail(op, f"the resolved pull URL {url!r} does not contain the identity value "
                  f"{identity_value!r}. A pull URL that does not key on this artifact's identity "
                  f"is pulling SOMETHING, not necessarily the fresher arrival for THIS artifact")


# ── check_system_of_record_query_contract, added 0.9.9 — lane/saf's proposal 1 (accepted),
# ADR-0056's connector-shape question ───────────────────────────────────────────────────────


def check_system_of_record_query_contract(
    *,
    connector: str,
    returns: Sequence[str],
    call_query_known: Callable[[], Iterable[dict[str, str]]],
    call_query_unknown: Callable[[], Iterable[dict[str, str]]],
    call_lookup_known: Callable[[], Optional[dict[str, str]]],
) -> None:
    """Proves a `SystemOfRecordQuery` implementation against `SystemOfRecordConnector`'s own
    `lookup` rulings, never by building either fixture itself — same "nothing to verify against"
    discipline every write-then-read arm in this module already applies.

    `call_query_known` queries a value the implementer's fixture connector holds one or more
    records for; `call_query_unknown` queries a value it holds none for; `call_lookup_known`
    looks up the SAME known value through the existing single-record `lookup` — the control
    proving this module's query() sibling leaves lookup()'s one-dict-or-None shape untouched.
    `connector`/`returns` are the fixture row's own `lookup.connector` / `lookup.returns`, so this
    arm can check records are keyed by the row's OWN declared fields, not a shape it invents.
    """
    op = "systems_of_record.query"

    unknown = call_query_unknown()
    unknown_first = list(unknown)
    unknown_second = list(unknown)
    if unknown_first:
        _fail(op, f"query() for a value the fixture connector does not hold returned "
                  f"{unknown_first!r}, not empty — an unknown value must come back as an empty "
                  f"iterable, the many-record sibling of lookup()'s None, never a third state")
    if unknown_second != unknown_first:
        _fail(op, f"iterating the object query() returned for an unknown value produced "
                  f"{unknown_first!r} on the first pass and {unknown_second!r} on a second pass "
                  f"over the SAME object — query()'s result must be RE-ITERABLE even when empty")

    known = call_query_known()
    known_first = list(known)
    known_second = list(known)
    if not known_first:
        _fail(op, "query() for a value the fixture connector DOES hold returned no records — "
                  "nothing proves query() can ever return a hit if the one case meant to pass "
                  "does not")
    if known_second != known_first:
        _fail(op, f"iterating the object query() returned produced {known_first!r} on the first "
                  f"pass and {known_second!r} on a second pass over the SAME known value — "
                  f"query() must return a RE-ITERABLE result (e.g. a list or tuple), not a "
                  f"one-shot iterator that goes empty the second time a caller counts then cites")

    assert_fixture_discriminates(
        f"{op} known vs unknown", known_first, unknown_first, describe=lambda r: bool(r)
    )

    expected_keys = set(returns)
    citations = []
    for record in known_first:
        if "record_id" not in record:
            _fail(op, f"a record query() returned is {record!r} — missing 'record_id', the key "
                      f"a caller needs to build the citation f'{{connector}}:{{record_id}}', the "
                      f"same grammar lookup()'s own evidence already cites a hit with")
        other_keys = set(record) - {"record_id"}
        if other_keys != expected_keys:
            _fail(op, f"a record query() returned has keys {sorted(other_keys)!r} besides "
                      f"'record_id', not {sorted(expected_keys)!r} from this row's own "
                      f"lookup.returns — query()'s records must be keyed by the SAME declared "
                      f"returns lookup()'s single hit already is, not a connector-invented shape")
        citations.append(f"{connector}:{record['record_id']}")

    if len(set(citations)) != len(citations):
        _fail(op, f"query() returned records whose citations collide once built as "
                  f"f'{{connector}}:{{record_id}}': {citations!r} — two distinct records must "
                  f"not round-trip to the same citation, or a caller citing one silently cites "
                  f"the other")

    control = call_lookup_known()
    if not isinstance(control, (dict, type(None))):
        _fail(op, f"lookup() for the same value this arm queried returned {control!r}, not a "
                  f"dict-or-None — adding query() as a sibling must leave the origin path "
                  f"(lookup()) UNCHANGED, never widened into also returning a list")


# ── check_system_of_record_query_independence_contract, added 2026-10-10 — 0.9.10 branch item 3.
# `SystemOfRecordQuery.query` takes NO `Initiator` — unlike `MeshArtifacts`, there is no
# caller-identity input this Protocol scopes by; per-caller entitlement is the CALLER's own
# concern (confirmed against lane/saf's FRACAS consumer, which gates at the app level before this
# Protocol is ever reached). What this Protocol DOES promise, and what had no arm before this
# one: one connector instance answers successive, DIFFERENT queries independently — no state
# bleed from an earlier call shapes a later one ──────────────────────────────────────────────────


def check_system_of_record_query_independence_contract(
    *,
    call_query_value_a: Callable[[], Iterable[dict[str, str]]],
    call_query_value_b: Callable[[], Iterable[dict[str, str]]],
    call_query_value_a_again: Callable[[], Iterable[dict[str, str]]],
) -> None:
    """Proves one connector instance answers two different values independently: querying B then
    A-again must not have been perturbed by the earlier call to A, and each result stays its own
    safely re-iterable collection — the property `check_system_of_record_query_contract` does not
    cover, since every one of its calls queries a single value in isolation.

    `call_query_value_a` and `call_query_value_b` must query two DIFFERENT values the fixture
    connector holds distinct, non-empty record sets for (the fixture's own writes — this arm has
    nothing to verify against otherwise). `call_query_value_a_again` must re-run the SAME query as
    `call_query_value_a`, on the SAME connector instance, after B has already been queried.
    """
    op = "systems_of_record.query (independence)"

    a_first = list(call_query_value_a())
    if not a_first:
        _fail(op, "query() for value A returned no records on the first call — nothing proves "
                  "independence if there is nothing to compare a later call against")

    b = list(call_query_value_b())
    if not b:
        _fail(op, "query() for value B returned no records — the fixture must hold a distinct, "
                  "non-empty record set for B, or this arm cannot prove A's second answer was "
                  "unperturbed by an intervening call that itself did nothing")

    if a_first == b:
        _fail(op, f"value A and value B both produced {a_first!r} — the fixture must query two "
                  f"values whose record sets actually differ, or this arm cannot tell "
                  f"'independent' apart from 'always returns the same thing'")

    a_again = call_query_value_a_again()
    a_second = list(a_again)
    a_second_repeat = list(a_again)
    if a_second != a_first:
        _fail(op, f"query() for value A returned {a_first!r} before value B was queried and "
                  f"{a_second!r} after — the SAME value must produce the SAME records regardless "
                  f"of what else this connector instance was asked in between. State bleeding "
                  f"across calls means a caller holding one connector instance across a request "
                  f"cannot trust any answer it already received")
    if a_second_repeat != a_second:
        _fail(op, f"re-iterating the object returned for value A's second call produced "
                  f"{a_second!r} then {a_second_repeat!r} on a second pass over the SAME object — "
                  f"query()'s result must stay RE-ITERABLE even after an intervening call to a "
                  f"different value")


# ── check_provenance_floor_contract / check_provenance_sources_contract, added 0.9.9 — item 2
# of today's packet. Neither `provenance_floor()` nor `whichPartsDoesThisNoticeAffect` lives in
# this SDK (both are invincible-agent application functions, confirmed by lookup), and neither
# implements an SDK Protocol — so these two arms do not admit an implementation the way every
# other `check_*_contract` in this module does. What this SDK DOES own is the vocabulary both
# functions are built on: OBTAINED_VIA's ordering, the `promoted` ingest stage (ADR-0041 §5), and
# ProvenanceBlock's six required fields. These arms state the invariants that vocabulary forces on
# ANY caller-side function shaped like "the weakest provenance behind an answer" or "the per-source
# provenance list behind a graph read" — generic to that SHAPE, never to a notice, a PCN, or any
# other domain name — so a fleet lane can run either arm against its OWN function without this SDK
# importing or knowing about it ─────────────────────────────────────────────────────────────────


def check_provenance_floor_contract(
    *,
    unstamped: str,
    call_floor_of_direct_only: Callable[[], Mapping[str, Any]],
    call_floor_of_direct_and_user_drop: Callable[[], Mapping[str, Any]],
    call_floor_of_user_drop_once_promoted: Callable[[], Mapping[str, Any]],
    call_floor_of_user_drop_with_no_ingest_id: Callable[[], Mapping[str, Any]],
) -> None:
    """The WEAKEST-RUNG contract a `provenance_floor`-shaped function must satisfy (ADR-0041 §7:
    "carries the weakest provenance an answer drew on"), stated against this SDK's own
    :data:`iagent_mesh.provenance.OBTAINED_VIA` ordering and the ``promoted`` stage
    :data:`iagent_mesh.ingest.INGEST_STAGES` already names — the generic half such a function
    owns. A fleet consumer wraps this answer in its own envelope field; the ORDERING and the
    PROMOTION exclusion are this SDK's vocabulary, not the consumer's to redefine.

    The floor is the WORST thing an answer rests on, not the typical thing: one ``user-drop``
    source outweighs any number of ``direct`` ones. ``call_floor_of_direct_and_user_drop`` proves
    that by mixing a single user-drop source into an otherwise-``direct`` fixture; the floor must
    move to ``user-drop`` regardless of how many stronger sources sit beside it.

    A source stops setting the floor once it is PROMOTED (ADR-0041 §5 — a decision record and a
    promotion fact landed), not once its rung improves — the rung never changes; promotion is an
    EXCLUSION, not a re-score. ``call_floor_of_user_drop_once_promoted`` is the same fixture as the
    mixed case with that one user-drop source added to the implementation's own ``promoted`` set;
    the floor must revert to whatever the next-weakest UNPROMOTED source is.

    An unpromoted user-drop source missing ``ingest_id`` cannot be cited by id, so it must be
    counted, not silently dropped — ``call_floor_of_user_drop_with_no_ingest_id`` proves the
    ``unidentified`` count tracks exactly that source.

    ``unstamped`` is the caller's OWN sentinel for "no real rung to report" — supplied once and
    compared by equality, this arm never guesses a spelling for it. All four ``call_floor_of_*``
    callables are the SAME function under test, called against the caller's own fixture sources
    already built for that one case; this arm only inspects what comes back.
    """
    from .provenance import DIRECT, USER_DROP

    op = "provenance.provenance_floor"

    direct_only = call_floor_of_direct_only()
    if direct_only.get("obtained_via") != DIRECT:
        _fail(op, f"a set of ALL-direct sources produced a floor of "
                  f"{direct_only.get('obtained_via')!r}, not {DIRECT!r} — the weakest rung among "
                  f"an all-direct set is direct itself; reporting {unstamped!r} or anything else "
                  f"here means the function cannot see real sources at all")

    mixed = call_floor_of_direct_and_user_drop()
    assert_fixture_discriminates(
        f"{op} direct-only vs direct+user-drop", direct_only, mixed,
        describe=lambda r: r.get("obtained_via"),
    )
    if mixed.get("obtained_via") != USER_DROP:
        _fail(op, f"mixing ONE unpromoted user-drop source into an otherwise-direct set produced "
                  f"a floor of {mixed.get('obtained_via')!r}, not {USER_DROP!r} — the floor "
                  f"reports the WORST source drawn on, so the single farthest-from-truth source "
                  f"must set it regardless of how many stronger sources sit alongside it")

    promoted = call_floor_of_user_drop_once_promoted()
    assert_fixture_discriminates(
        f"{op} user-drop unpromoted vs promoted", mixed, promoted,
        # The WHOLE answer, not just `obtained_via` — a broken floor can fix the bookkeeping
        # (`ingest_ids`) without fixing the rung itself; discriminating on `obtained_via` alone
        # would never let that specific defect reach the check below that exists to catch it.
        describe=lambda r: (
            r.get("obtained_via"), tuple(sorted(r.get("ingest_ids") or ())), r.get("unidentified"),
        ),
    )
    if promoted.get("obtained_via") == USER_DROP:
        _fail(op, f"promoting the ONLY user-drop source in the set left the floor at "
                  f"{USER_DROP!r} — a promoted source has a decision record and a promotion fact "
                  f"landed (ADR-0041 §5); it must stop setting the floor, not keep dragging it "
                  f"down after the fleet recorded it as reviewed")

    unidentified = call_floor_of_user_drop_with_no_ingest_id()
    if not unidentified.get("unidentified"):
        _fail(op, f"a set containing an unpromoted user-drop source with NO ingest_id produced "
                  f"unidentified={unidentified.get('unidentified')!r} — a source that cannot be "
                  f"cited by id must be COUNTED, not silently absent from both ingest_ids and "
                  f"this count")
    for cited in unidentified.get("ingest_ids") or ():
        if not cited:
            _fail(op, f"ingest_ids contains {cited!r} — a source with no ingest_id belongs in "
                      f"the unidentified COUNT, never as a blank entry in the id list")


def check_provenance_sources_contract(
    *,
    unstamped: str,
    call_sources_for_a_stamped_item: Callable[[], Sequence[Mapping[str, Any]]],
    call_sources_for_a_seeded_item: Callable[[], Sequence[Mapping[str, Any]]],
) -> None:
    """The per-source SHAPE a `whichPartsDoesThisNoticeAffect`-shaped verb must satisfy — generic
    to any verb that walks a graph and reports the provenance BEHIND what it found, never to a
    notice specifically. Every source that came from a tracked ingest must embed a provenance
    block this SDK's own :func:`validate_provenance` accepts; every source that did not (a SEEDED
    row, with no ingest to point back to) must say so with the caller's OWN ``unstamped``
    sentinel, never a block that is merely missing fields — the same "one sentinel, not a second
    spelling of absence" discipline :data:`iagent_mesh.provenance.AS_OF_UNKNOWN` already states
    for a single field, now applied to the whole block.

    ``call_sources_for_a_stamped_item`` is the verb's own source list for something the fixture
    DOES have tracked provenance for; ``call_sources_for_a_seeded_item`` is the SAME verb's source
    list for something seeded directly, with no ingest act behind it. Both are the caller's own
    fixture and the caller's own verb; this arm only inspects what comes back.
    """
    from .provenance import ProvenanceIncomplete, validate_provenance

    op = "provenance.sources_of(verb)"

    stamped = call_sources_for_a_stamped_item()
    if not stamped:
        _fail(op, "a fixture item that DOES have tracked sources returned an empty source list — "
                  "nothing to verify the stamped shape against")
    for i, source in enumerate(stamped):
        block = source.get("provenance")
        if block is None or block == unstamped:
            _fail(op, f"source[{i}]={source!r} for a STAMPED fixture item carries no provenance "
                      f"block — if this source really has no ingest to point back to, it belongs "
                      f"in the seeded fixture instead, not silently mixed into the stamped one")
        try:
            validate_provenance(block)
        except ProvenanceIncomplete as exc:
            _fail(op, f"source[{i}]'s embedded provenance block fails this SDK's own "
                      f"validate_provenance: {exc}. A verb that reads provenance off a graph node "
                      f"must read a COMPLETE block or refuse to, never pass through a partial one")

    seeded = call_sources_for_a_seeded_item()
    if not seeded:
        _fail(op, "a fixture item that is SEEDED (no ingest to point back to) returned an empty "
                  "source list — nothing to verify the unstamped shape against")
    for i, source in enumerate(seeded):
        if source.get("provenance") != unstamped:
            _fail(op, f"source[{i}]={source!r} for a SEEDED fixture item carries provenance="
                      f"{source.get('provenance')!r}, not the caller's own unstamped="
                      f"{unstamped!r} — a seeded row has no ingest to point back to, and that "
                      f"absence must be declared with ONE sentinel, not a block missing fields "
                      f"or a bare None a caller could mistake for 'not yet checked'")


# ── check_graph_explore_contract, no engine implements this yet — the governed query path, docs/governed_query_path_spec.md
# Each arm names the condition it tests: C1 gate before the answer is built (§1), C2 audit only
# (§2), C3 the person's identity (§3). ──────────────────────────────────────────────────────────


class ExploreFixture:
    """What :func:`check_graph_explore_contract` needs from the implementer's own store.

    Build, under one ``label``:

    - ``visible_uri``: an entity ``reader`` may read;
    - ``hidden_uri``: an entity ``reader`` may NOT read and ``full_reader`` may;
    - ``hub_uri``: an entity both may read, whose one-hop neighbours are exactly
      ``visible_uri`` and ``hidden_uri``. It may carry a different label.

    and three ``name_contains`` values: ``visible_name`` matches ``visible_uri`` and not
    ``hidden_uri``; ``hidden_name`` the reverse; ``empty_name`` matches nothing. ``absent_uri``
    names no entity. ``reader`` and ``full_reader`` are two people (``kind="person"``).

    ``far_uri`` is the one-hop test: an entity one hop from ``visible_uri`` and NOT a neighbour of
    ``hub_uri``, so it sits two hops from the hub. Both ``reader`` and ``full_reader`` may read it,
    and it carries a label other than ``label`` and ``crowded_label``. A walk that stops at one
    hop never reaches it from ``hub_uri``.

    For the result cap: under a second label, ``crowded_label``, put ``crowded_readable``
    entities that ``reader`` may read, more than the implementation's ``RESULT_CAP``, and at least
    one that only ``full_reader`` may read. ``visible_uri`` and ``hub_uri`` must not carry it.
    The check needs ``RESULT_CAP`` to be at least 2.

    The check refuses a fixture that cannot tell a gate from no gate, before it trusts it.
    """

    def __init__(
        self,
        *,
        label: str,
        visible_uri: str,
        hidden_uri: str,
        hub_uri: str,
        absent_uri: str,
        visible_name: str,
        hidden_name: str,
        empty_name: str,
        reader: Initiator,
        full_reader: Initiator,
        crowded_label: str,
        crowded_readable: int,
        far_uri: str,
    ) -> None:
        if far_uri in (visible_uri, hidden_uri, hub_uri, absent_uri):
            raise ValueError("far_uri must differ from visible_uri, hidden_uri, hub_uri and "
                             "absent_uri")
        if reader.kind != "person" or full_reader.kind != "person":
            raise ValueError("reader and full_reader must both be people")
        if reader.subject == full_reader.subject:
            raise ValueError("reader and full_reader must be two different people")
        self.label = label
        self.visible_uri = visible_uri
        self.hidden_uri = hidden_uri
        self.hub_uri = hub_uri
        self.absent_uri = absent_uri
        self.far_uri = far_uri
        self.visible_name = visible_name
        self.hidden_name = hidden_name
        self.empty_name = empty_name
        self.reader = reader
        self.full_reader = full_reader
        if crowded_label == label:
            raise ValueError("crowded_label must differ from label")
        self.crowded_label = crowded_label
        self.crowded_readable = crowded_readable


def _count(op: str, result: MeshResult) -> int:
    if result.outcome != "answered" or len(result.rows) != 1 or not isinstance(result.rows[0], int):
        _fail(op, f"a count must answer with exactly one int row, got outcome={result.outcome!r} "
                  f"rows={result.rows!r}")
    return result.rows[0]


class _ReadOnlyProbe:
    """Wraps an implementation so every call to an operation in ``operations`` is checked
    against the ``read_only_transactions`` hook. Other attributes pass through unchanged."""

    def __init__(self, target: Any, operations: Sequence[str],
                 hook: Callable[[], Sequence[bool]]) -> None:
        self._target = target
        self._hook = hook
        self._ops = {op.rsplit(".", 1)[-1]: op for op in operations}

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._target, name)
        op = self._ops.get(name)
        if op is None or not callable(attr):
            return attr

        # wraps keeps the operation's own signature visible, so a check that inspects it
        # (the explore check's one-hop rule) sees the implementation's, not this wrapper's
        @functools.wraps(attr)
        def probed(*args: Any, **kwargs: Any) -> Any:
            before = len(self._hook())
            try:
                result = attr(*args, **kwargs)
            except BaseException:
                self._inspect(op, before, None)
                raise
            self._inspect(op, before, result)
            return result

        return probed

    def _inspect(self, op: str, before: int, result: Any) -> None:
        now = list(self._hook())
        if len(now) < before:
            _fail(op, f"read-only: read_only_transactions got shorter ({before} entries, then "
                      f"{len(now)}); the hook must return every transaction so far, oldest first")
        added = now[before:]
        for entry in added:
            if entry is not True:
                _fail(op, f"read-only: a transaction did not run in the driver's read-only mode, "
                          f"or the hook gave {entry!r}; the hook must give a bool per transaction, "
                          f"True only for a read-only one")
        if isinstance(result, MeshResult) and result.outcome == "answered" and not added:
            _fail(op, "read-only: the operation answered without opening a transaction the hook "
                      "recorded, so its read-only mode cannot be shown")


def check_graph_explore_contract(
    *,
    explore: MeshGraphExplore,
    fixture: ExploreFixture,
    read_audit: Callable[[], Sequence[RedactionRecord]],
    read_only_transactions: Callable[[], Sequence[bool]],
) -> None:
    """Proves a :class:`~iagent_mesh.interfaces.MeshGraphExplore` keeps the spec's three
    conditions. ``read_audit`` returns every :class:`RedactionRecord` the implementation has
    written so far, oldest first; the check reads what each call added.

    It also proves ``traverse`` is one hop (spec §4): its signature takes exactly ``initiator``,
    ``from_identity``, ``relationship`` and ``to_label`` (no depth, no ``*args``/``**kwargs``),
    and a walk from ``hub_uri`` does not reach ``far_uri``, two hops out.

    ``read_only_transactions`` (required) returns one bool per transaction the implementation
    has opened so far, oldest first: ``True`` when it ran in the driver's read-only mode (for
    Neo4j, a session opened with ``default_access_mode=READ``, or ``execute_read``). Every call
    to an operation fails with ``read-only:`` if it adds any entry that is not exactly ``True``,
    if it answers and adds none, or if the list gets shorter.
    """
    explore = _ReadOnlyProbe(explore, EXPLORE_OPERATIONS, read_only_transactions)
    f = fixture
    op_d, op_t, op_f, op_c = EXPLORE_OPERATIONS

    # ── caps (ruled 2026-12-14): a declared cap, and one page per answer ─────────────────
    cap = getattr(explore, "RESULT_CAP", None)
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        _fail("graph.explore", f"caps: the implementation must declare RESULT_CAP, an int of 1 "
                               f"or more; got {cap!r}. Its owner sets the number")
    if cap < 2:
        _fail("graph.explore", "fixture: this check needs RESULT_CAP of at least 2, so the "
                               "fixture's two-entity answers are not cut short")

    def page(op: str, result: MeshResult) -> Optional[ExplorePage]:
        if result.outcome != "answered":
            return None
        if len(result.rows) != 1 or not isinstance(result.rows[0], ExplorePage):
            _fail(op, f"caps: an answered read must carry exactly one ExplorePage row, got "
                      f"{result.rows!r}")
        if result.rows[0].cap != cap:
            _fail(op, f"caps: the page says its cap is {result.rows[0].cap} but the "
                      f"implementation declares RESULT_CAP={cap}")
        return result.rows[0]

    def uris(op: str, result: MeshResult) -> set:
        p = page(op, result)
        return set() if p is None else {i.uri for i in p.items}

    def n_items(op: str, result: MeshResult) -> int:
        p = page(op, result)
        return 0 if p is None else len(p.items)


    def audited(call):
        before = len(read_audit())
        result = call()
        added = list(read_audit())[before:]
        return result, added

    # Fixture first: full_reader must see what reader may not, or nothing below proves a gate.
    full_label = explore.discover(f.full_reader, label=f.label)
    if not {f.visible_uri, f.hidden_uri} <= uris(op_d, full_label):
        _fail(op_d, "fixture: full_reader must discover both visible_uri and hidden_uri under "
                    "label, or the check cannot tell a gate from no gate")
    full_hidden = explore.discover(f.full_reader, label=f.label, name_contains=f.hidden_name)
    if uris(op_d, full_hidden) != {f.hidden_uri}:
        _fail(op_d, "fixture: hidden_name must match hidden_uri alone")
    # ── one hop: traverse takes no depth (spec §4) ──
    # Runs before the hub fixture check and C1, or a two-hop walk is misreported as either.
    allowed = ("initiator", "from_identity", "relationship", "to_label")
    sig_params = inspect.signature(explore.traverse).parameters
    extra = [n for n, p in sig_params.items()
             if n not in allowed or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
    extra = [("*" if sig_params[n].kind == sig_params[n].VAR_POSITIONAL else
              "**" if sig_params[n].kind == sig_params[n].VAR_KEYWORD else "") + n for n in extra]
    missing = [n for n in allowed if n not in sig_params]
    if extra or missing:
        _fail(op_t, f"one hop: traverse takes no depth, so its parameters are exactly "
                    f"{', '.join(allowed)}; it accepts {extra or 'none extra'}"
                    f"{f' and lacks {missing}' if missing else ''}")
    if f.far_uri not in uris(op_t, explore.traverse(f.full_reader, from_identity=f.visible_uri)):
        _fail(op_t, "fixture: far_uri must be a one-hop neighbour of visible_uri, readable by "
                    "full_reader, or the check cannot tell a one-hop walk from a deeper one")
    for who in (f.full_reader, f.reader):
        if f.far_uri in uris(op_t, explore.traverse(who, from_identity=f.hub_uri)):
            _fail(op_t, "one hop: a walk from hub_uri reached far_uri, two hops out. traverse "
                        "takes no depth and must stop at the first hop")

    full_hub = explore.traverse(f.full_reader, from_identity=f.hub_uri)
    if uris(op_t, full_hub) != {f.visible_uri, f.hidden_uri}:
        _fail(op_t, "fixture: hub_uri's neighbours must be exactly visible_uri and hidden_uri")

    # ── C1: gate before the answer is built, over identities, counts and content ──────────
    # ── C2 alongside it: every gated-out entity is one audit record, and nothing in-band ──
    label_r, label_audit = audited(lambda: explore.discover(f.reader, label=f.label))
    if f.hidden_uri in uris(op_d, label_r):
        _fail(op_d, "C1: reader discovered hidden_uri. An identity was returned without the "
                    "need-to-know gate, which is the find_nodes leak the spec measured")
    if f.visible_uri not in uris(op_d, label_r):
        _fail(op_d, "C1: reader did not discover visible_uri, which it may read. A gate that "
                    "refuses everything proves nothing")
    assert_fixture_discriminates(f"{op_d} reader vs full_reader", label_r, full_label,
                                 describe=lambda r: uris(op_d, r))
    visible_r = explore.discover(f.reader, label=f.label, name_contains=f.visible_name)
    if label_r.model_dump() != visible_r.model_dump() and uris(op_d, label_r) == uris(op_d, visible_r):
        _fail(op_d, "C2: the same rows came back differently when a hidden match was gated "
                    "out. Something in the answer reports the hidden match")
    if sum(r.redacted_count for r in label_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_d for r in label_audit
    ):
        _fail(op_d, f"C2: one hidden match was gated out, so the audit must hold redaction "
                    f"records for {op_d} and reader's subject totalling 1, got {label_audit!r}")

    hidden_only = explore.discover(f.reader, label=f.label, name_contains=f.hidden_name)
    nothing = explore.discover(f.reader, label=f.label, name_contains=f.empty_name)
    if hidden_only.outcome != "empty" or hidden_only.model_dump() != nothing.model_dump():
        _fail(op_d, f"C1: a query whose only match is hidden returned {hidden_only!r}, and one "
                    f"that matches nothing returned {nothing!r}. They must be the same, or the "
                    f"answer tells the reader that a hidden entity exists")

    hub_r, hub_audit = audited(lambda: explore.traverse(f.reader, from_identity=f.hub_uri))
    if uris(op_t, hub_r) != {f.visible_uri}:
        _fail(op_t, f"C1: from hub_uri the reader must reach visible_uri alone, got "
                    f"{sorted(map(str, uris(op_t, hub_r)))}. A neighbour was returned ungated, the "
                    f"traverse leak the spec measured")
    if hub_r.detail is not None:
        _fail(op_t, f"C2: an answered traverse carries detail {hub_r.detail!r}")
    if sum(r.redacted_count for r in hub_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_t for r in hub_audit
    ):
        _fail(op_t, f"C2: one neighbour was gated out; expected audit totalling 1 for {op_t}, "
                    f"got {hub_audit!r}")
    from_hidden = explore.traverse(f.reader, from_identity=f.hidden_uri)
    from_absent = explore.traverse(f.reader, from_identity=f.absent_uri)
    if from_hidden.outcome != "empty" or from_hidden.model_dump() != from_absent.model_dump():
        _fail(op_t, "C1: a walk from an entity the reader may not read must look exactly like "
                    "a walk from one that does not exist")

    content_r, content_audit = audited(
        lambda: explore.fetch_content(f.reader, identities=[f.visible_uri, f.hidden_uri]))
    if uris(op_f, content_r) != {f.visible_uri}:
        _fail(op_f, f"C1: content was returned for {sorted(map(str, uris(op_f, content_r)))}; the "
                    f"reader may read visible_uri alone")
    if content_r.detail is not None:
        _fail(op_f, f"C2: answered content carries detail {content_r.detail!r}. A denied list, "
                    f"or any word about what was withheld, belongs in the audit only")
    if sum(r.redacted_count for r in content_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_f for r in content_audit
    ):
        _fail(op_f, f"C2: one identity was gated out; expected audit totalling 1 for {op_f}, "
                    f"got {content_audit!r}")
    content_hidden = explore.fetch_content(f.reader, identities=[f.hidden_uri])
    content_absent = explore.fetch_content(f.reader, identities=[f.absent_uri])
    if content_hidden.outcome != "empty" or content_hidden.model_dump() != content_absent.model_dump():
        _fail(op_f, "C1: asking for a hidden entity's content must look exactly like asking for "
                    "one that does not exist")

    count_r, count_audit = audited(lambda: explore.count_accessible(f.reader, label=f.label))
    if _count(op_c, count_r) != n_items(op_d, label_r):
        _fail(op_c, f"C1: the reader's count is {count_r.rows[0]} but discover returns "
                    f"{n_items(op_d, label_r)} identities for the same label. A count over entities "
                    f"the reader may not see is the aggregate leak the spec names")
    if _count(op_c, explore.count_accessible(f.full_reader, label=f.label)) <= count_r.rows[0]:
        _fail(op_c, "C1: full_reader's count must be larger than reader's, or the count is not "
                    "gated per person")
    if sum(r.redacted_count for r in count_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_c for r in count_audit
    ):
        _fail(op_c, f"C2: one entity was left out of the count; expected audit totalling 1 for "
                    f"{op_c}, got {count_audit!r}")
    count_hidden = explore.count_accessible(f.reader, label=f.label, name_contains=f.hidden_name)
    count_nothing = explore.count_accessible(f.reader, label=f.label, name_contains=f.empty_name)
    if count_hidden.model_dump() != count_nothing.model_dump() or _count(op_c, count_hidden) != 0:
        _fail(op_c, "C1: counting only hidden matches must answer 0, the same as counting no "
                    "matches")

    # ── caps with C1 and C2: cut short by the cap, counted only over what passed the gate ──
    if f.crowded_readable <= cap:
        _fail(op_d, f"fixture: crowded_label must hold more readable entities than RESULT_CAP "
                    f"({cap}); crowded_readable is {f.crowded_readable}")
    if _count(op_c, explore.count_accessible(f.reader, label=f.crowded_label)) != f.crowded_readable:
        _fail(op_c, f"caps: reader's count under crowded_label must be crowded_readable "
                    f"({f.crowded_readable}). A count is never cut short by the result cap")
    if _count(op_c, explore.count_accessible(f.full_reader, label=f.crowded_label)) <= f.crowded_readable:
        _fail(op_c, "fixture: crowded_label must also hold an entity only full_reader may read, "
                    "or the check cannot tell a cut counted over passed entities from one that "
                    "is not")
    crowd = page(op_d, explore.discover(f.reader, label=f.crowded_label))
    if crowd is None or len(crowd.items) != cap:
        _fail(op_d, f"caps: {f.crowded_readable} readable matches must fill a page of {cap}")
    if crowd.cut_short_by != f.crowded_readable - cap:
        _fail(op_d, f"caps: the page holds {cap} of {f.crowded_readable} readable matches, so "
                    f"cut_short_by must be {f.crowded_readable - cap}, got {crowd.cut_short_by}. "
                    + ("C2: it counts an entity the reader may not see"
                       if crowd.cut_short_by > f.crowded_readable - cap
                       else "A result cut short must say so, and by how much"))
    crowd_uris = [i.uri for i in crowd.items]
    if f.visible_uri in crowd_uris or f.hub_uri in crowd_uris:
        _fail(op_d, "fixture: visible_uri and hub_uri must not carry crowded_label")
    asked = crowd_uris + [f.visible_uri, f.hub_uri, f.hidden_uri]
    got = page(op_f, explore.fetch_content(f.reader, identities=asked))
    if got is None or len(got.items) != cap or got.cut_short_by != 2:
        _fail(op_f, f"caps: {cap + 2} readable identities were asked for (and one hidden), so "
                    f"the page must hold {cap} and say cut_short_by=2; got "
                    f"{None if got is None else (len(got.items), got.cut_short_by)}. A larger "
                    f"number counts the hidden identity, which is C2's in-band count")

    # ── C3: the person's identity; a service or a delegate is refused, never served ───────
    service = Initiator(subject=f"{f.full_reader.subject}-service", kind="service")
    delegate = Initiator(subject=f"{f.full_reader.subject}-delegate", kind="delegate",
                         on_behalf_of=f.full_reader.subject)
    calls = {
        op_d: lambda who: explore.discover(who, label=f.label),
        op_t: lambda who: explore.traverse(who, from_identity=f.hub_uri),
        op_f: lambda who: explore.fetch_content(who, identities=[f.visible_uri]),
        op_c: lambda who: explore.count_accessible(who, label=f.label),
    }
    for op, call in calls.items():
        for who, refusal in ((service, ServiceIdentityRefused), (delegate, DelegateIdentityRefused)):
            try:
                got = call(who)
            except refusal as e:
                if op not in str(e):
                    _fail(op, f"C3: the refusal of a {who.kind} must name the operation, got "
                              f"{str(e)!r}")
                continue
            except Exception as e:  # noqa: BLE001
                _fail(op, f"C3: a {who.kind} identity must be refused with "
                          f"{refusal.__name__}, got {type(e).__name__}: {e}")
            _fail(op, f"C3: a {who.kind} identity was served ({got.outcome!r}) instead of "
                      f"refused with {refusal.__name__}. Reads are person-only, and the gate "
                      f"input must be a person")


# ── check_graph_route_reads_contract, no engine implements this yet — MeshGraphRouteReads, code-only (G1–G6, 2026-12-18) ─
# The same three conditions as the explore arm (C1, C2, C3) plus one tag per gap: G1 key lookup,
# G2 equality on declared properties, G3 closure over a declared depth gated at every node, G4
# order then cap, G5 an opaque cursor bound to the initiator and the query, G6 a batched
# one-hop check with each start gated. "declarations", "fixture" and "caps" are the others. ───


class RouteReadsFixture:
    """What :func:`check_graph_route_reads_contract` needs from the implementer's own store.

    Two people, ``reader`` and ``full_reader`` (``kind="person"``). ``full_reader`` may read
    everything below; ``reader`` may not read what is called hidden. ``absent_uri`` names no
    entity. The numbers below are measured against the implementation's own ``RESULT_CAP`` (at
    least 2) and ``CLOSURE_DEPTHS``, so size the store after declaring them.

    **find** (G1, G2, G4), all under ``find_label``:

    - ``visible_uri`` (``reader`` may read) and ``hidden_uri`` (``reader`` may not);
    - ``pair_equals``: an equality filter matching exactly those two, for ``full_reader``;
      ``hidden_equals`` matches ``hidden_uri`` alone; ``empty_equals`` matches nothing;
    - ``key_equals``: one declared key property whose value matches ``visible_uri`` alone (G1);
    - ``undeclared_property``: a property name in neither ``MATCH_PROPERTIES[find_label]`` nor
      ``ORDER_PROPERTIES[find_label]``;
    - ``order_property``, declared in ``ORDER_PROPERTIES[find_label]``, and ``crowd_equals``: a
      filter matching more entities ``reader`` may read than ``RESULT_CAP``, and at least one it
      may not. ``crowd_order_desc`` lists the readable matches in descending ``order_property``
      order (all values distinct); ``crowd_hidden_uri`` is a hidden match whose value is higher
      than every readable one, so an implementation that cuts before it gates shows.

    **find, absent** (G2; optional, all five or none. The two refusal arms always run, using
    ``undeclared_property`` and a key of ``pair_equals`` (or ``key_equals``, ``crowd_equals``); the filtering arms run only when given):
    ``absent_property`` is declared in ``MATCH_PROPERTIES[find_label]``; ``absent_equals`` matches
    entities ``reader`` may read, at least one that has ``absent_property`` (``absent_has_uri``)
    and at least two that lack it, each carrying ``order_property`` with distinct values, and
    ``absent_has_uri`` has the highest of them. ``absent_lacks_desc`` lists those that lack it in
    descending ``order_property`` order, the newest first, and the uri order of the two must not
    be their newest-first order, so an adapter that ignores ordering shows. ``absent_outside_uri``
    lacks ``absent_property`` too but is outside ``absent_equals``, so the arm can tell ``equals``
    still filtering once ``absent`` is given. ``absent_equals`` must match more than
    ``RESULT_CAP`` entities, so that a cursor exists to replay with another ``absent``.

    **closure** (G3): ``closure_relationship`` is declared in ``CLOSURE_DEPTHS`` with a depth ``d``
    of at least 2; ``undeclared_relationship`` is not declared. From ``closure_start`` (both
    people may read it): ``closure_expected`` maps each node ``reader`` reaches to ``(hops, via)``
    and holds more entries than ``RESULT_CAP``; ``closure_hidden`` is a hop-1 node ``reader`` may
    not read, and the only node ``reader`` may not read that a gated walk from ``closure_start``,
    within the declared depth, meets (each node gated out counts once per call, however many
    edges lead to it, so the call's audit totals 1); ``closure_behind_hidden`` is a node ``reader`` may read, within ``d`` hops, reached
    ONLY through ``closure_hidden``; ``closure_beyond_depth`` is a node ``reader`` may read, at
    exactly ``d + 1`` hops along a readable path and not nearer.

    **has_neighbours** (G6), over ``neighbour_relationship``: ``start_with_readable`` is readable
    and has a readable neighbour; ``start_with_only_hidden`` is readable and its ONLY neighbour,
    exactly one, is hidden; ``hidden_start`` is a start ``reader`` may not read that has a
    readable neighbour.

    The check refuses a fixture that cannot tell a gate from no gate, before it trusts it.
    """

    def __init__(
        self,
        *,
        reader: Initiator,
        full_reader: Initiator,
        absent_uri: str,
        find_label: str,
        visible_uri: str,
        hidden_uri: str,
        pair_equals: Mapping[str, object],
        hidden_equals: Mapping[str, object],
        empty_equals: Mapping[str, object],
        key_equals: Mapping[str, object],
        undeclared_property: str,
        order_property: str,
        crowd_equals: Mapping[str, object],
        crowd_order_desc: Sequence[str],
        crowd_hidden_uri: str,
        closure_relationship: str,
        undeclared_relationship: str,
        closure_start: str,
        closure_expected: Mapping[str, tuple],
        closure_hidden: str,
        closure_behind_hidden: str,
        closure_beyond_depth: str,
        neighbour_relationship: str,
        start_with_readable: str,
        start_with_only_hidden: str,
        hidden_start: str,
        absent_property: Optional[str] = None,
        absent_equals: Optional[Mapping[str, object]] = None,
        absent_has_uri: Optional[str] = None,
        absent_lacks_desc: Optional[Sequence[str]] = None,
        absent_outside_uri: Optional[str] = None,
    ) -> None:
        given = [absent_property, absent_equals, absent_has_uri, absent_lacks_desc,
                 absent_outside_uri]
        if any(g is not None for g in given) and any(g is None for g in given):
            raise ValueError("absent_property, absent_equals, absent_has_uri and "
                             "absent_lacks_desc and absent_outside_uri must be given together or not at all")
        if reader.kind != "person" or full_reader.kind != "person":
            raise ValueError("reader and full_reader must both be people")
        if reader.subject == full_reader.subject:
            raise ValueError("reader and full_reader must be two different people")
        self.reader = reader
        self.full_reader = full_reader
        self.absent_uri = absent_uri
        self.find_label = find_label
        self.visible_uri = visible_uri
        self.hidden_uri = hidden_uri
        self.pair_equals = pair_equals
        self.hidden_equals = hidden_equals
        self.empty_equals = empty_equals
        self.key_equals = key_equals
        self.undeclared_property = undeclared_property
        self.order_property = order_property
        self.crowd_equals = crowd_equals
        self.crowd_order_desc = list(crowd_order_desc)
        self.crowd_hidden_uri = crowd_hidden_uri
        self.closure_relationship = closure_relationship
        self.undeclared_relationship = undeclared_relationship
        self.closure_start = closure_start
        self.closure_expected = dict(closure_expected)
        self.closure_hidden = closure_hidden
        self.closure_behind_hidden = closure_behind_hidden
        self.closure_beyond_depth = closure_beyond_depth
        self.neighbour_relationship = neighbour_relationship
        self.start_with_readable = start_with_readable
        self.start_with_only_hidden = start_with_only_hidden
        self.hidden_start = hidden_start
        self.absent_property = absent_property
        self.absent_equals = absent_equals
        self.absent_has_uri = absent_has_uri
        self.absent_outside_uri = absent_outside_uri
        self.absent_lacks_desc = None if absent_lacks_desc is None else list(absent_lacks_desc)


#: A walk through cursors that has not ended after this many pages is a loop, not a long answer.
_MAX_PAGES = 1000


def check_graph_route_reads_contract(
    *,
    reads: MeshGraphRouteReads,
    fixture: RouteReadsFixture,
    read_audit: Callable[[], Sequence[RedactionRecord]],
    read_only_transactions: Callable[[], Sequence[bool]],
) -> None:
    """Proves a :class:`~iagent_mesh.interfaces.MeshGraphRouteReads` keeps C1, C2 and C3 and
    closes gaps G1-G6. ``read_audit`` returns every :class:`RedactionRecord` the implementation
    has written so far, oldest first; the check reads what each call added.

    ``read_only_transactions`` (required) returns one bool per transaction the implementation
    has opened so far, oldest first: ``True`` when it ran in the driver's read-only mode (for
    Neo4j, a session opened with ``default_access_mode=READ``, or ``execute_read``). Every call
    to an operation fails with ``read-only:`` if it adds any entry that is not exactly ``True``,
    if it answers and adds none, or if the list gets shorter.
    """
    reads = _ReadOnlyProbe(reads, ROUTE_READ_OPERATIONS, read_only_transactions)
    f = fixture
    op_find, op_closure, op_nb = ROUTE_READ_OPERATIONS[:3]
    stem = "graph.route"

    # ── declarations: set by the engine's owner, never defaulted ──────────────────────────
    cap = getattr(reads, "RESULT_CAP", None)
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 2:
        _fail(stem, f"declarations: the implementation must declare RESULT_CAP, an int of 2 or "
                    f"more (this check's two-entity answers must not be cut short); got {cap!r}")
    for name in ("MATCH_PROPERTIES", "ORDER_PROPERTIES", "CLOSURE_DEPTHS"):
        if not isinstance(getattr(reads, name, None), Mapping):
            _fail(stem, f"declarations: the implementation must declare {name}, a Mapping; got "
                        f"{getattr(reads, name, None)!r}")
    depths = reads.CLOSURE_DEPTHS
    if any(not isinstance(d, int) or isinstance(d, bool) or d < 1 for d in depths.values()):
        _fail(stem, f"declarations: every CLOSURE_DEPTHS value must be an int of 1 or more; got "
                    f"{dict(depths)!r}")

    def page(op: str, result: MeshResult) -> Optional[RoutePage]:
        if result.outcome != "answered":
            return None
        if len(result.rows) != 1 or not isinstance(result.rows[0], RoutePage):
            _fail(op, f"caps: an answered read must carry exactly one RoutePage row, got "
                      f"{result.rows!r}")
        if result.rows[0].cap != cap:
            _fail(op, f"caps: the page says its cap is {result.rows[0].cap} but the "
                      f"implementation declares RESULT_CAP={cap}")
        return result.rows[0]

    def audited(call):
        before = len(read_audit())
        result = call()
        return result, list(read_audit())[before:]

    def follow(op: str, call, first: Optional[MeshResult] = None) -> list:
        """Every page of one read, following ``next_cursor`` until a page has none."""
        pages: list = []
        cursor = None
        for n in range(_MAX_PAGES):
            if n == 0 and first is not None:
                result = first
            else:
                try:
                    result = call(cursor)
                except CursorRefused as e:
                    _fail(op, f"G5: the implementation refused a cursor it issued, presented "
                              f"back by the person it was issued to: {e}")
            p = page(op, result)
            if p is None:
                if n == 0:
                    return pages
                _fail(op, f"G5: a cursor the implementation issued answered "
                          f"{result.outcome!r} when presented back by its own initiator")
            pages.append(p)
            if p.cut_short_by > 0 and p.next_cursor is None:
                _fail(op, "G5: a page cut short carries no cursor to the rest")
            if p.next_cursor is None:
                return pages
            cursor = p.next_cursor
        _fail(op, f"G5: the last page still carries a cursor after {_MAX_PAGES} pages")

    def uris_of(pages: list) -> list:
        return [i.uri for p in pages for i in p.items]

    def must_raise(op: str, exc: type, why: str, call) -> Exception:
        """``call`` must raise ``exc``, and its message must name ``op``."""
        raised: Optional[Exception] = None
        try:
            call()
        except Exception as e:  # noqa: BLE001
            raised = e
        if not isinstance(raised, exc):
            _fail(op, f"{why}; got "
                      f"{'no exception' if raised is None else f'{type(raised).__name__}: {raised}'}")
        return raised

    def find(who: Initiator, **kw) -> MeshResult:
        return reads.find(who, label=f.find_label, **kw)

    def crowd(who: Initiator, cursor=None, descending=True) -> MeshResult:
        return find(who, equals=f.crowd_equals, order_by=f.order_property,
                    descending=descending, cursor=cursor)

    def closure(who: Initiator, cursor=None, start=None, relationship=None) -> MeshResult:
        return reads.closure(who, from_identity=start or f.closure_start,
                             relationship=relationship or f.closure_relationship, cursor=cursor)

    def neighbours(who: Initiator, starts: Sequence[str]) -> MeshResult:
        return reads.has_neighbours(who, from_identities=starts,
                                    relationship=f.neighbour_relationship)

    # ── fixture first: full_reader must see what reader may not, or nothing below proves a gate ─
    pair_full = page(op_find, find(f.full_reader, equals=f.pair_equals))
    if pair_full is None or {i.uri for i in pair_full.items} != {f.visible_uri, f.hidden_uri}:
        _fail(op_find, "fixture: full_reader's find(pair_equals) must return exactly visible_uri "
                       "and hidden_uri, or the check cannot tell a gate from no gate")
    hidden_full = page(op_find, find(f.full_reader, equals=f.hidden_equals))
    if hidden_full is None or {i.uri for i in hidden_full.items} != {f.hidden_uri}:
        _fail(op_find, "fixture: hidden_equals must match hidden_uri alone")
    crowd_full = page(op_find, crowd(f.full_reader))
    if crowd_full is None or crowd_full.items[0].uri != f.crowd_hidden_uri:
        _fail(op_find, "fixture: full_reader's crowd_equals, ordered descending by "
                       "order_property, must start with crowd_hidden_uri, which must carry the "
                       "highest value, or the check cannot tell a cut before the gate from one "
                       "after it")
    depth = depths.get(f.closure_relationship)
    if not isinstance(depth, int) or depth < 2:
        _fail(op_closure, "fixture: closure_relationship must be declared in CLOSURE_DEPTHS with "
                          f"a depth of at least 2; got {depth!r}")
    closure_full = set(uris_of(follow(op_closure, lambda c: closure(f.full_reader, c))))
    if not {f.closure_hidden, f.closure_behind_hidden} <= closure_full:
        _fail(op_closure, "fixture: full_reader's closure must contain closure_hidden and "
                          "closure_behind_hidden, or the check cannot tell a walk that stops at a "
                          "gated node from one that goes through it")
    if f.closure_beyond_depth in closure_full:
        _fail(op_closure, "fixture: closure_beyond_depth must lie beyond the declared depth, so "
                          "not in full_reader's closure")
    if len(f.closure_expected) <= cap:
        _fail(op_closure, f"fixture: closure_expected must hold more than RESULT_CAP ({cap}) "
                          f"entries, so the closure takes more than one page")
    if len(f.crowd_order_desc) <= cap:
        _fail(op_find, f"fixture: crowd_order_desc must hold more than RESULT_CAP ({cap}) "
                       f"entities, so the crowd takes more than one page")
    for start in (f.start_with_only_hidden, f.hidden_start):
        nb_full = neighbours(f.full_reader, [start])
        if [(r.uri, r.has_neighbour) for r in nb_full.rows] != [(start, True)]:
            _fail(op_nb, "fixture: full_reader's has_neighbours must answer true for each of "
                         "start_with_only_hidden and hidden_start")

    # ── G2 with C1 and C2: equality, gated before the answer, audited ─────────────────────
    pair_r, pair_audit = audited(lambda: find(f.reader, equals=f.pair_equals))
    pair_uris = {i.uri for p in [page(op_find, pair_r)] if p for i in p.items}
    if f.hidden_uri in pair_uris:
        _fail(op_find, "C1: reader found hidden_uri by equality. An identity was returned "
                       "without the need-to-know gate")
    if f.visible_uri not in pair_uris:
        _fail(op_find, "C1: reader did not find visible_uri, which it may read. A gate that "
                       "refuses everything proves nothing")
    if pair_uris != {f.visible_uri}:
        _fail(op_find, f"C1: reader's find(pair_equals) must return visible_uri alone, got "
                       f"{sorted(pair_uris)}")
    if sum(r.redacted_count for r in pair_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_find for r in pair_audit
    ):
        _fail(op_find, f"C2: one hidden match was gated out, so the audit must hold redaction "
                       f"records for {op_find} and reader's subject totalling 1, got "
                       f"{pair_audit!r}")
    if pair_r.detail is not None:
        _fail(op_find, f"C2: an answered find carries detail {pair_r.detail!r}")
    hidden_only = find(f.reader, equals=f.hidden_equals)
    nothing = find(f.reader, equals=f.empty_equals)
    if hidden_only.outcome != "empty" or hidden_only.model_dump() != nothing.model_dump():
        _fail(op_find, f"C1: a query whose only match is hidden returned {hidden_only!r}, and one "
                       f"that matches nothing returned {nothing!r}. They must be the same, or "
                       f"the answer tells the reader that a hidden entity exists")

    # ── G1: a lookup by a declared key property ────────────────────────────────────────
    key_page = page(op_find, find(f.reader, equals=f.key_equals))
    if key_page is None or [i.uri for i in key_page.items] != [f.visible_uri]:
        _fail(op_find, "G1: a lookup by a declared key must return that entity alone, got "
                       f"{None if key_page is None else [i.uri for i in key_page.items]}")

    # ── G2 / G4: only declared properties; anything else is a ValueError ───────────────
    must_raise(op_find, ValueError,
               "G2: a caller can match on a property the implementation did not declare; "
               "find must raise ValueError",
               lambda: find(f.reader, equals={f.undeclared_property: "x"}))
    must_raise(op_find, ValueError,
               "G4: a caller can order by a property the implementation did not declare; "
               "find must raise ValueError",
               lambda: find(f.reader, order_by=f.undeclared_property))

    # ── G4 order then cap, G5 paging, and the cap counted over what passed the gate ──────
    pages = follow(op_find, lambda c: crowd(f.reader, c))
    want = f.crowd_order_desc
    if not pages or [i.uri for i in pages[0].items] != want[:cap]:
        got = [] if not pages else [i.uri for i in pages[0].items]
        _fail(op_find, "G4: the gate must run before ordering and the cap; the first page is "
                       f"{got}, expected {want[:cap]}" if len(got) < cap else
                       f"G4: order; the first page is {got}, expected {want[:cap]}")
    if pages[0].cut_short_by != len(want) - cap:
        _fail(op_find, f"caps: the page holds {cap} of {len(want)} readable matches, so "
                       f"cut_short_by must be {len(want) - cap}, got {pages[0].cut_short_by}. "
                       + ("C2: it counts an entity the reader may not see"
                          if pages[0].cut_short_by > len(want) - cap
                          else "A result cut short must say so, and by how much"))
    if uris_of(pages) != want:
        _fail(op_find, f"G5: pages overlap or skip; following the cursors gave {uris_of(pages)}, "
                       f"expected {want}")
    asc = page(op_find, crowd(f.reader, descending=False))
    if asc is None or [i.uri for i in asc.items] != list(reversed(want))[:cap]:
        _fail(op_find, "G4: order; ascending must reverse the order, and descending was ignored "
                       "or ascending is not its mirror")

    # ── G5: a cursor is bound to the person and the query, altered or empty is refused, and
    #    it carries no identity the reader may not read ──────────────────────────────────
    c = pages[0].next_cursor
    refusals = [
        must_raise(op_find, CursorRefused,
                   "G5: a cursor issued to one person was served to another",
                   lambda: crowd(f.full_reader, c)),
        must_raise(op_find, CursorRefused,
                   "G5: a cursor was reused on another query (the same person, descending "
                   "flipped)",
                   lambda: crowd(f.reader, c, descending=False)),
    ]
    mid = len(c) // 2
    altered = c[:mid] + ("B" if c[mid] == "A" else "A") + c[mid + 1:]
    refusals.append(must_raise(op_find, CursorRefused, "G5: an altered cursor was served",
                               lambda: crowd(f.reader, altered)))
    refusals.append(must_raise(op_find, CursorRefused,
                               "G5: an empty cursor is not 'no cursor'; it was served",
                               lambda: crowd(f.reader, "")))
    seen = [c]
    try:
        seen.append(base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode("utf-8", "ignore"))
    except Exception:  # noqa: BLE001
        pass
    if any(h in text for text in seen for h in (f.crowd_hidden_uri, f.hidden_uri, f.closure_hidden)):
        _fail(op_find, "G5: a cursor carries an identity the reader may not read")
    if any(op_find not in str(e) for e in refusals):
        _fail(op_find, "G5: the refusal of a cursor must name the operation")

    # ── G3: closure over a declared depth, gated at every node ──────────────────────────
    first, closure_audit = audited(lambda: closure(f.reader))
    cpages = follow(op_closure, lambda cur: closure(f.reader, cur), first=first)
    steps = [i for p in cpages for i in p.items]
    if any(not isinstance(i, ClosureStep) for i in steps):
        _fail(op_closure, "G3: a closure's rows must be ClosureStep, with hops and via")
    got_steps = {i.uri: (i.hops, i.via) for i in steps}
    if f.closure_hidden in got_steps:
        _fail(op_closure, "C1: reader's closure holds closure_hidden, a node it may not read")
    if f.closure_behind_hidden in got_steps:
        _fail(op_closure, "G3: a branch continued past a node the reader may not read")
    if f.closure_beyond_depth in got_steps:
        _fail(op_closure, "G3: walked beyond the declared depth")
    if f.closure_start in got_steps:
        _fail(op_closure, "G3: the start is not a step")
    if len(got_steps) != len(steps):
        _fail(op_closure, "G3: a node was returned more than once")
    if got_steps != f.closure_expected:
        _fail(op_closure, f"G3: hops/via; reader's closure is {got_steps}, expected "
                          f"{f.closure_expected}")
    if [(i.hops, i.uri) for i in steps] != sorted((i.hops, i.uri) for i in steps):
        _fail(op_closure, "G3: order; steps must come by hops, then uri")
    if not closure_audit or any(
        r.subject != f.reader.subject or r.operation != op_closure for r in closure_audit
    ):
        _fail(op_closure, f"C2: the gated-out nodes must be audit records for {op_closure} and "
                          f"reader's subject, at least one in all, got {closure_audit!r}")
    if sum(r.redacted_count for r in closure_audit) != 1:
        _fail(op_closure, f"C2: a closure call must audit each node it gated out once; expected "
                          f"a total of 1 for {op_closure}, got {closure_audit!r}")
    if first.detail is not None:
        _fail(op_closure, f"C2: an answered closure carries detail {first.detail!r}")
    from_hidden = closure(f.reader, start=f.closure_hidden)
    from_absent = closure(f.reader, start=f.absent_uri)
    if from_hidden.outcome != "empty" or from_hidden.model_dump() != from_absent.model_dump():
        _fail(op_closure, "G3: a hidden start was walked, or answered unlike an absent one (C1)")
    must_raise(op_closure, ValueError,
               "G3: a relationship with no declared depth was walked; closure must raise "
               "ValueError",
               lambda: closure(f.reader, relationship=f.undeclared_relationship))
    closure_refusal = must_raise(
        op_closure, CursorRefused,
        "G5: a closure cursor issued to one person was served to another",
        lambda: closure(f.full_reader, cpages[0].next_cursor))
    if op_closure not in str(closure_refusal):
        _fail(op_closure, "G5: the refusal of a cursor must name the operation")

    # ── G2, absent: the refusals need no fixture data, so they always run; an adapter whose
    #    find has no ``absent`` fails here rather than passing by omission ─────────────────
    must_raise(op_find, ValueError,
               "G2: a caller can name an undeclared property in absent; find must raise "
               "ValueError",
               lambda: find(f.reader, absent=[f.undeclared_property]))
    overlap = next(iter({**f.crowd_equals, **f.key_equals, **f.pair_equals}), None)
    if overlap is not None:
        must_raise(op_find, ValueError,
                   "G2: a property in both equals and absent was accepted; find must raise "
                   "ValueError",
                   lambda: find(f.reader, equals={overlap: "x"}, absent=[overlap]))

    # ── G2, absent: "has no value for" a declared property, with equals, and newest-first.
    #    These need the optional fixture fields and run only when they are given ──────────
    if f.absent_property is not None:
        prop, lacks = f.absent_property, f.absent_lacks_desc
        if f.absent_has_uri in lacks or len(lacks) < 2:
            _fail(op_find, "fixture: absent_lacks_desc must hold at least two entities and not "
                           "absent_has_uri")
        if lacks == sorted(lacks):
            _fail(op_find, "fixture: absent_lacks_desc must not already be in uri order, so an "
                           "adapter that ignores ordering shows")
        with_prop = set(uris_of(follow(op_find, lambda c: find(
            f.reader, equals=f.absent_equals, order_by=f.order_property, descending=True,
            cursor=c))))
        if with_prop != {f.absent_has_uri, *lacks}:
            _fail(op_find, "fixture: absent_equals must match exactly absent_has_uri and "
                           "absent_lacks_desc for reader")
        if f.absent_outside_uri in with_prop:
            _fail(op_find, "fixture: absent_outside_uri must lie outside absent_equals")
        got = uris_of(follow(op_find, lambda c: find(
            f.reader, equals=f.absent_equals, absent=[prop], cursor=c)))
        if f.absent_outside_uri in got:
            _fail(op_find, "G2: equals stopped filtering once absent was given; an entity "
                           "outside equals came back")
        if f.absent_has_uri in got:
            _fail(op_find, f"G2: absent excluded nothing; an entity with {prop!r} came back")
        if set(got) != set(lacks):
            _fail(op_find, f"G2: absent must keep every matching entity that lacks {prop!r} "
                           f"and only those, got {sorted(got)}, expected {sorted(lacks)}")
        if f.absent_outside_uri not in set(uris_of(follow(
                op_find, lambda c: find(f.reader, absent=[prop], cursor=c)))):
            _fail(op_find, "fixture: absent_outside_uri must lack absent_property and be "
                           "readable by reader")
        newest = page(op_find, find(f.reader, equals=f.absent_equals, absent=[prop],
                                    order_by=f.order_property, descending=True))
        if newest is None or [i.uri for i in newest.items] != lacks[:cap]:
            _fail(op_find, "G2: with order_by descending, absent's first rows must be the "
                           f"newest entities lacking {prop!r}, "
                           f"expected {lacks[:cap]}, got "
                           f"{None if newest is None else [i.uri for i in newest.items]}")
        # G5: a cursor is bound to absent as it is to equals
        first_page = page(op_find, find(f.reader, equals=f.absent_equals,
                                        order_by=f.order_property, descending=True))
        if first_page is None or first_page.next_cursor is None:
            _fail(op_find, "fixture: absent_equals must match more than RESULT_CAP entities "
                           "reader may read, so a cursor exists to replay")
        must_raise(op_find, CursorRefused,
                   "G5: a cursor issued for one absent set was served for another",
                   lambda: find(f.reader, equals=f.absent_equals, absent=[prop],
                                order_by=f.order_property, descending=True,
                                cursor=first_page.next_cursor))

    # ── G6: a batched one-hop check, each start gated (three calls of at most two starts, so
    #    RESULT_CAP of 2 is enough) ─────────────────────────────────────────────────────────
    def nb_rows(result: MeshResult) -> list:
        rows = list(result.rows) if result.outcome == "answered" else []
        if any(not isinstance(r, NeighbourCheck) for r in rows):
            _fail(op_nb, "G6: rows must be NeighbourCheck, one per start that passed the gate")
        return rows

    readable_row = NeighbourCheck(uri=f.start_with_readable, has_neighbour=True)
    nb_a, audit_a = audited(lambda: neighbours(f.reader, [f.start_with_readable,
                                                          f.start_with_only_hidden]))
    rows_a = nb_rows(nb_a)
    if any(r.uri == f.start_with_only_hidden and r.has_neighbour for r in rows_a):
        _fail(op_nb, "G6: a hidden neighbour was counted")
    if rows_a != [readable_row, NeighbourCheck(uri=f.start_with_only_hidden, has_neighbour=False)]:
        _fail(op_nb, f"G6: the rows must be one check per start that passed, in input order, "
                     f"got {rows_a!r}")
    if sum(r.redacted_count for r in audit_a) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_nb for r in audit_a
    ):
        _fail(op_nb, f"C2: a hidden neighbour was gated out; expected audit totalling 1 for "
                     f"{op_nb}, got {audit_a!r}")
    nb_b, audit_b = audited(lambda: neighbours(f.reader, [f.start_with_readable, f.hidden_start]))
    rows_b = nb_rows(nb_b)
    if any(r.uri == f.hidden_start for r in rows_b):
        _fail(op_nb, "G6: a hidden start was answered")
    if rows_b != [readable_row]:
        _fail(op_nb, f"G6: the rows must be the readable start alone, got {rows_b!r}")
    if sum(r.redacted_count for r in audit_b) != 1 or any(
        r.subject != f.reader.subject or r.operation != op_nb for r in audit_b
    ):
        _fail(op_nb, f"C2: a hidden start was gated out; expected audit totalling 1 for "
                     f"{op_nb}, got {audit_b!r}")
    rows_c = nb_rows(neighbours(f.reader, [f.start_with_readable, f.absent_uri]))
    if any(r.uri == f.absent_uri for r in rows_c):
        _fail(op_nb, "G6: an absent start was answered")
    if rows_c != [readable_row]:
        _fail(op_nb, f"G6: the rows must be the readable start alone, got {rows_c!r}")
    nb_hidden = neighbours(f.reader, [f.hidden_start])
    nb_absent = neighbours(f.reader, [f.absent_uri])
    if nb_hidden.outcome != "empty" or nb_hidden.model_dump() != nb_absent.model_dump():
        _fail(op_nb, "G6: a hidden start must look exactly like an absent one")
    must_raise(op_nb, ValueError,
               "G6/caps: a batch larger than RESULT_CAP was accepted; has_neighbours must "
               "raise ValueError",
               lambda: neighbours(f.reader, [f"{f.absent_uri}-{i}" for i in range(cap + 1)]))
    must_raise(op_nb, ValueError, "G6: an empty batch was accepted; has_neighbours must raise "
                                  "ValueError", lambda: neighbours(f.reader, []))

    # ── C3: the person's identity; a service or a delegate is refused, never served ───────
    service = Initiator(subject=f"{f.full_reader.subject}-service", kind="service")
    delegate = Initiator(subject=f"{f.full_reader.subject}-delegate", kind="delegate",
                         on_behalf_of=f.full_reader.subject)
    calls = {
        op_find: lambda who: find(who),
        op_closure: lambda who: closure(who),
        op_nb: lambda who: reads.has_neighbours(who, from_identities=[f.start_with_readable]),
    }
    for op, call in calls.items():
        for who, refusal in ((service, ServiceIdentityRefused), (delegate, DelegateIdentityRefused)):
            try:
                got = call(who)
            except refusal as e:
                if op not in str(e):
                    _fail(op, f"C3: the refusal of a {who.kind} must name the operation, got "
                              f"{str(e)!r}")
                continue
            except Exception as e:  # noqa: BLE001
                _fail(op, f"C3: a {who.kind} identity must be refused with "
                          f"{refusal.__name__}, got {type(e).__name__}: {e}")
            _fail(op, f"C3: a {who.kind} identity was served ({got.outcome!r}) instead of "
                      f"refused with {refusal.__name__}. Reads are person-only, and the gate "
                      f"input must be a person")


# ── check_mesh_graph_class_edges_contract — MeshGraph.class_edges, person-only (lane/ca-class-edges) ─


@dataclass(frozen=True)
class ClassEdgesFixture:
    """What :func:`check_mesh_graph_class_edges_contract` needs from the implementer's own store.

    Every field names something the store really holds. ``person`` is a person initiator.

    - ``lone_class``: an ``OntologyClass`` with no edges at all.
    - ``subject``: an ``OntologyClass`` with TWO parents; ``parents`` names both. ``walk_nodes``
      is every class on both paths up from ``subject`` within 8 hops, ``subject`` included, and
      ``walk_edges`` is every ``subClassOf`` edge on them, each ``(source, target,
      relationship)``, ``source`` the child. ``subclass_relationship`` is that relationship name.
    - ``linked_class`` and ``incoming_neighbour``: two classes with ``incoming_edge`` running
      from ``incoming_neighbour`` TO ``linked_class``. ``incoming_neighbour`` must be on no path
      of ``walk_nodes`` and not equal to any class named in another field.
    - ``instance_uri``: an instance, not a class.
    - ``mixed_class`` and ``instance_neighbour``: ``mixed_class`` is a class with an edge to
      ``instance_neighbour``, which is not a class.
    - ``chain`` and ``chain_max_hops``: ``chain[0]`` is a class and each next entry its one
      parent, with ``len(chain) >= chain_max_hops + 2`` so a class lies beyond the limit.
      ``chain_max_hops`` is from 1 to 8. The chain must not meet ``walk_nodes``.
    - ``leaving_edge``: an edge that is NOT ``subclass_relationship``, from a class in
      ``walk_nodes`` to a class on no walk and not among the classes the check passes in
      ``uris``. A walk that follows every relationship returns it; a correct one does not. The
      check also calls with ``uris=[source]``, and requires the edge back with its direction and
      no node row for its target.

    ``subject`` must be in ``walk_nodes``. "Never cuts" cannot be shown by one fixture; the check
    shows it only for the hop limit and the walk's edges, not for a store of any size.

    The check refuses a fixture that cannot tell a right answer from a wrong one, before it
    trusts it.
    """

    person: Initiator
    lone_class: str
    subject: str
    parents: tuple[str, str]
    walk_nodes: tuple[str, ...]
    walk_edges: tuple[tuple[str, str, str], ...]
    linked_class: str
    incoming_neighbour: str
    incoming_edge: tuple[str, str, str]
    instance_uri: str
    mixed_class: str
    instance_neighbour: str
    chain: tuple[str, ...]
    chain_max_hops: int
    leaving_edge: tuple[str, str, str]
    subclass_relationship: str = "subClassOf"


def check_mesh_graph_class_edges_contract(
    *,
    graph: Any,
    fixture: ClassEdgesFixture,
) -> None:
    """Proves ``graph.class_edges`` keeps its contract, over the store ``fixture`` describes.

    Person only, never echoes a non-class, keeps every parent edge, returns a one-hop edge with
    its direction and no node row for its far end, incoming or outgoing, honours ``max_hops``,
    sorts and de-duplicates its rows, and raises ``ValueError`` on a bad argument.
    """
    f = fixture
    op = "graph.class_edges"

    # ── the fixture itself must be able to fail the arm ──────────────────────────────────
    if f.person.kind != "person":
        _fail(op, "fixture: person must be a person initiator")
    if (not isinstance(f.chain_max_hops, int) or isinstance(f.chain_max_hops, bool)
            or not 1 <= f.chain_max_hops <= 8):
        _fail(op, f"fixture: chain_max_hops must be an int from 1 to 8, got {f.chain_max_hops!r}")
    assert_fixture_discriminates("two parents", f.parents[0], f.parents[1])
    for label, pair in (
        ("walk_nodes holds both parents", set(f.parents)),
    ):
        if not pair <= set(f.walk_nodes):
            _fail(op, f"fixture: {label}: {sorted(pair - set(f.walk_nodes))!r} missing")
    if f.subject not in f.walk_nodes:
        _fail(op, "fixture: subject must be in walk_nodes")
    le_src, le_dst, le_rel = f.leaving_edge
    if (le_rel == f.subclass_relationship or le_src not in f.walk_nodes
            or le_dst in set(f.walk_nodes) | set(f.chain)
            or le_dst in (f.lone_class, f.linked_class, f.mixed_class, f.incoming_neighbour)):
        _fail(op, "fixture: leaving_edge must be a non-subclass edge from a walk node to a "
                  "class on no walk and not in uris")
    if f.leaving_edge in f.walk_edges:
        _fail(op, "fixture: walk_edges must not hold the leaving_edge")
    if len({e for e in f.walk_edges if e[0] == f.subject}) < 2:
        _fail(op, "fixture: walk_edges must hold both edges from the subject to its parents")
    if len(f.chain) < f.chain_max_hops + 2:
        _fail(op, "fixture: chain must reach beyond chain_max_hops, or the limit is never tested")
    if set(f.chain) & set(f.walk_nodes):
        _fail(op, "fixture: chain must not meet walk_nodes, or the limit cannot be told apart")
    if f.incoming_edge[1] != f.linked_class or f.incoming_edge[0] != f.incoming_neighbour:
        _fail(op, "fixture: incoming_edge must run from incoming_neighbour to linked_class")
    if f.incoming_neighbour in set(f.walk_nodes) | set(f.chain):
        _fail(op, "fixture: incoming_neighbour must be on no walk, or a node row for it is "
                  "legitimate")
    classes_in_uris = [f.lone_class, f.linked_class, f.mixed_class, f.subject]
    given = [f.subject, f.mixed_class, f.lone_class, f.linked_class, f.lone_class]
    assert_fixture_discriminates("uris order", given, sorted(given))
    assert_fixture_discriminates("uris duplicates", len(given), len(set(given)))
    named = [f.lone_class, f.subject, f.linked_class, f.incoming_neighbour, f.instance_uri,
             f.mixed_class, f.instance_neighbour, *f.chain]
    if any(not isinstance(n, str) or not n.strip() for n in named):
        _fail(op, "fixture: a named uri is blank")
    if f.instance_uri in f.instance_neighbour or f.instance_neighbour in f.instance_uri:
        _fail(op, "fixture: instance_uri and instance_neighbour must not contain one another")

    def call(who: Initiator, uris, **kw) -> MeshResult:
        out = graph.class_edges(who, uris, **kw)
        if not isinstance(out, MeshResult):
            _fail(op, f"returned {type(out).__name__}, not MeshResult")
        return out

    def rows_of(out: MeshResult, why: str) -> tuple[list[dict], list[dict]]:
        if out.outcome != "answered":
            _fail(op, f"{why}: produced {out.outcome!r} (detail {out.detail!r}), not 'answered'")
        nodes, edges, seen_edge = [], [], False
        for row in out.rows:
            if not isinstance(row, Mapping) or row.get("kind") not in ("node", "edge"):
                _fail(op, f"{why}: a row is not a dict with kind 'node' or 'edge': {row!r}")
            if row["kind"] == "node":
                if seen_edge:
                    _fail(op, f"{why}: a node row follows an edge row; node rows come first")
                if set(row) != {"kind", "uri", "labels"}:
                    _fail(op, f"{why}: a node row must hold exactly kind, uri, labels: {row!r}")
                labels = row["labels"]
                if not isinstance(labels, list) or labels != sorted(labels):
                    _fail(op, f"{why}: labels must be a sorted list: {row!r}")
                nodes.append(row)
            else:
                seen_edge = True
                if set(row) != {"kind", "source", "target", "relationship"}:
                    _fail(op, f"{why}: an edge row must hold exactly kind, source, target, "
                              f"relationship: {row!r}")
                edges.append(row)
        return nodes, edges

    def triples(edges: list[dict]) -> list[tuple[str, str, str]]:
        return [(e["source"], e["target"], e["relationship"]) for e in edges]

    # ── 1. a lone class: its node row, no edge row ───────────────────────────────────────
    lone = call(f.person, [f.lone_class])
    if lone.outcome != "answered":
        _fail(op, f"a class with no edges must still get its node row; got {lone.outcome!r}")
    nodes, edges = rows_of(lone, "a lone class")
    if [n["uri"] for n in nodes] != [f.lone_class]:
        _fail(op, f"a class with no edges must still get its node row; got node rows for "
                  f"{[n['uri'] for n in nodes]!r}, wanted [{f.lone_class!r}]")
    if edges:
        _fail(op, f"a class with no edges produced edge rows {triples(edges)!r}")

    # ── 2. two parents: both edges, and a node row for every class on both paths ─────────
    nodes, edges = rows_of(
        call(f.person, [f.lone_class], ancestors_of=f.subject), "the ancestor walk")
    got_edges = set(triples(edges))
    missing = set(f.walk_edges) - got_edges
    if missing:
        _fail(op, f"the walk from a class with two parents dropped edges {sorted(missing)!r}; "
                  "every edge on every path is returned, not one predecessor per node")
    extra = got_edges - set(f.walk_edges)
    if extra:
        _fail(op, f"the walk returned extra edges {sorted(extra)!r}: only subClassOf edges on "
                  "a path up from ancestors_of belong to it")
    walked = {n["uri"] for n in nodes}
    absent = set(f.walk_nodes) - walked
    if absent:
        _fail(op, f"no node row for classes the walk reached: {sorted(absent)!r}")

    # ── 3. an incoming edge, in the right direction, and no node row for its far end ─────
    nodes, edges = rows_of(call(f.person, [f.linked_class]), "an incoming edge")
    if tuple(f.incoming_edge) not in set(triples(edges)):
        _fail(op, f"the incoming edge {f.incoming_edge!r} was not returned with its direction; "
                  f"got {triples(edges)!r}")
    if f.incoming_neighbour in {n["uri"] for n in nodes}:
        _fail(op, f"a node row for {f.incoming_neighbour!r}, a neighbour outside uris; it "
                  "appears only by uri in an edge row")

    # ── 3b. an outgoing edge, in the right direction, and no node row for its far end ────
    nodes, edges = rows_of(call(f.person, [le_src]), "an outgoing edge")
    if tuple(f.leaving_edge) not in set(triples(edges)):
        _fail(op, f"the outgoing edge {f.leaving_edge!r} was not returned with its direction; "
                  f"got {triples(edges)!r}")
    if le_dst in {n["uri"] for n in nodes}:
        _fail(op, f"a node row for {le_dst!r}, the far end of an outgoing edge outside uris; "
                  "it appears only by uri in an edge row")

    # ── 4. an instance, in uris and as ancestors_of, appears nowhere ─────────────────────
    for why, out in (
        ("an instance uri in uris", call(f.person, [f.lone_class, f.instance_uri])),
        ("an instance uri as ancestors_of",
         call(f.person, [f.lone_class], ancestors_of=f.instance_uri)),
    ):
        if out.outcome != "answered":
            _fail(op, f"{why}: produced {out.outcome!r}, not 'answered'; the lone class "
                      "beside it is a class and has a node row")
        for text in _strings_in(list(out.rows)):
            if f.instance_uri in text:
                _fail(op, f"{why} was revealed: {f.instance_uri!r} appears in {text!r}")

    # ── 5. an edge to a non-class neighbour is not returned ──────────────────────────────
    out = call(f.person, [f.mixed_class])
    nodes, edges = rows_of(out, "a class with a non-class neighbour")
    for text in _strings_in(list(out.rows)):
        if f.instance_neighbour in text:
            _fail(op, f"an edge to the non-class neighbour {f.instance_neighbour!r} was "
                      f"returned (in {text!r})")

    # ── 5b. nothing asked is a class: 'empty', never 'answered' with no rows ───────────────
    for why, out in (
        ("only an instance in uris", call(f.person, [f.instance_uri])),
        ("only a non-class in uris and as ancestors_of",
         call(f.person, [f.instance_uri], ancestors_of=f.instance_neighbour)),
    ):
        if out.outcome != "empty":
            _fail(op, f"{why}: produced {out.outcome!r}, not 'empty'")

    # ── 6. max_hops is honoured ──────────────────────────────────────────────────────────
    k = f.chain_max_hops
    nodes, edges = rows_of(
        call(f.person, [f.lone_class], ancestors_of=f.chain[0], max_hops=k), "the hop limit")
    beyond = set(f.chain[k + 1:])
    stray = {n["uri"] for n in nodes} & beyond
    if stray:
        _fail(op, f"max_hops={k} was not honoured: node rows for classes beyond it {sorted(stray)!r}")
    stray_edges = [t for t in triples(edges) if t[0] in beyond or t[1] in beyond]
    if stray_edges:
        _fail(op, f"max_hops={k} was not honoured: edges reach beyond it {stray_edges!r}")
    inside = set(f.chain[: k + 1]) - {n["uri"] for n in nodes}
    if inside:
        _fail(op, f"max_hops={k} cut short: no node row for {sorted(inside)!r}")
    want = {(f.chain[i], f.chain[i + 1], f.subclass_relationship) for i in range(k)}
    if want - set(triples(edges)):
        _fail(op, f"max_hops={k} cut short: missing edges {sorted(want - set(triples(edges)))!r}")

    # ── 7. order, no duplicates, no node row outside uris and the walk ───────────────────
    out = call(f.person, given, ancestors_of=f.subject)
    nodes, edges = rows_of(out, "the ordering call")
    node_uris = [n["uri"] for n in nodes]
    if node_uris != sorted(node_uris):
        _fail(op, f"node rows are not sorted by uri: {node_uris!r}")
    if len(node_uris) != len(set(node_uris)):
        _fail(op, f"a node appears more than once: {node_uris!r}")
    tri = triples(edges)
    if tri != sorted(tri):
        _fail(op, f"edge rows are not sorted by (source, target, relationship): {tri!r}")
    if len(tri) != len(set(tri)):
        _fail(op, f"an edge appears more than once: {tri!r}")
    # exact: the walk's edges plus the one-hop edges of the classes in uris (the incoming edge;
    # the lone and mixed classes have none, and the subject's are already walk edges)
    expected_edges = set(f.walk_edges) | {tuple(f.incoming_edge)}
    if set(tri) != expected_edges:
        _fail(op, f"edge rows are not exactly the walk plus the one-hop edges of uris: extra "
                  f"{sorted(set(tri) - expected_edges)!r}, missing "
                  f"{sorted(expected_edges - set(tri))!r}")
    expected_nodes = set(classes_in_uris) | set(f.walk_nodes)
    if set(node_uris) != expected_nodes:
        _fail(op, f"node rows are not exactly the classes in uris plus the walk: extra "
                  f"{sorted(set(node_uris) - expected_nodes)!r}, missing "
                  f"{sorted(expected_nodes - set(node_uris))!r}")

    # ── 8. validation: ValueError, every case ────────────────────────────────────────────
    bad = (
        ("empty uris", lambda: graph.class_edges(f.person, [])),
        ("a bare str as uris", lambda: graph.class_edges(f.person, f.lone_class)),
        ("a blank entry in uris", lambda: graph.class_edges(f.person, [f.lone_class, "  "])),
        ("a blank ancestors_of", lambda: graph.class_edges(f.person, [f.lone_class],
                                                           ancestors_of=" ")),
        ("max_hops 0", lambda: graph.class_edges(f.person, [f.lone_class], max_hops=0)),
        ("max_hops 9", lambda: graph.class_edges(f.person, [f.lone_class], max_hops=9)),
        ("max_hops True", lambda: graph.class_edges(f.person, [f.lone_class], max_hops=True)),
    )
    for why, run in bad:
        try:
            run()
        except ValueError:
            continue
        except Exception as exc:  # noqa: BLE001
            _fail(op, f"{why} raised {type(exc).__name__}, not ValueError")
        _fail(op, f"{why} was accepted; it must raise ValueError before any read")

    # ── 9. person only ───────────────────────────────────────────────────────────────────
    service = Initiator(subject="conformance-service", kind="service")
    delegate = Initiator(subject="conformance-delegate", kind="delegate",
                         on_behalf_of="conformance-person")
    assert_fixture_discriminates("initiator kinds", f.person, service, describe=lambda i: i.kind)
    for who, refusal, name in ((service, ServiceIdentityRefused, "a service"),
                               (delegate, DelegateIdentityRefused, "a delegate")):
        try:
            graph.class_edges(who, [f.lone_class])
        except refusal:
            continue
        except Exception as exc:  # noqa: BLE001
            _fail(op, f"{name} was refused with {type(exc).__name__}, not {refusal.__name__}")
        _fail(op, f"accepted {name} identity. class_edges is person-only and is not one of "
                  "the eight service reads")


# ── check_graph_route_reads_neighbours_contract, no engine implements this yet — MeshGraphRouteReads.neighbours ─
# One hop in either direction, paged by offset with a total. C1 at both ends, C2 and C3 as for
# the other route reads. Kept apart from RouteReadsFixture so existing fixtures keep passing. ───


@dataclass(frozen=True)
class NeighboursFixture:
    """What :func:`check_graph_route_reads_neighbours_contract` needs from the implementer's store.

    Two people, ``reader`` and ``full_reader`` (``kind="person"``): ``full_reader`` may read
    everything below, ``reader`` may not read what is called hidden. Everything is under
    ``relationship`` and ``label`` unless it says otherwise. ``absent_uri`` names no entity.
    Sizes are measured against the implementation's own ``RESULT_CAP``.

    - ``start``: a readable entity. ``in_expected`` are the readable entities with ``label`` that
      have a ``relationship`` edge TO ``start`` (one of them, ``double_edge_uri``, has two such
      edges); ``out_expected`` the readable ones ``start`` has an edge TO. The two sets are
      disjoint and neither is empty. ``hidden_in_uri`` is a hidden entity with ``label`` that has
      an edge TO ``start``; ``hidden_out_uri`` a hidden entity with ``label`` that ``start`` has
      an edge TO. The gate is checked at both ends, in either direction.
    - ``other_relationship``: a different relationship. ``other_relationship_uris`` are readable
      entities with ``label`` joined to ``start`` by it, in either direction, and by
      ``relationship`` in neither.
    - ``other_label``: a different label. ``other_label_uris`` are readable entities with it,
      joined to ``start`` by ``relationship``, in either direction.
    - ``start_with_only_hidden``: readable; its only neighbour with ``label`` by ``relationship``
      is hidden and points TO it, and it points to none.
    - ``hidden_start``: ``reader`` may not read it; a readable entity points TO it.
    - ``crowd_start``: readable. ``crowd_expected`` are the readable entities with ``label`` that
      have an edge TO it, in uri order, more than ``RESULT_CAP`` of them. ``crowd_hidden_uri`` is
      a hidden one that sorts BEFORE all of them by uri, so a read that gates after the offset
      shows.
    - ``order_property``: declared in ``ORDER_PROPERTIES[label]``. ``crowd_order_desc`` and
      ``crowd_order_asc`` are ``crowd_expected`` in the order that property gives, descending and
      ascending: ties by uri ascending, an entity without the property last in both. The
      fixture needs a tie and a missing value for the order check to mean anything.
    - ``undeclared_property``: not in ``ORDER_PROPERTIES[label]`` or ``FIELD_PROPERTIES[label]``.
    - ``field_property``: declared in ``FIELD_PROPERTIES[label]``. ``with_field_uri`` and
      ``without_field_uri`` are two of ``in_expected``: the first has ``field_property`` with the
      value ``field_value`` (not ``None``), the second lacks it.

    The check refuses a fixture that cannot tell a gate from no gate, before it trusts it.
    """

    reader: Initiator
    full_reader: Initiator
    absent_uri: str
    relationship: str
    label: str
    start: str
    in_expected: tuple
    out_expected: tuple
    double_edge_uri: str
    hidden_in_uri: str
    hidden_out_uri: str
    other_relationship: str
    other_relationship_uris: tuple
    other_label: str
    other_label_uris: tuple
    start_with_only_hidden: str
    hidden_start: str
    crowd_start: str
    crowd_expected: tuple
    crowd_hidden_uri: str
    order_property: str
    crowd_order_desc: tuple
    crowd_order_asc: tuple
    undeclared_property: str
    field_property: str
    field_value: object
    with_field_uri: str
    without_field_uri: str

    def __post_init__(self) -> None:
        if self.reader.kind != "person" or self.full_reader.kind != "person":
            raise ValueError("reader and full_reader must both be people")
        if self.reader.subject == self.full_reader.subject:
            raise ValueError("reader and full_reader must be two different people")


def check_graph_route_reads_neighbours_contract(
    *,
    reads: MeshGraphRouteReads,
    fixture: NeighboursFixture,
    read_audit: Callable[[], Sequence[RedactionRecord]],
    read_only_transactions: Callable[[], Sequence[bool]],
) -> None:
    """Proves ``reads.neighbours`` keeps C1, C2 and C3, reads the right direction, pages by offset
    with a total, orders as ``find`` does, and validates before it reads. ``read_audit`` returns
    every :class:`RedactionRecord` the implementation has written so far, oldest first.

    ``read_only_transactions`` (required) returns one bool per transaction the implementation
    has opened so far, oldest first: ``True`` when it ran in the driver's read-only mode (for
    Neo4j, a session opened with ``default_access_mode=READ``, or ``execute_read``). Every call
    to an operation fails with ``read-only:`` if it adds any entry that is not exactly ``True``,
    if it answers and adds none, or if the list gets shorter.
    """
    reads = _ReadOnlyProbe(reads, ROUTE_READ_OPERATIONS[3:], read_only_transactions)
    f = fixture
    op = ROUTE_READ_OPERATIONS[3]
    stem = "graph.route"

    # ── declarations ──────────────────────────────────────────────────────────────────────
    cap = getattr(reads, "RESULT_CAP", None)
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        _fail(stem, f"declarations: the implementation must declare RESULT_CAP, an int of 1 or "
                    f"more; got {cap!r}")
    if not isinstance(getattr(reads, "ORDER_PROPERTIES", None), Mapping):
        _fail(stem, "declarations: the implementation must declare ORDER_PROPERTIES, a Mapping")
    if not isinstance(getattr(reads, "FIELD_PROPERTIES", None), Mapping):
        _fail(stem, "declarations: the implementation must declare FIELD_PROPERTIES, a Mapping")
    if f.field_property not in reads.FIELD_PROPERTIES.get(f.label, ()) or (
            f.undeclared_property in reads.FIELD_PROPERTIES.get(f.label, ())):
        _fail(op, "fixture: field_property must be declared in FIELD_PROPERTIES for the label, "
                  "and undeclared_property must not be")

    def read(who: Initiator, start=None, direction="in", label=None, relationship=None, **kw):
        return reads.neighbours(
            who, of_identity=f.start if start is None else start,
            relationship=relationship or f.relationship, direction=direction,
            label=label or f.label, **kw)

    def audited(call):
        before = len(read_audit())
        result = call()
        return result, list(read_audit())[before:]

    def page(result: MeshResult, offset: int = 0, shape: bool = True) -> CountedPage:
        """The one CountedPage of an answered read, else a failure."""
        if result.outcome != "answered":
            _fail(op, f"answered: a start that passes the gate must answer 'answered' (with a "
                      f"CountedPage, items possibly empty), got {result.outcome!r}")
        if len(result.rows) != 1 or not isinstance(result.rows[0], CountedPage):
            _fail(op, f"caps: an answered read must carry exactly one CountedPage row, got "
                      f"{result.rows!r}")
        p = result.rows[0]
        if p.cap != cap:
            _fail(op, f"caps: the page says its cap is {p.cap} but the implementation declares "
                      f"RESULT_CAP={cap}")
        if p.offset != offset:
            _fail(op, f"offset: asked for offset {offset}, the page says it starts at {p.offset}")
        if result.detail is not None:
            _fail(op, f"C2: an answered neighbours read carries detail {result.detail!r}")
        want = max(0, min(p.cap, p.total - p.offset))
        if shape and len(p.items) < want:
            _fail(op, f"paging: a short page; {len(p.items)} items where cap={p.cap}, "
                      f"offset={p.offset} and total={p.total} leave {want}. A page is short only "
                      f"at the end. The gate must run before the offset and the cap")
        if shape and len(p.items) > want:
            _fail(op, f"paging: an overfull page; {len(p.items)} items where cap={p.cap}, "
                      f"offset={p.offset} and total={p.total} leave {want}. The offset was "
                      f"ignored, or the cap was")
        return p

    def uris(p: CountedPage) -> list:
        return [i.uri for i in p.items]

    def must_raise(why: str, call, exc: type = ValueError) -> Exception:
        raised: Optional[Exception] = None
        try:
            call()
        except Exception as e:  # noqa: BLE001
            raised = e
        if not isinstance(raised, exc):
            _fail(op, f"{why}; got "
                      f"{'no exception' if raised is None else f'{type(raised).__name__}: {raised}'}")
        return raised

    def walk(who: Initiator, shape: bool = True, **kw) -> list:
        """Every page by offset, from 0, until the offset reaches the total."""
        pages, offset = [], 0
        for _ in range(_MAX_PAGES):
            p = page(read(who, offset=offset, **kw), offset, shape)
            pages.append(p)
            offset += cap
            if offset >= p.total:
                return pages
        _fail(op, f"paging: the offset passed {_MAX_PAGES * cap} and the total was still not reached")

    def every(who: Initiator, shape: bool = True, **kw) -> list:
        """The uris of every page by offset, in order."""
        return [u for p in walk(who, shape, **kw) for u in uris(p)]

    # ── fixture first: full_reader must see what reader may not ────────────────────────────
    assert_fixture_discriminates("neighbours: direction", sorted(f.in_expected),
                                 sorted(f.out_expected), describe=lambda x: tuple(x))
    assert_fixture_discriminates("neighbours: order", list(f.crowd_order_desc),
                                 list(f.crowd_expected), describe=lambda x: tuple(x))
    assert_fixture_discriminates("neighbours: order is not a mirror", list(f.crowd_order_desc),
                                 list(reversed(f.crowd_order_asc)), describe=lambda x: tuple(x))
    # ── 1. direction ──────────────────────────────────────────────────────────────────────
    in_r, in_audit = audited(lambda: read(f.reader, direction="in"))
    in_page = page(in_r, 0, shape=False)
    out_r, out_audit = audited(lambda: read(f.reader, direction="out"))
    page(out_r, 0, shape=False)
    in_uris = every(f.reader, shape=False)
    out_uris = every(f.reader, shape=False, direction="out")
    if set(in_uris) & set(f.out_expected):
        _fail(op, "direction: 'in' returned an entity that start points to. 'in' is the entities "
                  "pointing INTO the start")
    if set(out_uris) & set(f.in_expected):
        _fail(op, "direction: 'out' returned an entity that points to start")
    if f.hidden_out_uri in out_uris:
        _fail(op, "C1: reader's 'out' neighbours hold hidden_out_uri, an entity it may not read. "
                  "The gate applies to a neighbour in either direction")

    # ── 2, 3. only the relationship, only the label ───────────────────────────────────────
    for direction, got in (("in", in_uris), ("out", out_uris)):
        if set(got) & set(f.other_relationship_uris):
            _fail(op, f"relationship: a neighbour by {f.other_relationship!r} was returned for "
                      f"{f.relationship!r} (direction {direction!r})")
        if set(got) & set(f.other_label_uris):
            _fail(op, f"label: an entity of label {f.other_label!r} was returned for label "
                      f"{f.label!r} (direction {direction!r})")

    # ── 4. a neighbour with two edges appears once ────────────────────────────────────────
    if any(a == b for a, b in zip(in_uris, in_uris[1:])):
        _fail(op, f"duplicates: a neighbour with two edges to start appeared twice in a row; "
                  f"got {in_uris}")
    if in_page.total != len(f.in_expected):
        _fail(op, f"C2: total is {in_page.total} but reader may read {len(f.in_expected)} "
                  f"neighbours. A total counts only entities that passed the gate, and is all "
                  f"of them, not the page")
    in_uris = every(f.reader)  # the same read, now with every page checked against its total
    out_uris = every(f.reader, direction="out")
    if in_uris.count(f.double_edge_uri) != 1:
        _fail(op, f"duplicates: double_edge_uri has two edges to start and must appear once; "
                  f"got {in_uris}")
    if sorted(set(in_uris)) != sorted(f.in_expected):
        _fail(op, f"direction: 'in' from start must return the entities pointing to it, "
                  f"{sorted(f.in_expected)}; got {in_uris}")
    if out_uris != sorted(f.out_expected):
        _fail(op, f"direction: 'out' from start must return the entities it points to, "
                  f"{sorted(f.out_expected)}; got {out_uris}")
    if in_uris != sorted(f.in_expected):
        _fail(op, f"order: without order_by the neighbours come by uri ascending, got "
                  f"{in_uris}")

    # ── the fixture must tell a gate from no gate (full_reader sees what reader may not) ─────
    in_all = sorted(set(f.in_expected) | {f.hidden_in_uri})
    full_in = every(f.full_reader)
    assert_fixture_discriminates("neighbours: gate", sorted(f.in_expected), full_in,
                                 describe=lambda x: tuple(x))
    if full_in != in_all:
        _fail(op, "fixture: full_reader's direction 'in' from start must return in_expected and "
                  "hidden_in_uri, or the check cannot tell a gate from no gate")
    out_all = sorted(set(f.out_expected) | {f.hidden_out_uri})
    full_out = every(f.full_reader, direction="out")
    if full_out != out_all or f.hidden_out_uri in f.in_expected or f.hidden_out_uri == f.hidden_in_uri:
        _fail(op, "fixture: full_reader's direction 'out' from start must return out_expected and "
                  "hidden_out_uri (a different entity from hidden_in_uri), or the check cannot "
                  "tell a gate from no gate")
    if set(f.in_expected) & set(f.out_expected) or not f.in_expected or not f.out_expected:
        _fail(op, "fixture: in_expected and out_expected must be non-empty and disjoint")
    if f.double_edge_uri not in f.in_expected:
        _fail(op, "fixture: double_edge_uri must be one of in_expected")
    seen_rel = set(every(f.full_reader, direction="in", relationship=f.other_relationship)) | set(
        every(f.full_reader, direction="out", relationship=f.other_relationship))
    if not set(f.other_relationship_uris) <= seen_rel:
        _fail(op, "fixture: full_reader's neighbours of start by other_relationship, in one "
                  "direction or the other, must include other_relationship_uris")
    seen_label = set(every(f.full_reader, direction="in", label=f.other_label)) | set(
        every(f.full_reader, direction="out", label=f.other_label))
    if not set(f.other_label_uris) <= seen_label:
        _fail(op, "fixture: full_reader's neighbours of start for other_label, in one direction "
                  "or the other, must include other_label_uris")
    if not f.other_relationship_uris or not f.other_label_uris:
        _fail(op, "fixture: other_relationship_uris and other_label_uris must not be empty")
    only_hidden_full = page(read(f.full_reader, start=f.start_with_only_hidden))
    if only_hidden_full.total != 1:
        _fail(op, "fixture: full_reader must see exactly one 'in' neighbour of "
                  "start_with_only_hidden")
    hidden_start_full = page(read(f.full_reader, start=f.hidden_start))
    if hidden_start_full.total < 1:
        _fail(op, "fixture: full_reader must see at least one 'in' neighbour of hidden_start")
    crowd_full = page(read(f.full_reader, start=f.crowd_start, offset=0))
    if len(f.crowd_expected) <= cap:
        _fail(op, f"fixture: crowd_expected must hold more than RESULT_CAP ({cap}) entities")
    if list(f.crowd_expected) != sorted(f.crowd_expected):
        _fail(op, "fixture: crowd_expected must be in uri order")
    if crowd_full.total != len(f.crowd_expected) + 1 or uris(crowd_full)[:1] != [f.crowd_hidden_uri]:
        _fail(op, "fixture: full_reader's crowd must hold crowd_expected and crowd_hidden_uri, "
                  "with crowd_hidden_uri first by uri")
    if set(f.crowd_order_desc) != set(f.crowd_expected) or set(f.crowd_order_asc) != set(
            f.crowd_expected) or len(f.crowd_order_desc) != len(f.crowd_expected):
        _fail(op, "fixture: crowd_order_desc and crowd_order_asc must each list crowd_expected")

    # ── 5. C1 and C2 on a neighbour ───────────────────────────────────────────────────────
    if f.hidden_in_uri in in_uris:
        _fail(op, "C1: reader's neighbours hold hidden_in_uri, an entity it may not read")
    if sum(r.redacted_count for r in in_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op for r in in_audit
    ):
        _fail(op, f"C2: one hidden neighbour was gated out, so the audit must hold redaction "
                  f"records for {op} and reader's subject totalling 1, got {in_audit!r}")
    if in_r.detail is not None:
        _fail(op, f"C2: an answered read carries detail {in_r.detail!r}")
    if sum(r.redacted_count for r in out_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op for r in out_audit
    ):
        _fail(op, f"C2: one hidden 'out' neighbour was gated out, so the audit must hold "
                  f"redaction records for {op} and reader's subject totalling 1, got {out_audit!r}")

    # ── 6. a gated-out start is an absent one ─────────────────────────────────────────────
    hidden_r, hidden_audit = audited(lambda: read(f.reader, start=f.hidden_start))
    absent_r = read(f.reader, start=f.absent_uri)
    if hidden_r.outcome != "empty" or hidden_r.model_dump() != absent_r.model_dump():
        _fail(op, f"C1: a gated-out start answered {hidden_r!r} and an absent one {absent_r!r}. "
                  f"They must be the same 'empty', or the answer tells the reader that a hidden "
                  f"entity exists")
    if sum(r.redacted_count for r in hidden_audit) != 1 or any(
        r.subject != f.reader.subject or r.operation != op for r in hidden_audit
    ):
        _fail(op, f"C2: a gated-out start must be one redaction record for {op} and reader's "
                  f"subject, got {hidden_audit!r}")

    # ── 7. a readable start with no readable neighbours: answered, empty page ─────────────
    bare = read(f.reader, start=f.start_with_only_hidden)
    if bare.outcome == "empty":
        _fail(op, "answered: a start that passes the gate with no readable neighbour must answer "
                  "'answered' with an empty CountedPage, not 'empty'")
    bare_page = page(bare)
    if bare_page.items or bare_page.total != 0:
        _fail(op, f"C2: the only neighbour of start_with_only_hidden is hidden, so the page must "
                  f"be empty with total 0, got {uris(bare_page)} total {bare_page.total}")

    # ── 8. paging by offset with a total ──────────────────────────────────────────────────
    want = list(f.crowd_expected)
    pages = walk(f.reader, start=f.crowd_start)
    first = pages[0]
    if first.total != len(want):
        _fail(op, f"total: the crowd holds {len(want)} readable neighbours, the first page says "
                  f"total {first.total}" + (". It counts a gated-out entity" if first.total > len(
                      want) else ". The total is all of them, not the page"))
    if uris(first) != want[:cap]:
        _fail(op, f"paging: offset 0 must give the first {cap} readable neighbours "
                  f"{want[:cap]}, got {uris(first)}. The gate must run before the offset and "
                  f"the cap")
    if any(p.total != len(want) for p in pages):
        _fail(op, "total: the total changed from page to page")
    flat = [u for p in pages for u in uris(p)]
    if len(set(flat)) != len(flat):
        _fail(op, f"paging: pages overlap; offsets walked gave {flat}")
    if flat != want:
        _fail(op, f"paging: the pages' union must be all {len(want)} readable neighbours in "
                  f"order {want}; got {flat}")
    if len(pages) > 1 and uris(pages[1]) != want[cap:2 * cap]:
        _fail(op, f"paging: the next offset ({cap}) must give {want[cap:2 * cap]}, got "
                  f"{uris(pages[1])}")
    for past in (len(want), len(want) + cap):
        beyond = page(read(f.reader, start=f.crowd_start, offset=past), past)
        if beyond.items or beyond.total != len(want):
            _fail(op, f"paging: offset {past} is at or past the end, so the page must be empty "
                      f"with total {len(want)}, got {uris(beyond)} total {beyond.total}")

    # ── 9. order ──────────────────────────────────────────────────────────────────────────
    for descending, expected in ((True, list(f.crowd_order_desc)), (False, list(f.crowd_order_asc))):
        got = [u for p in walk(f.reader, start=f.crowd_start, order_by=f.order_property,
                               descending=descending) for u in uris(p)]
        if got != expected:
            _fail(op, f"order: by {f.order_property!r} {'descending' if descending else 'ascending'} "
                      f"(ties by uri ascending, missing property last in either direction) must "
                      f"give {expected}; got {got}")

    # ── 10. validation, after the identity check and before any read ──────────────────────
    for name, kw in (("a blank of_identity", dict(start=" ")),
                     ("an empty of_identity", dict(start="")),
                     ("a blank relationship", dict(relationship=" ")),
                     ("a blank label", dict(label=" ")),
                     ("an unknown direction", dict(direction="sideways")),
                     ("a direction in capitals", dict(direction="IN")),
                     ("a negative offset", dict(offset=-1)),
                     ("a bool offset", dict(offset=True)),
                     ("a float offset", dict(offset=1.0)),
                     ("a string offset", dict(offset="0"))):
        must_raise(f"validation: {name} was accepted; neighbours must raise ValueError",
                   lambda kw=kw: read(f.reader, **kw))
    bad = must_raise("validation: an order_by that is not declared for the label was accepted; "
                     "neighbours must raise ValueError",
                     lambda: read(f.reader, order_by=f.undeclared_property))
    if f.undeclared_property not in str(bad) or f.label not in str(bad):
        _fail(op, f"validation: the message must name the property {f.undeclared_property!r} and "
                  f"the label {f.label!r}, got {str(bad)!r}")

    # ── 12. fields: the values come back with the page and the total ─────────────────────
    fp = f.field_property
    assert_fixture_discriminates("neighbours: field value", f.field_value, None)
    if not {f.with_field_uri, f.without_field_uri} <= set(f.in_expected):
        _fail(op, "fixture: with_field_uri and without_field_uri must be two of in_expected")
    plain = walk(f.reader)
    if any(type(i) is not EntityIdentity for p in plain for i in p.items):
        _fail(op, "F1: without fields every item must be an EntityIdentity")
    with_fields = walk(f.reader, fields=(fp,))
    if any(type(i) is not EntityFields for p in with_fields for i in p.items):
        _fail(op, "F2: with fields every item must be an EntityFields, not an identity")
    if f.hidden_in_uri in [i.uri for p in with_fields for i in p.items]:
        _fail(op, "F5: a gated-out neighbour's row came back with fields")
    if [i.uri for p in with_fields for i in p.items] != [u for q in plain for u in uris(q)] or [
            p.total for p in with_fields] != [p.total for p in plain]:
        _fail(op, "F2: with fields the pages, their order and total must be the same as without")
    got_fields = {i.uri: i for p in with_fields for i in p.items}
    for uri, want in ((f.with_field_uri, {fp: f.field_value}), (f.without_field_uri, {fp: None})):
        item = got_fields.get(uri)
        if item is None or dict(item.fields) != want or list(item.fields) != [fp]:
            _fail(op, f"F3: the fields of {uri} must be exactly {want!r} (a property the entity "
                      f"lacks is None, and no undeclared property comes back), got "
                      f"{None if item is None else dict(item.fields)!r}")
    if any(list(i.fields) != [fp] for i in got_fields.values()):
        _fail(op, f"F3: every item's fields must have exactly the key {fp!r}")
    for name, bad in (("a str", "mpn"), ("a blank field", (" ",)), ("a field named twice", (fp, fp)),
                      ("an undeclared field", (f.undeclared_property,))):
        must_raise(f"F4: {name} was accepted as fields; neighbours must raise ValueError",
                   lambda bad=bad: read(f.reader, fields=bad))
    bad_field = must_raise("F4: an undeclared field was accepted; neighbours must raise ValueError",
                           lambda: read(f.reader, fields=(f.undeclared_property,)))
    if f.undeclared_property not in str(bad_field) or f.label not in str(bad_field):
        _fail(op, f"F4: the message must name the field {f.undeclared_property!r} and the label "
                  f"{f.label!r}, got {str(bad_field)!r}")

    # ── 11. C3: a service or a delegate is refused by raising ─────────────────────────────
    service = Initiator(subject=f"{f.full_reader.subject}-service", kind="service")
    delegate = Initiator(subject=f"{f.full_reader.subject}-delegate", kind="delegate",
                         on_behalf_of=f.full_reader.subject)
    for who, refusal in ((service, ServiceIdentityRefused), (delegate, DelegateIdentityRefused)):
        try:
            got = read(who)
        except refusal as e:
            if op not in str(e):
                _fail(op, f"C3: the refusal of a {who.kind} must name the operation, got "
                          f"{str(e)!r}")
        except Exception as e:  # noqa: BLE001
            _fail(op, f"C3: a {who.kind} identity must be refused with {refusal.__name__}, got "
                      f"{type(e).__name__}: {e}")
        else:
            _fail(op, f"C3: a {who.kind} identity was served ({got.outcome!r}) instead of refused "
                      f"with {refusal.__name__}. Reads are person-only, and the gate input must be "
                      f"a person")
        # the identity check comes before the arguments are validated
        try:
            got = read(who, start=" ")
        except refusal:
            pass
        except Exception as e:  # noqa: BLE001
            _fail(op, f"C3: a {who.kind} with a blank of_identity must be refused with "
                      f"{refusal.__name__} before the arguments are validated, got "
                      f"{type(e).__name__}: {e}")
        else:
            _fail(op, f"C3: a {who.kind} with a blank of_identity was served ({got.outcome!r}) "
                      f"instead of refused with {refusal.__name__}")


# ── 2026-12-28: the record writes and the owner read, from sdk-linux's table (batch 1) ─────────
#
# The four writer checks take the writer itself and two read-backs on the implementer's store,
# because MeshGraphWriter has no read of a node's properties or of its links:
#   read_node(label, id)  -> the node's properties as a Mapping, or None when there is no node;
#   read_links(label, id) -> the links FROM that node, one (verb, target_label, target_id,
#                            link properties) tuple each, where target_id is the target's "id".
# Each check writes its own records through the writer, under labels and a sequence name it is
# given, so it needs a store that is empty under those labels and has never moved that sequence.

ReadNode = Callable[[str, str], Optional[Mapping[str, Any]]]
ReadLinks = Callable[[str, str], Sequence[tuple]]

_CONF_PERSON = Initiator(subject="conformance-person", kind="person")
_CONF_SERVICE = Initiator(subject="conformance-service", kind="service")


def _refuses_service(op: str, call: Callable[[Initiator], Any]) -> None:
    try:
        got = call(_CONF_SERVICE)
    except ServiceIdentityRefused:
        return
    except Exception as e:  # noqa: BLE001
        _fail(op, f"a service identity must be refused with ServiceIdentityRefused, got "
                  f"{type(e).__name__}: {e}")
    _fail(op, f"accepted a SERVICE identity ({got!r}). Writes admit a person or a delegate only")


def _raises_value_error(op: str, why: str, call: Callable[[], Any]) -> None:
    try:
        got = call()
    except ValueError:
        return
    except Exception as e:  # noqa: BLE001
        _fail(op, f"{why}: must raise ValueError before the store is asked, got "
                  f"{type(e).__name__}: {e}")
    _fail(op, f"{why}: must raise ValueError before the store is asked, got {got!r}")


def _written(op: str, what: str, result: Any) -> MeshWriteResult:
    if not isinstance(result, MeshWriteResult):
        _fail(op, f"{what}: returned {type(result).__name__}, not MeshWriteResult")
    if result.outcome != "written":
        _fail(op, f"{what}: outcome={result.outcome!r} detail={result.detail!r}, not 'written'")
    return result


def _same_value(a: Any, b: Any) -> bool:
    """Equal AND the same type, so 1, 1.0, True and "1" are four different values."""
    return type(a) is type(b) and a == b


def _same_strings(a: Any, b: Sequence[str]) -> bool:
    """A list property reads back as a list or a tuple of the same strings, in order."""
    return (isinstance(a, (list, tuple)) and all(type(x) is str for x in a)
            and tuple(a) == tuple(b))


def _cleared(node: Mapping[str, Any], name: str) -> bool:
    return name not in node or node[name] is None


def check_graph_writer_write_record_contract(
    *,
    writer: Any,
    read_node: ReadNode,
    read_links: ReadLinks,
    label: str = "ConformanceRecord",
    target_label: str = "ConformanceTarget",
    sequence: str = "conformance_record",
) -> None:
    """Proves ``writer.write_record`` upserts, keeps ``on_create`` from the first write, clears
    on ``None``, merges a link rather than adding a second, leaves a target's value on ``None``,
    keeps each value's type, and moves the sequence by exactly one per call and not at all on a
    refused call.

    Since 2027-01-01 it also proves ``RecordLink.target_clear``: a cleared name is absent from
    the target afterwards while nothing else on it changes, clearing a name the target never had
    succeeds, on a target the write creates too, an empty tuple in ``target_properties`` is
    stored as an empty list and not as a clear, and two links that reach one target by different
    verbs, one setting what the other clears, are refused before the store is asked, with the
    target left as it was.

    What it cannot prove is that a write failing half-way keeps nothing, a clear included: no
    store-neutral way to fail one half-way exists. An implementation proves that in its own
    tests.
    """
    op = "graph.write_record"
    _refuses_service(op, lambda who: writer.write_record(
        who, label=label, id="svc", properties={}, sequence=sequence))

    def link(**kw) -> RecordLink:
        return RecordLink(verb="FOR", target_label=target_label, target_key={"id": "t-1"}, **kw)

    first = _written(op, "the first write", writer.write_record(
        _CONF_PERSON, label=label, id="r-1",
        properties={"status": "open", "n": 1, "ratio": 0.5, "flag": True, "gone": "x"},
        on_create={"created": "first"},
        links=[link(target_properties={"tag": "first", "domains": ("A", "B")},
                    properties={"w": 1})],
        sequence=sequence))
    if first.watermark != 1:
        _fail(op, f"the first write on a new sequence must carry watermark=1, got "
                  f"{first.watermark!r}")
    node1 = read_node(label, "r-1")
    if node1 is None:
        _fail(op, "the write reported written and read_node finds no node")
    node1 = dict(node1)
    for k, v in {"status": "open", "n": 1, "ratio": 0.5, "flag": True, "gone": "x",
                 "created": "first", "watermark": 1}.items():
        if not _same_value(node1.get(k), v):
            _fail(op, f"after the first write {k!r} reads back {node1.get(k)!r}, expected {v!r} "
                      f"(the same value and type)")

    second = _written(op, "the second write to the same (label, id)", writer.write_record(
        _CONF_PERSON, label=label, id="r-1",
        properties={"status": "closed", "n": 2, "gone": None},
        on_create={"created": "second"},
        links=[link(target_properties={"tag": None, "domains": None}, properties={"w": 2})],
        sequence=sequence))
    if second.watermark != 2:
        _fail(op, f"the second write must move the sequence by exactly one, to 2, got "
                  f"{second.watermark!r}")
    node2 = read_node(label, "r-1")
    if node2 is None:
        _fail(op, "the second write reported written and read_node finds no node")
    node2 = dict(node2)
    assert_fixture_discriminates(f"{op} first vs second write", node1, node2,
                                 describe=lambda n: n.get("status"))
    if not _same_value(node2.get("status"), "closed") or not _same_value(node2.get("n"), 2):
        _fail(op, f"the second write did not update the node in place: {node2!r}")
    if not _cleared(node2, "gone"):
        _fail(op, f"a None in properties must clear the property, it reads {node2['gone']!r}")
    if not _same_value(node2.get("created"), "first"):
        _fail(op, f"on_create must be set only when the node is new; 'created' reads "
                  f"{node2.get('created')!r} after the second write, not 'first'")
    if not _same_value(node2.get("watermark"), 2):
        _fail(op, f"the record's watermark must be the value the write returned (2), reads "
                  f"{node2.get('watermark')!r}")

    links = [tuple(l) for l in read_links(label, "r-1")]
    if len(links) != 1:
        _fail(op, f"writing the same link twice must leave ONE link, read_links gives {links!r}")
    verb, t_label, t_id, props = links[0]
    if (verb, t_label, t_id) != ("FOR", target_label, "t-1"):
        _fail(op, f"the link reads back as {(verb, t_label, t_id)!r}, not "
                  f"{('FOR', target_label, 't-1')!r}")
    if not _same_value(dict(props).get("w"), 2):
        _fail(op, f"the second write's link properties must replace the first's; 'w' reads "
                  f"{dict(props).get('w')!r}")
    target = read_node(target_label, "t-1")
    if target is None:
        _fail(op, "the link's target was not created")
    if not _same_value(dict(target).get("tag"), "first"):
        _fail(op, f"a None in target_properties must leave the target's value; 'tag' reads "
                  f"{dict(target).get('tag')!r}, not 'first'")
    if not _same_strings(dict(target).get("domains"), ("A", "B")):
        _fail(op, f"a tuple of strings in target_properties must be set on the target as those "
                  f"strings, and a later None must leave it; 'domains' reads "
                  f"{dict(target).get('domains')!r}, not ['A', 'B']")

    for why, kw in (
        ("a blank id", dict(id=" ", properties={})),
        ("a blank sequence", dict(id="r-x", properties={}, sequence=" ")),
        ("'watermark' in properties", dict(id="r-x", properties={"watermark": 9})),
        ("'id' in on_create", dict(id="r-x", properties={}, on_create={"id": "y"})),
        ("a list value", dict(id="r-x", properties={"tags": ["a"]})),
        ("a name in both properties and on_create",
         dict(id="r-x", properties={"a": 1}, on_create={"a": 2})),
        ("two links with one identity", dict(id="r-x", properties={}, links=[link(), link()])),
        ("a link that is not a RecordLink", dict(id="r-x", properties={}, links=[{"verb": "V"}])),
    ):
        args = {"label": label, "sequence": sequence, **kw}
        _raises_value_error(op, why, lambda: writer.write_record(_CONF_PERSON, **args))
    if read_node(label, "r-x") is not None:
        _fail(op, "a refused write left a node behind")

    third = _written(op, "a write to a second record", writer.write_record(
        _CONF_PERSON, label=label, id="r-2", properties={}, sequence=sequence))
    if third.watermark != 3:
        _fail(op, f"the sequence is shared by every record that names it, and a refused call "
                  f"must not move it: the next write must carry 3, got {third.watermark!r}")

    # ── target_clear, added 2027-01-01 ──
    def to(target_id: str, verb: str = "FOR", **kw) -> RecordLink:
        return RecordLink(verb=verb, target_label=target_label, target_key={"id": target_id},
                          **kw)

    def target_now(target_id: str, what: str) -> dict:
        node = read_node(target_label, target_id)
        if node is None:
            _fail(op, f"{what}: read_node finds no target {target_id!r}")
        return dict(node)

    def rest(node: Mapping[str, Any], *cleared: str) -> dict:
        return {k: v for k, v in node.items() if k not in cleared and v is not None}

    _written(op, "a record that fills a second target", writer.write_record(
        _CONF_PERSON, label=label, id="r-3", properties={},
        links=[to("t-2", target_properties={"tag": "set", "domains": ("A", "B"), "keep": "k"})],
        sequence=sequence))
    filled = target_now("t-2", "after the write that fills it")
    _written(op, "a second record that clears 'tag' on the same target, and 'never', which the "
                 "target never had", writer.write_record(
        _CONF_PERSON, label=label, id="r-4", properties={},
        links=[to("t-2", target_clear=("tag", "never"))], sequence=sequence))
    cleared = target_now("t-2", "after the write that clears 'tag'")
    if not _cleared(cleared, "tag"):
        _fail(op, f"a name in target_clear must be absent from the target afterwards; 'tag' "
                  f"reads {cleared.get('tag')!r}")
    if not _cleared(cleared, "never"):
        _fail(op, f"clearing a name the target never had must leave it absent; 'never' reads "
                  f"{cleared.get('never')!r}")
    if not _same_strings(cleared.get("domains"), ("A", "B")) or \
            not _same_value(cleared.get("keep"), "k") or rest(cleared) != rest(filled, "tag"):
        _fail(op, f"a clear must change nothing else on the target: it read {rest(filled)!r} "
                  f"before and {rest(cleared)!r} after clearing 'tag'")

    _written(op, "a clear on a target the write creates", writer.write_record(
        _CONF_PERSON, label=label, id="r-5", properties={},
        links=[to("t-3", target_properties={"keep": "new"}, target_clear=("tag",))],
        sequence=sequence))
    created = target_now("t-3", "after a write that creates its target and clears on it")
    if not _cleared(created, "tag") or not _same_value(created.get("keep"), "new"):
        _fail(op, f"a write that creates its target must set target_properties and clear "
                  f"target_clear on it; it reads {created!r}")

    _written(op, "an empty tuple over a filled list", writer.write_record(
        _CONF_PERSON, label=label, id="r-3", properties={},
        links=[to("t-2", target_properties={"domains": ()})], sequence=sequence))
    emptied = target_now("t-2", "after the write of an empty tuple")
    if not _same_strings(emptied.get("domains"), ()):
        _fail(op, f"an empty tuple in target_properties must be stored as an empty list, not "
                  f"taken for a clear or a leave; 'domains' reads {emptied.get('domains')!r}")

    for why, links in (
        ("two links to one target by different verbs, one setting what the other clears",
         [to("t-2", target_properties={"keep": "changed"}),
          to("t-2", verb="ALSO", target_clear=("keep",))]),
        ("two links to one target by different verbs, one leaving (None) what the other clears",
         [to("t-2", target_properties={"keep": None}),
          to("t-2", verb="ALSO", target_clear=("keep",))]),
    ):
        _raises_value_error(op, why, lambda: writer.write_record(
            _CONF_PERSON, label=label, id="r-x", properties={}, links=links, sequence=sequence))
    if read_node(label, "r-x") is not None:
        _fail(op, "a refused write left a node behind")
    after = target_now("t-2", "after the refused writes")
    if after != emptied:
        _fail(op, f"a refused write must leave its target as it was: it read {emptied!r} and "
                  f"now reads {after!r}")

    last = _written(op, "a write after the clears", writer.write_record(
        _CONF_PERSON, label=label, id="r-6", properties={}, sequence=sequence))
    if last.watermark != 8:
        _fail(op, f"each of the four writes after the third moves the sequence by one and a "
                  f"refused call not at all: the next write must carry 8, got "
                  f"{last.watermark!r}")


def check_graph_writer_update_records_contract(
    *,
    writer: Any,
    read_node: ReadNode,
    label: str = "ConformanceUpdated",
    sequence: str = "conformance_update",
) -> None:
    """Proves ``writer.update_records`` updates exactly the matching records, honours
    ``only_if_absent`` and ``only_if_present``, appends in order, reports the count, gives every
    matched record the ONE watermark it took, and moves nothing when nothing matched.

    It writes its three records with ``write_record``, so that method must conform too.
    """
    op = "graph.update_records"
    _refuses_service(op, lambda who: writer.update_records(
        who, label=label, equals={"case": "c1"}, set={"x": 1}, sequence=sequence))

    for rid, case in (("u-1", "c1"), ("u-2", "c1"), ("u-3", "c2")):
        _written(op, f"writing {rid}", writer.write_record(
            _CONF_PERSON, label=label, id=rid, properties={"case": case}, sequence=sequence))

    def update(**kw) -> MeshWriteResult:
        return _written(op, f"update_records({kw!r})", writer.update_records(
            _CONF_PERSON, label=label, sequence=sequence, **kw))

    def node(rid: str) -> dict:
        got = read_node(label, rid)
        if got is None:
            _fail(op, f"read_node finds no {rid!r}, which write_record wrote")
        return dict(got)

    stamped = update(equals={"case": "c1"}, set={"seeded_by": "s"})
    if stamped.count != 2 or stamped.watermark != 4:
        _fail(op, f"two records match case=c1 and the sequence stood at 3: expected count=2 "
                  f"watermark=4, got count={stamped.count!r} watermark={stamped.watermark!r}")
    for rid in ("u-1", "u-2"):
        n = node(rid)
        if not _same_value(n.get("seeded_by"), "s") or not _same_value(n.get("watermark"), 4):
            _fail(op, f"{rid} matched and reads {n!r}; every match gets 'set' and the one "
                      f"watermark the call took")
    other = node("u-3")
    assert_fixture_discriminates(f"{op} matched vs unmatched", node("u-1"), other,
                                 describe=lambda n: n.get("seeded_by"))
    if not _same_value(other.get("watermark"), 3):
        _fail(op, f"u-3 did not match and its watermark moved: {other!r}")

    arch = dict(equals={"id": "u-1"}, only_if_absent=("archived_at",),
                set={"archived_at": 100, "archived_by": "p"}, append={"history": "e1"})
    done = update(**arch)
    if done.count != 1 or done.watermark != 5:
        _fail(op, f"archiving u-1: expected count=1 watermark=5, got count={done.count!r} "
                  f"watermark={done.watermark!r}")
    again = update(**arch)
    if again.count != 0 or again.watermark is not None:
        _fail(op, f"archiving u-1 again must match nothing (only_if_absent) and carry no "
                  f"watermark, got count={again.count!r} watermark={again.watermark!r}")
    n = node("u-1")
    if not _same_value(n.get("watermark"), 5) or list(n.get("history") or ()) != ["e1"]:
        _fail(op, f"a call that matched nothing changed u-1: {n!r}")

    undone = update(equals={"id": "u-1"}, only_if_present=("archived_at",),
                    set={"archived_at": None, "archived_by": None}, append={"history": "e2"})
    if undone.count != 1 or undone.watermark != 6:
        _fail(op, f"unarchiving u-1: expected count=1 watermark=6 (the repeat above must not "
                  f"have moved the sequence), got count={undone.count!r} "
                  f"watermark={undone.watermark!r}")
    n = node("u-1")
    if not _cleared(n, "archived_at") or list(n.get("history") or ()) != ["e1", "e2"]:
        _fail(op, f"unarchive must clear archived_at and append e2 after e1: {n!r}")

    for why, kw in (
        ("an empty equals", dict(equals={}, set={"x": 1})),
        ("equals with None", dict(equals={"case": None}, set={"x": 1})),
        ("nothing to set or append", dict(equals={"case": "c1"})),
        ("one name in set and append", dict(equals={"case": "c1"}, set={"h": "a"},
                                            append={"h": "b"})),
        ("'watermark' in set", dict(equals={"case": "c1"}, set={"watermark": 1})),
        ("a non-string append", dict(equals={"case": "c1"}, append={"h": 1})),
        ("one name in both conditions", dict(equals={"case": "c1"}, set={"x": 1},
                                             only_if_absent=("a",), only_if_present=("a",))),
        ("a bare str condition", dict(equals={"case": "c1"}, set={"x": 1},
                                      only_if_absent="archived_at")),
    ):
        args = {"label": label, "sequence": sequence, **kw}
        _raises_value_error(op, why, lambda: writer.update_records(_CONF_PERSON, **args))
    if "x" in node("u-1"):
        _fail(op, "a refused update changed a record")

    last = update(equals={"case": "c2"}, set={"x": 1})
    if last.count != 1 or last.watermark != 7:
        _fail(op, f"refused calls must not move the sequence: expected watermark=7, got "
                  f"count={last.count!r} watermark={last.watermark!r}")


def check_graph_writer_delete_node_if_unlinked_contract(
    *,
    writer: Any,
    label: str = "ConformanceUnlinked",
    sequence: str = "conformance_unlinked",
) -> None:
    """Proves ``writer.delete_node_if_unlinked`` deletes a node with no link, keeps a node with a
    link in either direction, and reports which with ``count``. It links nodes with
    ``write_record`` and reads them back with ``has_node``, so both must conform too."""
    op = "graph.delete_node_if_unlinked"
    _refuses_service(op, lambda who: writer.delete_node_if_unlinked(who, label=label, id="x"))

    def present(rid: str) -> bool:
        got = writer.has_node(_CONF_PERSON, label=label, id=rid)
        if got.outcome not in ("answered", "empty"):
            _fail(op, f"has_node({rid!r}) gave {got.outcome!r}; nothing to verify against")
        return got.outcome == "answered"

    def delete(rid: str) -> MeshWriteResult:
        return _written(op, f"deleting {rid!r}", writer.delete_node_if_unlinked(
            _CONF_PERSON, label=label, id=rid))

    _written(op, "write_node", writer.write_node(_CONF_PERSON, label=label, id="lonely"))
    _written(op, "write_record with a link", writer.write_record(
        _CONF_PERSON, label=label, id="holder", properties={},
        links=[RecordLink(verb="HOLDS", target_label=label, target_key={"id": "held"})],
        sequence=sequence))
    if not (present("lonely") and present("held") and present("holder")):
        _fail(op, "the fixture's nodes are not all present after writing them")

    lonely = delete("lonely")
    held = delete("held")
    if lonely.count != 1 or present("lonely"):
        _fail(op, f"a node with no link must be deleted with count=1, got count={lonely.count!r}"
                  f" and has_node says {'present' if present('lonely') else 'absent'}")
    if held.count != 0 or not present("held"):
        _fail(op, f"a node with an incoming link must stay, with count=0; got count="
                  f"{held.count!r}")
    assert_fixture_discriminates(f"{op} unlinked vs linked", lonely, held,
                                 describe=lambda r: r.count)
    holder = delete("holder")
    if holder.count != 0 or not present("holder"):
        _fail(op, f"a node with an outgoing link must stay, with count=0; got count="
                  f"{holder.count!r}")
    absent = delete("never-written")
    if absent.count != 0:
        _fail(op, f"a node that does not exist gives count=0, got {absent.count!r}")
    _raises_value_error(op, "a blank id", lambda: writer.delete_node_if_unlinked(
        _CONF_PERSON, label=label, id=" "))


def check_graph_writer_delete_links_contract(
    *,
    writer: Any,
    read_links: ReadLinks,
    source_label: str = "ConformanceSource",
    target_label: str = "ConformanceNotice",
    sequence: str = "conformance_links",
) -> None:
    """Proves ``writer.delete_links`` deletes exactly the ``verb`` links between the two matched
    ends, counts them, finds nothing on a replay, and never deletes a node. It writes the links
    with ``write_record``, so that method must conform too."""
    op = "graph.delete_links"
    notices = {"n-1": "i-1", "n-2": "i-2"}

    def match_src(**kw) -> NodeMatch:
        return NodeMatch(labels=(source_label,), **kw)

    tgt = NodeMatch(labels=(target_label,), equals={"ingest": "i-1"})
    _refuses_service(op, lambda who: writer.delete_links(
        who, verb="SUBJECT_TO", source=match_src(equals={"mpn": "a"}), target=tgt))

    for sid, mpn in (("s-1", "a"), ("s-2", "b"), ("s-3", "c")):
        links = [RecordLink(verb="SUBJECT_TO", target_label=target_label, target_key={"id": n},
                            target_properties={"ingest": i}) for n, i in notices.items()]
        if sid == "s-1":
            links.append(RecordLink(verb="OTHER", target_label=target_label,
                                    target_key={"id": "n-1"}))
        _written(op, f"writing {sid}", writer.write_record(
            _CONF_PERSON, label=source_label, id=sid, properties={"mpn": mpn}, links=links,
            sequence=sequence))

    def held(sid: str) -> set:
        return {(l[0], l[2]) for l in read_links(source_label, sid)}

    before = {s: held(s) for s in ("s-1", "s-2", "s-3")}
    if before["s-1"] != {("SUBJECT_TO", "n-1"), ("SUBJECT_TO", "n-2"), ("OTHER", "n-1")}:
        _fail(op, f"the fixture's links did not land as written: s-1 holds {before['s-1']!r}")

    def delete(src: NodeMatch, verb: str = "SUBJECT_TO") -> MeshWriteResult:
        return _written(op, f"delete_links({verb!r}, {src!r})", writer.delete_links(
            _CONF_PERSON, verb=verb, source=src, target=tgt))

    none = delete(match_src(one_of={"mpn": ()}))
    if none.count != 0 or {s: held(s) for s in before} != before:
        _fail(op, f"an empty one_of matches no node: expected count=0 and no change, got "
                  f"count={none.count!r}")
    gone = delete(match_src(one_of={"mpn": ("a", "b")}))
    assert_fixture_discriminates(f"{op} empty one_of vs two values", none, gone,
                                 describe=lambda r: r.count)
    if gone.count != 2:
        _fail(op, f"two SUBJECT_TO links run from mpn a or b to ingest i-1: expected count=2, "
                  f"got {gone.count!r}")
    expect = {
        "s-1": {("SUBJECT_TO", "n-2"), ("OTHER", "n-1")},
        "s-2": {("SUBJECT_TO", "n-2")},
        "s-3": before["s-3"],
    }
    for sid, want in expect.items():
        if held(sid) != want:
            _fail(op, f"after the delete {sid} holds {held(sid)!r}, expected {want!r}: only the "
                      f"verb's links between the two matched ends may go")
    replay = delete(match_src(one_of={"mpn": ("a", "b")}))
    if replay.count != 0:
        _fail(op, f"a replay finds nothing left to delete: expected count=0, got "
                  f"{replay.count!r}")
    for lbl, nid in ((source_label, "s-1"), (target_label, "n-1")):
        if writer.has_node(_CONF_PERSON, label=lbl, id=nid).outcome != "answered":
            _fail(op, f"delete_links deleted the node ({lbl}, {nid}); it must never delete a node")
    _raises_value_error(op, "a blank verb", lambda: writer.delete_links(
        _CONF_PERSON, verb=" ", source=match_src(equals={"mpn": "a"}), target=tgt))
    _raises_value_error(op, "a source that is not a NodeMatch", lambda: writer.delete_links(
        _CONF_PERSON, verb="SUBJECT_TO", source={"labels": (source_label,)}, target=tgt))
    unchecked = NodeMatch.model_construct(labels=(source_label, "x) DETACH DELETE (n"),
                                          equals={"mpn": "a"}, one_of={})
    _raises_value_error(op, "a NodeMatch built without validation, holding a label that is not "
                            "a label name", lambda: writer.delete_links(
        _CONF_PERSON, verb="SUBJECT_TO", source=unchecked, target=tgt))


@dataclass(frozen=True)
class ListMineFixture:
    """What :func:`check_mesh_artifacts_list_mine_contract` needs from the implementer's store.

    ``owner`` and ``other`` are two people. Under ``kind``:

    - ``mine_newest_first``: every artifact produced for ``owner``, in the documented order
      (``newest_by`` greatest first, ties by id ascending, one without ``newest_by`` last). At
      least three, and the order must differ from id order both ways, so a sort by id shows.
    - ``others``: the ids produced for ``other``, at least one; ``owner`` must never see them.
    - ``equals_property``/``equals_value``/``equals_ids``: the owner's artifacts with that value;
      ``present_property``/``present_ids``: those with that property set. Each a non-empty,
      proper subset of ``mine_newest_first``.
    - ``field``/``field_values``: ``field``'s value on each of the owner's artifacts that carries
      it; at least one carries it and at least one does not.

    ``owner_other_kind_id`` is an artifact produced for ``owner`` under ``other_kind``, and
    ``empty_kind`` a kind ``owner`` has nothing under.
    """

    owner: Initiator
    other: Initiator
    kind: str
    newest_by: str
    mine_newest_first: tuple
    others: tuple
    equals_property: str
    equals_value: Any
    equals_ids: frozenset
    present_property: str
    present_ids: frozenset
    field: str
    field_values: Mapping[str, Any]
    other_kind: str
    owner_other_kind_id: str
    empty_kind: str

    def __post_init__(self) -> None:
        mine = tuple(self.mine_newest_first)
        if self.owner.kind != "person" or self.other.kind != "person":
            raise ValueError("owner and other must both be people")
        if self.owner.subject == self.other.subject:
            raise ValueError("owner and other must be two different people")
        if len(mine) < 3 or len(set(mine)) != len(mine):
            raise ValueError("mine_newest_first needs three or more distinct ids")
        if list(mine) in (sorted(mine), sorted(mine, reverse=True)):
            raise ValueError("mine_newest_first is in id order, so a sort by id would pass")
        if not self.others or set(self.others) & set(mine):
            raise ValueError("others must be non-empty and share no id with mine_newest_first")
        for name in ("equals_ids", "present_ids"):
            ids = set(getattr(self, name))
            if not ids or not ids < set(mine):
                raise ValueError(f"{name} must be a non-empty proper subset of mine_newest_first")
        carriers = set(self.field_values)
        if not carriers or not carriers < set(mine):
            raise ValueError("field_values must cover some of mine_newest_first, not all")
        if self.owner_other_kind_id in set(mine) or self.other_kind in (self.kind,
                                                                        self.empty_kind):
            raise ValueError("other_kind and its id must be distinct from kind's")


def check_mesh_artifacts_list_mine_contract(*, artifacts: Any, fixture: ListMineFixture) -> None:
    """Proves ``artifacts.list_mine`` admits a person only, lists only the caller's own artifacts
    of the kind, filters, orders, limits, returns exactly ``id`` and the requested fields, and
    validates before it reads."""
    op = "artifacts.list_mine"
    f = fixture

    def listed(who: Initiator = f.owner, **kw) -> MeshResult:
        args = {"kind": f.kind, "newest_by": f.newest_by,
                "limit": len(f.mine_newest_first) + len(f.others) + 5, **kw}
        got = artifacts.list_mine(who, **args)
        if not isinstance(got, MeshResult):
            _fail(op, f"returned {type(got).__name__}, not MeshResult")
        return got

    def ids(result: MeshResult) -> list:
        if result.outcome != "answered":
            _fail(op, f"expected 'answered', got {result.outcome!r} detail={result.detail!r}")
        return [r["id"] for r in result.rows]

    service = Initiator(subject=f"{f.owner.subject}-service", kind="service")
    delegate = Initiator(subject=f"{f.owner.subject}-delegate", kind="delegate",
                         on_behalf_of=f.owner.subject)
    for who, refusal in ((service, ServiceIdentityRefused), (delegate, DelegateIdentityRefused)):
        try:
            got = listed(who)
        except refusal:
            continue
        except Exception as e:  # noqa: BLE001
            _fail(op, f"a {who.kind} must be refused with {refusal.__name__}, got "
                      f"{type(e).__name__}: {e}")
        _fail(op, f"a {who.kind} was served ({got.outcome!r}); list_mine admits a person only")

    mine = list(f.mine_newest_first)
    everything = ids(listed())
    if everything != mine:
        _fail(op, f"the owner's list reads {everything!r}, expected {mine!r}: only the caller's "
                  f"own artifacts of the kind, newest first")
    theirs = ids(listed(f.other))
    assert_fixture_discriminates(f"{op} owner vs other", everything, theirs,
                                 describe=lambda l: sorted(l))
    if sorted(theirs) != sorted(f.others):
        _fail(op, f"the other person's list reads {theirs!r}, expected the ids {sorted(f.others)!r}")
    if ids(listed(limit=2)) != mine[:2]:
        _fail(op, f"limit=2 must give the first two, {mine[:2]!r}")
    got = ids(listed(equals={f.equals_property: f.equals_value}))
    if got != [i for i in mine if i in f.equals_ids]:
        _fail(op, f"equals filtered to {got!r}, expected the owner's artifacts with "
                  f"{f.equals_property}={f.equals_value!r} in order")
    got = ids(listed(present=(f.present_property,)))
    if got != [i for i in mine if i in f.present_ids]:
        _fail(op, f"present filtered to {got!r}, expected those with {f.present_property} set")
    rows = listed(fields=(f.field,))
    if ids(rows) != mine:
        _fail(op, "asking for fields must not change which artifacts are listed")
    for row in rows.rows:
        want = {"id": row["id"]}
        if row["id"] in f.field_values:
            want[f.field] = f.field_values[row["id"]]
        if dict(row) != want:
            _fail(op, f"a row must be id plus the requested fields it carries, absent when it "
                      f"does not: got {dict(row)!r}, expected {want!r}")
    if [r["id"] for r in listed().rows if set(r) != {"id"}]:
        _fail(op, "with no fields requested a row must carry id alone")
    if listed(kind=f.empty_kind).outcome != "empty":
        _fail(op, "a kind the caller has nothing under must be 'empty'")
    if f.owner_other_kind_id in everything:
        _fail(op, f"{f.owner_other_kind_id!r} is of another kind and was listed")

    for why, kw in (
        ("limit=0", dict(limit=0)),
        ("limit=True", dict(limit=True)),
        ("a blank newest_by", dict(newest_by=" ")),
        ("fields naming id", dict(fields=("id",))),
        ("a repeated field", dict(fields=(f.field, f.field))),
        ("a bare str fields", dict(fields=f.field)),
        ("equals with None", dict(equals={f.equals_property: None})),
    ):
        _raises_value_error(op, why, lambda: listed(**kw))


# ── batch 2 of sdk-linux's missing methods, 2026-12-28 ─────────────────────────────────

#: ``(label, id)`` of a target node -> one ``(verb, source_handle, source_labels,
#: source_properties, link_properties)`` per link INTO it. ``source_handle`` is any value that
#: is equal for the same source node and different for two (an element id, say).
ReadIncoming = Callable[[str, str], Sequence[tuple]]

_CONF_DELEGATE = Initiator(subject="conformance-delegate", kind="delegate",
                           on_behalf_of="conformance-person")


def _person_only(op: str, call: Callable[[Initiator], Any]) -> None:
    for who, refusal in ((_CONF_SERVICE, ServiceIdentityRefused),
                         (_CONF_DELEGATE, DelegateIdentityRefused)):
        try:
            got = call(who)
        except refusal:
            continue
        except Exception as e:  # noqa: BLE001
            _fail(op, f"a {who.kind} must be refused with {refusal.__name__}, got "
                      f"{type(e).__name__}: {e}")
        _fail(op, f"answered a {who.kind} ({got!r}). This read is person only")


def _person_or_service(op: str, call: Callable[[Initiator], Any]) -> None:
    try:
        got = call(_CONF_SERVICE)
    except ServiceIdentityRefused:
        _fail(op, "refused a service. This read admits a person or a service")
    if not isinstance(got, MeshResult) or got.outcome not in ("answered", "empty"):
        _fail(op, f"a service was not answered: got {got!r}")
    try:
        got = call(_CONF_DELEGATE)
    except DelegateIdentityRefused:
        return
    except Exception as e:  # noqa: BLE001
        _fail(op, f"a delegate must be refused with DelegateIdentityRefused, got "
                  f"{type(e).__name__}: {e}")
    _fail(op, f"answered a delegate ({got!r}). This read admits a person or a service only")


def _outcome(op: str, what: str, result: Any, want: str) -> MeshResult:
    if not isinstance(result, MeshResult):
        _fail(op, f"{what}: returned {type(result).__name__}, not MeshResult")
    if result.outcome != want:
        _fail(op, f"{what}: outcome={result.outcome!r} detail={result.detail!r}, expected "
                  f"{want!r}")
    return result


def check_graph_writer_merge_links_contract(
    *,
    writer: Any,
    read_incoming: ReadIncoming,
    source_label: str = "ConformancePart",
    domain_label: str = "ConformanceDomain",
    target_label: str = "ConformanceLinked",
    sequence: str = "conformance_merge",
) -> None:
    """Proves ``writer.merge_links`` links one source to every matched target, makes no source
    when nothing matches, keeps one link per pair on a repeat, removes a link property on
    ``None``, keeps each value's type, and changes nothing on a refused call. It writes the
    targets with ``write_record`` and looks for a stray source with ``has_node``, so those must
    conform too."""
    op = "graph.merge_links"
    labels = (source_label, domain_label)

    def tgt(ingest: str) -> NodeMatch:
        return NodeMatch(labels=(target_label,), equals={"ingest": ingest})

    _refuses_service(op, lambda who: writer.merge_links(
        who, verb="SUBJECT_TO", source_labels=labels, source_key={"mpn": "svc"},
        target=tgt("i-1")))
    for nid, ingest in (("n-1", "i-1"), ("n-2", "i-1"), ("n-3", "i-2")):
        _written(op, f"writing target {nid}", writer.write_record(
            _CONF_PERSON, label=target_label, id=nid, properties={"ingest": ingest},
            sequence=sequence))

    def merge(key: Mapping[str, Any], ingest: str, props: Mapping[str, Any],
              what: str) -> MeshWriteResult:
        return _written(op, what, writer.merge_links(
            _CONF_PERSON, verb="SUBJECT_TO", source_labels=labels, source_key=key,
            target=tgt(ingest), properties=props))

    def incoming(nid: str) -> list:
        return list(read_incoming(target_label, nid))

    def one(nid: str) -> tuple:
        got = incoming(nid)
        if len(got) != 1:
            _fail(op, f"{nid} has {len(got)} incoming links, expected exactly one: {got!r}")
        return tuple(got[0])

    none = merge({"id": "ghost", "mpn": "ghost"}, "i-none", {"w": 1},
                 "a target that matches nothing")
    if none.count != 0:
        _fail(op, f"no target matched: expected count=0, got {none.count!r}")
    if writer.has_node(_CONF_PERSON, label=source_label, id="ghost").outcome == "answered":
        _fail(op, "made a source node although no target matched; nothing matched must make "
                  "nothing")
    if any(incoming(n) for n in ("n-1", "n-2", "n-3")):
        _fail(op, "linked a target that did not match")

    want = {"obtained_via": "steward-entered", "reason": "r", "n": 2, "ratio": 0.5,
            "flag": True}
    first = merge({"mpn": "a"}, "i-1", want, "the first merge")
    assert_fixture_discriminates(f"{op} no target vs two", none, first,
                                 describe=lambda r: r.count)
    if first.count != 2:
        _fail(op, f"two targets carry ingest i-1: expected count=2, got {first.count!r}")
    a1, a2 = one("n-1"), one("n-2")
    if incoming("n-3"):
        _fail(op, "linked n-3, whose ingest is i-2; only the matched targets may be linked")
    for nid, (verb, _, slabels, sprops, lprops) in (("n-1", a1), ("n-2", a2)):
        if verb != "SUBJECT_TO":
            _fail(op, f"the link into {nid} is {verb!r}, not 'SUBJECT_TO'")
        if not set(labels) <= set(slabels):
            _fail(op, f"the source of {nid}'s link carries {sorted(slabels)!r}, not every one "
                      f"of {list(labels)!r}")
        if not _same_value(sprops.get("mpn"), "a"):
            _fail(op, f"the source of {nid}'s link has mpn {sprops.get('mpn')!r}, not 'a'")
        for k, v in want.items():
            if not _same_value(lprops.get(k), v):
                _fail(op, f"the link into {nid} has {k}={lprops.get(k)!r}, expected {v!r} of "
                          f"type {type(v).__name__}")
    if a1[1] != a2[1]:
        _fail(op, "the two targets were linked from two source nodes; one source_key names "
                  "one node")

    redo = dict(want, obtained_via="steward-corrected", reason=None)
    again = merge({"mpn": "a"}, "i-1", redo, "the repeat")
    if again.count != 2:
        _fail(op, f"the repeat links the same two targets: expected count=2, got "
                  f"{again.count!r}")
    b1 = one("n-1")
    one("n-2")
    if b1[1] != a1[1]:
        _fail(op, "the repeat linked n-1 from a new source node")
    if not _same_value(b1[4].get("obtained_via"), "steward-corrected"):
        _fail(op, f"the repeat did not set obtained_via again: {b1[4]!r}")
    if not _cleared(b1[4], "reason"):
        _fail(op, f"None must remove the link property: reason is {b1[4].get('reason')!r}")
    if not _same_value(b1[4].get("n"), 2):
        _fail(op, f"a property the repeat set to the same value changed: {b1[4]!r}")

    second = merge({"mpn": "b"}, "i-2", {}, "a second source")
    if second.count != 1:
        _fail(op, f"one target carries ingest i-2: expected count=1, got {second.count!r}")
    c3 = one("n-3")
    if c3[1] == a1[1] or not _same_value(c3[3].get("mpn"), "b"):
        _fail(op, "mpn b was linked from mpn a's node; a different source_key names a "
                  "different node")

    good = dict(verb="SUBJECT_TO", source_labels=labels, source_key={"mpn": "a"},
                target=tgt("i-1"), properties={})
    for why, change in (
        ("a blank verb", {"verb": " "}),
        ("no source labels", {"source_labels": ()}),
        ("source labels as a bare str", {"source_labels": source_label}),
        ("a source label twice", {"source_labels": (source_label, source_label)}),
        ("a blank source label", {"source_labels": (source_label, " ")}),
        ("a source label that is not a label name", {"source_labels": (source_label, "a b")}),
        ("a target NodeMatch built without validation, holding a label that is not a label "
         "name", {"target": NodeMatch.model_construct(labels=("x) DETACH DELETE (n",),
                                                     equals={"ingest": "i-1"}, one_of={})}),
        ("an empty source key", {"source_key": {}}),
        ("None in the source key", {"source_key": {"mpn": None}}),
        ("watermark in the source key", {"source_key": {"mpn": "a", "watermark": 1}}),
        ("a blank property name", {"properties": {" ": "x"}}),
        ("watermark in the properties", {"properties": {"watermark": 1}}),
        ("a value that is not a RecordValue", {"properties": {"tags": ["x"]}}),
        ("a target that is not a NodeMatch", {"target": {"labels": (target_label,)}}),
    ):
        _raises_value_error(op, why, lambda change=change: writer.merge_links(
            _CONF_PERSON, **{**good, **change}))
    if one("n-1")[4] != b1[4]:
        _fail(op, "a refused call changed the link into n-1")


def check_graph_writer_linked_sources_contract(
    *,
    writer: Any,
    source_label: str = "ConformanceNoticePart",
    domain_label: str = "ConformanceDomain",
    target_label: str = "ConformanceNotice",
    sequence: str = "conformance_linked_sources",
) -> None:
    """Proves ``writer.linked_sources`` counts every matched target, linked or not, answers
    ``targets=0`` for a target that does not exist, lists only the sources that carry every
    source label and link by the verb, and refuses a bad name before the store is asked. It
    writes the targets with ``write_record`` and the links with ``merge_links``, so those must
    conform too."""
    op = "graph.linked_sources"
    labels = (source_label, domain_label)

    def tgt(**equals: Any) -> NodeMatch:
        return NodeMatch(labels=(target_label,), equals=equals)

    _refuses_service(op, lambda who: writer.linked_sources(
        who, verb="SUBJECT_TO", source_labels=labels, source_key="mpn", target=tgt(notice="a")))
    for nid, notice in (("t-a", "a"), ("t-b", "b"), ("t-c", "c")):
        _written(op, f"writing target {nid}", writer.write_record(
            _CONF_PERSON, label=target_label, id=nid, properties={"notice": notice},
            sequence=sequence))
    for verb, slabels, mpn in (("SUBJECT_TO", labels, "p1"), ("SUBJECT_TO", labels, "p2"),
                               ("SUBJECT_TO", (source_label,), "p3"),
                               ("MENTIONS", labels, "p4")):
        _written(op, f"linking {mpn}", writer.merge_links(
            _CONF_PERSON, verb=verb, source_labels=slabels, source_key={"mpn": mpn},
            target=tgt(notice="a")))
    _written(op, "linking p1 to notice c as well", writer.merge_links(
        _CONF_PERSON, verb="SUBJECT_TO", source_labels=labels, source_key={"mpn": "p1"},
        target=tgt(notice="c")))

    def ask(target: NodeMatch, what: str) -> tuple:
        got = writer.linked_sources(_CONF_PERSON, verb="SUBJECT_TO", source_labels=labels,
                                    source_key="mpn", target=target)
        _outcome(op, what, got, "answered")
        if len(got.rows) != 1 or not isinstance(got.rows[0], Mapping):
            _fail(op, f"{what}: expected exactly one row of targets and sources, got "
                      f"{got.rows!r}")
        row = got.rows[0]
        if set(row) != {"targets", "sources"}:
            _fail(op, f"{what}: the row's keys are {sorted(row)!r}, not ['sources', 'targets']")
        n, keys = row["targets"], row["sources"]
        if type(n) is not int or n < 0:
            _fail(op, f"{what}: targets is {n!r}, not a count")
        if isinstance(keys, (str, bytes)) or not isinstance(keys, Iterable):
            _fail(op, f"{what}: sources is {keys!r}, not a sequence of key values")
        keys = list(keys)
        if len(set(keys)) != len(keys):
            _fail(op, f"{what}: sources lists a source twice: {keys!r}")
        return n, set(keys)

    linked = ask(tgt(notice="a"), "a target with links")
    if linked != (1, {"p1", "p2"}):
        _fail(op, f"notice a, linked by SUBJECT_TO from p1 and p2 (p3 lacks the domain label, p4 "
                  f"links by another verb): expected targets=1 sources={{'p1', 'p2'}}, got "
                  f"targets={linked[0]!r} sources={sorted(linked[1])!r}")
    bare = ask(tgt(notice="b"), "a target with no links")
    if bare != (1, set()):
        _fail(op, f"notice b exists and nothing links to it: expected targets=1 and no sources, "
                  f"got targets={bare[0]!r} sources={sorted(bare[1])!r}")
    absent = ask(tgt(notice="none"), "a target that does not exist")
    if absent != (0, set()):
        _fail(op, f"no notice is 'none': expected targets=0 and no sources, got "
                  f"targets={absent[0]!r} sources={sorted(absent[1])!r}")
    assert_fixture_discriminates(f"{op} no target vs one unlinked", absent, bare,
                                 describe=lambda r: r[0])
    both = ask(NodeMatch(labels=(target_label,), one_of={"notice": ("a", "c")}),
               "two targets, one source linked to both")
    if both != (2, {"p1", "p2"}):
        _fail(op, f"notices a and c, p1 linked to both: expected targets=2 sources={{'p1', "
                  f"'p2'}}, got targets={both[0]!r} sources={sorted(both[1])!r}")

    good = dict(verb="SUBJECT_TO", source_labels=labels, source_key="mpn", target=tgt(notice="a"))
    for why, change in (
        ("a blank verb", {"verb": " "}),
        ("a verb that is not a label name", {"verb": "SUBJECT_TO]->() DETACH DELETE (n"}),
        ("a blank source key", {"source_key": " "}),
        ("a source key that is not a label name", {"source_key": "mpn} RETURN 1 //"}),
        ("no source labels", {"source_labels": ()}),
        ("source labels as a bare str", {"source_labels": source_label}),
        ("a source label twice", {"source_labels": (source_label, source_label)}),
        ("a blank source label", {"source_labels": (source_label, " ")}),
        ("a source label that is not a label name", {"source_labels": (source_label, "a b")}),
        ("a target that is not a NodeMatch", {"target": {"labels": (target_label,)}}),
        ("a target NodeMatch built without validation, holding a label that is not a label "
         "name", {"target": NodeMatch.model_construct(labels=("x) DETACH DELETE (n",),
                                                     equals={"notice": "a"}, one_of={})}),
    ):
        _raises_value_error(op, why, lambda change=change: writer.linked_sources(
            _CONF_PERSON, **{**good, **change}))


def _label_sets(sets: Iterable[Iterable[str]]) -> tuple:
    return tuple(sorted(tuple(sorted(s)) for s in sets))


def _link_shapes(links: Iterable[Sequence[Any]]) -> tuple:
    return tuple(sorted((tuple(sorted(a)), v, tuple(sorted(b))) for a, v, b in links))


@dataclass(frozen=True)
class ShapeFixture:
    """What :func:`check_graph_shape_contract` needs from the implementer's graph.

    - ``label_sets`` and ``links``: what ``shape(within=within)`` must answer.
    - ``touching_label_sets`` and ``touching_links``: what ``shape(within, touching=touching)``
      must answer. ``touching_links`` is a non-empty proper subset of ``links``, and
      ``touching_label_sets`` a proper subset of ``label_sets``, so a store that ignores
      ``touching`` shows.
    - ``unlinked_touching`` is carried by nodes in ``within`` that no link touches, and
      ``unlinked_touching_label_sets`` are those nodes' label sets. ``shape`` with it as
      ``touching`` must answer them with no links, not ``empty``.
    - ``outside_label`` is carried only by nodes outside ``within``, and ``outside_verb`` only
      by links with one end outside, so a store that leaks past ``within`` shows.
    - ``empty_within`` is a label no node carries.
    - ``uri`` and ``uri_label_sets``: what ``labels_of(within, uri)`` must answer, one label set
      per node. ``outside_uri`` is carried only by a node outside ``within``.

    Label sets and links may be given in any order; they are compared sorted.
    """

    within: str
    label_sets: tuple
    links: tuple
    touching: str
    touching_label_sets: tuple
    touching_links: tuple
    outside_label: str
    outside_verb: str
    empty_within: str
    uri: str
    uri_label_sets: tuple
    outside_uri: str
    unlinked_touching: str
    unlinked_touching_label_sets: tuple

    def __post_init__(self) -> None:
        op = "ShapeFixture"
        for name in ("within", "touching", "outside_label", "outside_verb", "empty_within",
                     "unlinked_touching"):
            if not re.fullmatch(LABEL_NAME_PATTERN, getattr(self, name) or ""):
                _fail(op, f"{name}={getattr(self, name)!r} is not a label name")
        for name in ("label_sets", "touching_label_sets", "uri_label_sets",
                     "unlinked_touching_label_sets"):
            object.__setattr__(self, name, _label_sets(getattr(self, name)))
        for name in ("links", "touching_links"):
            object.__setattr__(self, name, _link_shapes(getattr(self, name)))
        if not self.links or not self.uri_label_sets:
            _fail(op, "links and uri_label_sets must each hold at least one entry")
        if any(self.within not in s for s in self.label_sets + self.uri_label_sets):
            _fail(op, f"every label set must carry {self.within!r}")
        ends = {s for a, _, b in self.links for s in (a, b)}
        if not ends <= set(self.label_sets) or any(v == self.outside_verb for _, v, _ in self.links):
            _fail(op, "every end of a link must be one of label_sets, and outside_verb must not "
                      "be the verb of a link inside within")
        kept = tuple(l for l in self.links if self.touching in l[0] or self.touching in l[2])
        if not kept or kept == self.links or kept != self.touching_links:
            _fail(op, f"touching_links must be exactly the links with {self.touching!r} at an "
                      f"end, and neither none nor all of them")
        if (not set(self.touching_label_sets) < set(self.label_sets)
                or not {s for a, _, b in kept for s in (a, b)} <= set(self.touching_label_sets)):
            _fail(op, "touching_label_sets must be a proper subset of label_sets holding every "
                      "end of touching_links")
        if any(self.outside_label in s for s in self.label_sets):
            _fail(op, f"outside_label {self.outside_label!r} is in a label set of within")
        if not set(self.uri_label_sets) <= set(self.label_sets):
            _fail(op, "uri_label_sets must be label sets of within")
        if not self.uri.strip() or not self.outside_uri.strip() or self.uri == self.outside_uri:
            _fail(op, "uri and outside_uri must be two non-blank values")
        lonely = self.unlinked_touching_label_sets
        if (not lonely or any(self.unlinked_touching not in s for s in lonely)
                or not set(lonely) <= set(self.label_sets)
                or any(self.unlinked_touching in x for a, _, b in self.links for x in (a, b))):
            _fail(op, f"unlinked_touching_label_sets must be label sets of within that carry "
                      f"{self.unlinked_touching!r}, and no link may have it at an end")


def _one_shape(op: str, what: str, result: Any) -> tuple:
    _outcome(op, what, result, "answered")
    if len(result.rows) != 1 or not isinstance(result.rows[0], Mapping):
        _fail(op, f"{what}: expected exactly one row of labels and links, got {result.rows!r}")
    row = result.rows[0]
    if set(row) != {"labels", "links"}:
        _fail(op, f"{what}: the row's keys are {sorted(row)!r}, not ['labels', 'links']")
    labels, links = _label_sets(row["labels"]), _link_shapes(row["links"])
    if tuple(tuple(s) for s in row["labels"]) != labels:
        _fail(op, f"{what}: labels are not sorted, each set and the whole: {row['labels']!r}")
    if tuple((tuple(a), v, tuple(b)) for a, v, b in row["links"]) != links:
        _fail(op, f"{what}: links are not sorted: {row['links']!r}")
    return labels, links


def check_graph_shape_contract(
    graph: Any, fixture: ShapeFixture, *, timed_out: Any = None
) -> None:
    """Proves ``graph.shape`` and ``graph.labels_of`` answer the fixture's shape, keep to
    ``within``, honour ``touching``, answer a ``touching`` label with no links, answer ``empty``
    where no node is, refuse a service and a delegate, and refuse a label that is not a label
    name before any read.

    ``timed_out``, when given, is the same implementation built with a time limit its reads
    pass. Both reads on it must answer ``unreachable`` with a detail, and never raise. Without
    it, the time limit is left to the implementation's own tests."""
    f = fixture
    op_s, op_l = "graph.shape", "graph.labels_of"
    _person_only(op_s, lambda who: graph.shape(who, within=f.within))
    _person_only(op_l, lambda who: graph.labels_of(who, within=f.within, uri=f.uri))

    whole = _one_shape(op_s, f"shape({f.within!r})", graph.shape(_CONF_PERSON, within=f.within))
    if whole != (f.label_sets, f.links):
        _fail(op_s, f"shape({f.within!r}) answered labels={whole[0]!r} links={whole[1]!r}, "
                    f"expected labels={f.label_sets!r} links={f.links!r}")
    part = _one_shape(op_s, f"shape({f.within!r}, touching={f.touching!r})",
                      graph.shape(_CONF_PERSON, within=f.within, touching=f.touching))
    assert_fixture_discriminates(f"{op_s} whole vs touching", whole, part)
    if part != (f.touching_label_sets, f.touching_links):
        _fail(op_s, f"touching {f.touching!r} answered labels={part[0]!r} links={part[1]!r}, "
                    f"expected labels={f.touching_label_sets!r} links={f.touching_links!r}")
    _outcome(op_s, f"shape({f.empty_within!r})",
             graph.shape(_CONF_PERSON, within=f.empty_within), "empty")
    _outcome(op_s, f"shape({f.within!r}, touching={f.empty_within!r})",
             graph.shape(_CONF_PERSON, within=f.within, touching=f.empty_within), "empty")
    lonely = _one_shape(op_s, f"shape({f.within!r}, touching={f.unlinked_touching!r}), a "
                              f"label no link touches",
                        graph.shape(_CONF_PERSON, within=f.within, touching=f.unlinked_touching))
    if lonely != (f.unlinked_touching_label_sets, ()):
        _fail(op_s, f"touching {f.unlinked_touching!r}, which no link touches, answered "
                    f"labels={lonely[0]!r} links={lonely[1]!r}, expected labels="
                    f"{f.unlinked_touching_label_sets!r} and no links")

    got = _outcome(op_l, f"labels_of({f.uri!r})",
                   graph.labels_of(_CONF_PERSON, within=f.within, uri=f.uri), "answered")
    if any(not isinstance(r, Mapping) or set(r) != {"labels"} for r in got.rows):
        _fail(op_l, f"each row is {{'labels': ...}}, got {got.rows!r}")
    if any(tuple(r["labels"]) != tuple(sorted(r["labels"])) for r in got.rows):
        _fail(op_l, f"a row's labels are not sorted: {got.rows!r}")
    if _label_sets(r["labels"] for r in got.rows) != f.uri_label_sets:
        _fail(op_l, f"labels_of({f.uri!r}) answered {got.rows!r}, expected label sets "
                    f"{f.uri_label_sets!r}")
    _outcome(op_l, f"labels_of({f.outside_uri!r}), a uri outside within",
             graph.labels_of(_CONF_PERSON, within=f.within, uri=f.outside_uri), "empty")

    for bad in ("", "has space", "back`tick", "1digit"):
        _raises_value_error(op_s, f"within={bad!r}",
                            lambda bad=bad: graph.shape(_CONF_PERSON, within=bad))
        _raises_value_error(op_l, f"within={bad!r}",
                            lambda bad=bad: graph.labels_of(_CONF_PERSON, within=bad, uri=f.uri))
    _raises_value_error(op_s, "touching='has space'", lambda: graph.shape(
        _CONF_PERSON, within=f.within, touching="has space"))
    _raises_value_error(op_l, "a blank uri", lambda: graph.labels_of(
        _CONF_PERSON, within=f.within, uri=" "))

    if timed_out is not None:
        for op, call in ((op_s, lambda: timed_out.shape(_CONF_PERSON, within=f.within)),
                         (op_l, lambda: timed_out.labels_of(_CONF_PERSON, within=f.within,
                                                            uri=f.uri))):
            try:
                got = call()
            except Exception as e:  # noqa: BLE001
                _fail(op, f"past its time limit it raised {type(e).__name__}: {e}. It must "
                          f"answer unreachable and never raise")
            _outcome(op, "past its time limit", got, "unreachable")


def _turtle(op: str, what: str, result: Any) -> str:
    _outcome(op, what, result, "answered")
    if any(not isinstance(r, str) for r in result.rows):
        _fail(op, f"{what}: rows must be Turtle text (str), got {result.rows!r}")
    text = "\n".join(result.rows)
    if not text.strip():
        _fail(op, f"{what}: answered with blank Turtle")
    return text


def check_ontology_construct_where_contract(
    impl: Any,
    *,
    graphs: Sequence[str],
    of_type: Sequence[str],
    with_predicate: Sequence[str],
    type_terms: Sequence[str],
    predicate_terms: Sequence[str],
    unselected_terms: Sequence[str],
    cross_graph_terms: Sequence[str],
    absent_type: str,
    service_vocabulary: Sequence[str],
    content_type: str,
) -> None:
    """Proves ``impl.construct_where`` selects by type and by predicate, each alone and both
    together, selects a subject only in the graph that selects it, leaves out every other
    subject and every graph not named, keeps term types, answers
    ``empty`` when nothing is selected, admits a service, refuses a delegate, and refuses what
    would read the whole store.

    The fixture: ``type_terms`` are exact substrings of the Turtle for triples of subjects that
    ``of_type`` selects and ``with_predicate`` does not; ``predicate_terms`` the reverse;
    ``unselected_terms`` come from subjects neither selects, or from a graph not in ``graphs``.
    ``cross_graph_terms`` come from triples in one of ``graphs`` whose subject ``of_type`` or
    ``with_predicate`` selects only in another of ``graphs``.
    At least one selected term must carry a datatype or a language tag. ``absent_type`` is a type
    no subject in ``graphs`` has.

    ``service_vocabulary`` is the implementation's policy vocabulary, the IRIs a service may name
    (saf, 2026-12-31); ``of_type`` and ``with_predicate`` must be in it. ``content_type`` is a
    type outside it. A service naming it, alone, beside a vocabulary term, or as a predicate, must
    be refused with ``ServiceIdentityRefused``; a person naming it must not be.
    """
    op = "ontology.construct_where"
    for name, terms in (("type_terms", type_terms), ("predicate_terms", predicate_terms),
                        ("unselected_terms", unselected_terms),
                        ("cross_graph_terms", cross_graph_terms)):
        if isinstance(terms, str) or not terms:
            _fail(op, f"fixture {name} must be a non-empty sequence of terms")
    typed = [t for t in (*type_terms, *predicate_terms) if "^^" in t or _LANG_SUFFIX.search(t)]
    if not typed:
        _fail(op, "fixture does not discriminate: no selected term carries a datatype or a "
                  "language tag, so a construct that dropped term types would pass")
    graphs, of_type, with_predicate = tuple(graphs), tuple(of_type), tuple(with_predicate)
    if isinstance(service_vocabulary, str) or not service_vocabulary:
        _fail(op, "fixture service_vocabulary must be a non-empty sequence of IRIs")
    vocabulary = set(service_vocabulary)
    if not set(of_type) | set(with_predicate) <= vocabulary or content_type in vocabulary:
        _fail(op, "the fixture is unsound: of_type and with_predicate must be in "
                  "service_vocabulary, and content_type must not be")
    _person_or_service(op, lambda who: impl.construct_where(
        who, graphs=graphs, of_type=of_type, with_predicate=with_predicate))
    for what, kw in (
        ("a content type", dict(of_type=(content_type,))),
        ("a rule type and a content type", dict(of_type=(*of_type, content_type),
                                                with_predicate=with_predicate)),
        ("a content type as a predicate", dict(with_predicate=(content_type,))),
    ):
        try:
            got = impl.construct_where(_CONF_SERVICE, graphs=graphs, **kw)
        except ServiceIdentityRefused:
            continue
        except Exception as e:  # noqa: BLE001
            _fail(op, f"a service asked for {what}: it must be refused with "
                      f"ServiceIdentityRefused, got {type(e).__name__}: {e}")
        _fail(op, f"a service asked for {what} and was answered ({got!r}). A service reads "
                  f"the rule vocabulary only; anything else is refused before the store is asked")
    try:
        mine = impl.construct_where(_CONF_PERSON, graphs=graphs, of_type=(content_type,))
    except ServiceIdentityRefused as e:
        _fail(op, f"a person asking for a content type was refused ({e}). The vocabulary "
                  f"binds a service only")
    if not isinstance(mine, MeshResult) or mine.outcome not in ("answered", "empty"):
        _fail(op, f"a person asking for a content type was not answered: got {mine!r}")

    def read(what: str, **kw) -> str:
        return _turtle(op, what, impl.construct_where(_CONF_PERSON, graphs=graphs, **kw))

    def holds(what: str, text: str, want: Sequence[str], never: Sequence[str]) -> None:
        for t in want:
            if t not in text:
                _fail(op, f"{what}: the Turtle does not contain {t!r}. A selected triple is "
                          f"missing, or its term type was dropped")
        for t in never:
            if t in text:
                _fail(op, f"{what}: the Turtle contains {t!r}, which it does not select")

    both = read("by type and predicate", of_type=of_type, with_predicate=with_predicate)
    never = (*unselected_terms, *cross_graph_terms)
    holds("by type and predicate", both, (*type_terms, *predicate_terms), never)
    by_type = read("by type alone", of_type=of_type)
    holds("by type alone", by_type, type_terms, (*predicate_terms, *never))
    by_pred = read("by predicate alone", with_predicate=with_predicate)
    holds("by predicate alone", by_pred, predicate_terms, (*type_terms, *never))
    _outcome(op, f"of_type=({absent_type!r},), a type no subject has", impl.construct_where(
        _CONF_PERSON, graphs=graphs, of_type=(absent_type,)), "empty")

    for why, kw in (
        ("no graphs", dict(graphs=(), of_type=of_type)),
        ("graphs as a bare str", dict(graphs=graphs[0], of_type=of_type)),
        ("a blank graph", dict(graphs=(*graphs, " "), of_type=of_type)),
        ("no type and no predicate, which reads every triple", dict(graphs=graphs)),
        ("of_type as a bare str", dict(graphs=graphs, of_type=of_type[0])),
        ("a blank type", dict(graphs=graphs, of_type=(" ",))),
        ("a blank predicate", dict(graphs=graphs, with_predicate=(" ",))),
    ):
        _raises_value_error(op, why, lambda kw=kw: impl.construct_where(_CONF_PERSON, **kw))


def check_ontology_holds_triples_contract(
    impl: Any, *, filled_graph: str, empty_graph: str
) -> None:
    """Proves ``impl.holds_triples`` answers for a graph that holds a triple and is ``empty``
    for one that holds none, admits a service, refuses a delegate, and refuses a bad ``graphs``
    before any read. ``empty_graph`` holds no triple; ``filled_graph`` holds at least one."""
    op = "ontology.holds_triples"
    _person_or_service(op, lambda who: impl.holds_triples(who, graphs=(filled_graph,)))
    filled = _outcome(op, "a graph that holds a triple",
                      impl.holds_triples(_CONF_PERSON, graphs=(filled_graph,)), "answered")
    if [dict(r) if isinstance(r, Mapping) else r for r in filled.rows] != [{"holds": True}]:
        _fail(op, f"answered rows must be exactly ({{'holds': True}},), got {filled.rows!r}")
    empty = _outcome(op, "a graph that holds none",
                     impl.holds_triples(_CONF_PERSON, graphs=(empty_graph,)), "empty")
    assert_fixture_discriminates(f"{op} filled vs empty", filled, empty,
                                 describe=lambda r: r.outcome)
    _outcome(op, "an empty graph and a filled one", impl.holds_triples(
        _CONF_PERSON, graphs=(empty_graph, filled_graph)), "answered")
    for why, graphs in (("no graphs", ()), ("graphs as a bare str", filled_graph),
                        ("a blank graph", (filled_graph, " "))):
        _raises_value_error(op, why, lambda graphs=graphs: impl.holds_triples(
            _CONF_PERSON, graphs=graphs))


def check_store_answers_contract(answering: Any, silent: Any) -> None:
    """Proves ``store_answers`` on any protocol: ``answering`` (its store up) answers with the
    one acknowledgement row, and ``silent`` (its store down) reports ``unreachable`` with a
    detail and does not raise."""
    op = "store_answers"
    up = _outcome(op, "a store that answers", answering.store_answers(), "answered")
    if [dict(r) if isinstance(r, Mapping) else r for r in up.rows] != [{"answers": True}]:
        _fail(op, f"answered rows must be exactly ({{'answers': True}},), got {up.rows!r}")
    try:
        down = silent.store_answers()
    except Exception as e:  # noqa: BLE001 - any raise is the defect
        _fail(op, f"raised {type(e).__name__} for a store that does not answer: {e}. It must "
                  f"report unreachable and never raise")
    _outcome(op, "a store that does not answer", down, "unreachable")
    if not down.detail:
        _fail(op, "unreachable carries no detail")


def check_result_completeness_contract(
    *,
    op: str,
    stopped_empty: Callable[[], MeshResult],
    stopped_short: Callable[[], MeshResult],
    ran_to_end: Callable[[], MeshResult],
    stopped_on_withheld: Callable[[], MeshResult],
    stopped_on_bound: Callable[[], MeshResult],
) -> None:
    """Proves a bounded read says when it was cut short, and says nothing else about it. ``op``
    names the method. Each argument is a read the implementer arranges against its fixture:

    - ``stopped_empty``: the read reaches its bound before anything readable, so it must be
      ``empty`` with completeness ``"truncated"``. This arm also kills a provider that works the
      marker out from ``len(rows) < limit``: no rows is under every limit.
    - ``stopped_short``: the read reaches its bound after finding some rows, so it must be
      ``answered`` with ``"truncated"``.
    - ``ran_to_end``: the store is exhausted within the bound, so it must be ``answered`` or
      ``empty`` with ``"complete"``. A provider that never says ``"complete"`` makes the marker
      carry nothing.
    - ``stopped_on_withheld`` and ``stopped_on_bound``: both reach the bound, the first because
      rows withheld from this initiator were ranked ahead, the second with nothing withheld.
      Both must be ``"truncated"``, and every field but ``rows`` and ``outcome`` must be the
      same, byte for byte: the marker never says why.

    A cut-short reply carries no ``detail``: a count, ids or a cause written there would be the
    leak the marker's single value exists to avoid.

    Added 2026-12-31 at saf's request. The default, ``"unknown"``, is the type's and is pinned
    in the type's own tests, so a provider cannot pass this check by leaving the field alone.
    """
    where = f"completeness.{op}"
    fields = sorted(set(MeshResult.model_fields) - {"rows", "outcome"})

    def _stopped(label: str, r: MeshResult, outcomes: tuple[str, ...]) -> MeshResult:
        if r.outcome not in outcomes:
            _fail(where, f"the fixture is unsound: the read {label} got outcome={r.outcome!r}, "
                         f"not {' or '.join(repr(o) for o in outcomes)}")
        if r.completeness == "complete":
            _fail(where, f"served the read {label} as complete: it stopped at its bound and "
                         f"there may be more")
        if r.completeness != "truncated":
            _fail(where, f"the read {label} carried completeness {r.completeness!r}, not "
                         f"'truncated'")
        if r.detail is not None:
            _fail(where, f"the read {label} carried detail {r.detail!r}: a cut-short reply says "
                         f"only that the list may be short, with no count, ids or cause")
        return r

    _stopped("that stopped before anything readable", stopped_empty(), ("empty",))
    _stopped("that stopped after finding rows", stopped_short(), ("answered",))

    whole = ran_to_end()
    if not whole.answered_ok:
        _fail(where, f"the fixture is unsound: the read that runs to the end got "
                     f"outcome={whole.outcome!r}, not 'answered' or 'empty'")
    if whole.completeness != "complete":
        _fail(where, f"a read that ran to the end carried completeness {whole.completeness!r}, "
                     f"not 'complete'")

    withheld = _stopped("that stopped on withheld rows", stopped_on_withheld(),
                        ("answered", "empty"))
    bound = _stopped("that stopped on its bound alone", stopped_on_bound(), ("answered", "empty"))
    a = withheld.model_dump_json(include=set(fields))
    b = bound.model_dump_json(include=set(fields))
    if a != b:
        _fail(where, f"the marker differs by cause: stopped on withheld rows gave {a}, stopped on "
                     f"the bound alone gave {b}. Withheld rows and a plain bound must look the "
                     f"same, or the marker tells the person what they may not read")
