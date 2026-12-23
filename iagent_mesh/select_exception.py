"""SPARQL SELECT exception declaration and checker.

The architect ruled (2026-12-18) that the ontology service's SPARQL SELECTs are a declared
exception to adopting `MeshOntology`, under three conditions:
  1. every SELECT goes through one helper (`execute_sparql`), to the query endpoint only;
  2. the exception lists each site by name;
  3. no SELECT returns instance data without a person gate.
This module lets another repo's CI state the exception as data (`declare_select_exception`)
and check conditions 1 and 2 against its source (`find_select_exception_findings`,
`assert_select_exception_holds`). Condition 3 is DECLARED, not judged: each site records its
class and, for a gated instance read, the gate's name. The checker never decides whether a
gate is sound; `ungated_instance_sites` only lists what the declaration says is not covered.

Like `sdk_adoption`, files are parsed with `ast` and never imported or executed.

What this CANNOT see (condition 1): a query form built in a variable and passed by name, e.g.
`form = {"query": q}; client.post(url, data=form)`. Only a dict LITERAL with a string-constant
"query" key, written at the call, is recognised. Calls through an alias of the HTTP method
(`send = client.post`) are not recognised either. A helper call is recognised by the callee's
name (or a local import alias of it), not by resolving where it came from.

Scope with `paths=`: only files under those paths are scanned, and a declared site is judged
stale only when its own path is inside that scope.

"To the query endpoint only" (condition 1) is checked only as far as "every SELECT goes
through the helper". The checker does not read which URL the helper posts to.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from iagent_mesh.sdk_adoption import _iter_py_files

SELECT_SITE_KINDS = ("schema", "gated_instance", "ungated_instance")

_SEND_NAMES = frozenset({"post", "get", "put", "patch", "request"})
_FORM_KEYWORDS = frozenset({"data", "params", "content"})


@dataclass(frozen=True)
class SelectSite:
    path: str
    function: str
    kind: str
    gate: str = ""
    note: str = ""


@dataclass(frozen=True)
class SelectException:
    helper_path: str
    helper_function: str
    sites: tuple[SelectSite, ...]
    exempt_senders: tuple[tuple[str, str, str], ...] = ()


def declare_select_exception(helper_path, helper_function, sites, *, exempt_senders=()) -> SelectException:
    """Build a validated `SelectException`; raise ValueError listing every problem.

    Every site needs a kind from `SELECT_SITE_KINDS`; a `gated_instance` site must name its gate
    and no other kind may carry one. Paths and functions must be non-blank, a (path, function)
    may be declared once, a site may not be the helper itself, and each exempt sender needs a
    non-blank reason. `sites` may be any iterable; it is stored as a tuple.
    """
    sites = tuple(sites)
    exempt = tuple(tuple(e) for e in exempt_senders)
    problems: list[str] = []
    for s in sites:
        if not isinstance(s, SelectSite):
            problems.append(f"site {s!r}: not a SelectSite")
    sites_ok = tuple(s for s in sites if isinstance(s, SelectSite))
    if not str(helper_path).strip() or not str(helper_function).strip():
        problems.append("helper path and function must be non-blank")
    seen: set[tuple[str, str]] = set()
    for s in sites_ok:
        if not s.path.strip() or not s.function.strip():
            problems.append(f"site {(s.path, s.function)!r}: path and function must be non-blank")
        if s.kind not in SELECT_SITE_KINDS:
            problems.append(f"site {s.path}::{s.function}: unknown kind {s.kind!r}")
        elif s.kind == "gated_instance" and not s.gate.strip():
            problems.append(f"site {s.path}::{s.function}: gated_instance needs a gate")
        elif s.kind != "gated_instance" and s.gate:
            problems.append(f"site {s.path}::{s.function}: gate given but kind is {s.kind!r}")
        key = (s.path, s.function)
        if key in seen:
            problems.append(f"site {s.path}::{s.function}: declared more than once")
        seen.add(key)
        if s.path == helper_path and s.function == helper_function:
            problems.append(f"site {s.path}::{s.function}: is the helper itself")
    for e in exempt:
        if len(e) != 3 or not str(e[2]).strip():
            problems.append(f"exempt sender {e!r}: needs (path, function, non-blank reason)")
    if problems:
        raise ValueError("invalid SELECT exception: " + "; ".join(problems))
    return SelectException(helper_path, helper_function, sites, exempt)


@dataclass(frozen=True)
class SelectExceptionFinding:
    condition: int
    kind: str  # query_sent_outside_helper | undeclared_call | stale_site | helper_missing
    path: str
    line: int
    function: str
    detail: str


def _callee_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_query_form(node: ast.expr) -> bool:
    return isinstance(node, ast.Dict) and any(
        isinstance(k, ast.Constant) and k.value == "query" for k in node.keys
    )


def _sends_query_form(call: ast.Call, callee: str | None) -> bool:
    # A data=/params=/content= dict literal with a "query" key counts for ANY callee (wrappers
    # included); a positional one only when the callee is a plain send. JSON bodies never count:
    # the SPARQL protocol sends a query as a form or as GET params, not as JSON.
    if any(kw.arg in _FORM_KEYWORDS and _is_query_form(kw.value) for kw in call.keywords):
        return True
    return callee in _SEND_NAMES and any(_is_query_form(a) for a in call.args)


def _aliases(tree: ast.AST, name: str) -> set[str]:
    out = {name}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                if a.asname and a.name.split(".")[-1] == name:
                    out.add(a.asname)
    return out


def _walk(tree: ast.AST):
    """Yield (qualname, node) for every Call and every def/class qualname."""
    def visit(node, stack):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                new = stack + [child.name]
                yield ("def", ".".join(new), child)
                yield from visit(child, new)
            else:
                if isinstance(child, ast.Call):
                    yield ("call", ".".join(stack) or "<module>", child)
                yield from visit(child, stack)
    yield from visit(tree, [])


def _scan_files(root: Path, paths):
    if paths is None:
        for f in _iter_py_files(root):
            yield f
        return
    seen: set[Path] = set()
    for p in paths:
        target = root / p
        if target.is_dir():
            for f in _iter_py_files(target):
                if f not in seen:
                    seen.add(f)
                    yield f
        elif target.is_file() and target.suffix == ".py" and target not in seen:
            seen.add(target)
            yield target


def _normalise_paths(root: Path, paths) -> list[str]:
    """Return `paths` as posix paths relative to `root`; raise ValueError naming a bad entry."""
    out = []
    base = root.resolve()
    for entry in paths:
        try:
            out.append((root / entry).resolve().relative_to(base).as_posix())
        except ValueError:
            raise ValueError(f"paths entry {str(entry)!r} is outside the scanned root {str(root)!r}") from None
    return [("" if p == "." else p) for p in out]


def _in_scope(site_path: str, paths) -> bool:
    if paths is None:
        return True
    for p in paths:
        p = p.rstrip("/")
        if p == "" or site_path == p or site_path.startswith(p + "/"):
            return True
    return False


def _parse(path: Path):
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError, ValueError):
        return None


def find_select_exception_findings(root, exception, *, paths=None) -> list[SelectExceptionFinding]:
    """Check conditions 1 and 2 of `exception` against the source under `root`.

    Returns `SelectExceptionFinding`s sorted by (path, line, kind): `helper_missing` and
    `query_sent_outside_helper` for condition 1, `undeclared_call` and `stale_site` for
    condition 2. `paths` limits the scan to files or directories under `root`. Condition 3 is
    never judged here. "To the query endpoint only" is checked only as far as "every SELECT goes
    through the helper": the URL the helper posts to is not read.

    What the heuristic does not see: a query form built by `data=dict(query=q)` or in a variable
    passed by name, a query placed in the URL string, a JSON body (deliberately not counted),
    and SPARQLWrapper or any client that hides the send. A `paths` entry outside `root` raises
    ValueError; only `.py` files are scanned.
    """
    root = Path(root)
    paths = None if paths is None else _normalise_paths(root, paths)
    findings: list[SelectExceptionFinding] = []
    helper_last = exception.helper_function.split(".")[-1]
    declared = {(s.path, s.function) for s in exception.sites}
    exempt = {(p, f) for p, f, _ in exception.exempt_senders}
    called: set[tuple[str, str]] = set()

    helper_file = root / exception.helper_path
    helper_tree = _parse(helper_file) if helper_file.is_file() else None
    if helper_tree is None or not any(
        kind == "def" and q == exception.helper_function for kind, q, _ in _walk(helper_tree)
    ):
        findings.append(SelectExceptionFinding(
            1, "helper_missing", exception.helper_path, 0, exception.helper_function,
            f"helper {exception.helper_function!r} not found in {exception.helper_path}",
        ))

    for f in _scan_files(root, paths):
        rel = f.relative_to(root).as_posix()
        tree = _parse(f)
        if tree is None:
            continue
        names = _aliases(tree, helper_last)
        for kind, qual, node in _walk(tree):
            if kind != "call":
                continue
            in_helper = rel == exception.helper_path and (
                qual == exception.helper_function or qual.startswith(exception.helper_function + ".")
            )
            callee = _callee_name(node.func)
            if callee in names:
                if in_helper:
                    continue
                called.add((rel, qual))
                if (rel, qual) not in declared:
                    findings.append(SelectExceptionFinding(
                        2, "undeclared_call", rel, node.lineno, qual,
                        f"{helper_last} called from undeclared site {qual!r}",
                    ))
            elif not in_helper and (rel, qual) not in exempt and _sends_query_form(node, callee):
                findings.append(SelectExceptionFinding(
                    1, "query_sent_outside_helper", rel, node.lineno, qual,
                    f"{callee}() sends a 'query' form outside {helper_last}",
                ))

    for s in exception.sites:
        if _in_scope(s.path, paths) and (s.path, s.function) not in called:
            findings.append(SelectExceptionFinding(
                2, "stale_site", s.path, 0, s.function,
                f"declared site {s.function!r} makes no {helper_last} call",
            ))

    return sorted(findings, key=lambda x: (x.path, x.line, x.kind))


def assert_select_exception_holds(root, exception, *, paths=None) -> None:
    """Raise AssertionError listing every finding, one per line as
    "path:line: [condition N kind] detail"; return None when there are none. Same scope and
    limits as `find_select_exception_findings`, including that the helper's URL is not read.
    """
    findings = find_select_exception_findings(root, exception, paths=paths)
    if findings:
        lines = [f"{f.path}:{f.line}: [condition {f.condition} {f.kind}] {f.detail}" for f in findings]
        raise AssertionError("SELECT exception does not hold:\n" + "\n".join(lines))


def ungated_instance_sites(exception) -> tuple[SelectSite, ...]:
    """Return the sites the declaration names as `ungated_instance`, i.e. the ones condition 3
    does not cover. This reads the declaration only; it never inspects source or judges a gate.
    """
    return tuple(s for s in exception.sites if s.kind == "ungated_instance")
