# Project Status — AI Development Context Intelligence Platform

Last updated: 2026-12-16. Full design and decisions: `.claude/context.md` (imported by `CLAUDE.md`).

## Layout
- `context-platform/` — the platform (engine, analyzers, MCP server, hook). Created, empty.
- `hrms/` — sample HRMS test app (FastAPI backend first, Flutter client later). Not created yet.
- App code is read-only for the platform. It must NEVER modify it.
- `CLAUDE.md` + `.claude/context.md` — session context. `STATUS.md` — this file.

## Current phase
Phase 9 (Flutter client + Dart analyzer + cross-platform mapping, HRMS only): DONE (see the 2026-12-28 section at the end). Phase 8 (hook + 8-tool MCP server): DONE for the hook, confirmed live in a Claude Code session on 2026-12-28 (injected 2,320 tokens in 787 ms on a half-day-leave prompt). The MCP server is registered in `.mcp.json` but still needs the user to approve it in an interactive `claude` session (`/mcp`); its 8 tools are verified over stdio only. Next phase waits for the user. Phases 0-7 complete (see the dated sections below).

## Completed phases
- Phase 0 — Setup and verification (2026-12-16)
- Phase 1 — HRMS sample backend (2026-12-16)
- Phase 2 — Repo ingestion and safety (2026-12-17)
- Phase 3 — Python backend analyzer (2026-12-17)
- Environment assessment and roadmap (2026-12-15)

## Completed tasks
- Inspected Mac, installed software, candidate repos
- Created `context-platform/`, `STATUS.md`, `.claude/context.md`, `CLAUDE.md`
- Agreed scope changes (see Important decisions)

## Pending tasks (Phase 0)
- [x] Ollama 0.40.21 running (binary used from app bundle), `qwen3-embedding:0.6b` pulled (639 MB), verified 1024-dim embedding
- [x] Docker Desktop 4.103.0 (Apple Silicon) installed via brew (old Intel app moved to Trash as `Docker-Intel-4.102.0.app`); `postgres:16` (16.16) and `qdrant/qdrant:v1.20.4` pulled and running via `context-platform/docker-compose.yml`
- [x] Python 3.12.13 via uv; `context-platform/.venv` pinned to 3.12 (`.python-version`, `requires-python`)
- [x] `docker-compose.yml`, `.env` (random Postgres password, chmod 600), `.gitignore` created. Ports bound to 127.0.0.1; mem limits 512m/1g
- [x] Acceptance test passed: Postgres responds, Qdrant responds, embed -> upsert -> search round trip ranked leave above payroll
- [x] Hook/MCP contract checked against docs (2026-12-16), see 'Verified Claude Code integration facts'
- [ ] Confirm Ollama availability of benchmark models (Jina v2 code etc.)

## Environment snapshot (2026-12-15)
- Apple M1 Pro, 8 cores, 16 GB, arm64, macOS 27.2.1, 84 GiB disk free
- Installed: Homebrew 7.0.2, git 2.54, uv 0.11.19, Node 26, Flutter 3.50.0, Dart 3.14.0, Docker Desktop 29.10.1 (app present, daemon not checked), Ollama.app (never launched, no CLI, no models), Azure CLI (logged in, azure-devops extension), gh, Postman CLI 1.73, Claude Code 2.1.347, JDK 17, Xcode 27.2
- Python 3.13.9 is Anaconda's and first on PATH. Do not use it for this project.
- Missing: Ollama CLI/models, Postgres and Qdrant (via Docker), pipx

## Software installed by this project
- Ollama server started manually via `/Applications/Ollama.app/Contents/Resources/ollama serve` (not on PATH; log in session scratchpad). Model in `~/.ollama/models` (610 MB).
- Python 3.12.13 (uv-managed).
- Docker Desktop 4.103.0 (brew cask docker-desktop; `docker` symlinked in /usr/local/bin). Images: postgres:16 (738 MB), qdrant/qdrant:v1.20.4 (306 MB).
- Run services: `cd context-platform && docker compose up -d` (stop: `docker compose down`). Data persists in `context-platform/data/`.

## Important decisions
- Backend: Python 3.12 (uv) + FastAPI. No .NET/Roslyn (dropped 2026-12-15). Backend analysis via Python `ast`, FastAPI OpenAPI and SQLAlchemy models.
- Dashboard (Flutter Web) dropped for now (2026-12-15). Engine keeps `/health`, `/stats`, `/docs`.
- Test app: small HRMS (leave, attendance, employees, auth, payroll stub), its own git repo with deliberate test branches. Flutter client later.
- Data stack (option A): Ollama + Qdrant + PostgreSQL 16, with Docker for the last two. pgvector or SQLite are acceptable simplifications if requested.
- Embeddings: Qwen3-Embedding-0.6B via Ollama as default, Jina v2 base code as benchmark challenger. No local chat LLM. Reranker postponed. Embeddings only suggest candidates; parsers/graph establish facts.
- Integration: UserPromptSubmit hook (automatic, 2 s timeout, fails open, intent gate, on/off switch) plus ONE MCP server exposing 8 tools: analyze_requirement, find_relevant_schema, find_relevant_apis, get_dependency_map, get_optimized_context, check_context_freshness, get_business_rules, get_branch_status.
- Token counting is local by default (no repo content sent externally).
- Azure DevOps access read-only; local git first, read-only PAT only when PR data is needed.
- Measure a baseline first (5 real PatientApp feature requests, tokens and tool calls without help) before building everything; drop embeddings if grep+symbols+graph perform nearly as well.

## Roadmap (summary; effort in focused days)
0 Setup (0.5) · 1 HRMS sample backend · 2 Repo ingestion + safety (2) · 3 Python backend analyzer (3–4) · 4 Graph + API mapping, backend side (3) · 5 Incremental indexing + embeddings (3) · 6 Model benchmark (1.5, parallel with 5) · 7 Retrieval + token optimiser (5) · 8 Hook + 8-tool MCP (3) · 9 Flutter HRMS client + Dart analyzer + cross-platform mapping (later) · 10 Hardening + runbook (3)

## Open questions (defaults if unanswered)
- Flutter client for HRMS later? (yes)
- One MCP server with 8 tools? (yes)
- `hrms/` as its own git repo? (yes)
- Keep assistant-added tools 7 and 8? (yes)
- Keep option A (Qdrant + Postgres)? (yes)
- Run the baseline measurement on a real Flutter repo before building the HRMS? (recommended)
- Phase 0 install approval (Ollama CLI + model, Docker images, Python 3.12 ≈ 1.2 GB)

## Known issues / risks
- No real Flutter + backend monorepo is available locally. The HRMS only validates the pipeline and cannot prove token savings.
- Injected context can mislead Claude if stale or wrong, and it costs tokens itself.
- Anaconda Python is first on PATH. Always run through `uv run`.
- Docker Desktop VM defaults to 8 GB of the 16 GB RAM; consider lowering to 3–4 GB in Docker Desktop > Settings > Resources. Docker quit once unexpectedly during first launch; second launch was stable.
- Ollama is started manually (`/Applications/Ollama.app/Contents/Resources/ollama serve`); not yet a login item. Docker containers use restart: unless-stopped.
- Hook `timeout` is in seconds per the docs read in Phase 0; still to be confirmed by a live run once the hook is connected (the hook also has its own 1.8 s watchdog, so a wrong unit cannot hang a prompt).

## 2026-12-17 — Phase 2 complete: repository ingestion and safety
Code: `context-platform/engine/` (stdlib + psycopg), tests in `context-platform/tests/` (123 pass, ~30 s). GitHub: https://github.com/VISHNUP005/Ai-Project (main). Commit/push after every change (user instruction, 2026-12-17).
| Module | Purpose |
|---|---|
| `gitread.py` | Read-only git: allow-list of subcommands (rev-parse, ls-tree, cat-file, log, for-each-ref, diff-tree, merge-base), write-flags refused, hooks/fsmonitor/pager/config disabled, symlinks and submodules not followed, reads any branch from the object store with no checkout |
| `rules.py` | Path rules (`RULES_VERSION` 2026-12-17.1): excluded dirs, secret/credential file names (content never read), generated/lock files, data/db files, binaries, >512 KB, unknown types |
| `scanners.py` | Secret scanner (high = block file, medium = redact value), PII/patient guard (strong IDs, >=5 distinct emails/phones, data-like file names), prompt-injection phrase flags. Findings hold rule+line only, never the value |
| `untrusted.py` | Wraps released content in `<repo_content untrusted="true" ...>`; envelope escapes neutralised |
| `audit.py` | Postgres schema `audit`: `repo_access_log`, `scan_runs`, `scan_file_decisions`; UPDATE/DELETE rejected by triggers; no audit DB = no repo access (unless `--no-audit` dry run) |
| `scan.py` | `evaluate()`, `scan_repo()`, `read_safe()` (the only sanctioned way for later phases to get file text), CLI |
Run: `cd context-platform && uv run python -m engine.scan <repo> --ref <branch> [--all-branches] [--show blocked|redacted|excluded|all] [--json] [--no-audit]`
Software added: `psycopg[binary]` (+pytest dev) in context-platform/.venv only (~18 MB total venv).
Results: HRMS main 78 files (74 allowed, 3 redacted demo-password lines in tests, 1 lockfile excluded); the 3 test branches 80 files each; PatientApp-Mobile-PromptDev `dev` 603 files: 382 allowed, 221 excluded (binary 140, unsupported 30, excluded dirs 25, generated 21, sensitive-name 3, too large 2), 0 blocked, 0 redacted. Cross-checked with `git grep`: no secrets, no secret-named files tracked. The repo's working tree/branch were untouched.
Found and fixed during the phase: `.env.example` was dropped as unknown type; email rule mistook `Icon@2x.png` for an address and counted one repeated address as a data dump (both fixed, regression tests added); two of my own tests were too loose (found by deliberately breaking the code; mutation checks now fail as they should).
Known limits: secret detection is pattern-based (no entropy scan, a default in `os.environ.get("X", "value")` is not flagged); PII rules tuned for Indian/US formats; Postgres schema created with `CREATE IF NOT EXISTS` (no Alembic yet); audit rows for the 2 PatientApp runs show the pre-fix result too (append-only by design).
Operational: after reboot start Docker Desktop (`open -a Docker`), `docker compose up -d`, and Ollama if embeddings are needed.
HRMS test-bed branches live only in local `hrms/.git`; GitHub copy has hrms `main` files as plain files. To refresh them: move `hrms/.git` aside, `git add hrms`, restore (see 2026-12-16 commit).

## 2026-12-17 — Phase 3 complete: Python backend analyzer
Code: `context-platform/engine/analyze.py` + `engine/analyzers/pybackend/` (project, structure, routes, rules, calls, compare, facts). Facts format: `context-platform/docs/FACTS.md`. Tests: 169 pass in total (46 new; ~50 s). No new packages.
Run: `cd context-platform && uv run python -m engine.analyze ../hrms --ref main [--out facts.json] [--route "POST /api/v1/leave/requests"] [--openapi openapi.json] [--no-audit]`
Design: purely static (`ast`), repository code is never imported or executed; reads only through Phase 2 (`scan_repo`), so excluded/blocked files are never analysed and every read is audited. FastAPI's OpenAPI and SQLAlchemy metadata are used only as a TEST oracle (`tests/oracle/hrms_oracle.py` runs the HRMS app in its own venv).
Extracts: routes (prefixes resolved through include_router chains incl. loops), parameters/body/response/status, auth (security-scheme dependency = same signal FastAPI uses; role from `require_role(Role.X)` factory = medium), Pydantic schemas, enums, SQLAlchemy tables, validations (raise + guard + status/code/message), constants, rule-ID annotations, requirement coverage, call/reference edges, endpoint->service->repository->table chains.
Results on HRMS: main = 58 modules, 176 functions, 55 classes, 37 routes (2 public), 31 schemas, 7 enums, 10 tables, 65 validations (40 without a rule ID), 156 rule mentions, 28 constants, ~450 edges, 0 unresolved. Full analysis takes ~2 s.
Verification: static results equal FastAPI OpenAPI + SQLAlchemy metadata on all 4 branches (37/37/37/41 routes; 30 schemas, 7 enums, 10-11 tables, 100+ columns compared); the comparison catches 8 deliberate tamperings; every edge/rule/validation/constant/route/table cites a line whose text contains what is claimed; rule IDs equal an independent regex scan; 5 deliberate code breakages (mutations) were each caught by the tests.
Branch truth found: geofence adds ATT-07 logic (+4 constants); half-day adds `duration_type` column but LEAVE-07 is only a declaration; regularization adds 4 routes + table, REG-* not implemented; main: REG-01..08 not referenced, ATT-07/ATT-12/LEAVE-07 only in a docstring range, every implemented rule has a test except ATT-11.
Fixed during the phase: dependency factories (`require_role` returns `_check`) were not followed -> roles missing and a spurious `minimum` parameter; `ast.walk` Load-context crash; own-line `# RULE-ID` comments not linked to the guard's raise; unresolved router prefixes silently became "" (now shown as `«?»`, low confidence, listed under unresolved); coverage status "annotated" overstated stubs/declarations (now 6 distinct statuses).
Known limits: see docs/FACTS.md (no type inference for calls on variables; mounts/websockets/class-based deps not handled; read vs write not proven; Python only).
Attempted and blocked: an UPDATE against the real audit table (to demo append-only) was blocked by the permission classifier; dropped, covered by tests on a throwaway schema.

## Next steps
1. User confirms Phase 3; then Phase 4: Postgres graph schema (nodes, edges, evidence, snapshots per branch/commit), load the facts, branch/status labels (contract found / backend found / committed / merged / verified / unknown). Open: baseline measurement on a real Flutter repo; Docker VM memory (8 GB).


## 2026-12-17 Phase 4: graph and API mapping (backend side) - DONE
| Item | Result |
|---|---|
| `engine/graph/build.py` | facts -> nodes/edges, every edge has file+line evidence and confidence; dangling edges dropped and counted (0 on HRMS); digests ignore line moves, detect logic edits |
| `engine/graph/store.py` | Postgres schema `graph`: repos, snapshots (unique per repo+commit+analyzer+safety version, so loads are idempotent), snapshot_refs, nodes, edges, verifications; staleness check per ref |
| `engine/graph/queries.py` | recursive-CTE reach/callers, route trace, routes reaching a table, requirement trace, branch diff |
| `engine/graph/status.py` | per-branch labels: contract found / backend found (stub vs implemented) / committed / merged / contract verified / implementation status unknown, each with its basis; merged uses git ancestry or identical implementation on a fresh default branch |
| CLI | `uv run python -m engine.graph load|snapshots|trace|callers|table|req|find|diff|status|verify` |
| `scripts/sync.py` | the one command from `.claude/sync-instructions.md`; stops on first failure; reports step 5 as NOT RUN |
| Tests | 195 pass (23 graph, 2 sync). SQL reach equals the Phase 3 chains for every route on all 4 branches; graph requirement statuses equal Phase 3 coverage; 6 mutations each caught |
Known limits: stub detection only sees NotImplementedError / HTTP 501 within depth 1; "implemented" does not mean correct; verified needs an OpenAPI export (test oracle only so far); no Azure DevOps PR data yet (Phase 10).
Next: Phase 5 (incremental indexing + code embeddings) - waiting for approval.


## 2026-12-24 Phase 5: incremental code indexing and embeddings - DONE
| Item | Result |
|---|---|
| `engine/index/chunks.py` | one chunk per function/method/class (decorators included); header has file/module/layer/signature/routes, no line numbers, so moved code is not a change; secret-like chunks withheld; long ones truncated with a visible marker |
| `engine/index/indexer.py` | content-addressed Qdrant points: unchanged code is never re-embedded; payload `commits` + `locations` tag each chunk with the commits it exists in; cleanup of a ref's old commit (unless another ref uses it) and deletion of vanished code; model-mismatch guard |
| Search | `--search` is restricted to the commit a ref was indexed at, reports STALE if the branch moved, wraps hits as untrusted, flags injection-like text |
| State | Postgres schema `index_state` (ref -> indexed commit) |
| `sync.py` | step 5 now real; `--skip-embed`, `--code-collection` |
| Real run (HRMS) | main 231 chunks; re-run embedded 0; geofence branch embedded 4, reused 229 |
| Tests | 210 pass (15 new, fake embedder, throwaway collection); 8 mutations: 7 caught, 1 equivalent |
Not built: local overlay for uncommitted edits (only committed code is indexed); Python only (Dart in Phase 9). Collections `hrms_code` (half-day branch) exist from testing.
Incident: Docker Desktop stopped mid-session; restart it and Ollama after a reboot.
Next: Phase 6 (embedding benchmark; Jina v2 code may need PyTorch ~2 GB: will ask first) - waiting for approval.


## 2026-12-24 Phase 6: embedding benchmark - DONE (on HRMS)
Harness `scripts/benchmark.py`, queries `bench/hrms_queries.json`, results `docs/benchmarks/hrms_models_compare.json`. Compared Qwen3-Embedding-0.6B, nomic-embed-text, mxbai-embed-large, Jina v2 base code (community Ollama build) and BM25. Decision: KEEP Qwen3-Embedding-0.6B + query instruction (paraphrase MRR 0.79 vs 0.60-0.62 for the others; BM25 0.33; naive BM25+vector fusion worse than vectors alone). Installed with approval: 3 extra Ollama models, 1.2 GB (removable with `ollama rm`). Caveats: 231 chunks, own queries; repeat on a real repo before relying on it. Phase 7 must add the query instruction at search time. Full write-up: `PHASEDOCUMENTATION.md`.
Next: Phase 7 (retrieval + token optimiser) - waiting for approval; open: baseline measurement on a real repo.


## 2026-12-24 Phase 7: retrieval and token optimiser - DONE (on HRMS)
`engine/retrieve/` (analyze, tokens, pack, CLI): intent gate, exact + semantic candidates, graph expansion, priority packing into a token budget, always-present MISSING/UNVERIFIED section, one untrusted envelope, audit (prompt hash only), cache keyed on branch head. Run: `uv run python -m engine.retrieve <repo> --ref main "requirement" --budget 4000`. Eval (`scripts/eval_retrieval.py`): graph raises any-recall 0.78 -> 0.87 (paraphrases) and 0.74 -> 0.92 (requirement wording); 12/12 unrelated prompts inject nothing; 227 tests pass; 8/9 mutations caught. HONEST: no token savings shown on HRMS (pack ~ cost of reading the right files); needs a large real repo. Not built: uncommitted-edit overlay, Dart. Next: Phase 8 (hook + 8-tool MCP) - waiting for approval; open: PatientApp baseline.

## 2026-12-24 Phase 8: hook + 8-tool MCP server - BUILT, NOT YET CONNECTED
New: `engine/registry.py` (only repos in `config/repos.json` can be read), `engine/tools.py` (the 8 tools), `engine/mcp_server.py` + `mcp_server/server.py` (stdio JSON-RPC, no SDK, no new dependency), `engine/hook.py` + `hooks/user_prompt_submit.py`, `config/*.example.json`. Tests: `tests/test_phase8.py` (33); full suite 259 + 1 passing; 12/12 effective mutations caught (one survivor was a faulty mutation and exposed a test gap, now closed).
- Hook: fails open (any error/timeout = inject nothing, exit 0), 1.8 s watchdog, off switch (`CTX_HOOK=off` or `python -m engine.hook off`), slash commands and non-feature prompts skipped, output kept under Claude Code's 10,000 character cap by rebuilding smaller (never truncating), log holds a prompt hash and timings only. Measured on HRMS: 0.78 s for a feature prompt, 0.17 s for a non-feature prompt, 0.03 s outside a registered repo.
- MCP: the 8 agreed tools, read-only, every result wrapped as untrusted data and flagged with `ref`, `commit`, `stale`; every call audited with a query hash; no audit = no access. Ran all 8 over real stdio against HRMS.
- Speed fix: git answers are shared within one pack (`GitRepo(memo=True)`): 1.4 s -> 0.78 s with identical output.
- NOT done: writing `.claude/settings.json` / `.mcp.json` (needs approval), a live test inside Claude Code, a local overlay for uncommitted edits, Dart.
- Activate (after approval): `config/claude-settings.example.json` -> `.claude/settings.json`, `config/mcp.example.json` -> `.mcp.json`; register the repo: `uv run python -m engine.hook register ../hrms --ref main`.

## 2026-12-28 Phase 8 connected (approved by user: "start")
Wrote `.claude/settings.json` (UserPromptSubmit hook, timeout 3) and `.mcp.json` (context-platform stdio server) from `config/*.example.json`; registered `hrms` (main) with cwds `hrms/` and the project root. Cold first prompt after starting Docker/Ollama took 3.5 s (the hook's 1.8 s watchdog would skip it: fails open); warm it is about 0.8 s. MCP server shows "Pending approval": the user must run `claude` in the project and approve it. Live test inside a Claude Code session still to do.

## 2026-12-28 Phase 8 confirmed by user
Live hook check passed: non-feature prompt skipped (352 ms), feature prompt injected (787 ms, log has hash only). Pack quality note: right route/schema/code surfaced, one irrelevant route (GET /api/v1/attendance/me) and ~40 items omitted for budget (listed by name). Half-day branch `feature/half-day-leave` has schema/enum/migration but no change to `leave/service.py`. Open: MCP approval, PatientApp baseline, Phase 9 (Dart), Phase 10.

## 2026-12-28 Phase 9: Flutter client, Dart analyzer, cross-platform mapping - DONE (HRMS only)
Scope: sample HRMS only; no real app repo was touched. `hrms/mobile/` (14 Dart files) on branch `feature/mobile-client`; `hrms/main` unchanged. Dart extractor (`engine/analyzers/dart/`, parse-only via `package:analyzer` 7.6.0 from the local pub cache, nothing downloaded), Python linking (`mobile.py`), graph nodes/edges, Dart chunks in the vector index, pack section `MOBILE CLIENT CALLERS`, tools `get_dependency_map`/`find_relevant_apis` extended, CLI `python -m engine.graph mobile`. On the client: 14 HTTP calls, 12 linked to the right route, 2 reported unresolved (a run-time path; an endpoint the backend does not have). Chains carry `exact` / `class-level` precision. Tests: 18 new, full suite 278 passed, 10/10 mutations caught. Limits: only repository/ApiClient conventions, no dio/http direct calls, no JSON field-name comparison yet. Re-run `sync.py` for existing branches to get analyzer 0.2.0 snapshots. Next: Phase 10 (hardening, runbook, read-only Azure DevOps PR status) - waiting for approval. Still open: MCP approval in `claude`, any baseline measurement (user has said not to touch real app repos).

## 2026-12-31 Phase 10 (part 1): hardening and runbook - DONE; Azure DevOps part NOT built
`scripts/ctl.py` (up/down/status/doctor/backup), hook log rotation, `docs/RUNBOOK.md`. Backup verified by restoring into a scratch database (identical counts). 15 new tests, 10/10 mutations caught. Azure DevOps read-only PR/merge status is NOT built: it needs a read-only token and reads a real project, which the user has not approved (they asked not to touch real app repos). Open: MCP approval in `claude` (/mcp). The audit database holds path/decision metadata (no contents) from the Phase 2 scan of a real app repo; it is append-only by design and was left alone.

## 2026-12-31 Decision: Azure DevOps dropped
User: forget Azure DevOps, connect nothing, use GitHub only if required. Nothing external is connected; "merged" status stays git-history based. Roadmap Phases 0-10 are complete (Phase 8 MCP still needs the user's one-time approval in `claude` /mcp). Optional later: a PatientApp baseline (only if the user asks; real app repos are off limits until then), JSON field-name comparison between Dart models and backend schemas, overlay for uncommitted edits.

## 2026-12-31 Everything pushed
Main repo up to date. The sample `hrms/` repo (no remote) was pushed to the same GitHub repo as `hrms/main` and `hrms/feature/*` (5 branches, no secret-like files in history), so the Flutter client source and the test branches are no longer only on this Mac. See RUNBOOK section 10.
