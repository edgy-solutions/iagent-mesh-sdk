"""Every outcome a read's text promises can be built as a `MeshResult`.

0.9.30's docstrings promised `answered` with no rows, on two `store_answers` methods and on
`MeshVectors.fields`. `MeshResult` refuses that shape, so an adapter that did what the text said
raised, and nothing in this repo noticed, because no test built what the text described.

Two arms, so the text and the type cannot part again:

- A read with an outcome TABLE in its docstring has that table parsed and every row built. The
  text is the input; there is no second copy here to drift from it.
- A read that names its outcomes in PROSE has its cases written out in `PROSE`, and the set of
  outcomes its docstring names must equal the set of cases. Naming a new one turns this red.
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from iagent_mesh import interfaces
from iagent_mesh.interfaces import (
    ClosureStep,
    EntityIdentity,
    ExplorePage,
    MeshGraph,
    MeshOntology,
    MeshVectors,
    NeighbourCheck,
    CountedPage,
    RoutePage,
    VectorField,
)
from iagent_mesh.results import OUTCOMES, MeshResult

_DOC = Path(__file__).resolve().parents[1] / "docs" / "interfaces.md"
_HEADER = ("outcome", "when", "rows", "detail")


def _tables(text: str) -> list[list[dict]]:
    """Every markdown table headed `outcome | when | rows | detail`, one dict per row."""
    found, current = [], None
    for line in text.splitlines():
        line = line.strip()
        if not (line.startswith("|") and line.endswith("|")):
            current = None
            continue
        cells = tuple(c.strip() for c in line.strip("|").split("|"))
        if cells == _HEADER:
            current = []
            found.append(current)
        elif current is not None and not set("".join(cells)) <= set("-"):
            assert len(cells) == len(_HEADER), f"malformed outcome row: {line}"
            current.append(dict(zip(_HEADER, cells)))
    return found


def _build(row: dict) -> MeshResult:
    """The result this row of text describes. Unknown wording fails rather than being guessed."""
    outcome = row["outcome"].strip("`")
    assert outcome in OUTCOMES, f"not an outcome: {row}"

    if row["rows"] == "none":
        rows = ()
    elif row["rows"].startswith("exactly one acknowledgement row"):
        rows = ({"acknowledgement": True},)
    elif row["rows"].startswith("one or more"):
        rows = (VectorField(name="doc_id", data_type="text"),)
    elif row["rows"].startswith("exactly one ``RoutePage`` of ``EntityIdentity``"):
        rows = (RoutePage(items=(EntityIdentity(uri="u", label="L"),), cap=1, cut_short_by=0),)
    elif row["rows"].startswith("exactly one ``RoutePage`` of ``ClosureStep``"):
        rows = (RoutePage(items=(ClosureStep(uri="u", label="L", hops=1, via="s"),),
                          cap=1, cut_short_by=0),)
    elif row["rows"].startswith("exactly one ``CountedPage``"):
        rows = (CountedPage(items=(), cap=1, offset=0, total=0),)
    elif row["rows"].startswith("one ``NeighbourCheck`` per start"):
        rows = (NeighbourCheck(uri="u", has_neighbour=False),)
    elif row["rows"].startswith("exactly one ``ExplorePage``"):
        rows = (ExplorePage(items=(EntityIdentity(uri="u", label="L"),), cap=1, cut_short_by=0),)
    elif row["rows"].startswith("one row per distinct name"):
        rows = ({"name": "n", "uris": []},)
    elif row["rows"].startswith("exactly one row, an ``int``"):
        rows = (0,)
    elif row["rows"].startswith("exactly one row of ``labels`` and ``links``"):
        rows = ({"labels": (), "links": ()},)
    elif row["rows"].startswith("exactly one row of ``targets`` and ``sources``"):
        rows = ({"targets": 0, "sources": ()},)
    else:
        pytest.fail(f"the rows cell says something this test cannot build: {row}")

    if row["detail"] == "none":
        detail = None
    elif row["detail"].startswith("required"):
        detail = "the reason"
        with pytest.raises(ValidationError):  # "required" has to mean the type requires it
            MeshResult(outcome=outcome, rows=rows)
    else:
        pytest.fail(f"the detail cell says something this test cannot build: {row}")

    return MeshResult(outcome=outcome, rows=rows, detail=detail)


def _reads() -> dict[str, str]:
    """`Protocol.method` -> docstring, for every method typed to return `MeshResult`."""
    out = {}
    for cls_name, cls in vars(interfaces).items():
        if not (inspect.isclass(cls) and getattr(cls, "_is_protocol", False)):
            continue
        if cls.__module__ != interfaces.__name__:
            continue
        for name, fn in vars(cls).items():
            if inspect.isfunction(fn) and fn.__annotations__.get("return") == "MeshResult":
                out[f"{cls_name}.{name}"] = inspect.getdoc(fn) or ""
    return out


READS = _reads()
TABLED = {name: _tables(doc)[0] for name, doc in READS.items() if _tables(doc)}

_FAILED = lambda: MeshResult.failed("the reason")            # noqa: E731
_UNREACHABLE = lambda: MeshResult.unreachable("the reason")  # noqa: E731
_ANSWERED = lambda: MeshResult.answered([{"id": "x"}])       # noqa: E731

PROSE = {
    "MeshGraph.providers_for": {"unreachable": _UNREACHABLE},
    "MeshGraph.classes_with_a_verb": {"failed": _FAILED},
    # added 2026-12-18: the docstring names empty, failed and unreachable for `not_offered`
    "MeshGraph.not_offered": {"empty": MeshResult.empty, "failed": _FAILED,
                              "unreachable": _UNREACHABLE},
    "MeshOntology.ask": {"empty": MeshResult.empty},
    "MeshArtifacts.get": {"empty": MeshResult.empty},
    "MeshArtifacts.list_by_kind": {"empty": MeshResult.empty},
    "MeshData.resolve": {"failed": _FAILED, "empty": MeshResult.empty},
    "MeshGraphWriter.has_edges": {"answered": _ANSWERED, "empty": MeshResult.empty},
    "MeshGraphWriter.has_node": {"answered": _ANSWERED, "empty": MeshResult.empty},
    "MeshVectorsWriter.has": {"answered": _ANSWERED, "empty": MeshResult.empty},
}


def _named_in_prose(doc: str) -> set[str]:
    return set(re.findall(r'`(?:outcome=")?(%s)"?`' % "|".join(OUTCOMES), doc))


def test_the_reads_were_found():
    """POSITIVE CONTROL: an empty scan would make every arm below pass over nothing."""
    assert len(READS) > 15, sorted(READS)
    assert set(TABLED) == {
        "MeshGraph.store_answers", "MeshVectors.store_answers", "MeshGraph.classes_named",
        "MeshVectors.fields", "MeshVectors.collection_present",
        "MeshCatalogue.resolve_instance", "MeshCatalogue.lineage_edges",
        "MeshCatalogue.lineage_by_platform", "MeshCatalogue.search", "MeshCatalogue.tools_for",
        "MeshGraphExplore.discover", "MeshGraphExplore.traverse",
        "MeshGraphExplore.fetch_content", "MeshGraphExplore.count_accessible",
        "MeshGraphRouteReads.find", "MeshGraphRouteReads.closure",
        "MeshGraphRouteReads.has_neighbours",
        "MeshGraphWriter.edge_payloads",
        "MeshGraph.class_edges",
        "MeshGraphRouteReads.neighbours",
        "MeshArtifacts.list_mine",
        # ADDED 2026-12-28, batch 2 of sdk-linux's missing methods
        "MeshGraph.shape", "MeshGraph.labels_of",
        "MeshOntology.construct_where", "MeshOntology.holds_triples",
        "MeshOntology.store_answers",
        # ADDED 2026-12-31, batch 3
        "MeshGraphWriter.linked_sources",
    }


@pytest.mark.parametrize(
    "where,row",
    [(n, r) for n, rows in TABLED.items() for r in rows]
    + [(f"docs/interfaces.md#{i}", r)
       for i, t in enumerate(_tables(_DOC.read_text(encoding="utf-8"))) for r in t],
)
def test_every_row_of_an_outcome_table_can_be_built(where, row):
    result = _build(row)
    assert result.outcome == row["outcome"].strip("`"), where


def test_the_doc_and_the_docstrings_promise_the_same_outcomes():
    """`docs/interfaces.md` repeats the tables; it must not say something else."""
    def shape(rows):
        return [(r["outcome"].strip("`"), r["when"], r["rows"] == "none", r["detail"]) for r in rows]

    doc = [shape(t) for t in _tables(_DOC.read_text(encoding="utf-8"))]
    assert len(doc) == 26
    for name, rows in TABLED.items():
        assert shape(rows) in doc, f"{name}: docs/interfaces.md does not carry this table"


def test_every_outcome_named_in_prose_has_a_case_that_builds_it():
    named = {n: _named_in_prose(d) for n, d in READS.items() if n not in TABLED}
    assert {n: o for n, o in named.items() if o} == {n: set(c) for n, c in PROSE.items()}, (
        "a docstring names an outcome with no case here, or a case outlived its text"
    )
    for name, cases in PROSE.items():
        for outcome, build in cases.items():
            assert build().outcome == outcome, name


def test_the_shape_0_9_30_promised_is_still_refused():
    """The defect itself. If `MeshResult` ever accepts this, the acknowledgement row is moot."""
    with pytest.raises(ValidationError):
        MeshResult.answered(())
    old = {"outcome": "`answered`", "when": "", "rows": "none", "detail": "none"}
    with pytest.raises(ValidationError):
        _build(old)


@pytest.mark.parametrize("protocol", [MeshGraph, MeshVectors, MeshOntology])
def test_store_answers_has_two_outcomes_and_no_others(protocol):
    rows = TABLED[f"{protocol.__name__}.store_answers"]
    assert [r["outcome"] for r in rows] == ["``answered``", "``unreachable``"]


def test_fields_tells_an_absent_collection_from_one_with_no_properties():
    by_when = {r["when"]: r for r in TABLED["MeshVectors.fields"]}
    bare = _build(by_when["the collection exists and declares no properties"])
    absent = _build(by_when["there is no such collection"])
    assert (bare.outcome, absent.outcome) == ("empty", "failed")
    assert bare.answered_ok and not absent.answered_ok


@pytest.mark.parametrize("read", ["MeshVectors.fields", "MeshVectors.collection_present"])
def test_a_gateway_502_503_or_504_is_unreachable_not_failed(read):
    """The architect's ruling of 2026-12-15, in 0.9.32: a gateway that answers 502, 503 or 504
    has not reached the store. The docs carry the same rows; the test above holds them equal."""
    by_outcome: dict[str, list[str]] = {}
    for r in TABLED[read]:
        by_outcome.setdefault(r["outcome"].strip("`"), []).append(r["when"])
    statuses = re.compile(r"\b502, 503 or 504\b")
    assert [w for w in by_outcome["unreachable"] if statuses.search(w)], read
    assert not [w for w in by_outcome["failed"] if statuses.search(w)], read
