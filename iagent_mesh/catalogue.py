"""Row models and a remote client for :class:`~iagent_mesh.interfaces.MeshCatalogue`.

**ADDED 2026-12-18, ARCHITECT RULING: "Catalogue: MeshCatalogue for the 5, declared exceptions for
the 3."** The five are the data reads of invincible-agent's Engine D wrapper
(``agent_fleet/datahub_wrapper/main.py``): ``/resolve_instance``, ``/lineage_edges``,
``/lineage_by_platform``, ``/query_metadata`` (which becomes ``search``) and ``/find_tools`` (which
becomes ``tools_for``). The wrapper becomes the DataHub implementation of the Protocol and its
callers use :class:`MeshCatalogueRemoteClient`; converting the wrapper is that repo's work. This
module is the SDK half only.

Every URN here is OPAQUE: carried, compared for equality, never parsed — the same posture
:class:`~iagent_mesh.interfaces.MeshData` takes for its own ``urn``.

**THE CLIENT POSTS TO ``{base_url}/catalogue/<method>``, A NEW PREFIX ON PURPOSE.** The wrapper can
serve it beside its old routes while callers migrate, and a route that still answers the old shape
cannot be mistaken for one that answers a ``MeshResult``.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .interfaces import Initiator, MeshCatalogue
from .results import MeshResult

__all__ = [
    "CatalogueInstance",
    "LineageEdge",
    "LineageNode",
    "CatalogueAsset",
    "CatalogueTool",
    "MeshCatalogueRemoteClient",
]


def _non_blank(v: str) -> str:
    if not v.strip():
        raise ValueError("must not be blank")
    return v


def _names(what: str, names: Sequence[str]) -> list[str]:
    """A filter's names as a list, refusing a bare str, a blank name and a repeated one."""
    if isinstance(names, str):
        raise ValueError(f"{what} is a bare str, not a sequence of names")
    out = list(names)
    for n in out:
        if not isinstance(n, str) or not n.strip():
            raise ValueError(f"{what} holds a blank or non-str name: {n!r}")
    if len(set(out)) != len(out):
        raise ValueError(f"{what} names one twice: {out!r}")
    return out


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CatalogueInstance(_Row):
    """A catalogue instance an identifier-shaped token may name."""

    instance_id: str
    """An opaque catalogue URN; never parsed."""
    class_uri: str
    label: str
    score: float = Field(ge=0.0, le=1.0)

    _instance_id_set = field_validator("instance_id")(_non_blank)
    _class_uri_set = field_validator("class_uri")(_non_blank)


class LineageEdge(_Row):
    """A direct lineage edge: ``upstream`` feeds ``downstream``. Both ends are URNs."""

    upstream: str
    downstream: str

    _upstream_set = field_validator("upstream")(_non_blank)
    _downstream_set = field_validator("downstream")(_non_blank)

    @model_validator(mode="after")
    def _not_a_self_loop(self) -> "LineageEdge":
        if self.upstream == self.downstream:
            raise ValueError(f"upstream and downstream are the same URN ({self.upstream!r})")
        return self


class LineageNode(_Row):
    """An upstream node of the subject of a ``lineage_by_platform`` read."""

    urn: str
    degree: int = Field(ge=1)
    """Hops upstream of the subject."""
    platform: Optional[str] = None

    _urn_set = field_validator("urn")(_non_blank)


class CatalogueAsset(_Row):
    """One search hit. The fields are those of the Engine D wrapper's ``MatchedAsset``, plus
    ``owners``.

    **OWNERS, ADDED 2027-01-01, at sdk-linux's request.** ``owners`` is every owner of the asset,
    in the order the catalogue gives them. ``owner`` stays as the first of them, so a reader of
    ``owner`` is unchanged:
    - given ``owners`` and no ``owner``, ``owner`` is ``owners[0]``;
    - an ``owner`` that is not ``owners[0]`` is refused;
    - so is a blank or repeated owner.
    A row with ``owner`` and no ``owners`` comes from a producer that named only the first, and
    ``owners`` is then ``()``: it is never filled from ``owner``, since one owner is not known to
    be all of them.
    """

    urn: str
    type: str
    label: str
    owner: Optional[str] = None
    """The first of :attr:`owners` when they are given."""
    owners: tuple[str, ...] = ()
    """Every owner, in the catalogue's order. ``()`` when the producer did not give them."""
    last_updated: Optional[str] = None
    description: Optional[str] = None
    tags: tuple[str, ...] = ()
    upstream: tuple[str, ...] = ()
    downstream: tuple[str, ...] = ()
    columns: Optional[str] = None
    open_url: Optional[str] = None

    _urn_set = field_validator("urn")(_non_blank)

    @model_validator(mode="before")
    @classmethod
    def _owner_is_the_first_owner(cls, data: Any) -> Any:
        if isinstance(data, Mapping):
            owners = data.get("owners")
            if isinstance(owners, (list, tuple)) and owners and data.get("owner") is None:
                data = {**data, "owner": owners[0]}
        return data

    @model_validator(mode="after")
    def _owners_are_coherent(self) -> "CatalogueAsset":
        for name in self.owners:
            if not name.strip():
                raise ValueError(f"owners holds a blank name: {self.owners!r}")
        if len(set(self.owners)) != len(self.owners):
            raise ValueError(f"owners repeats a name: {self.owners!r}")
        if self.owners and self.owner != self.owners[0]:
            raise ValueError(f"owner {self.owner!r} is not the first of owners {self.owners!r}")
        return self


class CatalogueTool(_Row):
    """A registered tool that serves an ontology class."""

    urn: str
    name: str
    description: str = ""
    type: str = "AITool"
    endpoint_url: Optional[str] = None
    openapi_schema: Optional[str] = None
    """In DataHub custom properties this is a string."""

    _urn_set = field_validator("urn")(_non_blank)
    _name_set = field_validator("name")(_non_blank)


_UNREACHABLE_STATUSES = (502, 503, 504)


class MeshCatalogueRemoteClient:
    """Reads a :class:`~iagent_mesh.interfaces.MeshCatalogue` served over HTTP at
    ``{base_url}/catalogue/<method>``. It satisfies the Protocol.

    Each method enforces the identity rule LOCALLY first (:meth:`Initiator.require_person`), so a
    refused identity never reaches the wire, then POSTs ``{"initiator": ..., <the method's own
    arguments by name>}`` and reads the body as ``MeshResult[Row]``.

    | status | result |
    |---|---|
    | 200, valid body | that result |
    | 200, invalid body | ``failed``, naming the method and the validation error type |
    | 502, 503, 504 | ``unreachable``, with the status |
    | any other non-200 | ``failed``, with the status |
    | ``httpx.RequestError`` | ``unreachable``, with the exception type |

    On top of the type: an ``answered`` result whose ``mode`` is not in
    :attr:`MeshCatalogue.MODES` is ``failed`` (the server broke the contract); ``lineage_edges``
    naming a URN that was not sent is ``failed`` (the client enforces the reveal rule); ``search``
    returning more rows than ``limit``, or an asset whose ``type`` is not one of ``types`` when
    types were given, is ``failed``. ``search`` refuses a bad ``platforms`` or ``types`` with
    ``ValueError`` before anything is sent.
    """

    MODES = MeshCatalogue.MODES

    def __init__(self, base_url: str, client: httpx.Client) -> None:
        if not base_url.strip():
            raise ValueError("base_url is empty — a client with nowhere to post is not a client")
        parsed = urlsplit(base_url)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError(
                "base_url carries userinfo — refused. A credential in a URL is printed into every "
                "log that records the request; pass it through the httpx client instead"
            )
        self._base = base_url.rstrip("/")
        self._client = client

    def _call(
        self,
        method: str,
        initiator: Initiator,
        row_type: type[BaseModel],
        args: dict[str, Any],
        check: Optional[Callable[[MeshResult], Optional[str]]] = None,
    ) -> MeshResult:
        initiator.require_person(f"MeshCatalogue.{method}")
        body = {"initiator": initiator.model_dump(mode="json"), **args}
        try:
            resp = self._client.post(f"{self._base}/catalogue/{method}", json=body)
        except httpx.RequestError as exc:
            return MeshResult.unreachable(f"{method}: {type(exc).__name__}")
        if resp.status_code in _UNREACHABLE_STATUSES:
            return MeshResult.unreachable(f"{method}: the catalogue answered {resp.status_code}")
        if resp.status_code != 200:
            return MeshResult.failed(f"{method}: the catalogue answered {resp.status_code}")
        try:
            result = MeshResult[row_type].model_validate(resp.json())
        except (ValidationError, ValueError) as exc:
            kind = type(exc).__name__
            if isinstance(exc, ValidationError) and exc.errors():
                kind += f" ({exc.errors()[0]['type']})"
            return MeshResult.failed(f"{method}: the response body is not a valid MeshResult, {kind}")
        if result.outcome == "answered" and result.mode not in self.MODES:
            return MeshResult.failed(
                f"{method}: answered with mode {result.mode!r}, not one of {list(self.MODES)}"
            )
        problem = check(result) if check else None
        if problem:
            return MeshResult.failed(f"{method}: {problem}")
        return result

    def resolve_instance(self, initiator: Initiator, identifier: str, *, query: str = "") -> MeshResult:
        return self._call(
            "resolve_instance", initiator, CatalogueInstance,
            {"identifier": identifier, "query": query},
        )

    def lineage_edges(self, initiator: Initiator, urns: Sequence[str]) -> MeshResult:
        asked = list(urns)

        def no_reveal(result: MeshResult) -> Optional[str]:
            sent = set(asked)
            for edge in result.rows:
                for urn in (edge.upstream, edge.downstream):
                    if urn not in sent:
                        return f"the server revealed a URN that was not asked for ({urn!r})"
            return None

        return self._call("lineage_edges", initiator, LineageEdge, {"urns": asked}, no_reveal)

    def lineage_by_platform(
        self, initiator: Initiator, urn: str, *, platforms: Sequence[str] = ()
    ) -> MeshResult:
        return self._call(
            "lineage_by_platform", initiator, LineageNode,
            {"urn": urn, "platforms": list(platforms)},
        )

    def search(
        self,
        initiator: Initiator,
        text: str,
        *,
        limit: int = 10,
        platforms: Sequence[str] = (),
        types: Sequence[str] = (),
    ) -> MeshResult:
        initiator.require_person("MeshCatalogue.search")
        if not 1 <= limit <= 100:
            raise ValueError(f"limit must be from 1 to 100, got {limit}")
        on = _names("platforms", platforms)
        of = _names("types", types)
        wanted = {t.casefold() for t in of}

        def as_asked(result: MeshResult) -> Optional[str]:
            if len(result.rows) > limit:
                return f"returned {len(result.rows)} rows for limit={limit}"
            if wanted:
                for row in result.rows:
                    if row.type.casefold() not in wanted:
                        return f"returned an asset of type {row.type!r}, not one of {of!r}"
            return None

        return self._call(
            "search", initiator, CatalogueAsset,
            {"text": text, "limit": limit, "platforms": on, "types": of}, as_asked,
        )

    def tools_for(self, initiator: Initiator, class_uri: str) -> MeshResult:
        return self._call("tools_for", initiator, CatalogueTool, {"class_uri": class_uri})
