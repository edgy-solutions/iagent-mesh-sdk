# iagent-mesh-sdk — project memory

## What this is

The `iagent_mesh` SDK core library plus the Data-Driven DevEx Hub for the iagent Mesh
platform: universal contracts (`MeshGraph` / `MeshOntology` / `MeshVectors`, `MeshResult`),
an infrastructure wrapper, a conformance suite, and scaffolding templates for domain nodes.
Current version: `version` in `pyproject.toml`; last release: `git tag --sort=-v:refname | head -1`.

## Repos

- **Primary:** `~/git/iagent-mesh-sdk` (this repo; main = `master`, work on `lane/ca-*` branches
  in the main checkout, no worktrees)
- **Neighbours, read-only from here:** `~/git/invincible-agent` (`src/iagent/`, `agent_fleet/`,
  `helm/`) and `~/git/dag-tools`. Some tests read them and SKIP when they are absent, as in CI.
  Allowed: `git fetch` and `git pull --ff-only` on their `master`. Nothing else: no edit, commit,
  stash or branch switch. If one is dirty or not on `master`, stop and report.
- **Lane packets:** `~/packets/lanes/<lane>/`, outside every repo (see Handoff below).

Only ~108 tracked files. The whole repo is small; the hazards are all untracked.

## Key directories and files

- `iagent_mesh/` — the library (21 files). Largest: `core.py` 639, `interfaces.py` 585,
  `graph_manifest.py` 537, `transport_auth.py` 526.
- `iagent_mesh/interfaces.py` — substrate interface surface; `docs/interfaces.md` (658) is its spec.
- `iagent_mesh/rows.py` — `reachable_for`, SOURCE_LEDGER vocabulary.
- `iagent_mesh/graph_manifest.py` — `SlotDecl`, `narrowed_by`.
- `tests/` — 36 files, pytest. Largest: `test_interfaces.py` 523, `test_core.py` 500.
- `templates/` — 5 scaffold templates (`01_pure_math`, `02_instructor_polars`, `03_baml_pandas`,
  `legacy_adapter`, `smolagents_subswarm`); force-included into the wheel by hatch.
- `mcp_server/`, `app.py` — the hub's server surface.
- `docs/architecture_manifesto.md`, `docs/interfaces.md`, `docs/jupyter_guide.md`.
- `docs/outbound/` — patches aimed at OTHER repos, not applied here.
- `scripts/scaffold.sh`, `scripts/sandbox/` (k8s yaml + minio writer).
- `sessions/` — gitignored; the old home of handoffs and packets, absent from a fresh clone.
- `schemas/`, `llms.txt`, `agents.md`, `.cursorrules`, `.cursorignore`.

## Run / test / build

    uv pip install -e ".[dev]"      # dev extra self-references [server]; do not duplicate bounds
    uv run --extra dev python -m pytest -q    # what CI runs; pytest.ini: asyncio_mode = auto
    uv build                        # sdist + wheel, both (PyPI wants both)
    uvx twine check dist/*
    bash scripts/scaffold.sh        # new domain-node template

CI: `.github/workflows/build-package.yml`.

Use `uv run`; a bare `python` may not be on PATH. `uv run` rewrites `uv.lock` when it disagrees
with `pyproject.toml`, so **a version bump or dependency change commits `uv lock`'s result in the
same PR**. `uv lock --check` says whether it is current.

## Never read (context hazards) — inspect cheaply instead

- `uv.lock` (2855 lines) — **never read**. `grep -n '^name = ' uv.lock | wc -l`, or grep one package.
- `dist/` — build output, gitignored. `ls -1 dist/`. Never read a wheel or tarball. Two
  tests in `test_packaging.py` check whatever wheel is there and skip if there is none, so an old
  wheel makes them pass without checking current code: clear `dist/` and `uv build` first.
- `__pycache__/`, `iagent_mesh/__pycache__/`, `mcp_server/__pycache__/`, `tests/__pycache__/`,
  `.pytest_cache/`, `.venv/`, `.coverage` — all gitignored, never read.
- `docs/outbound/*.patch` — diffs for other repos. `git apply --stat` or `grep '^+++'`, never cat.
- Long result logs at the root: `ENGINE_W_AND_DATAHUB_RESULTS.md` (508),
  `BACKEND_COVERAGE_RESULTS.md`, `STRIX_HALO_OLLAMA_DIAGNOSTICS.md` (351) — grep by heading
  (`grep -n '^#' <file>`), never read whole.
- Handoffs and `docs/HANDOFF-*.md` run to ~385 lines — grep a `##` section, unless told to read in full.
- `scripts/sandbox/*.yaml` — k8s manifests; `grep -n 'kind:\|name:'`.

## Handoff

Live handoff for this lane: `~/packets/lanes/ca/handoff.md`. There is deliberately **no root
`HANDOFF.md`** in the repo; a second file would diverge silently.

Packets and reports also live in `~/packets/lanes/<lane>/`, one file each, with `to:` / `Lane:`
headers. This lane's own reports go in `~/packets/lanes/ca/`, named
`YYYY-MM-DD-<to>-from-ca-<subject>.md`; a packet for lane X goes in `~/packets/lanes/<X>/`.
They are never committed.

Also present, a narrower one: `docs/HANDOFF-meshtool-execute.md`.

**Session files are placed, never committed** (ruled 2026-11-12, all repos). `sessions/` stays
gitignored because old branches still track files there. Before
merging master into a branch that still tracks files under `sessions/`: `git rm -r --cached
sessions` and commit that first, *then* merge — merging master's untrack directly would record
your tracked copies as deletions and remove them from disk. If that already happened, restore
with `git archive ORIG_HEAD sessions | tar -x` (or `HEAD^1` if `ORIG_HEAD` has since moved) —
never `git checkout ORIG_HEAD -- sessions`, which re-stages them.

## Conventions and gotchas visible from the survey

- **Do not squash lane commits.** Each commit carries its own justification in the subject line;
  subjects are full sentences, not conventional-commit stubs alone.
- **A handoff that lists its own commits is stale the moment it is committed.** Read
  branch, PR and tag state from git or GitHub when you need it.
- **Distribution name `iagent_mesh` is deliberate** — pyproject carries a comment explaining why
  it is NOT renamed. Do not "fix" it.
- **`mcp` dependency upper bound is load-bearing** — `mcp` 2.x renamed `FastMCP` → `MCPServer`.
- **`[dev]` self-references `[server]`** rather than restating bounds; two lists would drift.
- Templates are a top-level wheel name; hatch `force-include` handles them. Touching the build
  target config can silently drop them from the wheel.
- `.mcp.json` configures one server: `forge_extension` at `http://localhost:42385/mcp`.
