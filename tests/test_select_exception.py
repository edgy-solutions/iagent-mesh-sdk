"""Tests for iagent_mesh.select_exception, on fixture packages in tmp_path."""
import ast
import os
import sys
from pathlib import Path

import pytest

from iagent_mesh.select_exception import (
    SelectSite,
    GATE_IDENTITIES,
    assert_gates_resolve,
    assert_select_exception_holds,
    declare_select_exception,
    find_select_exception_findings,
    ungated_instance_sites,
)

HELPER = '''
def execute_sparql(q, depth=0):
    if depth:
        return execute_sparql(q, depth - 1)
    return client.post(URL, data={"query": q})
'''


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _decl(*sites, **kw):
    return declare_select_exception(
        "svc/main.py", "execute_sparql",
        [SelectSite("svc/main.py", f, "schema") for f in sites], **kw)


def _kinds(findings):
    return [f.kind for f in findings]


def test_clean(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + "\ndef resolve():\n    return execute_sparql('x')\n")
    ex = _decl("resolve")
    assert find_select_exception_findings(tmp_path, ex) == []
    assert_select_exception_holds(tmp_path, ex)


def test_helper_missing(tmp_path):
    _write(tmp_path, "svc/main.py", "def other(): pass\n")
    assert _kinds(find_select_exception_findings(tmp_path, _decl())) == ["helper_missing"]
    ex = declare_select_exception("nope.py", "execute_sparql", [])
    f = find_select_exception_findings(tmp_path, ex)
    assert _kinds(f) == ["helper_missing"] and f[0].condition == 1 and f[0].line == 0


def test_undeclared_call(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + "\ndef rogue():\n    return execute_sparql('x')\n")
    f = find_select_exception_findings(tmp_path, _decl())
    assert _kinds(f) == ["undeclared_call"]
    assert f[0].condition == 2 and f[0].function == "rogue" and f[0].line > 0


def test_stale_site(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + "\ndef resolve():\n    return 1\n")
    f = find_select_exception_findings(tmp_path, _decl("resolve", "gone"))
    assert _kinds(f) == ["stale_site", "stale_site"]
    assert {x.function for x in f} == {"resolve", "gone"} and all(x.line == 0 for x in f)


def test_stale_site_file_gone(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER)
    ex = declare_select_exception("svc/main.py", "execute_sparql", [SelectSite("svc/x.py", "f", "schema")])
    assert _kinds(find_select_exception_findings(tmp_path, ex)) == ["stale_site"]


@pytest.mark.parametrize("kw", ["data", "params", "content"])
def test_form_keywords_are_findings(tmp_path, kw):
    _write(tmp_path, "svc/main.py", HELPER + f"\ndef s():\n    return client.post(URL, {kw}={{'query': 'x'}})\n")
    f = find_select_exception_findings(tmp_path, _decl())
    assert [(x.kind, x.function) for x in f] == [("query_sent_outside_helper", "s")]


def test_query_sent_outside_helper(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def sneaky():
    return client.post(URL, data={"query": "x"})

def sneaky2():
    return httpx.get(URL, params={"query": "x"})

def positional():
    return client.request("POST", URL, {"query": "x"})

def fine():
    return client.post(URL, data={"other": "x"})
''')
    f = find_select_exception_findings(tmp_path, _decl())
    assert _kinds(f) == ["query_sent_outside_helper"] * 3
    assert {x.function for x in f} == {"sneaky", "sneaky2", "positional"}
    assert all(x.condition == 1 for x in f)


def test_json_body_with_query_is_not_a_finding(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def call_other_agent():
    return client.post(URL, json={"identifier": "i", "query": "q"})
''')
    assert find_select_exception_findings(tmp_path, _decl()) == []


def test_wrapper_with_data_form_is_a_finding(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def probe():
    return _jena_post(ENDPOINT, data={"query": "ASK {}"}, timeout=3)
''')
    f = find_select_exception_findings(tmp_path, _decl())
    assert [(x.kind, x.function) for x in f] == [("query_sent_outside_helper", "probe")]


def test_positional_dict_to_non_send_callee_is_not_a_finding(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def build():
    return make_payload({"query": "x"})
''')
    assert find_select_exception_findings(tmp_path, _decl()) == []


def test_scope_excludes_sibling_prefix_and_other_package(tmp_path):
    _write(tmp_path, "pkg/main.py", HELPER)
    _write(tmp_path, "pkg2/a.py", "def f():\n    return 1\n")
    ex = declare_select_exception("pkg/main.py", "execute_sparql", [SelectSite("pkg2/a.py", "f", "schema")])
    assert find_select_exception_findings(tmp_path, ex, paths=["pkg"]) == []
    assert _kinds(find_select_exception_findings(tmp_path, ex)) == ["stale_site"]


def test_method_helper(tmp_path):
    _write(tmp_path, "svc/o.py", """
class Onto:
    def _sparql(self, q):
        return self._sparql(q) if q is None else client.post(URL, data={"query": q})

    def declared(self):
        return self._sparql("x")

    def undeclared(self):
        return self._sparql("y")
""")
    ex = declare_select_exception("svc/o.py", "Onto._sparql", [SelectSite("svc/o.py", "Onto.declared", "schema")])
    f = find_select_exception_findings(tmp_path, ex)
    assert [(x.kind, x.function) for x in f] == [("undeclared_call", "Onto.undeclared")]


def test_send_in_function_nested_in_helper_is_inside(tmp_path):
    _write(tmp_path, "svc/main.py", """
def execute_sparql(q):
    def _send():
        return client.post(URL, data={"query": q})
    return _send()
""")
    assert find_select_exception_findings(tmp_path, _decl()) == []


def test_module_level_call(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + "\nRESULT = execute_sparql('x')\n")
    f = find_select_exception_findings(tmp_path, _decl())
    assert [(x.kind, x.function) for x in f] == [("undeclared_call", "<module>")]
    assert find_select_exception_findings(tmp_path, _decl("<module>")) == []


def test_overlapping_paths_report_once(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER)
    _write(tmp_path, "pkg/sub/x.py", "def rogue():\n    return execute_sparql('x')\n")
    f = find_select_exception_findings(tmp_path, _decl(), paths=["pkg", "pkg/sub", "pkg/sub/x.py"])
    assert len(f) == 1 and f[0].kind == "undeclared_call"


def test_findings_are_ordered_by_path_then_line(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER)
    _write(tmp_path, "svc/b.py", "def r2():\n    return execute_sparql('x')\n\ndef r3():\n    return execute_sparql('x')\n")
    _write(tmp_path, "svc/a.py", "def r1():\n    return execute_sparql('x')\n")
    f = find_select_exception_findings(tmp_path, _decl())
    assert [(x.path, x.line) for x in f] == [("svc/a.py", 2), ("svc/b.py", 2), ("svc/b.py", 5)]
    # stale findings are produced last; they must still sort by path
    ex = declare_select_exception("svc/main.py", "execute_sparql", [SelectSite("svc/a.py", "gone", "schema")])
    f = find_select_exception_findings(tmp_path, ex)
    assert [(x.path, x.kind) for x in f] == [
        ("svc/a.py", "stale_site"), ("svc/a.py", "undeclared_call"),
        ("svc/b.py", "undeclared_call"), ("svc/b.py", "undeclared_call")]


def test_a_scope_of_the_root_finds_what_no_scope_finds(tmp_path):
    """`paths=["."]` and the absolute root must scan everything, as `paths=None` does. Both map to
    the empty relative path, and that entry must match every file and every declared site; if it
    matched nothing, a scope of the root would scan nothing and go green."""
    _write(tmp_path, "svc/main.py", HELPER)
    _write(tmp_path, "svc/a.py", "def r1():\n    return execute_sparql('x')\n")
    _write(tmp_path, "pkg/b.py", "def r2():\n    return execute_sparql('x')\n")
    ex = declare_select_exception("svc/main.py", "execute_sparql", [SelectSite("pkg/b.py", "gone", "schema")])
    everything = find_select_exception_findings(tmp_path, ex)
    assert _kinds(everything) == ["stale_site", "undeclared_call", "undeclared_call"]
    for scope in (["."], ["./"], [str(tmp_path)], [tmp_path]):
        assert find_select_exception_findings(tmp_path, ex, paths=scope) == everything, scope


def test_non_py_file_in_paths_is_not_scanned(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER)
    _write(tmp_path, "svc/notes.txt", "def rogue():\n    return execute_sparql('x')\n")
    assert find_select_exception_findings(tmp_path, _decl(), paths=["svc/notes.txt"]) == []


def test_paths_entry_outside_root_raises_naming_it(tmp_path):
    root = tmp_path / "root"
    _write(root, "svc/main.py", HELPER)
    outside = str(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="elsewhere"):
        find_select_exception_findings(root, _decl(), paths=[outside])
    with pytest.raises(ValueError, match="outside the scanned root"):
        find_select_exception_findings(root, _decl(), paths=["../elsewhere"])


def test_non_site_joins_collected_value_error():
    with pytest.raises(ValueError) as e:
        declare_select_exception("h.py", "helper", [("a.py", "f", "schema"), SelectSite("b.py", "g", "weird")])
    assert "not a SelectSite" in str(e.value) and "unknown kind" in str(e.value)


def test_exempt_sender(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def ask():
    return client.post(URL, data={"query": "ASK {}"})

def idle():
    return 1
''')
    ex = _decl(exempt_senders=[("svc/main.py", "ask", "ASK poster"), ("svc/main.py", "idle", "does not post")])
    assert find_select_exception_findings(tmp_path, ex) == []


def test_alias_import_seen(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER)
    _write(tmp_path, "svc/other.py", "from svc.main import execute_sparql as run\n\ndef use():\n    return run('x')\n")
    f = find_select_exception_findings(tmp_path, _decl())
    assert [(x.kind, x.function) for x in f] == [("undeclared_call", "use")]


def test_nested_qualname(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def outer():
    def inner():
        return execute_sparql('x')
    return inner

class Cls:
    def meth(self):
        return [execute_sparql(q) for q in ()]
''')
    assert find_select_exception_findings(tmp_path, _decl("outer.inner", "Cls.meth")) == []
    f = find_select_exception_findings(tmp_path, _decl("outer"))
    assert {x.function for x in f if x.kind == "undeclared_call"} == {"outer.inner", "Cls.meth"}


def test_two_calls_one_site(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + "\ndef resolve():\n    execute_sparql('a')\n    return execute_sparql('b')\n")
    assert find_select_exception_findings(tmp_path, _decl("resolve")) == []


def test_paths_limits_scan(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + "\ndef resolve():\n    return execute_sparql('x')\n")
    _write(tmp_path, "svc/other.py", "def rogue():\n    return execute_sparql('x')\n")
    ex = _decl("resolve")
    assert _kinds(find_select_exception_findings(tmp_path, ex)) == ["undeclared_call"]
    assert find_select_exception_findings(tmp_path, ex, paths=["svc/main.py"]) == []
    assert _kinds(find_select_exception_findings(tmp_path, ex, paths=["svc"])) == ["undeclared_call"]


def test_declare_rules():
    S = SelectSite
    def bad(sites, **kw):
        with pytest.raises(ValueError) as e:
            declare_select_exception("h.py", "helper", sites, **kw)
        return str(e.value)
    assert "unknown kind" in bad([S("a.py", "f", "weird")])
    assert "needs a gate" in bad([S("a.py", "f", "gated_instance", identity="person")])
    assert "gate given" in bad([S("a.py", "f", "schema", gate=GOOD)])
    assert "more than once" in bad([S("a.py", "f", "schema"), S("a.py", "f", "ungated_instance")])
    assert "non-blank" in bad([S("", "f", "schema")])
    assert "non-blank" in bad([S("a.py", " ", "schema")])
    assert "helper path and function" in str(pytest.raises(ValueError, declare_select_exception, "", "helper", []).value)
    assert "helper path and function" in str(pytest.raises(ValueError, declare_select_exception, "h.py", " ", []).value)
    assert "helper itself" in bad([S("h.py", "helper", "schema")])
    assert "reason" in bad([], exempt_senders=[("a.py", "f", " ")])
    msg = bad([S("a.py", "f", "weird"), S("a.py", "g", "gated_instance", identity="person")])
    assert "unknown kind" in msg and "needs a gate" in msg
    ok = declare_select_exception("h.py", "helper", iter([S("a.py", "f", "schema")]))
    assert isinstance(ok.sites, tuple)


GOOD = "iagent_mesh.select_exception:declare_select_exception"


def _gated(f="b", **kw):
    kw = {"gate": GOOD, "identity": "person", **kw}
    return SelectSite("a.py", f, "gated_instance", **kw)


def _bad(*sites):
    with pytest.raises(ValueError) as e:
        declare_select_exception("h.py", "helper", sites)
    return str(e.value)


def test_gate_must_be_a_reference():
    assert "not a 'module:function' reference" in _bad(_gated(gate="can_read per declared document"))
    assert "not a 'module:function' reference" in _bad(_gated(gate="iagent.policy.can_read"))
    assert "not a 'module:function' reference" in _bad(_gated(gate="a..b:f"))
    assert "not a 'module:function' reference" in _bad(_gated(gate="a.b:f..g"))
    assert "not a 'module:function' reference" in _bad(_gated(gate="a.b:"))
    ok = declare_select_exception("h.py", "helper", [_gated(gate="iagent.policy:Cls.can_read")])
    assert ok.sites[0].gate == "iagent.policy:Cls.can_read"


def test_identity_rules():
    assert GATE_IDENTITIES == ("person", "declared_delegate")
    m = _bad(_gated(identity="service"))
    assert "service" in m and "does not satisfy condition 3" in m
    assert "identity" in _bad(_gated(identity=""))
    assert "identity given" in _bad(SelectSite("a.py", "f", "schema", identity="person"))
    assert "identity given" in _bad(SelectSite("a.py", "f", "ungated_instance", identity="person"))
    for ident in GATE_IDENTITIES:
        declare_select_exception("h.py", "helper", [_gated(identity=ident)])


@pytest.mark.parametrize("ident", ["agent", "Person", " person", "delegate", "declared-delegate"])
def test_identity_outside_the_two_is_refused(ident):
    # Not only blank and "service": anything but exactly "person" or "declared_delegate".
    m = _bad(_gated(identity=ident))
    assert repr(ident) in m and "must be one of" in m


def test_condition_rules():
    assert "condition given" in _bad(SelectSite("a.py", "f", "ungated_instance", condition="FLAG"))
    assert "condition given" in _bad(SelectSite("a.py", "f", "schema", condition="FLAG"))
    assert "condition must not be blank" in _bad(_gated(condition="  "))
    ok = declare_select_exception("h.py", "helper", [_gated(condition="FLAG")])
    assert ok.sites[0].condition == "FLAG"


def test_all_refusals_are_collected():
    m = _bad(_gated("x", gate="prose here", identity="service"), _gated("y", condition=" "))
    assert "not a 'module:function'" in m and "service" in m and "must not be blank" in m


def test_ungated_instance_sites():
    S = SelectSite
    ex = declare_select_exception("h.py", "h", [
        S("a.py", "a", "schema"), _gated("b"), S("a.py", "c", "ungated_instance"),
        _gated("d", condition="FLAG"), _gated("e", condition="OTHER")])
    names = lambda **kw: [s.function for s in ungated_instance_sites(ex, **kw)]
    assert names() == ["c", "d", "e"]
    assert names(flags_on=["FLAG"]) == ["c", "e"]
    assert names(flags_on={"FLAG", "OTHER"}) == ["c"]
    assert names(flags_on=[]) == ["c", "d", "e"]
    with pytest.raises(ValueError):
        ungated_instance_sites(ex, flags_on="FLAG")


def test_assert_gates_resolve():
    def ex(*gates):
        return declare_select_exception("h.py", "h", [_gated(f"f{i}", gate=g) for i, g in enumerate(gates)])
    assert_gates_resolve(ex(GOOD, "iagent_mesh.select_exception:SelectSite.__init__"))
    assert_gates_resolve(declare_select_exception("h.py", "h", [SelectSite("a.py", "s", "schema")]))
    with pytest.raises(AssertionError, match="module did not import"):
        assert_gates_resolve(ex("no_such_module_xyz:f"))
    with pytest.raises(AssertionError, match="attribute is missing"):
        assert_gates_resolve(ex("iagent_mesh.select_exception:nope"))
    with pytest.raises(AssertionError, match="target is not callable"):
        assert_gates_resolve(ex("iagent_mesh.select_exception:SELECT_SITE_KINDS"))
    with pytest.raises(AssertionError) as e:
        assert_gates_resolve(ex(GOOD, "no_such_module_xyz:f", "iagent_mesh.select_exception:nope",
                                "iagent_mesh.select_exception:SELECT_SITE_KINDS"))
    lines = str(e.value).splitlines()[1:]
    assert len(lines) == 3
    assert lines[0].startswith("a.py::f1: gate 'no_such_module_xyz:f' module did not import")
    assert lines[1] == "a.py::f2: gate 'iagent_mesh.select_exception:nope' attribute is missing"
    assert lines[2].endswith("target is not callable")


def test_gate_with_a_missing_later_dotted_part_is_an_attribute_missing():
    # The first part resolves (SelectSite exists); the second does not.
    ex = declare_select_exception(
        "h.py", "h", [_gated("f", gate="iagent_mesh.select_exception:SelectSite.nope")])
    with pytest.raises(AssertionError) as e:
        assert_gates_resolve(ex)
    assert str(e.value).splitlines()[1:] == [
        "a.py::f: gate 'iagent_mesh.select_exception:SelectSite.nope' attribute is missing"]


def test_gate_module_that_raises_at_import_is_a_module_did_not_import(tmp_path, monkeypatch):
    # A module that exists but raises something other than ImportError while importing.
    (tmp_path / "gate_mod_raises_xyz.py").write_text("raise RuntimeError('boom at import')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "gate_mod_raises_xyz", raising=False)
    ex = declare_select_exception("h.py", "h", [_gated("f", gate="gate_mod_raises_xyz:g")])
    with pytest.raises(AssertionError) as e:
        assert_gates_resolve(ex)
    lines = str(e.value).splitlines()[1:]
    assert lines == ["a.py::f: gate 'gate_mod_raises_xyz:g' module did not import "
                     "(RuntimeError: boom at import)"]


def test_assert_lists_every_finding(tmp_path):
    _write(tmp_path, "svc/main.py", HELPER + '''
def rogue():
    return execute_sparql('x')

def sneaky():
    return client.post(URL, data={"query": "x"})
''')
    with pytest.raises(AssertionError) as e:
        assert_select_exception_holds(tmp_path, _decl("gone"))
    lines = str(e.value).splitlines()[1:]
    assert len(lines) == 3
    assert any("[condition 2 undeclared_call]" in l and l.startswith("svc/main.py:") for l in lines)
    assert any("[condition 1 query_sent_outside_helper]" in l for l in lines)
    assert any("[condition 2 stale_site]" in l for l in lines)


NEIGHBOUR = Path(os.environ.get("INVINCIBLE_AGENT_ROOT", Path(__file__).resolve().parents[2] / "invincible-agent"))
MAIN = "agent_fleet/ontology_service/main.py"


@pytest.mark.skipif(not (NEIGHBOUR / MAIN).is_file(), reason="invincible-agent not present")
def test_invincible_agent_ontology_service_declaration():
    S = SelectSite
    sites = [S(MAIN, f, "schema") for f in (
        "_get_active_ontology_classes", "_check_jena_populated", "resolve", "classify_legacy_table", "classes")]
    sites += [
        S(MAIN, "_filter_sustainment_candidates", "gated_instance",
          gate="agent_fleet.ontology_service.notice_parts:visible_notice_ids", identity="person"),
        S(MAIN, "resolve_instance", "gated_instance",
          gate="agent_fleet.ontology_service.main:_filter_sustainment_candidates", identity="person"),
        S(MAIN, "declared_query_route", "gated_instance",
          gate="agent_fleet.ontology_service.main:_directory_check", identity="person",
          condition="ENABLE_AGENTIC_AUTH", note="can_read per declared document"),
        S(MAIN, "_match_docs_subject", "ungated_instance", note="gated on the /resolve path, not on /fill_slots"),
        S(MAIN, "instances_by_property", "ungated_instance"),
        S(MAIN, "page_for_subject_route", "ungated_instance"),
    ]
    exempt = [
        (MAIN, "_run_construct_turtle", "CONSTRUCT poster, to be replaced by MeshOntology.construct"),
        (MAIN, "_run_ask", "ASK poster, to be replaced by MeshOntology.ask"),
        (MAIN, "_jena_answers", "readiness ASK probe; deliberately not through execute_sparql"),
    ]
    ex = declare_select_exception(MAIN, "execute_sparql", sites, exempt_senders=exempt)
    assert find_select_exception_findings(NEIGHBOUR, ex, paths=[MAIN]) == []
    # The SDK cannot import invincible-agent, so check each gate reference statically: the
    # module's file exists and defines the function at top level. A wrong reference goes red here.
    for site in ex.sites:
        if site.kind != "gated_instance":
            continue
        module, function = site.gate.split(":")
        src = NEIGHBOUR / (module.replace(".", "/") + ".py")
        assert src.is_file(), f"{site.function}: gate module {module} has no file {src}"
        top = {n.name for n in ast.parse(src.read_text()).body
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assert function in top, f"{site.function}: gate {site.gate} is not defined in {src}"
