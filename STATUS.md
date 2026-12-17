# Project Status — AI Development Context Intelligence Platform

Last updated: 2026-12-16. Full design and decisions: `.claude/context.md` (imported by `CLAUDE.md`).

## Layout
- `context-platform/` — the platform (engine, analyzers, MCP server, hook). Created, empty.
- `hrms/` — sample HRMS test app (FastAPI backend first, Flutter client later). Not created yet.
- App code is read-only for the platform. It must NEVER modify it.
- `CLAUDE.md` + `.claude/context.md` — session context. `STATUS.md` — this file.

## Current phase
Phase 1 — HRMS sample backend: COMPLETE and verified (awaiting user confirmation to start Phase 2). Phase 0 complete (benchmark-model availability check deferred to Phase 6).

## Completed phases
- Phase 0 — Setup and verification (2026-12-16)
- Phase 1 — HRMS sample backend (2026-12-16)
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
- Timeout units for hook `timeout` stated as seconds in docs but not explicitly confirmed; test with a real hook in Phase 8. Settings page not fetched.

## Next steps
1. User answers the open questions and approves Phase 0 installs.
2. Decide on the baseline measurement against a real Flutter repo.
3. Begin Phase 0, updating this file after each step.

## Verified Claude Code integration facts (docs: code.claude.com/docs/en/hooks.md, mcp.md)
- UserPromptSubmit stdin JSON: session_id, transcript_path, cwd, permission_mode, hook_event_name, prompt (plus prompt_id, optional session_title, attachments on v2.1.348+).
- Inject context on exit 0 via plain stdout OR JSON `{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"..."}}`.
- Exit 2 blocks the prompt. A timeout cancels the hook, discards its output and lets the prompt through (fail-open) unless `onFailure: "block"` is set.
- Hook default timeout 30 s; set `timeout` on the hook entry (target 2).
- **additionalContext / stdout cap: 10,000 characters** (~2.5k tokens). Larger output is saved to a file with a 2,000-char preview. The context pack must fit in this.
- Config: `.claude/settings.json` (shared), `.claude/settings.local.json` (gitignored). UserPromptSubmit has no matcher.
- MCP: project `.mcp.json`, stdio entries need command/args/env. Interactive sessions ask approval for project servers.
- MCP tool search is on by default: tool definitions are deferred, only names load at session start. So 8 tools in one server cost little context. `alwaysLoad` can override per server.

## 2026-12-16 — Requirements loaded into Qdrant (early ingestion test, ahead of Phase 5)
- `hrms/REQUIREMENTS.md` written (v1.0 DRAFT, awaiting user approval of section 13 defaults).
- `context-platform/scripts/ingest_markdown.py` (stdlib only): chunks markdown (one chunk per business-rule row, otherwise by heading), embeds with qwen3-embedding:0.6b, replaces all points of the source file, stores in Qdrant collection `hrms_requirements` (94 points, 1024 dims, cosine; payload indexes on source/type/rule_id).
- `context-platform/scripts/search_test.py`: semantic search test using the Qwen3 query-instruction prefix.
- Containers had stopped (Docker restart); `docker compose up -d` brought them back, data persisted.
- Early retrieval observations (single embedding model, 5 queries): half-day -> LEAVE-07 rank 1; geofence -> ATT-07 rank 2; payslip -> payroll stub rank 5; regularize missed check-out -> REG-01 rank 8 (ATT-13 rank 2). Pure vector search is imperfect: combine with exact/ID/keyword search and rerank (Phase 7). These queries are a seed for the Phase 6 benchmark set.

## 2026-12-16 — Phase 1 complete: HRMS backend
Location: `hrms/` (own git repo, local only, no remote, nothing pushed). Backend: `hrms/backend/` (uv project, Python 3.12.13, FastAPI 0.168, SQLAlchemy 2.1, Alembic, SQLite).
- Requirements approved by user (REQUIREMENTS.md v1.0, 61 business rules with IDs).
- 37 API endpoints, 10 tables, 4 background jobs (APScheduler optional, HRMS_ENABLE_SCHEDULER=1), seed script (17 employees), README.
- Layout per module: router.py -> service.py -> repository.py -> models.py (+ schemas.py). Cross-module deps: attendance -> leave/holidays/employees repos; reports -> attendance/leave/holidays/employees; leave -> holidays/employees.
- Verified: 135 tests pass on main (98 test functions, parametrised), every rule ID on main has code + a test reference; migrations apply, roll back, and `alembic check` is clean; real server run (check-in/out, leave apply/approve, role block, payroll 501).
- Run: `cd hrms/backend && uv sync && uv run alembic upgrade head && uv run python seed.py && uv run uvicorn app.main:app`. Demo password Passw0rd! (HRMS_SEED_PASSWORD overrides). Demo data only.
- Extras beyond the spec (documented in code): POST /employees/{id}/role (ADMIN), error codes DUPLICATE (409), NON_WORKING_DAY (422), NOT_IMPLEMENTED (501); leave requests may not span two calendar years; HR-approved working days are a config set (no table in spec).
- Fixed during build: JWT `iat` was validated against the system clock instead of the app clock (security.decode_token now uses app.clock only).

### Git test-bed (hrms repo) — states for platform testing
| Branch | Commits ahead of main | State |
|---|---|---|
| main (61513e8) | — | Baseline, 135 tests. No geofence, no half-day logic, no regularization, payroll = 501 stub |
| feature/geofence (90a7303) | 1 | ATT-07 fully implemented + tests (150 tests). NOT merged |
| feature/half-day-leave (1dabc6c) | 1 | `duration_type` in model, migration, schema; service ignores it (LEAVE-07, ATT-12 not implemented); 3 strict-xfail tests |
| feature/regularization-api (735e983) | 1 | Endpoints, schemas, table, migration present; service raises NotImplementedError -> HTTP 501 (REG-01..08 not implemented) |
Merge-conflict potential: geofence and regularization both edit attendance/service.py.

## Next steps
1. User confirms Phase 1 and decides: baseline measurement on a real Flutter repo first (recommended earlier), then Phase 2 (repo ingestion + safety).
2. Phase 2: git read-only layer, include/exclude rules, secret scanner, audit log. Test against hrms/ (all four branches).
