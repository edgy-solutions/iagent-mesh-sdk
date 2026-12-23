"""A ratchet on raw Cypher reads, for a package converting them onto the SDK's graph-read operations.

The consuming repo's CI declares the raw-read sites NOT YET CONVERTED (`remaining`) and the
adapter modules whose raw reads are the adapter's own (`adapters`, exempt). The check fails when
a read appears outside both (`new_raw_read`) and when a listed site no longer holds a read
(`converted_still_listed`), so the list only shrinks. `survey_cypher_reads` writes the first list.

Pure `ast`: the scanned package is parsed, never imported or executed. File discovery reuses
`sdk_adoption._iter_py_files` and its skip list.

A "Cypher read" is a string the parser sees (a str constant, an f-string with each `{...}`
replaced by a placeholder, or a `+` chain with at least one literal piece, or made only of names that all resolve) that matches `MATCH (` and
`RETURN` case-insensitively and contains none of CREATE, MERGE, SET, DELETE, DETACH, REMOVE in
UPPER case (so the words "set" and "delete" in prose do not hide a read). Docstrings are never
queries. Several reads in one function are one site, at the line of the first, and the site
carries a count of its read strings. A read assigned at module or class level to a single name
(`NAME = "MATCH ..."`, or annotated) is its own site, named `NAME` or `Cls.NAME`; any other
module-level read is `<module>`, and any other class-level one is the class's qualname. The ratchet
fails when a site holds more reads than declared or fewer.

WHAT IS RESOLVED: a `Name` in a `+` chain or an f-string `{NAME}` is replaced by the text of a
module-level `NAME = <string expression>` in the SAME file (a plain assignment to one name, or an
annotated one; the last such assignment wins). Resolution is recursive, so a constant built from
other constants resolves too; a cycle, or a chain deeper than 10, stops and the name keeps the
placeholder. A zero-argument str method called on a resolved name (`strip`, `lstrip`, `rstrip`,
`upper`, `lower`) is applied to its text, so `_RETURN.rstrip()` resolves; no other call does.
A bare name is never a read by itself, but a `+` chain of names with no literal (`_M + _R`)
is a string expression when every name resolves, and counts like any other; a chain naming an
unresolvable name is not counted. COUNTING: a read is counted once per string expression, at
the site that holds the expression. A constant that is only a fragment (`_RETURN = "RETURN ..."`,
`_MATCH_FILTER = "MATCH (n) WHERE ..."`) is not a read and does not become a site because a read
uses it. A constant that is a full read is a site of its own, and is counted again, at the
reader's site, in each other read string that uses it.

WHAT THIS CANNOT SEE: a query loaded from a file (`.cypher`, a resource, a database row), or built
by a helper in another function, is invisible at its call site. A query built by a helper is
counted at the helper, not at its callers, and a query only ever read from a file is not counted
at all. A constant defined in another file, a class attribute or a function local is not
resolved: a name that cannot be resolved stays a placeholder, so a query whose MATCH or RETURN
sits only in such a name is not seen.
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

_MATCH = re.compile(r"\bMATCH(?:\s*|\s+\w+\s*=\s*)\(", re.IGNORECASE)
_RETURN = re.compile(r"\bRETURN\b", re.IGNORECASE)
_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE)\b")  # case-sensitive on purpose
_PLACEHOLDER = "?"
_MAX_DEPTH = 10
_STR_METHODS = frozenset({"strip", "lstrip", "rstrip", "upper", "lower"})


@dataclass(frozen=True)
class CypherReadSite:
    path: str  # posix, relative to the scanned root
    function: str  # dotted qualname or "<module>"
    note: str = ""
    reads: int = 1  # how many read strings the site holds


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


def _is_absolute(norm: str) -> bool:
    return norm.startswith("/") or bool(re.match(r"^[A-Za-z]:", norm))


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
        if _is_absolute(norm):
            problems.append(f"absolute adapter path: {a!r}")
            continue
        clean_adapters.append(norm)
    seen: set[tuple[str, str]] = set()
    for s in remaining:
        if not isinstance(s, CypherReadSite):
            problems.append(f"remaining entry is not a CypherReadSite: {s!r}")
            continue
        if isinstance(s.reads, bool) or not isinstance(s.reads, int) or s.reads < 1:
            problems.append(f"reads must be an int of at least 1: {s.path} {s.function} has {s.reads!r}")
        if not s.path.strip() or not s.function.strip():
            problems.append(f"blank path or function: {s!r}")
            continue
        key = (_norm(s.path), s.function)
        if _is_absolute(key[0]):
            problems.append(f"absolute remaining path: {s.path!r}")
            continue
        if key in seen:
            problems.append(f"duplicate site: {key[0]} {key[1]}")
        seen.add(key)
        for a in clean_adapters:
            if _inside(key[0], a):
                problems.append(f"remaining site {key[0]} {key[1]} lies inside adapter {a}")
    if problems:
        raise ValueError("; ".join(problems))
    return CypherReadRatchet(adapters=tuple(clean_adapters), remaining=remaining)


def _constants(tree: ast.Module) -> dict[str, ast.expr]:
    """Module-level `NAME = <expr>` and `NAME: T = <expr>`; the last assignment of a name wins."""
    out: dict[str, ast.expr] = {}
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            out[stmt.targets[0].id] = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value:
            out[stmt.target.id] = stmt.value
    return out


def _text(node: ast.AST, consts: dict, stack: tuple = ()) -> str | None:
    """The text of a string expression, with same-file constants resolved; None if not one."""
    if len(stack) > _MAX_DEPTH:
        return None
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        if node.id in stack or node.id not in consts:
            return None
        return _text(consts[node.id], consts, stack + (node.id,))
    if (
        isinstance(node, ast.Call)
        and not node.args
        and not node.keywords
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _STR_METHODS
        and isinstance(node.func.value, ast.Name)
    ):
        inner = _text(node.func.value, consts, stack)
        return None if inner is None else getattr(inner, node.func.attr)()
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                inner = _text(v.value, consts, stack)
                parts.append(_PLACEHOLDER if inner is None else inner)
            else:
                parts.append(_PLACEHOLDER)
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left, consts, stack), _text(node.right, consts, stack)
        if left is None and right is None:
            return None
        # A leaf that is not a string, beside one that is, is an interpolated value.
        return (_PLACEHOLDER if left is None else left) + (_PLACEHOLDER if right is None else right)
    return None


def _has_literal(node: ast.AST) -> bool:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _has_literal(node.left) or _has_literal(node.right)
    return isinstance(node, ast.JoinedStr) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def _leaves(node: ast.AST) -> list[ast.AST]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _leaves(node.left) + _leaves(node.right)
    return [node]


def _names_only_chain(node: ast.AST, consts: dict) -> bool:
    """A `+` chain with no literal whose every piece is a name (or a str method on one) that
    resolves to a string: `_MATCH + _RETURN`. A piece that does not resolve disqualifies it."""
    return all(
        isinstance(leaf, (ast.Name, ast.Call)) and _text(leaf, consts) is not None
        for leaf in _leaves(node)
    )


def _string_of(node: ast.AST, consts: dict) -> str | None:
    """The text of a string expression a read can be, or None. A bare name or call is not one."""
    if isinstance(node, (ast.Constant, ast.JoinedStr)):
        return _text(node, consts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        if _has_literal(node) or _names_only_chain(node, consts):
            return _text(node, consts)
    return None


def _is_read(text: str) -> bool:
    return bool(_MATCH.search(text) and _RETURN.search(text) and not _WRITE.search(text))


def _scan_source(source: str) -> list[tuple[str, int, str, int]]:
    """(site, line, first query, read count) for each site, in source order."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    consts = _constants(tree)
    first: dict[str, tuple[int, str]] = {}
    counts: dict[str, int] = {}

    def visit_body(body: list[ast.stmt], scope: str, func_scope: str, in_def: bool) -> None:
        for i, stmt in enumerate(body):
            if (
                i == 0
                and isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            ):
                continue  # docstring
            visit(stmt, scope, func_scope, in_def)

    def visit(node: ast.AST, scope: str, func_scope: str, in_def: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = f"{scope}.{node.name}" if scope else node.name
            for dec in getattr(node, "decorator_list", []):
                visit(dec, scope, func_scope, in_def)
            if isinstance(node, ast.ClassDef):
                for b in node.bases:
                    visit(b, scope, func_scope, in_def)
                visit_body(node.body, name, name, in_def)
            else:
                args = node.args
                for d in [*args.defaults, *[x for x in args.kw_defaults if x is not None]]:
                    visit(d, scope, func_scope, in_def)
                visit_body(node.body, name, name, True)
            return
        if not in_def and (
            (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            )
            or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name))
        ):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            site = f"{scope}.{target.id}" if scope else target.id
            if node.value is not None:
                visit(node.value, scope, site, in_def)
            return
        text = _string_of(node, consts)
        if text is not None:
            if _is_read(text):
                counts[func_scope] = counts.get(func_scope, 0) + 1
                first.setdefault(func_scope, (node.lineno, text))
            return
        for child in ast.iter_child_nodes(node):
            visit(child, scope, func_scope, in_def)

    visit_body(tree.body, "", "<module>", False)
    return sorted(
        ((f, ln, q, counts[f]) for f, (ln, q) in first.items()), key=lambda t: (t[1], t[0])
    )


def _selected_files(root: Path, paths) -> list[tuple[str, Path]]:
    scopes = None if paths is None else [_norm(p) for p in paths]
    out = []
    for f in _iter_py_files(root):
        rel = f.relative_to(root).as_posix()
        if scopes is None or any(_inside(rel, s) for s in scopes):
            out.append((rel, f))
    return out


def _scan_root(root, paths, adapters):
    """[(path, site, line, query, reads)] for every site outside adapters."""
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
        for func, line, query, n in _scan_source(source):
            found.append((rel, func, line, query, n))
    return found


def survey_cypher_reads(root, *, paths=None, adapters=()) -> list[CypherReadSite]:
    """Every read site outside `adapters`, sorted: the way to write a first `remaining` list."""
    return sorted(
        {CypherReadSite(rel, func, reads=n) for rel, func, _l, _q, n in _scan_root(root, paths, adapters)},
        key=lambda s: (s.path, s.function),
    )


def find_cypher_read_ratchet_findings(root, ratchet, *, paths=None) -> list[CypherReadFinding]:
    found = _scan_root(root, paths, ratchet.adapters)
    listed = {(_norm(s.path), s.function): s.reads for s in ratchet.remaining}
    scopes = None if paths is None else [_norm(p) for p in paths]
    findings: list[CypherReadFinding] = []
    present: set[tuple[str, str]] = set()
    for rel, func, line, query, n in found:
        present.add((rel, func))
        declared = listed.get((rel, func))
        if declared is None:
            findings.append(
                CypherReadFinding("new_raw_read", rel, line, func, " ".join(query.split())[:80])
            )
        elif n > declared:
            findings.append(
                CypherReadFinding(
                    "new_raw_read", rel, line, func, f"{func}: {declared} declared, {n} found"
                )
            )
        elif n < declared:
            findings.append(
                CypherReadFinding(
                    "converted_still_listed",
                    rel,
                    0,
                    func,
                    f"{func}: {declared} declared, {n} found; lower reads to {n}",
                )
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
