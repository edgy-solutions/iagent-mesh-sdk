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


@pytest.mark.parametrize(
    "q", ["MATCH p = (a)-[:R*0..3]->(b) RETURN p", "match path=(a)-->(b) return path", "MATCH(n) RETURN n"]
)
def test_named_path_and_unspaced_match_are_reads(tmp_path, q):
    assert _sites(tmp_path, {"a.py": f'Q = "{q}"\n'}) == [("a.py", "Q")]


def test_function_with_named_path_and_plain_match_counts_two(tmp_path):
    src = (
        "def f():\n"
        '    a = "MATCH path = (a)-[:R*0..3]->(b) RETURN path"\n'
        '    b = "MATCH (n) RETURN n"\n'
    )
    root = _pkg(tmp_path, {"a.py": src})
    assert [(s.function, s.reads) for s in survey_cypher_reads(root)] == [("f", 2)]


@pytest.mark.parametrize(
    "q",
    [
        "MATCH p = (a)-->(b) CREATE (b)-[:X]->(a) RETURN p",
        "MATCH p = (a)-->(b) MERGE (b)-[:X]->(a) RETURN p",
        "MATCH p = (a)-->(b) SET a.x = 1 RETURN p",
    ],
)
def test_named_path_write_is_not_a_read(tmp_path, q):
    assert _sites(tmp_path, {"a.py": f'Q = "{q}"\n'}) == []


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
        ("a.py", "C.g"),
        ("a.py", "C.m.inner"),
        ("a.py", "Q"),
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


def test_module_constants_are_separate_sites_named_by_the_assignment(tmp_path):
    src = (
        'A = "MATCH (n) RETURN n"\n'
        'B: str = "MATCH (m) RETURN m"\n'
        'C = ("MATCH (m) RETURN m").replace("m", "x")\n'
        'print("MATCH (z) RETURN z")\n'
    )
    assert _sites(tmp_path, {"a.py": src}) == [
        ("a.py", "<module>"),
        ("a.py", "A"),
        ("a.py", "B"),
        ("a.py", "C"),
    ]


def test_class_level_constant_is_cls_dot_name(tmp_path):
    src = (
        "class K:\n"
        '    Q = "MATCH (n) RETURN n"\n'
        '    OTHER = ["MATCH (n) RETURN n"]\n'
        "    class In:\n"
        '        Z = "MATCH (n) RETURN n"\n'
        "    def m(self):\n"
        '        Y = "MATCH (n) RETURN n"\n'
    )
    assert _sites(tmp_path, {"a.py": src}) == [
        ("a.py", "K.In.Z"),
        ("a.py", "K.OTHER"),
        ("a.py", "K.Q"),
        ("a.py", "K.m"),
    ]


def test_unassigned_module_string_stays_module(tmp_path):
    src = 'run("MATCH (n) RETURN n")\nX, Y = "MATCH (n) RETURN n", 1\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "<module>")]


def test_survey_counts_reads_per_site(tmp_path):
    src = 'def f():\n    a = "MATCH (n) RETURN n"\n    b = "MATCH (m) RETURN m"\n'
    root = _pkg(tmp_path, {"a.py": src})
    assert [(s.function, s.reads) for s in survey_cypher_reads(root)] == [("f", 2)]


def test_count_increase_is_a_new_raw_read(tmp_path):
    src = 'def f():\n    a = "MATCH (n) RETURN n"\n    b = "MATCH (m) RETURN m"\n'
    root = _pkg(tmp_path, {"a.py": src})
    ratchet = declare_cypher_read_ratchet((), [CypherReadSite("a.py", "f", reads=1)])
    (finding,) = find_cypher_read_ratchet_findings(root, ratchet)
    assert (finding.kind, finding.line, finding.detail) == (
        "new_raw_read",
        2,
        "f: 1 declared, 2 found",
    )


def test_count_decrease_is_converted_still_listed(tmp_path):
    root = _pkg(tmp_path, {"a.py": 'def f():\n    a = "MATCH (n) RETURN n"\n'})
    ratchet = declare_cypher_read_ratchet((), [CypherReadSite("a.py", "f", reads=3)])
    (finding,) = find_cypher_read_ratchet_findings(root, ratchet)
    assert (finding.kind, finding.line) == ("converted_still_listed", 0)
    assert "lower reads to 1" in finding.detail


def test_exact_count_gives_no_finding(tmp_path):
    root = _pkg(tmp_path, {"a.py": 'def f():\n    a = "MATCH (n) RETURN n"\n'})
    ratchet = declare_cypher_read_ratchet((), [CypherReadSite("a.py", "f", reads=1)])
    assert find_cypher_read_ratchet_findings(root, ratchet) == []


@pytest.mark.parametrize("bad", [0, -1, True, 1.5])
def test_declare_refuses_bad_reads(bad):
    with pytest.raises(ValueError, match="reads"):
        declare_cypher_read_ratchet((), [CypherReadSite("a.py", "f", reads=bad)])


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


# ── Same-file module constants are resolved (rev-b's shapes) ──────────────────────────────────


def _reads(tmp_path, src):
    root = _pkg(tmp_path, {"a.py": src})
    return [(s.function, s.reads) for s in survey_cypher_reads(root)]


def test_fstring_placeholder_resolves_a_module_constant(tmp_path):
    src = (
        '_EDGE_COLUMNS = "RETURN DISTINCT a.id AS id"\n'
        'def read_one_hop(label):\n'
        '    return f"MATCH (a:{label})-[r]->(b) {_EDGE_COLUMNS}"\n'
    )
    assert _reads(tmp_path, src) == [("read_one_hop", 1)]


def test_chain_with_a_stripped_constant_resolves(tmp_path):
    src = (
        '_RETURN = "RETURN a.id AS id   "\n'
        'Q = """MATCH (a) """ + _RETURN.rstrip() + """ ORDER BY id"""\n'
    )
    assert _reads(tmp_path, src) == [("Q", 1)]


def test_chain_ending_in_a_constant_resolves(tmp_path):
    src = '_RETURN = "RETURN a.id"\nQ = """MATCH (a) """ + _RETURN\n'
    assert _reads(tmp_path, src) == [("Q", 1)]


def test_chain_starting_with_a_constant_resolves(tmp_path):
    src = '_MATCH_FILTER = "MATCH (n) WHERE n.x = 1 "\ndef f():\n    return _MATCH_FILTER + """RETURN n"""\n'
    assert _reads(tmp_path, src) == [("f", 1)]


def test_a_write_constant_keeps_the_read_a_write(tmp_path):
    src = '_DELETE = "DETACH DELETE n"\nQ = "MATCH (n) " + _DELETE + " RETURN count(n)"\n'
    assert _reads(tmp_path, src) == []


def test_fragment_constants_are_not_sites_and_the_reader_is(tmp_path):
    src = (
        '_RETURN = "RETURN a.id"\n'
        '_MATCH_FILTER = "MATCH (n) WHERE n.x = 1 "\n'
        'def f():\n    return _MATCH_FILTER + _RETURN + " LIMIT 1"\n'
    )
    assert _reads(tmp_path, src) == [("f", 1)]


def test_a_full_read_constant_counts_once_and_again_in_the_chain_that_uses_it(tmp_path):
    src = (
        'BASE = "MATCH (n) RETURN n"\n'
        'def f():\n    return BASE + " LIMIT 1"\n'
        'def g():\n    return run(BASE)\n'
    )
    assert _reads(tmp_path, src) == [("BASE", 1), ("f", 1)]


def test_constants_resolve_recursively_and_annotated(tmp_path):
    src = (
        'A: str = "RETURN n"\n'
        'B = "MATCH (n) " + A\n'
        'def f():\n    return f"{B} LIMIT 1"\n'
    )
    assert _reads(tmp_path, src) == [("B", 1), ("f", 1)]


def test_cycles_and_unresolvable_names_stay_placeholders(tmp_path):
    src = (
        'A = B + " RETURN n"\n'
        'B = A + "MATCH (n) "\n'
        'def f():\n    return "MATCH (n) " + imported_return\n'
        'def g(self):\n    return "MATCH (n) " + self.RET\n'
    )
    _reads(tmp_path, src)  # a cycle must not hang or raise
    assert [s for s in _reads(tmp_path, src) if s[0] in ("f", "g")] == []


def test_only_zero_argument_str_methods_resolve(tmp_path):
    ok = '_R = "return n"\nQ = "MATCH (n) " + _R.upper()\n'
    assert _reads(tmp_path, ok) == [("Q", 1)]
    no = '_R = "RETURN n"\nQ = "MATCH (n) " + _R.replace("n", "m")\n'
    assert _reads(tmp_path, no) == []
    no2 = '_R = "RETURN n"\nQ = "MATCH (n) " + _R.strip("n")\n'
    assert _reads(tmp_path, no2) == []


def test_a_bare_name_or_call_is_not_a_read(tmp_path):
    src = 'BASE = "MATCH (n) RETURN n"\ndef f():\n    return BASE.strip()\n'
    assert _reads(tmp_path, src) == [("BASE", 1)]


# ── Pins for behaviour a mutation of the checker would otherwise change unseen ─────────────────


def test_match_without_return_is_not_a_read(tmp_path):
    assert _sites(tmp_path, {"a.py": 'Q = "MATCH (n) WITH n"\n'}) == []


def test_declared_two_found_one_says_lower_reads_to_one(tmp_path):
    root = _pkg(tmp_path, {"a.py": 'def f():\n    return "MATCH (n) RETURN n"\n'})
    ratchet = declare_cypher_read_ratchet((), [CypherReadSite("a.py", "f", reads=2)])
    (finding,) = find_cypher_read_ratchet_findings(root, ratchet)
    assert finding.kind == "converted_still_listed"
    assert "lower reads to 1" in finding.detail


def test_a_chain_with_an_unknown_piece_counts_one_read(tmp_path):
    src = 'def f(x):\n    return "MATCH (n) RETURN n" + x\n'
    assert _reads(tmp_path, src) == [("f", 1)]


def test_class_level_read_that_is_not_a_single_assignment_is_sited_at_the_class(tmp_path):
    src = 'class C:\n    A, B = "MATCH (n) RETURN n", 1\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "C")]


def test_argument_default_and_decorator_argument_are_sited_at_module(tmp_path):
    q = '"MATCH (n) RETURN n"'
    assert _sites(tmp_path, {"a.py": f"def f(q={q}):\n    return 1\n"}) == [("a.py", "<module>")]
    assert _sites(tmp_path, {"a.py": f"@d({q})\ndef f():\n    return 1\n"}) == [("a.py", "<module>")]


def test_class_bases_and_keyword_defaults_are_scanned(tmp_path):
    q = '"MATCH (n) RETURN n"'
    assert _sites(tmp_path, {"a.py": f"class C(make({q})):\n    pass\n"}) == [("a.py", "<module>")]
    assert _sites(tmp_path, {"a.py": f"def f(*, q={q}):\n    return 1\n"}) == [("a.py", "<module>")]


def test_a_bare_string_after_the_first_statement_is_still_a_read(tmp_path):
    src = 'def f():\n    x = 1\n    "MATCH (n) RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_an_fstring_placeholder_still_separates_words(tmp_path):
    src = 'def f(a):\n    return f"MATCH (n) X{a}RETURN n"\n'
    assert _sites(tmp_path, {"a.py": src}) == [("a.py", "f")]


def test_adapter_prefix_needs_a_path_separator(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    files = {"pkg/adapter/a.py": q, "pkg/adapter_two.py": q, "pkg/adapter.py": q}
    got = _sites(tmp_path, files, adapters=("pkg/adapter",))
    assert got == [("pkg/adapter.py", "f"), ("pkg/adapter_two.py", "f")]


def test_declare_refuses_absolute_adapters_of_both_styles():
    for bad in ("/abs", "C:/x", "C:\\x"):
        with pytest.raises(ValueError, match="absolute adapter"):
            declare_cypher_read_ratchet((bad,), ())


def test_declare_refuses_a_blank_function_and_an_absolute_remaining_path():
    with pytest.raises(ValueError, match="blank path or function"):
        declare_cypher_read_ratchet((), [CypherReadSite("a.py", "")])
    for bad in ("/abs/a.py", "C:/x/a.py"):
        with pytest.raises(ValueError, match="absolute remaining path"):
            declare_cypher_read_ratchet((), [CypherReadSite(bad, "f")])


def test_declare_collects_a_non_site_entry_instead_of_raising_attribute_error():
    with pytest.raises(ValueError) as e:
        declare_cypher_read_ratchet(("",), ["a.py:f", CypherReadSite("a.py", "f", reads=0)])
    msg = str(e.value)
    assert "not a CypherReadSite" in msg and "blank adapter" in msg and "reads" in msg


def test_a_windows_style_declaration_behaves_like_the_posix_one(tmp_path):
    q = 'def f():\n    return "MATCH (n) RETURN n"\n'
    root = _pkg(tmp_path, {"pkg/a.py": q, "pkg/adapter/b.py": q})
    win = declare_cypher_read_ratchet(("pkg\\adapter\\",), [CypherReadSite("pkg\\a.py", "f")])
    assert win.adapters == ("pkg/adapter",)
    assert find_cypher_read_ratchet_findings(root, win) == []  # matches the site, exempts the adapter
    with pytest.raises(ValueError, match="duplicate"):
        declare_cypher_read_ratchet(
            (), [CypherReadSite("pkg\\a.py", "f"), CypherReadSite("pkg/a.py", "f")]
        )
    with pytest.raises(ValueError, match="duplicate"):
        declare_cypher_read_ratchet(
            (), [CypherReadSite("pkg/a.py", "f"), CypherReadSite("pkg\\a.py", "f")]
        )
    with pytest.raises(ValueError, match="inside adapter"):
        declare_cypher_read_ratchet(("pkg\\adapter\\",), [CypherReadSite("pkg/adapter/b.py", "f")])


# ── A chain of constant names alone, and the last assignment of a constant ───────────────────


def test_a_chain_of_names_only_that_resolves_to_a_read_is_counted(tmp_path):
    src = (
        '_M = "MATCH (n:Item) WHERE n.k = $k "\n'
        '_R = "RETURN n"\n'
        "Q = _M + _R\n"
        "def f(s):\n    return s.run(_M + _R.rstrip())\n"
    )
    assert _reads(tmp_path, src) == [("Q", 1), ("f", 1)]


def test_a_chain_of_names_that_resolves_to_a_non_read_is_not_counted(tmp_path):
    src = '_M = "MATCH (n) "\n_W = "WITH n"\nQ = _M + _W\n'
    assert _reads(tmp_path, src) == []


def test_a_chain_whose_resolved_names_hold_no_read_is_not_counted_and_does_not_crash(tmp_path):
    # The unresolvable piece is a placeholder; _M alone has no RETURN, so no text is a read.
    src = (
        '_M = "MATCH (n) "\n'
        "def f(self):\n    return _M + other_module.RET\n"
        "def g():\n    return _M + _MISSING\n"
        "def h():\n    return 1 + 2\n"
    )
    assert _reads(tmp_path, src) == []


@pytest.mark.parametrize("expr", ["x + _M + _R", "_M + x + _R", "_M + _R + x",
                                  "obj.attr + _M + _R", "_M + _R.rstrip() + run()"])
def test_an_unresolvable_piece_in_a_names_only_chain_counts_one_read_wherever_it_sits(tmp_path, expr):
    src = (
        '_M = "MATCH (n:Item) WHERE n.k = $k "\n'
        '_R = "RETURN n"\n'
        f"def f(x, obj, run):\n    return {expr}\n"
    )
    assert _reads(tmp_path, src) == [("f", 1)]


def test_a_names_only_chain_of_three_pieces_is_counted_only_as_a_whole(tmp_path):
    # Only all three together hold MATCH and RETURN: no two-piece sub-chain is a read.
    src = (
        '_M = "MATCH (n:Item) "\n'
        '_W = "WHERE n.k = $k "\n'
        '_R = "RETURN n"\n'
        "def f():\n    return _M + _W + _R\n"
        "def g():\n    return _W + _R\n"
    )
    assert _reads(tmp_path, src) == [("f", 1)]


def test_a_chain_in_which_nothing_resolves_is_not_a_string_expression(tmp_path):
    src = "def f(a, b, obj):\n    return a + b + obj.MATCH_RETURN\n"
    assert _reads(tmp_path, src) == []


def test_the_last_module_assignment_of_a_constant_decides(tmp_path):
    first_full = (
        'Q = "MATCH (n) RETURN n"\nQ = "RETURN 1"\n'
        'def f():\n    return Q + " LIMIT 1"\n'
    )
    assert _reads(tmp_path, first_full) == [("Q", 1)]  # f uses the fragment Q: not a read
    last_full = (
        'Q = "RETURN 1"\nQ = "MATCH (n) RETURN n"\n'
        'def f():\n    return Q + " LIMIT 1"\n'
    )
    assert _reads(tmp_path / "second", last_full) == [("Q", 1), ("f", 1)]
