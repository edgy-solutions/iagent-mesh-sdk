"""A ratchet on raw Cypher reads, for a package converting them onto the SDK's graph-read operations.

The consuming repo's CI declares the raw-read sites NOT YET CONVERTED (`remaining`) and the
adapter modules whose raw reads are the adapter's own (`adapters`, exempt). The check fails when
a read appears outside both (`new_raw_read`) and when a listed site no longer holds a read
(`converted_still_listed`), so the list only shrinks. `survey_cypher_reads` writes the first list.

Pure `ast`: the scanned package is parsed, never imported or executed. File discovery reuses
`sdk_adoption._iter_py_files` and its skip list.

A "Cypher read" is a string the parser sees in a function body (a str constant, an f-string with
each `{...}` replaced by a placeholder, or a `+` chain of those) that matches `MATCH (` and
`RETURN` case-insensitively and contains none of CREATE, MERGE, SET, DELETE, DETACH, REMOVE in
UPPER case (so the words "set" and "delete" in prose do not hide a read). Docstrings are never
queries. Several reads in one function are one site, at the line of the first.

WHAT THIS CANNOT SEE: a query loaded from a file (`.cypher`, a resource, a database row), or built
by a helper in another function, is invisible at its call site. A query built by a helper is
counted at the helper, not at its callers, and a query only ever read from a file is not counted
at all.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from iagent_mesh.sdk_adoption import _iter_py_files

__all__ = [
    "CypherReadSite",
    "CypherReadRatchet",
    "CypherReadFinding",
    "declare_cypher_read_ratchet",
    "survey_cypher_reads",
    "find_cypher_read_ratchet_findings",
    "assert_cypher_read_ratchet_holds",
]

_MATCH = re.compile(r"\bMATCH\s*\(", re.IGNORECASE)
_RETURN = re.compile(r"\bRETURN\b", re.IGNORECASE)
_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE)\b")  # case-sensitive on purpose
_PLACEHOLDER = "?"


@dataclass(frozen=True)
class CypherReadSite:
    path: str  # posix, relative to the scanned root
    function: str  # dotted qualname or "<module>"
    note: str = ""


@dataclass(frozen=True)
class CypherReadRatchet:
    adapters: tuple[str, ...]  # relative files or directories whose raw reads are exempt
    remaining: tuple[CypherReadSite, ...]


@dataclass(frozen=True)
class CypherReadFinding:
    kind: str  # "new_raw_read" | "converted_still_listed"
    path: str
    line: int  # 0 for converted_still_listed
    function: str
    detail: str


def _inside(path: str, base: str) -> bool:
    base = base.rstrip("/")
    return path == base or path.startswith(base + "/")


def _norm(p: str) -> str:
    return PurePosixPath(str(p).replace("\\", "/")).as_posix().rstrip("/")


def declare_cypher_read_ratchet(adapters, remaining) -> CypherReadRatchet:
    """Build a ratchet, raising one ValueError that lists every problem found."""
    adapters = tuple(adapters)
    remaining = tuple(remaining)
    problems: list[str] = []
    clean_adapters: list[str] = []
    for a in adapters:
        if not isinstance(a, str) or not a.strip():
            problems.append("blank adapter path")
            continue
        norm = _norm(a.strip())
        if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
            problems.append(f"absolute adapter path: {a!r}")
            continue
        clean_adapters.append(norm)
    seen: set[tuple[str, str]] = set()
    for s in remaining:
        if not s.path.strip() or not s.function.strip():
            problems.append(f"blank path or function: {s!r}")
            continue
        key = (_norm(s.path), s.function)
        if key in seen:
            problems.append(f"duplicate site: {key[0]} {key[1]}")
        seen.add(key)
        for a in clean_adapters:
            if _inside(key[0], a):
                problems.append(f"remaining site {key[0]} {key[1]} lies inside adapter {a}")
    if problems:
        raise ValueError("; ".join(problems))
    return CypherReadRatchet(adapters=tuple(clean_adapters), remaining=remaining)


def _string_of(node: ast.AST) -> str | None:
    """The text of a string expression, or None when `node` is not one."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(
            v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else _PLACEHOLDER
            for v in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _string_of(node.left), _string_of(node.right)
        if left is None and right is None:
            return None
        # A non-string leaf beside a string leaf is an interpolated value.
        return (_PLACEHOLDER if left is None else left) + (_PLACEHOLDER if right is None else right)
    return None


def _is_read(text: str) -> bool:
    return bool(_MATCH.search(text) and _RETURN.search(text) and not _WRITE.search(text))


def _scan_source(source: str) -> list[tuple[str, int, str]]:
    """(function, line, query) for the first read of each function, in source order."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    first: dict[str, tuple[int, str]] = {}

    def visit_body(body: list[ast.stmt], scope: str, func_scope: str) -> None:
        for i, stmt in enumerate(body):
            if (
                i == 0
                and isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            ):
                continue  # docstring
            visit(stmt, scope, func_scope)

    def visit(node: ast.AST, scope: str, func_scope: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = f"{scope}.{node.name}" if scope else node.name
            for dec in getattr(node, "decorator_list", []):
                visit(dec, scope, func_scope)
            if isinstance(node, ast.ClassDef):
                for b in node.bases:
                    visit(b, scope, func_scope)
                visit_body(node.body, name, name)
            else:
                args = node.args
                for d in [*args.defaults, *[x for x in args.kw_defaults if x is not None]]:
                    visit(d, scope, func_scope)
                visit_body(node.body, name, name)
            return
        text = _string_of(node)
        if text is not None:
            if _is_read(text) and func_scope not in first:
                first[func_scope] = (node.lineno, text)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, scope, func_scope)

    visit_body(tree.body, "", "<module>")
    return sorted(((f, ln, q) for f, (ln, q) in first.items()), key=lambda t: (t[1], t[0]))


def _selected_files(root: Path, paths) -> list[tuple[str, Path]]:
    scopes = None if paths is None else [_norm(p) for p in paths]
    out = []
    for f in _iter_py_files(root):
        rel = f.relative_to(root).as_posix()
        if scopes is None or any(_inside(rel, s) for s in scopes):
            out.append((rel, f))
    return out


def _scan_root(root, paths, adapters):
    """[(path, function, line, query)] for every read outside adapters."""
    root = Path(root)
    adapters = tuple(_norm(a) for a in adapters)
    found = []
    for rel, f in _selected_files(root, paths):
        if any(_inside(rel, a) for a in adapters):
            continue
        try:
            source = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for func, line, query in _scan_source(source):
            found.append((rel, func, line, query))
    return found


def survey_cypher_reads(root, *, paths=None, adapters=()) -> list[CypherReadSite]:
    """Every read site outside `adapters`, sorted: the way to write a first `remaining` list."""
    return sorted(
        {CypherReadSite(rel, func) for rel, func, _l, _q in _scan_root(root, paths, adapters)},
        key=lambda s: (s.path, s.function),
    )


def find_cypher_read_ratchet_findings(root, ratchet, *, paths=None) -> list[CypherReadFinding]:
    found = _scan_root(root, paths, ratchet.adapters)
    listed = {(_norm(s.path), s.function) for s in ratchet.remaining}
    scopes = None if paths is None else [_norm(p) for p in paths]
    findings: list[CypherReadFinding] = []
    present: set[tuple[str, str]] = set()
    for rel, func, line, query in found:
        present.add((rel, func))
        if (rel, func) not in listed:
            findings.append(
                CypherReadFinding("new_raw_read", rel, line, func, " ".join(query.split())[:80])
            )
    for path, func in sorted(listed):
        if scopes is not None and not any(_inside(path, s) for s in scopes):
            continue
        if (path, func) not in present:
            findings.append(
                CypherReadFinding(
                    "converted_still_listed",
                    path,
                    0,
                    func,
                    f"{func} is listed as remaining but holds no raw read; remove it from the list",
                )
            )
    return sorted(findings, key=lambda f: (f.path, f.line, f.kind))


def assert_cypher_read_ratchet_holds(root, ratchet, *, paths=None) -> None:
    findings = find_cypher_read_ratchet_findings(root, ratchet, paths=paths)
    if findings:
        raise AssertionError(
            "\n".join(f"{f.path}:{f.line}: [{f.kind}] {f.detail}" for f in findings)
        )
