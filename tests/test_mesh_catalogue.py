"""`MeshCatalogue`, its rows, `MeshCatalogueRemoteClient`, and the four conformance arms.

Architect ruling 2026-12-18: "Catalogue: MeshCatalogue for the 5, declared exceptions for the 3."
The reference fake below passes every arm for all five methods; each defect subclass is caught by
the arm built for it. Nothing here imports a driver; the store is a dict.
"""
from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from iagent_mesh import conformance
from iagent_mesh.catalogue import (
    CatalogueAsset,
    CatalogueInstance,
    CatalogueTool,
    LineageEdge,
    LineageNode,
    MeshCatalogueRemoteClient,
)
from iagent_mesh.conformance import (
    ConformanceFailure,
    check_mesh_catalogue_entitlement_contract,
    check_mesh_catalogue_identity_contract,
    check_mesh_catalogue_lineage_edges_contract,
    check_mesh_catalogue_search_filters_contract,
    check_mesh_catalogue_truncation_contract,
)
from iagent_mesh.interfaces import (
    DelegateIdentityRefused,
    Initiator,
    MeshCatalogue,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult

ALICE = Initiator(subject="alice", kind="person")
MALLORY = Initiator(subject="mallory", kind="person")
SERVICE = Initiator(subject="svc", kind="service")
DELEGATE = Initiator(subject="bot", kind="delegate", on_behalf_of="alice")

A, B, C, D = (f"urn:li:dataset:({n})" for n in "abcd")
OPS = ("resolve_instance", "lineage_edges", "lineage_by_platform", "search", "tools_for")

# (args, kwargs) of a read the fixture answers, and of one it never held, per operation
PRESENT = {
    "resolve_instance": (("CUST-1",), {}),
    "lineage_edges": (([A, B],), {}),
    "lineage_by_platform": ((D,), {}),
    "search": (("beta",), {}),
    "tools_for": (("urn:class:Order",), {}),
}
ABSENT = {
    "resolve_instance": (("NOPE",), {}),
    "lineage_edges": ((["urn:z1", "urn:z2"],), {}),
    "lineage_by_platform": (("urn:nothing",), {}),
    "search": (("zzz",), {}),
    "tools_for": (("urn:class:Nothing",), {}),
}
# a read that holds more than the cap returns, and one that fits
OVER = {
    "resolve_instance": (("MANY",), {}),
    "lineage_by_platform": ((D,), {}),
    "search": (("alpha",), {"limit": 1}),
}
UNDER = {
    "resolve_instance": (("CUST-1",), {}),
    "lineage_by_platform": ((D,), {"platforms": ["s3"]}),
    "search": (("alpha",), {"limit": 10}),
}


def _inst(i: str, who="alice"):
    return (CatalogueInstance(instance_id=f"urn:inst:{i}", class_uri="urn:class:C", label=i, score=0.5),
            frozenset({who}))


class FakeCatalogue:
    """The reference implementation. Every item carries the subjects entitled to it; `caps` cuts a
    method's answer. Each defect below overrides ONE of the small hooks."""

    MODES = ("complete", "truncated")

    def __init__(self) -> None:
        self.caps = {"resolve_instance": 2, "lineage_by_platform": 2}
        self.instances = {
            "CUST-1": [_inst("1")],
            "MANY": [_inst("m1"), _inst("m2"), _inst("m3")],
        }
        self.assets = [
            (CatalogueAsset(urn="urn:a:1", type="dataset", label="alpha one"), frozenset({"alice"})),
            (CatalogueAsset(urn="urn:a:2", type="dashboard", label="alpha two"), frozenset({"alice"})),
            (CatalogueAsset(urn="urn:a:3", type="dataset", label="beta"), frozenset({"alice"})),
            (CatalogueAsset(urn="urn:a:4", type="dataset", label="alpha four"), frozenset({"alice"})),
        ]
        # the asset row carries no platform; the store knows each one's
        self.platform_of = {"urn:a:1": "warehouse", "urn:a:2": "bi", "urn:a:3": "warehouse",
                            "urn:a:4": "bi"}
        self.known_types = ("DATASET", "DASHBOARD", "CHART")
        self.edges = [
            (LineageEdge(upstream=A, downstream=B), frozenset({"alice"})),
            (LineageEdge(upstream=B, downstream=C), frozenset({"alice"})),  # C is never asked
        ]
        self.nodes = {D: [
            (LineageNode(urn="urn:n:1", degree=1, platform="s3"), frozenset({"alice"})),
            (LineageNode(urn="urn:n:2", degree=2, platform="snowflake"), frozenset({"alice"})),
            (LineageNode(urn="urn:n:3", degree=3, platform="snowflake"), frozenset({"alice"})),
        ]}
        self.tools = {"urn:class:Order": [
            (CatalogueTool(urn="urn:t:1", name="order-lookup"), frozenset({"alice"}))]}

    # ── hooks ──
    def _gate(self, initiator: Initiator, op: str) -> None:
        initiator.require_person(f"MeshCatalogue.{op}")

    def _visible(self, initiator: Initiator, subjects) -> bool:
        return initiator.subject in subjects

    def _nothing(self, hidden: bool) -> MeshResult:
        return MeshResult.empty()

    def _mode(self, cut: bool) -> str | None:
        return "truncated" if cut else "complete"

    def _edge_ok(self, edge: LineageEdge, asked: set) -> bool:
        return edge.upstream in asked and edge.downstream in asked

    def _on(self, asset: CatalogueAsset, platforms) -> bool:
        return not platforms or self.platform_of[asset.urn] in platforms

    def _of(self, asset: CatalogueAsset, types) -> bool:
        return not types or asset.type.casefold() in {t.casefold() for t in types}

    def _unknown_type(self, types) -> MeshResult | None:
        bad = [t for t in types if t.upper() not in self.known_types]
        if bad:
            return MeshResult.failed(f"the catalogue rejected the query: {bad[0]!r} is not an "
                                     f"entity type here. Valid types: {', '.join(self.known_types)}")
        return None

    # ── shared ──
    def _finish(self, op, initiator, items, limit=None) -> MeshResult:
        visible = [r for r, subs in items if self._visible(initiator, subs)]
        if not visible:
            return self._nothing(bool(items))
        cap = min(x for x in (self.caps.get(op), limit) if x is not None) if (
            self.caps.get(op) or limit) else None
        rows = visible if cap is None else visible[:cap]
        return MeshResult.answered(rows, mode=self._mode(len(rows) < len(visible)))

    # ── the five ──
    def resolve_instance(self, initiator, identifier, *, query=""):
        self._gate(initiator, "resolve_instance")
        return self._finish("resolve_instance", initiator, self.instances.get(identifier, []))

    def lineage_edges(self, initiator, urns):
        self._gate(initiator, "lineage_edges")
        asked = set(urns)
        items = [(e, s) for e, s in self.edges if self._edge_ok(e, asked)]
        return self._finish("lineage_edges", initiator, items)

    def lineage_by_platform(self, initiator, urn, *, platforms=()):
        self._gate(initiator, "lineage_by_platform")
        items = [(n, s) for n, s in self.nodes.get(urn, []) if not platforms or n.platform in platforms]
        return self._finish("lineage_by_platform", initiator, items)

    def search(self, initiator, text, *, limit=10, platforms=(), types=()):
        self._gate(initiator, "search")
        if not 1 <= limit <= 100:
            raise ValueError("limit")
        refused = self._unknown_type(types)
        if refused is not None:
            return refused
        items = [(a, s) for a, s in self.assets if text.lower() in a.label.lower()
                 and self._on(a, platforms) and self._of(a, types)]
        return self._finish("search", initiator, items, limit)

    def tools_for(self, initiator, class_uri):
        self._gate(initiator, "tools_for")
        return self._finish("tools_for", initiator, self.tools.get(class_uri, []))


def _call(store, op, who, table):
    args, kwargs = table[op]
    return lambda: getattr(store, op)(who, *args, **kwargs)


def run_entitlement(store, ops=OPS):
    for op in ops:
        check_mesh_catalogue_entitlement_contract(
            op=op,
            call_entitled=_call(store, op, ALICE, PRESENT),
            call_unentitled=_call(store, op, MALLORY, PRESENT),
            call_absent=_call(store, op, ALICE, ABSENT),
        )


def run_lineage(store):
    check_mesh_catalogue_lineage_edges_contract(
        call=lambda: store.lineage_edges(ALICE, [A, B]), asked_urns=[A, B], unasked_urn=C,
    )


def run_truncation(store, ops=tuple(OVER)):
    for op in ops:
        check_mesh_catalogue_truncation_contract(
            op=op, call_over=_call(store, op, ALICE, OVER), call_under=_call(store, op, ALICE, UNDER),
        )


def run_identity(store, ops=OPS):
    for op in ops:
        check_mesh_catalogue_identity_contract(
            op=op,
            call_as_service=_call(store, op, SERVICE, PRESENT),
            call_as_delegate=_call(store, op, DELEGATE, PRESENT),
        )


def run_search_filters(store):
    check_mesh_catalogue_search_filters_contract(
        call_all=lambda: store.search(ALICE, "alpha"),
        call_on_platforms=lambda: store.search(ALICE, "alpha", platforms=("bi",)),
        on_platforms_urns={"urn:a:2", "urn:a:4"},
        call_of_types=lambda: store.search(ALICE, "alpha", types=("DATASET",)),
        of_types_urns={"urn:a:1", "urn:a:4"},
        types=("DATASET",),
        call_unknown_type=lambda: store.search(ALICE, "alpha", types=("NOT_A_TYPE",)),
    )


def run_all(store):
    run_entitlement(store)
    run_lineage(store)
    run_truncation(store)
    run_identity(store)
    run_search_filters(store)


# ── the reference passes ────────────────────────────────────────────────────────────────────────


def test_the_reference_fake_passes_every_arm_for_all_five_methods():
    store = FakeCatalogue()
    assert isinstance(store, MeshCatalogue)
    run_all(store)


# ── the defects ─────────────────────────────────────────────────────────────────────────────────


class RowsWhenUnentitled(FakeCatalogue):
    def _visible(self, initiator, subjects):
        return True


class FailedWhenUnentitled(FakeCatalogue):
    def _nothing(self, hidden):
        return MeshResult.failed("not entitled") if hidden else MeshResult.empty()


class ModeNone(FakeCatalogue):
    def _mode(self, cut):
        return None


class RevealsUnasked(FakeCatalogue):
    def _edge_ok(self, edge, asked):
        return edge.upstream in asked or edge.downstream in asked


class CutButComplete(FakeCatalogue):
    def _mode(self, cut):
        return "complete"


class TruncatedOnFull(FakeCatalogue):
    def _mode(self, cut):
        return "truncated"


class CutButModeOutsideModes(FakeCatalogue):
    """Reports a cut answer as "partial", which is not in `MeshCatalogue.MODES`. Called in process,
    nothing but the truncation arm's own leg stops it."""

    def _mode(self, cut):
        return "partial" if cut else super()._mode(cut)


class FullButModeOutsideModes(FakeCatalogue):
    """Reports a full answer as "whole", which is not in `MeshCatalogue.MODES`."""

    def _mode(self, cut):
        return super()._mode(cut) if cut else "whole"


class DenyAll(FakeCatalogue):
    """Answers nobody: every read is `empty` for every initiator."""

    def _visible(self, initiator, subjects):
        return False


class AbsentIsFailed(FakeCatalogue):
    """Tells absent from unentitled by failing the absent read; everything else is correct."""

    def _nothing(self, hidden):
        return MeshResult.empty() if hidden else MeshResult.failed("no such thing")


class EmptyWhenNothingWasCut(FakeCatalogue):
    """Answers the over-cap read correctly but returns `empty` for the under-cap read."""

    def _finish(self, op, initiator, items, limit=None):
        result = super()._finish(op, initiator, items, limit)
        return MeshResult.empty() if result.mode == "complete" else result


class AdmitsService(FakeCatalogue):
    def _gate(self, initiator, op):
        if initiator.kind != "service":
            initiator.require_person(op)


class AdmitsDelegate(FakeCatalogue):
    def _gate(self, initiator, op):
        if initiator.kind != "delegate":
            initiator.require_person(op)


@pytest.mark.parametrize("defect,arm,match", [
    (RowsWhenUnentitled, run_entitlement, "NOT entitled"),
    (FailedWhenUnentitled, run_entitlement, "NOT entitled"),
    (ModeNone, run_entitlement, "carried mode None"),
    (RevealsUnasked, run_lineage, "revealed 'urn:li:dataset:\\(c\\)'"),
    (CutButComplete, run_truncation, "served a cut answer as complete"),
    (TruncatedOnFull, run_truncation, "named a full answer truncated"),
    (CutButModeOutsideModes, run_truncation, "a cut answer carried mode 'partial', not 'truncated'"),
    (FullButModeOutsideModes, run_truncation, "a full answer carried mode 'whole', not 'complete'"),
    (AdmitsService, run_identity, "admitted a SERVICE"),
    (AdmitsDelegate, run_identity, "admitted a DELEGATE"),
])
def test_each_defect_is_caught_by_its_arm(defect, arm, match):
    with pytest.raises(ConformanceFailure, match=match):
        arm(defect())


@pytest.mark.parametrize("defect,arm,match", [
    (DenyAll, run_entitlement, "an initiator entitled to what the fixture holds got"),
    (AbsentIsFailed, run_entitlement, "never held produced"),
    (DenyAll, run_lineage, "the fixture holds an edge between two asked URNs and got"),
    (DenyAll, run_truncation, "built to exceed its cap got"),
    (EmptyWhenNothingWasCut, run_truncation, "built to fit under its cap got"),
], ids=["1598", "1615", "1645", "1674", "1684"])
def test_an_implementation_that_answers_nobody_or_fails_an_absent_read_is_caught(defect, arm, match):
    with pytest.raises(ConformanceFailure, match=match):
        arm(defect())


def test_a_truncation_defect_is_caught_for_every_method_that_can_truncate():
    for op in OVER:
        with pytest.raises(ConformanceFailure, match="served a cut answer as complete"):
            run_truncation(CutButComplete(), ops=(op,))


def test_the_lineage_arm_refuses_an_unsound_fixture():
    with pytest.raises(ConformanceFailure, match="unsound"):
        check_mesh_catalogue_lineage_edges_contract(
            call=lambda: FakeCatalogue().lineage_edges(ALICE, [A, B]), asked_urns=[A, B], unasked_urn=A)


def test_the_identity_arm_wants_the_exception_each_kind_is_documented_to_raise():
    def swapped(who):
        raise (DelegateIdentityRefused if who == "service" else ServiceIdentityRefused)("x")
    with pytest.raises(ConformanceFailure, match="not ServiceIdentityRefused"):
        check_mesh_catalogue_identity_contract(
            op="search", call_as_service=lambda: swapped("service"), call_as_delegate=lambda: swapped("d"))


def test_the_arms_are_exported():
    import iagent_mesh
    for name in ("check_mesh_catalogue_entitlement_contract", "check_mesh_catalogue_lineage_edges_contract",
                 "check_mesh_catalogue_truncation_contract", "check_mesh_catalogue_identity_contract"):
        assert getattr(iagent_mesh, name) is getattr(conformance, name)
        assert name in iagent_mesh.__all__


# ── the method set ──────────────────────────────────────────────────────────────────────────────


def test_the_method_set_is_the_five_the_2026_12_18_ruling_named():
    """Architect ruling 2026-12-18, "Catalogue: MeshCatalogue for the 5, declared exceptions for the
    3": the five data reads of Engine D's DataHub wrapper, and nothing else. A sixth method is a
    new ruling, not an edit here (the same pin `test_writer_interfaces.py` holds for `MeshGraph`)."""
    assert {n for n in dir(MeshCatalogue) if not n.startswith("_") and n != "MODES"} == set(OPS)
    assert MeshCatalogue.MODES == ("complete", "truncated")


# ── the rows ────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("build", [
    lambda: CatalogueInstance(instance_id=" ", class_uri="c", label="l", score=0.5),
    lambda: CatalogueInstance(instance_id="i", class_uri="", label="l", score=0.5),
    lambda: CatalogueInstance(instance_id="i", class_uri="c", label="l", score=1.5),
    lambda: CatalogueInstance(instance_id="i", class_uri="c", label="l", score=-0.1),
    lambda: CatalogueInstance(instance_id="i", class_uri="c", label="l", score=0.5, extra=1),
    lambda: LineageEdge(upstream="", downstream="x"),
    lambda: LineageEdge(upstream="x", downstream=" "),
    lambda: LineageEdge(upstream="x", downstream="x"),
    lambda: LineageNode(urn="", degree=1),
    lambda: LineageNode(urn="u", degree=0),
    lambda: CatalogueAsset(urn=" ", type="t", label="l"),
    lambda: CatalogueAsset(urn="u", type="t", label="l", owner="bob", owners=("alice", "bob")),
    lambda: CatalogueAsset(urn="u", type="t", label="l", owners=("alice", " ")),
    lambda: CatalogueAsset(urn="u", type="t", label="l", owners=("alice", "bob", "alice")),
    lambda: CatalogueAsset(urn="u", type="t", label="l", owners="alice"),
    lambda: CatalogueTool(urn="u", name=""),
    lambda: CatalogueTool(urn="", name="n"),
])
def test_a_row_refuses_what_its_contract_forbids(build):
    with pytest.raises(ValidationError):
        build()


def test_rows_are_frozen_and_carry_their_defaults():
    tool = CatalogueTool(urn="u", name="n")
    assert (tool.type, tool.description, tool.openapi_schema) == ("AITool", "", None)
    with pytest.raises(ValidationError):
        tool.name = "other"
    asset = CatalogueAsset(urn="u", type="t", label="l")
    assert asset.tags == () and asset.upstream == () and asset.downstream == ()
    assert asset.owner is None and asset.owners == ()


# ── owners, added 2027-01-01 ────────────────────────────────────────────────────────────────────


def test_owners_keep_the_catalogues_order_and_owner_is_the_first():
    asset = CatalogueAsset(urn="u", type="t", label="l", owners=("carol", "alice", "bob"))
    assert asset.owners == ("carol", "alice", "bob")
    assert asset.owner == "carol"


def test_owner_and_owners_given_together_agree():
    asset = CatalogueAsset(urn="u", type="t", label="l", owner="alice", owners=("alice", "bob"))
    assert (asset.owner, asset.owners) == ("alice", ("alice", "bob"))


def test_an_owner_alone_is_never_taken_for_all_the_owners():
    asset = CatalogueAsset(urn="u", type="t", label="l", owner="alice")
    assert (asset.owner, asset.owners) == ("alice", ())


def test_owners_round_trip_as_json():
    asset = CatalogueAsset(urn="u", type="t", label="l", owners=("alice", "bob"))
    assert CatalogueAsset.model_validate_json(asset.model_dump_json()) == asset


# ── the remote client ───────────────────────────────────────────────────────────────────────────

BASE = "https://catalogue.example/api"

ROWS = {
    "resolve_instance": [{"instance_id": "i", "class_uri": "c", "label": "l", "score": 0.9}],
    "lineage_edges": [{"upstream": A, "downstream": B}],
    "lineage_by_platform": [{"urn": "u", "degree": 1}],
    "search": [{"urn": "u", "type": "dataset", "label": "l"}],
    "tools_for": [{"urn": "u", "name": "n"}],
}
CALLS = {
    "resolve_instance": (lambda c, who: c.resolve_instance(who, "CUST-1", query="q"),
                         {"identifier": "CUST-1", "query": "q"}),
    "lineage_edges": (lambda c, who: c.lineage_edges(who, (A, B)), {"urns": [A, B]}),
    "lineage_by_platform": (lambda c, who: c.lineage_by_platform(who, D, platforms=("s3",)),
                            {"urn": D, "platforms": ["s3"]}),
    "search": (lambda c, who: c.search(who, "alpha", limit=5, platforms=("bi",),
                                       types=("DATASET",)),
               {"text": "alpha", "limit": 5, "platforms": ["bi"], "types": ["DATASET"]}),
    "tools_for": (lambda c, who: c.tools_for(who, "urn:class:Order"), {"class_uri": "urn:class:Order"}),
}


def _client(handler):
    seen: list[httpx.Request] = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    return MeshCatalogueRemoteClient(BASE, httpx.Client(transport=httpx.MockTransport(wrapped))), seen


def _ok(op, mode="complete", rows=None):
    body = {"outcome": "answered", "rows": rows if rows is not None else ROWS[op], "mode": mode}
    return lambda request: httpx.Response(200, json=body)


@pytest.mark.parametrize("op", OPS)
def test_the_client_posts_the_exact_path_and_body(op):
    client, seen = _client(_ok(op))
    call, args = CALLS[op]
    result = call(client, ALICE)
    assert result.outcome == "answered" and result.mode == "complete"
    (request,) = seen
    assert request.method == "POST" and str(request.url) == f"{BASE}/catalogue/{op}"
    assert json.loads(request.content) == {"initiator": ALICE.model_dump(mode="json"), **args}


def test_the_client_keeps_every_owner_of_a_search_row_in_order():
    row = {"urn": "u", "type": "dataset", "label": "l", "owners": ["carol", "alice"]}
    client, _ = _client(_ok("search", rows=[row]))
    result = client.search(ALICE, "alpha")
    assert result.outcome == "answered"
    (asset,) = result.rows
    assert (asset.owner, asset.owners) == ("carol", ("carol", "alice"))


def test_the_client_fails_a_row_whose_owner_is_not_the_first_of_its_owners():
    row = {"urn": "u", "type": "dataset", "label": "l", "owner": "alice", "owners": ["carol", "alice"]}
    client, _ = _client(_ok("search", rows=[row]))
    result = client.search(ALICE, "alpha")
    assert result.outcome == "failed" and "search" in result.detail
    # saf, 2027-01-02: a failure detail names no owner, as no row's values are echoed there.
    assert not any(name in result.detail for name in ("alice", "carol"))


def test_a_trailing_slash_on_base_url_makes_no_double_slash():
    client = MeshCatalogueRemoteClient(BASE + "/", httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"outcome": "empty"}))))
    assert client.tools_for(ALICE, "c").outcome == "empty"


@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("who", [SERVICE, DELEGATE])
def test_a_refused_identity_sends_nothing(op, who):
    client, seen = _client(_ok(op))
    call, _ = CALLS[op]
    with pytest.raises((ServiceIdentityRefused, DelegateIdentityRefused)):
        call(client, who)
    assert seen == []


def test_the_client_names_the_exception_each_kind_raises():
    client, _ = _client(_ok("search"))
    with pytest.raises(ServiceIdentityRefused):
        client.search(SERVICE, "x")
    with pytest.raises(DelegateIdentityRefused):
        client.search(DELEGATE, "x")


@pytest.mark.parametrize("status", [502, 503, 504])
def test_a_gateway_status_is_unreachable(status):
    client, _ = _client(lambda r: httpx.Response(status))
    result = client.search(ALICE, "x")
    assert result.outcome == "unreachable" and str(status) in result.detail


@pytest.mark.parametrize("status", [400, 401, 403, 404, 500, 501, 429])
def test_any_other_non_200_is_failed(status):
    client, _ = _client(lambda r: httpx.Response(status))
    result = client.search(ALICE, "x")
    assert result.outcome == "failed" and str(status) in result.detail


@pytest.mark.parametrize("exc", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_a_request_error_is_unreachable_naming_its_type(exc):
    def boom(request):
        raise exc("down", request=request)
    client, _ = _client(boom)
    result = client.tools_for(ALICE, "c")
    assert result.outcome == "unreachable" and exc.__name__ in result.detail


@pytest.mark.parametrize("body", [
    {"outcome": "answered", "rows": [{"bad": 1}], "mode": "complete"},
    {"outcome": "nonsense"},
    {"outcome": "answered", "rows": [], "mode": "complete"},
    {"outcome": "failed"},
])
def test_an_invalid_body_is_failed_naming_the_method_and_the_error_type(body):
    client, _ = _client(lambda r: httpx.Response(200, json=body))
    result = client.search(ALICE, "x")
    assert result.outcome == "failed"
    assert "search" in result.detail and "ValidationError" in result.detail


def test_a_body_that_is_not_json_is_failed():
    client, _ = _client(lambda r: httpx.Response(200, content=b"<html>"))
    result = client.search(ALICE, "x")
    assert result.outcome == "failed" and "search" in result.detail


def test_a_well_spelled_unknown_mode_is_failed():
    client, _ = _client(_ok("search", mode="partial"))
    result = client.search(ALICE, "x")
    assert result.outcome == "failed" and "partial" in result.detail


def test_an_answered_result_with_no_mode_is_failed():
    client, _ = _client(_ok("search", mode=None))
    assert client.search(ALICE, "x").outcome == "failed"


def test_truncated_and_empty_pass_through():
    client, _ = _client(_ok("search", mode="truncated"))
    assert client.search(ALICE, "x").mode == "truncated"
    client, _ = _client(lambda r: httpx.Response(200, json={"outcome": "empty"}))
    assert client.search(ALICE, "x").outcome == "empty"


def test_the_client_enforces_the_reveal_rule():
    client, _ = _client(_ok("lineage_edges", rows=[{"upstream": A, "downstream": C}]))
    result = client.lineage_edges(ALICE, [A, B])
    assert result.outcome == "failed"
    assert "the server revealed a URN that was not asked for" in result.detail and C in result.detail


def test_more_rows_than_limit_is_failed():
    rows = [{"urn": f"u{i}", "type": "t", "label": "l"} for i in range(3)]
    client, _ = _client(_ok("search", rows=rows))
    assert client.search(ALICE, "x", limit=2).outcome == "failed"
    assert client.search(ALICE, "x", limit=3).outcome == "answered"


@pytest.mark.parametrize("limit", [0, 101, -1])
def test_limit_outside_1_to_100_is_a_value_error_and_sends_nothing(limit):
    client, seen = _client(_ok("search"))
    with pytest.raises(ValueError):
        client.search(ALICE, "x", limit=limit)
    assert seen == []


@pytest.mark.parametrize("base", ["", "  ", "https://user:pw@host/api", "https://user@host/api"])
def test_base_url_refusals(base):
    with pytest.raises(ValueError):
        MeshCatalogueRemoteClient(base, httpx.Client())


def test_the_client_satisfies_the_protocol():
    assert isinstance(MeshCatalogueRemoteClient(BASE, httpx.Client()), MeshCatalogue)


def test_the_client_passes_every_arm_against_the_reference_served_over_http():
    """The fake behind a MockTransport server, read through the client: the wire round-trips."""
    store = FakeCatalogue()

    def serve(request):
        body = json.loads(request.content)
        who = Initiator.model_validate(body.pop("initiator"))
        method = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=getattr(store, method)(who, **body).model_dump(mode="json"))

    client, _ = _client(serve)
    run_all(client)


# ── search's platforms and types, added 2026-12-31 (batch 3 of sdk-linux's missing methods) ──


class IgnoresPlatforms(FakeCatalogue):
    def _on(self, asset, platforms):
        return True


class IgnoresTypes(FakeCatalogue):
    def _of(self, asset, types):
        return True


class TypesKeepTheirCase(FakeCatalogue):
    def _of(self, asset, types):
        return not types or asset.type in types


class UnknownTypeIsEmpty(FakeCatalogue):
    def _unknown_type(self, types):
        return MeshResult.empty() if super()._unknown_type(types) is not None else None


class UnknownTypeRaises(FakeCatalogue):
    def _unknown_type(self, types):
        if super()._unknown_type(types) is not None:
            raise ValueError("not a type")
        return None


@pytest.mark.parametrize("defect, match", [
    (IgnoresPlatforms, "filtered by platforms it answered"),
    (IgnoresTypes, "filtered by types it answered"),
    (TypesKeepTheirCase, "the search filtered by types: outcome='empty'"),
    (UnknownTypeIsEmpty, "a type the catalogue does not know: outcome='empty'"),
    (UnknownTypeRaises, "a type the catalogue does not know raised ValueError"),
])
def test_the_search_filters_arm_fails_a_catalogue_with_its_defect(defect, match):
    with pytest.raises(ConformanceFailure, match=match):
        run_search_filters(defect())


def test_the_search_filters_arm_refuses_a_fixture_that_cannot_tell_a_filter_from_none():
    store = FakeCatalogue()
    with pytest.raises(ConformanceFailure, match="the fixture is unsound: on_platforms_urns"):
        check_mesh_catalogue_search_filters_contract(
            call_all=lambda: store.search(ALICE, "alpha"),
            call_on_platforms=lambda: store.search(ALICE, "alpha"),
            on_platforms_urns={"urn:a:1", "urn:a:2", "urn:a:4"},
            call_of_types=lambda: store.search(ALICE, "alpha", types=("DATASET",)),
            of_types_urns={"urn:a:1", "urn:a:4"},
            types=("DATASET",),
            call_unknown_type=lambda: store.search(ALICE, "alpha", types=("NOT_A_TYPE",)),
        )


@pytest.mark.parametrize("kw", [
    {"platforms": "bi"}, {"types": "DATASET"}, {"platforms": ("bi", " ")},
    {"types": ("DATASET", "DATASET")}, {"types": (None,)},
])
def test_the_client_refuses_a_bad_filter_before_anything_is_sent(kw):
    client, seen = _client(_ok("search"))
    with pytest.raises(ValueError):
        client.search(ALICE, "x", **kw)
    assert seen == []


def test_the_client_fails_an_asset_whose_type_was_not_asked_for():
    rows = [{"urn": "u1", "type": "dataset", "label": "l"},
            {"urn": "u2", "type": "chart", "label": "l"}]
    client, _ = _client(_ok("search", rows=rows))
    got = client.search(ALICE, "x", types=("DATASET", "DASHBOARD"))
    assert got.outcome == "failed" and "'chart'" in got.detail
    client, _ = _client(_ok("search", rows=rows))
    assert client.search(ALICE, "x").outcome == "answered"
