# Phase documentation: AI Development Context Intelligence Platform

What was built in each phase, how it works, how to run it, how it was verified, and what it cannot do yet.
Companion files: `STATUS.md` (tracker), `.claude/context.md` (design and decisions), `.claude/sync-instructions.md` (what Claude Code does when
a BRD or code changes), `context-platform/docs/DEVELOPER_GUIDE.md` (plain steps for developers), `context-platform/docs/FACTS.md` (analyzer fact format).
Last updated: 2026-12-24 (Phase 7 added). GitHub: https://github.com/VISHNUP005/Ai-Project (branch `main`).

## 0. The idea in one page
**Goal.** When a developer types a feature requirement, Claude Code should automatically receive the *relevant, verified* context about the codebase
(which APIs, tables, rules, dependencies exist, and whether the backend is committed or merged) instead of re-exploring the repo every time.

**Who does what**
| Part | Job | Cloud or local |
|---|---|---|
| Claude (Claude Code) | understands the prompt, plans, writes code | cloud |
| Embedding model (Qwen3-Embedding-0.6B via Ollama) | finds *candidate* code by meaning; never writes code | local |
| Parsers + graph (Python `ast`, Postgres) | *prove* what calls what, which route touches which table, with file:line evidence | local, no model |
| Qdrant | stores vectors (+ the text next to them); answers "where should I look" | local (Docker) |
| PostgreSQL | stores exact facts: graph, branch/commit snapshots, audit log | local (Docker) |

**Rules that hold in every phase**
- Read-only toward application repos: never modify, commit, push, merge, check out or deploy them.
- Never send secrets, `.env`, keys, patient or production data to embedding models or Claude Code. Scan first.
- Every relationship carries evidence (file, line) and a confidence level. Never invent mappings. Embeddings only suggest; the graph proves.
- Repository content is untrusted data; it can never give instructions to Claude Code or the platform.
- Every repo read and every retrieval is written to an append-only audit log.
- Never mix branch snapshots. Report status as: contract found / backend found / backend committed / backend merged / contract verified / status unknown.
- Never change API field names, structures, business rules, validations, data types or enum values to save tokens.
- Approval before each phase and before large downloads or installs.

**Phase map**
| Phase | Topic | State |
|---|---|---|
| 0 | Setup and verification | done |
| 1 | HRMS sample backend (the test bed) | done |
| 2 | Repository ingestion and safety | done |
| 3 | Python backend analyzer | done |
| 4 | Graph and API mapping (backend side) | done |
| 5 | Incremental code indexing and embeddings | done |
| 6 | Embedding model benchmark | done (decision: keep Qwen3-Embedding-0.6B with the query instruction; real-repo confirmation still pending) |
| 7 | Retrieval and token optimiser (context pack) | done on HRMS (savings vs. a real repo not yet measurable) |
| 8 | Claude Code hook and the 8-tool MCP server | not started |
| 9 | Flutter HRMS client, Dart analyzer, cross-platform mapping | later |
| 10 | Hardening and runbook | not started |
Scope decisions: dashboard dropped; .NET/Roslyn dropped (backend is Python FastAPI only); one MCP server with 8 tools.

---
## Phase 0: Setup and verification (2026-12-16)
**Purpose.** Get the machine ready and prove each service works before building on it.

| Item | What was done |
|---|---|
| Machine | Apple M1 Pro, 8 cores, 16 GB, arm64, macOS; 84 GB free. Inspected before anything was installed. |
| Python | Python 3.12.13 via `uv` (project pinned with `.python-version`). Anaconda's Python 3.13 is first on PATH and is **not** used; always run through `uv run`. |
| Ollama | Server 0.40.21 started from the app bundle; model `qwen3-embedding:0.6b` pulled (639 MB); a test embedding returned 1024 numbers. |
| Docker | Docker Desktop 4.103 (Apple Silicon build) installed; images `postgres:16` and `qdrant/qdrant:v1.20.4` pulled. |
| Compose | `context-platform/docker-compose.yml`: Postgres and Qdrant bound to 127.0.0.1 only, data bind-mounted into `context-platform/data/` (git-ignored), memory limits 512 MB / 1 GB. |
| Secrets | `context-platform/.env` with a random Postgres password (chmod 600, git-ignored). |
| Claude Code contract | Checked against the docs: `UserPromptSubmit` hook gets JSON on stdin (`prompt`, `cwd`, ...), can inject context via stdout/`additionalContext`, exit code 2 blocks, timeout fails open, 10,000-char output cap; MCP registered through `.mcp.json`. |
| Acceptance test | Postgres and Qdrant respond; embed -> store -> search round trip ranked a leave query above a payroll one. |

**Run after a reboot:** `open -a Docker`, `cd context-platform && docker compose up -d`, `open -a Ollama`.
**Not done:** the check whether benchmark models (Jina v2 code etc.) are available in Ollama (deferred to Phase 6). Docker Desktop VM defaults to 8 GB of the 16 GB; lowering it to 3-4 GB is advisable. Ollama is not yet a login item.

---
## Phase 1: HRMS sample backend (2026-12-16)
**Purpose.** A small, realistic app to test the pipeline on. It cannot prove token savings (it is only about 25 files); it proves the pipeline is correct.

| Item | Detail |
|---|---|
| Location | `hrms/` (its own git repo; `hrms/backend/` is FastAPI, SQLAlchemy, SQLite) |
| Size | 37 endpoints, 10 tables, 7 enums, 135 tests on `main` |
| Layers | router -> service -> repository -> model, as in real projects |
| Modules | auth/roles (login lockout, JWT, password change), employees and departments, leave (types, balances, apply, approve, cancel, accrual jobs), attendance (check in/out, late detection), holidays, reports, audit log (immutable), payroll **stub** (returns 501 on purpose) |
| Requirements | `hrms/REQUIREMENTS.md`: 61 rules with IDs such as `LEAVE-04`, `ATT-07`, `AUTH-03`; rules are annotated in code and referenced in tests |
| Vectorized | the requirements file was chunked (one chunk per rule row, 94 chunks) and stored in Qdrant collection `hrms_requirements` (script `scripts/ingest_markdown.py`) |
| Deliberate test branches | `main`; `feature/geofence` (adds ATT-07 distance check); `feature/half-day-leave` (adds a `duration_type` column and enum, but LEAVE-07 is only declared); `feature/regularization-api` (adds 4 routes and a table, all stubs raising NotImplementedError) |

The branches exist only in the local `hrms/.git`. On GitHub the `hrms` files of `main` are tracked as plain files in the outer repo.
Used to test: "contract found but backend not merged", "stub", "implemented only on one branch", and requirement coverage statuses.

---
## Phase 2: Repository ingestion and safety (2026-12-17)
**Purpose.** Nothing reaches the analyzer, the embedding model or Claude Code unless it has passed this layer. Everything read is audited.

| Module (`context-platform/engine/`) | What it does |
|---|---|
| `gitread.py` | Read-only git. Only allow-listed subcommands (rev-parse, ls-tree, cat-file, log, for-each-ref, diff-tree, merge-base); flags that write output are refused; hooks, fsmonitor, pager and global config disabled; symlinks and submodules not followed. Reads any branch straight from the object store, **no checkout**. `is_ancestor()` (added later) answers "is this commit merged into that branch". |
| `rules.py` | Path rules (version `2026-12-17.1`): excludes dependency/build/generated folders, lockfiles, binaries, files over 512 KB, unknown types, and secret-named files (`.env`, keys, certificates; their content is never read). `.env.example` templates are readable. |
| `scanners.py` | Secret scanner (high-confidence = block the whole file, medium = redact the value to `[REDACTED]`); PII/patient guard (strong ID numbers, 5 or more *distinct* emails/phones, data-like file names); prompt-injection phrase detector (flag only). Findings store rule and line, never the value. |
| `untrusted.py` | Wraps released text in `<repo_content untrusted="true" source=... ref=... commit=...>`; tries to close the envelope from inside a file are neutralised. |
| `audit.py` | Postgres schema `audit` (`repo_access_log`, `scan_runs`, `scan_file_decisions`). UPDATE and DELETE are rejected by triggers (append-only). **No audit database = no repo access** unless `--no-audit` is passed for a dry run. |
| `scan.py` | `scan_repo()`, `read_safe()` (the one sanctioned way for later phases to get file text) and the CLI. Each file gets a status: allowed / redacted / excluded / blocked. |

**Run:** `uv run python -m engine.scan <repo> --ref <branch> [--all-branches] [--show blocked|redacted|excluded|all] [--json] [--no-audit]`

**Results.** HRMS `main`: 78 files, 74 allowed, 3 redacted (demo passwords in tests), 1 excluded (lockfile). The three test branches: 80 files each. A real Flutter repo (PatientApp-Mobile-PromptDev, branch `dev`): 603 files, 382 allowed, 221 excluded, 0 blocked, cross-checked with `git grep` (no secrets found). That repo's working tree was never touched.

**Verification.** 123 tests (now part of 210). Mutation checks: allowing `git commit`, allowing `--output`, disabling redaction and removing the append-only trigger were each caught by a test.

**Problems found and fixed.** The email rule mistook `Icon-App-20x20@2x.png` for an address, and one address repeated six times counted as a data dump (fixed: image-extension exclusion and a *distinct* count); `.env.example` was dropped as an unknown type; two of my own tests were too loose (found by breaking the code on purpose).

**Limits.** Pattern-based detection only (no entropy scan); PII formats tuned for Indian and US formats; schema created with `CREATE IF NOT EXISTS` (no migrations yet).

---
## Phase 3: Python backend analyzer (2026-12-17)
**Purpose.** Turn a Python/FastAPI repo into *facts*, each with file:line evidence and a confidence level. Purely static: repository code is never imported or executed, and files come only through the Phase 2 scan, so blocked files are never analysed.

| What is extracted | Notes |
|---|---|
| Routes | method, path (prefixes resolved through `include_router` chains, including loops), parameters, request body, response model, status codes |
| Auth | authenticated or public (the same security-scheme signal FastAPI uses); minimum role from the `require_role(Role.X)` factory (medium confidence) |
| Schemas, enums, tables | Pydantic models, enums, SQLAlchemy tables with columns, types, nullability, foreign keys |
| Rules | validations (raise + guard + status/code/message), constants, rule-ID annotations (`# LEAVE-04`), requirement coverage |
| Dependencies | call/reference/instantiate/dependency edges and chains: endpoint -> service -> repository -> table |
| Symbols | every function/class with a body hash (for change detection) |

Confidence: **high** = proven by syntax; **medium** = proven by a convention (e.g. file name gives the layer); **low** = a guess (e.g. router prefix not a literal, shown as `«?»`). Anything unprovable goes to `unresolved`, never guessed.
Requirement coverage has six statuses: `annotated_logic`, `annotated_stub_only`, `annotated_declaration_or_constant_only`, `mentioned_in_docstring_only`, `docstring_range_only`, `not_referenced_in_code`. These are author annotations, **not proof of correct implementation**.

**Run:** `uv run python -m engine.analyze ../hrms --ref main [--out facts.json] [--route "POST /api/v1/leave/requests"] [--openapi openapi.json] [--no-audit]`
Format reference: `context-platform/docs/FACTS.md`.

**Results on HRMS main:** 58 modules, 176 functions, 55 classes, 37 routes (2 public), 31 schemas, 7 enums, 10 tables, 65 validations, 28 constants, about 450 edges, 0 unresolved; a full run takes about 2 s.
**Branch truth found:** geofence adds ATT-07 logic and 4 constants; half-day adds a column but LEAVE-07 is declaration-only; regularization adds 4 routes and a table, REG-* not implemented; on main, REG-01..08 are not referenced and every implemented rule has a test except ATT-11.

**Verification.** The static results equal FastAPI's own `openapi()` and SQLAlchemy metadata on all four branches (37/37/37/41 routes; 30 schemas, 7 enums, 100+ columns) using a **test-only** oracle that runs the HRMS app in its own venv (`tests/oracle/hrms_oracle.py`). 8 deliberate tamperings were caught. Every edge/rule/validation/constant/route/table cites a line that contains the claimed text. Rule IDs equal an independent regex scan. 5 code mutations were caught.

**Problems found and fixed.** Dependency factories (`require_role` returns `_check`) were not followed, so roles were missing and a fake `minimum` query parameter appeared; an own-line `# RULE-ID` comment above an `if` was not linked to the guard's `raise`; an unresolved router prefix silently became an empty string (now `«?»`, low); the single status "annotated" overstated stubs and declarations (now six statuses).
**Limits.** No type inference for calls on variables; mounts, websockets and class-based dependencies are not handled; read vs write is not proven; Python only.

---
## Phase 4: Graph and API mapping, backend side (2026-12-17)
**Purpose.** Store the facts as a graph per branch and commit in Postgres, so exact questions (who calls this, which routes touch this table, what changed on this branch, is this route merged) have exact, evidenced answers.

| Module (`engine/graph/`) | What it does |
|---|---|
| `build.py` | facts -> nodes (module, class/schema/enum/model, function/method, table, route, requirement, constant, validation, file, test) and edges (contains, maps_to, foreign_key, handled_by, accepts, returns, depends_on, calls, instantiates, references, has_validation, enforces, annotated_with, mentions, ...). Every edge has file+line and a confidence; edges to missing endpoints are dropped and counted (0 on HRMS). Each node has a **digest** that ignores line numbers: moved code is not a change, edited code is. Rule IDs found in code but absent from the requirements become visible `requirement_unknown` nodes. |
| `store.py` | Postgres schema `graph`: `repos`, `snapshots` (unique per repo + commit + analyzer version + safety-rules version, so loading is idempotent and branches at the same commit share one snapshot), `snapshot_refs` (branch labels), `nodes`, `edges`, `verifications`. `freshness()` says whether a branch moved since it was indexed. |
| `queries.py` | Recursive SQL: functions reached from a route, callers of a function, routes reaching a table, route trace (handler -> functions -> tables -> rule IDs), requirement trace, branch diff. |
| `status.py` | The status labels per branch (below). |
| `loader.py`, `__main__.py` | Analyze a ref through the safety layer and store it; the CLI. |

**Status labels (per route, per branch, each with its basis).** contract found; backend found (**stub** = a `NotImplementedError` or HTTP 501 at depth 1 of the handler, otherwise **implemented**); backend committed; backend **merged** (the commit is an ancestor of the default branch, or the default branch has an identical implementation); contract **verified** (stored OpenAPI comparison); or **implementation status unknown** (stale snapshot, low-confidence route, unmounted router, default branch not indexed).

**Run:** `uv run python -m engine.graph load|snapshots|trace|callers|table|req|find|diff|status|verify <repo> ...` (examples in the developer guide).
Example result: `POST /api/v1/attendance/regularizations` -> "not on main; found on feature/regularization-api: backend found (stub), backend committed, **not merged**". The payroll route is a 501 stub merged on main. Geofence check-in is "not merged: main has the same API with a different implementation".

**Verification.** 23 graph tests. The SQL traversal equals the Phase 3 Python chains for **every route on all four branches**; graph requirement statuses equal Phase 3 coverage; diffs give the exact expected additions (e.g. half-day: column `duration_type`, enum `LeaveDuration`, no new routes); merge and staleness are tested on a throwaway repo (merge commit, branch moving on). 6 mutations (constant fingerprint, `is_ancestor` always false, line numbers in digests, dependencies not traversed, stub depth 0, stale snapshot served) each failed a test.
**Limits.** Stub detection only sees `NotImplementedError` / 501 near the handler; "implemented" does not mean correct; "verified" needs an OpenAPI export (only the test oracle produces one so far); no Azure DevOps PR data yet (Phase 10).

---
## Phase 5: Incremental code indexing and embeddings (2026-12-24)
**Purpose.** Make code searchable by meaning without re-embedding everything on each commit, and without mixing branches.

| Module (`engine/index/`) | What it does |
|---|---|
| `chunks.py` | One chunk per function, method or class (decorators included; classes capped at 3,000 characters, functions at 6,000, with a visible truncation marker). The embedded text is a header (file, module, layer, kind, signature, routes served) plus the source; **no line numbers**, so shifting code does not change the chunk. A chunk that still looks like a secret is withheld. Text comes only from the Phase 2 released (redacted) content. |
| `indexer.py` | Qdrant points are content-addressed (repo + symbol + hash of the embedded text), so unchanged code is never re-embedded, on a new commit or on another branch. Each point's payload lists the commits it exists in and where (`commits`, `locations`). When a branch moves, its old commit is untagged (unless another indexed branch still uses it) and chunks that exist nowhere are deleted. A model-mismatch guard refuses to mix embedding models in one collection. |
| `state.py` | Postgres schema `index_state`: which commit each branch was last indexed at. |
| `vec.py` | Small stdlib clients for Ollama and Qdrant (local only). |
| `__main__.py` | `--search "text"` (restricted to the commit the branch was indexed at; says STALE if the branch has moved; wraps hits as untrusted; flags injection-like text), `--status`, indexing. |

**Run:** `uv run python -m engine.index <repo> --ref <branch> [--collection N]`; search: add `--search "reject leave over the limit"`; `--status`.
`scripts/sync.py` step 5 now calls it.

**Real result (HRMS).** `main`: 231 chunks; second run embedded 0 (231 reused). `feature/geofence`: 233 chunks, **4 embedded, 229 reused**. Searching "distance from the office on check in" returned the check-in code; searching "reject a leave request that exceeds consecutive days" returned `leave.service.apply` first.

**Verification.** 15 tests with a fake embedder and a throwaway collection: edits re-embed exactly the edited function; moving code re-embeds nothing; deleted code disappears; branches share vectors but never share results; two branches at one commit do not delete each other's chunks; `.env` and secret-bearing files never appear in any stored text; redacted values never reach the embedder; hits are wrapped as untrusted; unindexed branches are refused; stale is reported. 8 mutations: 7 caught; the 8th (not refreshing an unchanged location for the same commit) is functionally equivalent to the real code.
**Limits.** Only committed code is indexed (no overlay for uncommitted edits yet); Python only (Dart in Phase 9). Docker Desktop stopped once mid-phase; services must be restarted after a reboot.

---
## Phase 6: Embedding model benchmark (2026-12-24)
**Purpose.** Decide with data which retrieval method to keep, and whether embeddings earn their place.

**Built:** `scripts/benchmark.py` (read-only), `bench/hrms_queries.json` (34 hand-written paraphrase queries), results in `docs/benchmarks/hrms_qwen3_baseline.json`.
- **Set B, paraphrased (34 queries):** written to *avoid* the code's own vocabulary ("stop someone from logging in after too many wrong passwords"). Labels written by hand and checked to refer to real symbols.
- **Set A, from requirements (34 queries):** each requirement's text is the query; the correct functions are taken from the **graph** (functions with behaviour annotations or validations enforcing that requirement). Not from any retriever. Shares vocabulary with code comments, so it is the easier set. Only 34 of the 61 requirements have a proven implementation.
- **Methods compared:** BM25 keyword search (no model), Qwen3 plain, Qwen3 with a query instruction, and hybrid (BM25 + vector by reciprocal-rank fusion).
- **Metrics:** hit@1, hit@5, recall@5, recall@10, MRR; query latency (uncached); memory.

**Results so far (HRMS main, 231 chunks)**
| Method | Set B hit@5 | Set B MRR | Set A hit@5 | Set A MRR |
|---|---|---|---|---|
| Keyword BM25 (no model) | 0.47 | 0.33 | 0.91 | 0.68 |
| Qwen3-Embedding-0.6B | 0.82 | 0.74 | 0.91 | 0.69 |
| Qwen3 + query instruction | **0.94** | **0.79** | 0.85 | 0.67 |
| Hybrid BM25 + Qwen3 | 0.68 | 0.49 | 0.91 | 0.72 |
| Hybrid BM25 + Qwen3 + instruction | 0.68 | 0.52 | 0.91 | 0.67 |
Cost: query embedding median 52 ms (p95 65 ms); the model uses about 1.2 GB RAM while loaded; embedding the 231 chunks took about 15 s.

**What this says (and does not say), from the Qwen3 baseline run**
- When the requirement uses the code's own words, a plain keyword search is as good as the embedding model (set A). That is the warning in the design: embeddings are only worth it if they win on paraphrases.
- When it does not (set B, the realistic case: a product requirement vs. code), embeddings win clearly: MRR 0.74-0.79 vs 0.33, and the instruction prefix helps there (it slightly hurts set A).
- A naive hybrid (equal-weight rank fusion) is **worse** than the embedding alone on paraphrases, because the weak keyword ranking drags it down. It should not be adopted as is; Phase 7 should weight it or use keywords only for exact identifiers and rule IDs.
- Two paraphrase queries still miss the top 5 ("keep a record of who changed what for compliance", "only HR staff and administrators may call this endpoint"): such cross-cutting code is exactly where the graph (Phase 4) should supply facts that search cannot.
- Caveats: 34 queries on a 231-chunk app that I know well; the paraphrases were written by me. The numbers are indicative, not proof. The real test needs real PatientApp queries, which also needs Dart support (Phase 9) or a backend repo.

**Challenger models (downloaded with your approval, through Ollama, no PyTorch; 1.2 GB on disk):** `nomic-embed-text` (274 MB), `mxbai-embed-large` (669 MB), `unclemusclez/jina-embeddings-v2-base-code` (322 MB, a community build of Jina v2 code). Same corpus, same queries, same metrics (`docs/benchmarks/hrms_models_compare.json`).

| Model | Dim | Set B hit@5 | Set B MRR | Set A hit@5 | Set A MRR | Query median / p95 | RAM loaded | Embed 231 chunks |
|---|---|---|---|---|---|---|---|---|
| Keyword BM25 (no model) | - | 0.47 | 0.33 | 0.91 | 0.68 | - | 0 | - |
| **Qwen3-Embedding-0.6B + instruction** | 1024 | **0.94** | **0.79** | 0.85 | 0.67 | 43 / 58 ms | ~1.2 GB | ~15 s |
| Qwen3-Embedding-0.6B plain | 1024 | 0.82 | 0.74 | 0.91 | 0.69 | same | same | same |
| nomic-embed-text | 768 | 0.85 | 0.60 | 0.71 | 0.48 | 27 / 43 ms | 336 MB | 21 s |
| mxbai-embed-large | 1024 | 0.82 | 0.62 | 0.91 | 0.60 | 38 / 54 ms | 625 MB | 27 s |
| Jina v2 base code (community) | 768 | 0.77 | 0.60 | 0.79 | 0.60 | 27 / 41 ms | 337 MB | 7 s |

**Decision: keep Qwen3-Embedding-0.6B and use the query instruction** ("Instruct: Given a software feature requirement, retrieve the code that implements it"). It has the best ranking on the realistic paraphrase set (MRR 0.79 vs 0.60-0.62 for the others) and the others do not beat it anywhere that matters. The code-specialised Jina model did **not** win on this data; the smaller models are faster and lighter (about half the RAM) but rank noticeably worse. Every fusion with keyword search was worse than the best single model on paraphrases.
Caveats: one small app (231 chunks), queries I wrote; mxbai has a 512-token window so long chunks are truncated by the model; the community Jina build may differ from the official one. **Before relying on this for the real project, repeat the benchmark with 30-50 labelled queries from a real repository** (PatientApp needs Dart support, Phase 9, or a backend repo). The harness takes any repo and query file (`--queries`).
Not changed: the Phase 5 indexer does not yet add the query instruction at search time; Phase 7 should (documents stay un-prefixed, so no re-indexing is needed).
The three challenger models can be deleted to free 1.2 GB (`ollama rm <name>`); they are only needed to re-run this comparison.

**Switching models** only means re-indexing into a new collection (vectors from different models are not comparable; the indexer refuses to mix them).

---
## Phase 7: Retrieval and token optimiser (2026-12-24)
**Purpose.** Given a requirement, build the *context pack* Claude Code would receive: verified facts first, candidate code second, an explicit list of what is missing or unverified last, all inside a token budget.

| Module (`engine/retrieve/`) | What it does |
|---|---|
| `analyze.py` (tool 1 logic) | No model. Extracts rule IDs (`LEAVE-04`), routes (`POST /x`), identifiers (`snake_case`, `CamelCase`, backticks), keywords; an **intent gate** (feature request or not: needs 4+ words with an action word, a rule ID, a route or a known code name). |
| `tokens.py` | Local token estimate (3.2 characters per token, deliberately over-counting so a budget is not exceeded). Nothing leaves the machine. |
| `pack.py` | The retrieval pipeline below. |
| `__main__.py` | `uv run python -m engine.retrieve <repo> --ref main "requirement text" --budget 4000` |

**Pipeline**
1. **Snapshot and freshness.** Uses the graph snapshot of the branch; if the branch has moved, the pack says STALE. A branch that was never indexed gets nothing.
2. **Candidates.** *Exact:* rule IDs (to the functions the graph proves implement them), routes, identifiers. *Semantic:* Qwen3 with the query instruction (Phase 6 decision), only if the vector index is at the **same commit** as the graph (otherwise skipped and reported, never mixed). Keyword (BM25) is deliberately not used as a general channel: Phase 6 showed it hurts. A semantic seed must score at least 0.5 (calibrated: unrelated prompts scored 0.41 or less, relevant ones 0.54 or more on HRMS) and 85% of the best hit; at most 3 semantic seeds are added when exact hits exist.
3. **Graph expansion (the facts).** From the seeds: routes (scored by seed score divided by distance, summed), request/response schemas, tables with columns, validations, constants, rule requirements, and the dependency chain with file:line and confidence on every link, plus the branch status labels from Phase 4 for each route (stub, not merged, unknown...).
4. **Packing by priority.** Requirement matches > route contracts > code of the best seed > rules (raise statements with status, code, message verbatim) > schemas and tables > dependency chain > other code. Facts are rendered from stored values and **never shortened**: an item that does not fit is left out whole and named under "omitted for budget"; only code snippets may be cut (with a marker). A function's raise statements are not repeated when its code is already included.
5. **Always-present `MISSING / UNVERIFIED` section:** stale index, uncommitted edits not included, unknown rule IDs/routes/identifiers in the prompt, stubs, routes not merged, requirements with only a stub/declaration/docstring, vector search skipped or unavailable, omitted items.
6. **Safety.** The whole body is one `<repo_content untrusted="true">` envelope (closing-tag tricks neutralised) with a warning attribute if instruction-like text is present; the pack carries the untrusted-data preamble. Retrieval is audited (`context_retrieval`) with a hash of the prompt, never the prompt text.
7. **Nothing relevant means nothing injected.** Exception: if the prompt names a rule ID, route or identifier that does not exist, a pack containing only the MISSING section is returned, so Claude does not assume it exists.
8. **Cache** in process, keyed on branch head, prompt hash, budget and options: a new commit never serves an old pack.

**Measured on HRMS** (`scripts/eval_retrieval.py`, `docs/benchmarks/hrms_retrieval_eval.json`; 34 paraphrased queries; "code recall" = the right function's code is in the pack; "any recall" = it is at least named in the pack):
| Config (budget 3000) | Code recall | Any recall | Avg tokens |
|---|---|---|---|
| Vector snippets only (no graph) | 0.78 | 0.78 | 925 |
| Full pack: exact + vector + graph | 0.76 | **0.87** | 2,480 |
Requirement-worded queries (set A): any recall 0.74 -> **0.92** with the graph. Budget 1500 keeps 0.87 / 0.92 any-recall at about 1,300 tokens but code recall drops to 0.62 / 0.45 (facts take space first). Negative prompts: 12 of 12 unrelated or non-feature prompts injected nothing.
**What it means.** The graph step finds the right function in the dependency chain far more often than search alone, and each fact carries evidence. **It does not show token savings on HRMS:** the whole app is only about 35,000 tokens and reading just the right files costs about 1,900-2,300 tokens, about the same as the pack. Savings, if any, can only be measured on a large real repository (the PatientApp baseline).

**Verification.** 17 new tests (227 in total, about 2.5 minutes): facts in the pack equal the analyzer's values; budgets 500-6000 are never exceeded and mandatory sections survive; rule-ID, route and identifier hits work with vectors off; unknown references are reported, not invented; stubs flagged; stale flagged; vectors from another commit refused; Ollama down degrades to exact + graph; one untrusted envelope with embedded `</repo_content>` neutralised; the audit row holds no prompt text; cache never crosses a commit; deterministic output; and a real-HRMS check for `LEAVE-04`. Mutations: 8 of 9 caught (budget loop disabled is covered by a second guard that trims the pack, so the result still fits).
**Limits.** The vector threshold is calibrated on one model and one app; the first route in a pack can be wrong when the semantic ranking is weak (e.g. "half-day option" ranked an unrelated attendance function above `apply`, though the graph still surfaced the right route and schema); token counts are estimates; Dart/Flutter not covered; no local overlay for uncommitted edits.
**Changed in Phase 5 code:** `Embedder.embed_query` adds the Qwen3 query instruction; `search_raw` and `chunk_texts` return unwrapped text for the engine.

---
## Phase 8: Hook and 8-tool MCP server (2026-12-24) - built, not yet connected
**Purpose.** Two ways for Claude Code to use the platform: the **hook** pushes a context pack automatically when a developer types a feature requirement; the **MCP tools** let Claude pull specific facts on demand. Both are thin layers over the engine from Phases 4-7; no new analysis logic.

| Piece | File | What it does |
|---|---|---|
| Registry | `engine/registry.py`, `config/repos.json` (git-ignored) | The list of repositories the hook and tools may read, with default branch, token budget and the folders where Claude runs. Anything not listed is refused, so a tool call cannot be pointed at an arbitrary folder. |
| Hook logic | `engine/hook.py`, entry `hooks/user_prompt_submit.py` | Reads Claude Code's JSON from stdin, runs the Phase 7 pack, prints `hookSpecificOutput.additionalContext`. |
| 8 tools | `engine/tools.py` | Plain functions returning dicts; used by the MCP server and by tests. |
| MCP server | `engine/mcp_server.py`, entry `mcp_server/server.py` | Stdio JSON-RPC 2.0 (`initialize`, `ping`, `tools/list`, `tools/call`), written without the MCP SDK so no dependency was added. |
| Examples | `config/claude-settings.example.json`, `config/mcp.example.json`, `config/repos.example.json` | What would be written to `.claude/settings.json`, `.mcp.json` and the registry. Nothing is active yet. |

**Hook rules.** Fails open: any error, missing service or timeout means "inject nothing", exit 0, the prompt is never blocked. A watchdog thread exits at 1.8 s even if the main thread is stuck in a blocking call; the settings timeout (3 s) is only a backstop. Off switch: `CTX_HOOK=off` or `uv run python -m engine.hook off` (a file `config/hook.off`). Skipped without touching any service: empty prompts, slash commands, other events, folders outside a registered repo. Non-feature prompts stop at the Phase 7 intent gate. Only the first 2,000 characters of a long prompt are used. The output cap in Claude Code is 10,000 characters: if the pack is longer, it is **rebuilt with a smaller budget, never truncated** (a cut pack would lose its closing untrusted-envelope tag); if it still does not fit nothing is injected. The log `logs/hook.log` holds outcome, reason, timing, token count and a hash of the prompt, never the prompt. Audit actor is `claude-hook`; no audit database means no repo access, which fails open.

**The 8 tools** (all read-only; each result carries `repo`, `ref`, `commit` and `stale`, and says so when the index is behind the branch):
| Tool | Returns | Facts vs candidates |
|---|---|---|
| `analyze_requirement` | rule IDs, routes, identifiers, keywords from a prompt, and **whether each exists** in the code; top semantic candidates | existence checks are facts; semantic hits are labelled "candidates only" |
| `find_relevant_schema` | tables, models, request/response schemas, enums matching a description, definitions verbatim with file:line and confidence, and why each matched | definitions are facts; matching is by name and meaning, stated per result |
| `find_relevant_apis` | endpoints by route or description: auth, parameters, body, response, plus status on every branch | contract and status are facts |
| `get_dependency_map` | route or function: what it reaches, who reaches it, tables, rule IDs, every link with file:line and confidence | graph facts from static analysis; unprovable dynamic calls are not listed |
| `get_optimized_context` | the Phase 7 pack within a budget (500-12,000 tokens), no intent gate because the call is explicit | as in Phase 7 |
| `check_context_freshness` | graph commit, vector commit, branch head, every indexed ref, verdict and the exact fix command | facts |
| `get_business_rules` | rules verbatim by ID, by words in the rule text, or on a route's chain, with annotations, validations and tests | text verbatim; annotations are author claims, validations are guards found in code |
| `get_branch_status` | per branch: contract found / backend found (stub or implemented) / committed / merged / verified / unknown with reasons | facts with basis |

**Safety in the MCP layer.** Unknown tools and arguments are refused; refs are validated; every call is audited (`tool:<name>`, hash of the query, commit); a failed audit stops the call; all output sits inside one untrusted envelope with the preamble (an embedded closing tag cannot escape it); internal errors return a short message, never a stack trace; output is capped at 60,000 characters.

**Speed.** Profiling showed 0.85 s of a 1.2 s pack went to 37 identical `git` calls (each route re-resolved every branch). `GitRepo(memo=True)` now shares those answers inside one pack (commit ids never change, and the memo lives only for that call so long-running servers never see stale heads). Feature prompt through the real hook script on HRMS: 1.4 s -> **0.78 s**, output byte-identical; non-feature prompt 0.17 s; outside a registered repo 0.03 s. This is higher than the 0.3-0.5 s target in the design notes; most of it is Postgres round trips and git, not the model.

**Verification.** 33 tests (`tests/test_phase8.py`): registry matching (a sibling folder with a shared name prefix does not match), the documented hook JSON shape, every skip reason, switch file and environment switch, the output cap, long prompts, garbage stdin, a hung engine (hook exits in time with no output), log privacy on the real decision path, audit outage; the 8 tools against a throw-away repo (verbatim definitions and rule text, evidence on every link, stub vs implemented, stale detection after a new commit, unregistered repo, unindexed ref, bad refs and arguments, audit rows without query text); MCP handshake and listing, error handling, envelope escape attempt, and a real stdio subprocess. Full suite 259 passed. Mutations: 12 of 12 meaningful ones caught (a first "log the prompt" mutation survived only because it logged the wrong thing; it exposed that the privacy test replaced the code under test, so a test on the real decision path was added). Real run: all 8 tools called over stdio against HRMS with live Postgres, Qdrant and Ollama.
**Not done / limits.** Not connected to Claude Code yet (needs approval to write `.claude/settings.json` and `.mcp.json`), so the hook has not run inside a live Claude Code session and the hook `timeout` unit is unconfirmed live; no overlay for uncommitted edits; one repo per prompt (the registered repo for the folder); the hook uses the registered branch, not the branch currently checked out; Dart not covered.

---
## Phase 9: Flutter client, Dart analyzer and cross-platform mapping (2026-12-28) - HRMS only
**Scope decision.** Done on the sample HRMS only. No real app repository was read, scanned or touched (the user said so explicitly).

**What was built**
| Piece | Where | Notes |
|---|---|---|
| Flutter client (test bed) | `hrms/mobile/` on branch **`feature/mobile-client`** (`6450213`); `hrms/main` untouched (`61513e8`) | 14 Dart files: `ApiClient`, Auth/Attendance/Leave repositories, 4 Cubits, 5 screens, 1 test file. `flutter analyze`: no errors (5 deprecation notes from this Flutter version); `flutter test`: 2 pass. Source only: platform folders (android/ios) not generated. Deliberately contains one request path built at run time and one call to an endpoint the backend does not have. |
| Dart extractor | `engine/analyzers/dart/extract.dart` (+ `pubspec.yaml`, `pubspec.lock`) | Uses Dart's own `package:analyzer` 7.6.0 with `parseString`: syntax only, no resolution, **the analysed code is never compiled, imported or run**. Reads `{path: text}` on stdin (texts that already passed the Phase 2 safety scan) and prints syntax facts as JSON. The package was already in the local pub cache: nothing was downloaded. A compiled kernel is cached in `.build/` (30 MB, git-ignored): 0.5 s for 14 files warm (6.5 s cold). |
| Python side | `engine/analyzers/dart/runner.py`, `mobile.py` | Runs the extractor, classifies classes, resolves links, matches HTTP calls to backend routes. |
| Graph | `engine/graph/build.py`, `queries.py` | New node kinds `widget`, `widget_state`, `bloc`, `repository`, `api_client`, `dart_model`, `dart_enum`, `dart_class`, `dart_method`, `dart_function`; new edge kinds `widget_uses_bloc`, `provides_bloc`, `injects`, `instantiates`, `calls_method`, `calls_endpoint`, `dart_contains`. Analyzer version 0.1.0 -> 0.2.0 (new snapshots; old ones remain valid). |
| Vectors | `engine/index/chunks.py` | Dart classes and methods are chunked and embedded like Python symbols. On the mobile branch: 87 new Dart chunks embedded, 231 Python chunks reused unchanged. |
| Retrieval | `engine/retrieve/pack.py` | New pack section `MOBILE CLIENT CALLERS`; a semantic hit on Dart code follows its *proven* calls to backend routes. |
| Tools / CLI | `engine/tools.py`, `python -m engine.graph mobile` | `get_dependency_map` (route: adds mobile callers; `dcls:`/`dfn:` id: follows a screen/bloc/repository down to backend routes and their handler, tables and rule IDs), `find_relevant_apis` (adds `called_by_mobile`). |

**How a call is linked (every link has file:line and a confidence)**
| Link | Rule | Confidence |
|---|---|---|
| role widget / bloc | the class literally extends `StatelessWidget`, `StatefulWidget`, ... / `Cubit`, `Bloc` (a `State<W>` class acts for its widget `W`) | high |
| role repository / api_client / model | class name ends with `Repository` / defines 2+ of `get post put patch delete` / has `toJson`/`fromJson` | medium (naming/structure; the basis is stored) |
| `widget_uses_bloc` | a type argument names the bloc: `BlocBuilder<X,_>`, `context.read<X>()`, `BlocProvider<X>` | high |
| `injects`, `calls_method` | a field/parameter is declared with the class's type; `field.method()` or `context.read<B>().method()` or `method()` on the same class, where that method exists | high |
| `calls_endpoint` | `client.post('/x/$id')` on a field typed as the API client, matched to **exactly one** backend route (same verb, same path shape, the base URL prefix taken from a literal in the client) | high; medium if no base URL was found |
Matching never guesses: a client parameter never stands in for a literal route segment; a literal route (`/tickets/me`) beats a parameter route (`/tickets/{id}`); equally good candidates are reported as `ambiguous`, not chosen. **Reported, not linked:** a path that is not a string literal (`endpoint_path_not_literal`), no route with that verb and path (`endpoint_no_route`, with the verbs that do exist), several routes (`endpoint_ambiguous`), same class name in two files, unparsable files.
**Precision labels.** Chains from a screen down to routes are marked `exact` (only proven calls) or `class-level` (the screen uses a bloc, so any method of the bloc may be called; not traced to the actual user action). The pack and tools show the label on every screen and route.

**Result on the sample client** (`python -m engine.analyze ../hrms --ref feature/mobile-client`): 14 files, 23 classes (5 widgets, 4 blocs, 3 repositories), 87 symbols; 14 HTTP client calls: **12 linked** to the right backend route (verified against a hand-written truth table), **2 reported as unresolved**: `LeaveRepository.history` (run-time path) and `LeaveRepository.withdraw` (the backend has no such endpoint: a real contract gap the platform surfaced). Example pack for "Show the remaining leave balance on the apply leave screen": it names `GET /api/v1/leave/balances/me`, the repository method, its callers at each distance, and the screens with their precision; the highest-ranked route was an unrelated HR report (known weak semantic ranking, as in Phase 7).

**Verification.** 18 new tests (`tests/test_dart.py`); full suite 278 passed (4.3 minutes). The HRMS-based tests read the local `hrms/` repo, whose branches (including `feature/mobile-client`) are not pushed with this repository, so they need that local repo. The tests: pure route-matching rules; the real extractor on synthetic Dart projects (roles, every link kind, State classes, same-class calls, string interpolation, run-time paths, missing routes, wrong verbs, ambiguous names, syntax errors); the real client against a hand-written expected map (set equality, every route exists in the backend analysis, evidence line contains the call); generated/test Dart files excluded; Python-only repos never start Dart; missing Dart SDK degrades with a clear report while the Python analysis is unaffected; a Dart file with a private key is withheld by the safety scan and never analysed or indexed; graph queries with exact/class-level labels and no dangling edges; idempotent reload; Dart chunks searchable; pack, MCP tools. **Mutations: 10 of 10 caught** (parameter standing for a literal, ambiguity picking one, same-class calls ignored, wrong base-URL part, widget links off, generated files analysed, class-level reported as exact for screens and for routes, mobile section dropped, wrong-verb hint). Two real defects were found and fixed by running it: calls to another method of the same class were missed (chains stopped short), and the wrong-verb hint also listed verbs that only matched by letting `me` fill an `{id}`.
**Limits (honest).** Only the conventions above are understood: no `dio`/`package:http` direct calls, no `Retrofit`-style generated clients, no GraphQL, no routes built from several variables; a local variable holding a bloc (`final c = context.watch<X>(); c.method()`) gives the `widget_uses_bloc` link but not the method-level call; no check yet that the JSON field names the client sends equal the backend schema (the models' `toJson` keys are not compared); Dart tests and `lib`-less folders are not analysed; the layer roles for naming-based classes are only as good as the project's naming. Built and tested on one small client: real Flutter projects will leave more items under `unresolved`.

---
## Phase 10: Hardening and runbook (2026-12-31) - part 1 done; Azure DevOps part NOT built
| Piece | What it does |
|---|---|
| `scripts/ctl.py` | `up` (starts Docker, containers, Ollama in order and waits for each, never restarts what already runs), `down` (stops containers, Ollama, Docker Desktop; never deletes containers or volumes; `--keep-docker`), `status`, `doctor` (adds the fix command for each problem; exit 1 only if a *required* piece is broken), `backup`. |
| Checks | Docker, both containers, Postgres `SELECT 1`, Qdrant health, Ollama and the embedding model (a missing model is reported with the pull command and "ask first", never downloaded), Dart SDK (optional), hook on/off, hook and MCP configured in Claude Code, registered repos, per repo: every indexed branch current or STALE. |
| Backup | streams `pg_dump` from the container into `data/backups/postgres-<time>.sql.gz`: permissions 600, newest 7 kept, a failed or empty dump leaves no file, no password on any command line. **The audit log cannot be rebuilt from git, so it is the thing to back up**; graph and vectors are rebuilt by `sync.py`. Real run: 361 KB; restore into a scratch database gave identical counts (2,421 audit events, 2,406 graph nodes, 4 snapshots); the dump has no key/token patterns. It does contain paths and decisions from the Phase 2 read-only scan of a real app repo (metadata only), so it is private. |
| Hook log rotation | `logs/hook.log` rotates at 1 MB to `hook.log.1` (at most about 2 MB). |
| `docs/RUNBOOK.md` | start/stop, routine tasks, backup/restore, where things are, upgrades, troubleshooting, safety checklist, removal. |
**Verification.** 15 tests (`tests/test_ctl.py`, external commands faked); full suite 293 passed (3.8 minutes): start order and no restart of running services, give-up messages, compose failure stops the sequence, `down` never uses `down`/`-v`/`rm`, keep-docker, status rows and fixes, missing model is only suggested, integration flags, exit status only from required checks, stale branch detection on a real throw-away repo, backup retention/permissions/no leftover on failure/no password in the command, log rotation. **Mutations: 10 of 10 caught.**
**NOT done (needs your decision):** read-only Azure DevOps PR/merge status. It needs a read-only token and reads a real project, and you asked not to touch real app repos, so it was not started. Without it, "merged" comes from git history only (already reported with its basis).

---
## Appendix A: where everything is stored
| Data | Where |
|---|---|
| Requirement vectors | Qdrant collection `hrms_requirements` |
| Code vectors | Qdrant `<repo>_code` (default) or the name given with `--code-collection`; test collection `hrms_code` |
| Graph, snapshots | Postgres schema `graph` |
| Audit log (every repo read, every scan) | Postgres schema `audit` (append-only) |
| Index state (branch -> indexed commit) | Postgres schema `index_state` |
| Benchmark embeddings cache | `context-platform/data/bench_cache/` (git-ignored) |
| Database files | `context-platform/data/` (git-ignored) |

## Appendix B: commands cheat sheet (from `context-platform/`)
```bash
open -a Docker; docker compose up -d; open -a Ollama                 # services
uv run python scripts/sync.py ../hrms --ref main                      # scan + analyze + graph + code vectors
uv run python scripts/sync.py ../hrms/REQUIREMENTS.md --collection hrms_requirements   # a BRD
uv run python -m engine.graph status ../hrms --route "POST /api/v1/leave/requests"
uv run python -m engine.index ../hrms --ref main --search "reject leave over the limit"
uv run python scripts/benchmark.py ../hrms --ref main                 # retrieval benchmark
uv run python -m engine.retrieve ../hrms --ref main "Change LEAVE-04 so casual leave may be 4 days"   # the context pack
uv run python scripts/eval_retrieval.py ../hrms --ref main            # pack quality and token cost
uv run python -m engine.hook register ../hrms --ref main             # allow the hook/tools to read a repo
uv run python -m engine.hook test "Add a half-day option to leave" --cwd ../hrms   # what the hook would inject
uv run python -m engine.hook off | on | status                        # hook switch
uv run python scripts/ctl.py up | status | doctor | backup | down      # run the platform (see docs/RUNBOOK.md)
uv run python -m engine.graph load ../hrms --ref feature/mobile-client
uv run python -m engine.graph mobile ../hrms --ref feature/mobile-client --route "POST /api/v1/leave/requests"   # Flutter callers of a route
uv run pytest -q                                                      # 293 tests
```

## Appendix C: tests and verification habits
227 tests pass (about 2.5 minutes). Beyond ordinary tests, each phase used **mutation checks** (break the code on purpose, confirm a test fails) and **independent oracles** (FastAPI's own OpenAPI, SQLAlchemy metadata, an independent regex scan, `git grep`) so tests cannot simply agree with the code under test. Test fixtures use throwaway database schemas and collections, never the real audit tables.
