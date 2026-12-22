"""Tests for `iagent_mesh.cypher_read_ratchet` (fixture packages in tmp_path, plus a neighbour check)."""

import os
from pathlib import Path

import pytest

from iagent_mesh.cypher_read_ratchet import (
    CypherReadSite,
    assert_cypher_read_ratchet_holds,
    declare_cypher_read_ratchet,
    find_cypher_read_ratchet_findings,
    survey_cypher_reads,
)


def _pkg(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def _sites(tmp_path, files, **kw):
    root = _pkg(tmp_path, files)
    return [(s.path, s.function) for s in survey_cypher_reads(root, **kw)]


def test_plain_read(tmp_path):
    src = 'def f():\n    return "MATCH (n:Thing) RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_fstring_read(tmp_path):
    src = 'def f(label):\n    return f"MATCH (n:{label}) RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_concatenated_read(tmp_path):
    src = 'def f(x):\n    return "MATCH (n) " + x + " RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_optional_match(tmp_path):
    src = 'def f():\n    return "OPTIONAL MATCH (n) RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_lowercase_read(tmp_path):
    src = 'def f():\n    return "match (n) return n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


@pytest.mark.parametrize(
    "q",
    [
        "MERGE (n:T {id: 1}) RETURN n",
        "CREATE (n:T) RETURN n",
        "MATCH (n) SET n.x = 1 RETURN n",
        "MATCH (n) DETACH DELETE n RETURN count(n)",
        "MATCH (n) REMOVE n.x RETURN n",
    ],
)
def test_write_is_not_a_read(tmp_path, q):
    src = f'def f():\n    return "{q}"\n'
    assert _sites(tmp_path, {"a.py": src}) == []


def test_prose_set_and_delete_do_not_hide_a_read(tmp_path):
    src = 'def f():\n    return "MATCH (n) WHERE n.set AND n.delete RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_docstrings_are_not_queries(tmp_path):
    src = (
        '"""MATCH (n) RETURN n"""\n'
        "class C:\n"
        '    """MATCH (n) RETURN n"""\n'
        "    def m(self):\n"
        '        """MATCH (n) RETURN n"""\n'
        "        return 1\n"
    )
    assert _sites(tmp_path, {"a.py": src}) == []


def test_nested_qualname_and_module_level(tmp_path):
    src = (
        'Q = "MATCH (n) RETURN n"\n'
        "class C:\n"
        "    def m(self):\n"
        "        def inner():\n"
        '            return "MATCH (n) RETURN n"\n'
        "        return inner\n"
        "    def g(self):\n"
        '        return [x for x in ("MATCH (n) RETURN n",)]\n'
    )
    assert _sites(tmp_path, {"a.py": src}) == [
        ("a.py", "<module>"),
        ("a.py", "C.g"),
        ("a.py", "C.m.inner"),
    ]


def test_two_reads_in_one_function_are_one_site_at_the_first(tmp_path):
    src = (
        "def f():\n"
        '    a = "MATCH (n) RETURN n"\n'
        '    b = "MATCH (m) RETURN m"\n'
    )
    root = _pkg(tmp_path, {"a.py": src})
    assert len(survey_cypher_reads(root)) == 1
    out = find_cypher_read_ratchet_findings(root, declare_cypher_read_ratchet((), ()))
    assert [(f.kind, f.line) for f in out] == [("new_raw_read", 2)]


def test_adapter_file_and_directory_are_exempt(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    files = {"svc/adapter.py": q, "svc/adapters/x.py": q, "svc/other.py": q}
    got = _sites(tmp_path, files, adapters=("svc/adapter.py", "svc/adapters"))
    assert got == [("svc/other.py", "f")]


def test_new_raw_read(tmp_path):
    root = _pkg(tmp_path, {"a.py": 'def f():\n    return """\n  MATCH (n)\n  RETURN n"""\n'})
    (finding,) = find_cypher_read_ratchet_findings(root, declare_cypher_read_ratchet((), ()))
    assert (finding.kind, finding.path, finding.function, finding.line) == (
        "new_raw_read",
        "a.py",
        "f",
        2,
    )
    assert finding.detail == "MATCH (n) RETURN n"


def test_new_raw_read_detail_is_truncated(tmp_path):
    root = _pkg(tmp_path, {"a.py": 'def f():\n    return "MATCH (n) RETURN ' + "x" * 200 + '"\n'})
    (finding,) = find_cypher_read_ratchet_findings(root, declare_cypher_read_ratchet((), ()))
    assert len(finding.detail) == 80


@pytest.mark.parametrize("how", ["function_gone", "file_gone", "read_removed"])
def test_converted_still_listed(tmp_path, how):
    files = {"a.py": 'def f():\n    return "MATCH (n) RETURN n"\n'}
    root = _pkg(tmp_path, files)
    ratchet = declare_cypher_read_ratchet((), survey_cypher_reads(root))
    assert find_cypher_read_ratchet_findings(root, ratchet) == []
    if how == "function_gone":
        (root / "a.py").write_text("def g():\n    return 1\n")
    elif how == "file_gone":
        (root / "a.py").unlink()
    else:
        (root / "a.py").write_text("def f():\n    return 'MATCH (n) SET n.x = 1 RETURN n'\n")
    (finding,) = find_cypher_read_ratchet_findings(root, ratchet)
    assert (finding.kind, finding.path, finding.line, finding.function) == (
        "converted_still_listed",
        "a.py",
        0,
        "f",
    )


def test_paths_limits_scan_and_reports(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    root = _pkg(tmp_path, {"in/a.py": q, "out/b.py": q})
    assert [s.path for s in survey_cypher_reads(root, paths=["in"])] == ["in/a.py"]
    ratchet = declare_cypher_read_ratchet((), [CypherReadSite("out/b.py", "gone")])
    assert [f.path for f in find_cypher_read_ratchet_findings(root, ratchet, paths=["in"])] == [
        "in/a.py"
    ]
    assert [f.kind for f in find_cypher_read_ratchet_findings(root, ratchet)] == [
        "new_raw_read",
        "converted_still_listed",  # out/b.py line 0 sorts before its own line-2 read
        "new_raw_read",
    ]


def test_results_sorted(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    root = _pkg(tmp_path, {"b.py": q, "a.py": q})
    out = find_cypher_read_ratchet_findings(root, declare_cypher_read_ratchet((), ()))
    assert [f.path for f in out] == ["a.py", "b.py"]


def test_declare_rejects_every_problem_at_once():
    with pytest.raises(ValueError) as e:
        declare_cypher_read_ratchet(
            ("", "/abs/adapter", "ad"),
            (
                CypherReadSite("", "f"),
                CypherReadSite("a.py", " "),
                CypherReadSite("a.py", "f"),
                CypherReadSite("a.py", "f"),
                CypherReadSite("ad/x.py", "g"),
            ),
        )
    msg = str(e.value)
    for needle in ("blank adapter", "absolute adapter", "blank path or function", "duplicate", "inside adapter"):
        assert needle in msg


def test_declare_accepts_clean_input():
    r = declare_cypher_read_ratchet(("ad",), (CypherReadSite("a.py", "f"),))
    assert r.adapters == ("ad",)


def test_survey_fed_back_gives_no_finding(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    root = _pkg(tmp_path, {"a.py": q, "ad/b.py": q, "c.py": q})
    remaining = survey_cypher_reads(root, adapters=("ad",))
    ratchet = declare_cypher_read_ratchet(("ad",), remaining)
    assert find_cypher_read_ratchet_findings(root, ratchet) == []
    assert_cypher_read_ratchet_holds(root, ratchet)


def test_assert_lists_every_finding(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    root = _pkg(tmp_path, {"a.py": q})
    ratchet = declare_cypher_read_ratchet((), [CypherReadSite("z.py", "h")])
    with pytest.raises(AssertionError) as e:
        assert_cypher_read_ratchet_holds(root, ratchet)
    lines = str(e.value).splitlines()
    assert lines[0].startswith("a.py:2: [new_raw_read] ")
    assert lines[1].startswith("z.py:0: [converted_still_listed] ")
    assert len(lines) == 2


def test_syntax_error_file_is_skipped(tmp_path):
    assert _sites(tmp_path, {"a.py": "def (:\n"}) == []


def _neighbour():
    return Path(
        os.environ.get(
            "INVINCIBLE_AGENT_ROOT", Path(__file__).resolve().parents[2] / "invincible-agent"
        )
    )


def test_invincible_agent_survey_round_trips():
    root = _neighbour()
    if not root.is_dir():
        pytest.skip("invincible-agent is not checked out next to this repo")
    paths = ["agent_fleet/ontology_service", "src/iagent/gateway.py"]
    adapters = ("agent_fleet/ontology_service/mesh_graph.py",)
    remaining = survey_cypher_reads(root, paths=paths, adapters=adapters)
    ratchet = declare_cypher_read_ratchet(adapters, remaining)
    assert find_cypher_read_ratchet_findings(root, ratchet, paths=paths) == []
