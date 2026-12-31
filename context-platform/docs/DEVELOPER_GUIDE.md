# Developer guide: keeping the platform up to date

Use this when a requirements document (BRD) is added or edited, or when a feature or code changes.
You run **one command**; it does the checks, analysis and storing for you. It only *reads* your repo
(never commits, pushes, merges or edits it).

> Short version: `uv run python scripts/ctl.py up` starts everything, `status`/`doctor` check it, `down` stops it. Full operations guide: `docs/RUNBOOK.md`.

## 1. Start the services (once per day / after a reboot)
```bash
cd context-platform
docker compose up -d        # Postgres (facts, graph) + Qdrant (vectors). Open Docker Desktop first if it is not running.
open -a Ollama              # the local embedding model (qwen3-embedding:0.6b)
```
Check: `docker compose ps` shows both containers up.

## 2. What changed? Run the matching command

| You changed... | Run |
|---|---|
| A BRD / requirements `.md` (new or edited) | `uv run python scripts/sync.py path/to/BRD.md --collection <project-name>` |
| Code: new feature, edit, new commit or branch | `uv run python scripts/sync.py path/to/repo --ref <branch>` |
| Both | `uv run python scripts/sync.py path/to/repo --ref <branch> --docs path/to/BRD.md --collection <project-name>` |

Example for the sample app:
```bash
uv run python scripts/sync.py ../hrms --ref main
uv run python scripts/sync.py ../hrms/REQUIREMENTS.md --collection hrms_requirements
```
Use the same `--collection` name every time for the same project (re-running replaces that file's old chunks, so nothing is duplicated).
Commit your code first: the platform analyzes **committed** code on the branch, not uncommitted edits.

## 3. What the command does (in order)
| Step | What | Where it is stored |
|---|---|---|
| 0 | Checks the services are running | - |
| 1 | Safety scan: skips or redacts secrets, `.env`, keys, patient/production data; logs every file read | Postgres `audit` |
| 2 | Analyze the code: routes, tables, schemas, business rules, who-calls-whom, each with file:line proof | in memory |
| 3 | Store the dependency graph for that branch + commit | Postgres `graph` |
| 4 | Vectorize the BRD: split into chunks, turn each into numbers with the local model | Qdrant |
| 5 | Vectorize code: one chunk per function/class; only changed chunks are re-embedded; tagged with the commit | Qdrant `<repo>_code` (name it with `--code-collection`) |

It stops at the first failure and prints a summary. Re-running when nothing changed is safe.

## 4. Check it worked
```bash
uv run python -m engine.index ../hrms --status                    # code vectors: each branch up to date or STALE
uv run python -m engine.graph snapshots ../hrms                    # each branch: "up to date" or STALE
curl -s localhost:6333/collections/<project-name> | jq .result.points_count   # BRD chunks stored
```
`STALE` means the branch has new commits since it was indexed: run the sync again.

## 5. Ask questions of what is stored
```bash
uv run python -m engine.graph status ../hrms --route "POST /api/v1/leave/requests"   # is it implemented / stub / merged?
uv run python -m engine.graph status ../hrms --req LEAVE-07                          # is this requirement in code?
uv run python -m engine.graph trace  ../hrms --ref main --route "POST /api/v1/leave/requests"   # handler -> functions -> tables -> rules
uv run python -m engine.graph diff   ../hrms main feature/geofence                   # what a branch changed
uv run python -m engine.index ../hrms --ref main --search "reject leave over the limit"   # find code by meaning (candidates, not proof)
```

## 6. See what Claude would be given for a requirement
```bash
uv run python -m engine.retrieve ../hrms --ref main "Change LEAVE-04 so casual leave may be 4 days" --budget 4000
```
Prints the context pack: matched requirements, API contracts, business rules (verbatim), tables and schemas, dependency chain, candidate code, and a `MISSING / UNVERIFIED` list. Prompts that are not feature requests, or match nothing, print `NOTHING INJECTED`. The branch must have been synced first (step 2 above).

## 6a. Flutter apps (Phase 9)
If the repo has Dart code under `lib/`, `sync.py` analyses it automatically (the Dart SDK must be on PATH; if not, the Python side still works and the report says Dart was skipped). Who calls a backend route from the mobile app:
```bash
uv run python -m engine.graph mobile ../hrms --ref feature/mobile-client --route "POST /api/v1/leave/requests"
uv run python -m engine.graph mobile ../hrms --ref feature/mobile-client --fn "dcls:mobile/lib/features/leave/leave_list_screen.dart::LeaveListScreen"
```
`exact` means proven calls only; `class-level` means the screen uses a bloc that reaches the call. Calls the tool could not match to exactly one route are listed under `unresolved` (run `uv run python -m engine.analyze ../hrms --ref feature/mobile-client --out facts.json` and look at `dart.unresolved`).

## 6b. The automatic hook and the MCP tools (Phase 8)
Only repositories you register can be read: `uv run python -m engine.hook register ../hrms --ref main`.
`uv run python -m engine.hook test "Add a half-day option to leave" --cwd ../hrms` shows exactly what the hook would add to a prompt (and how long it took).
Turn the automatic hook off or on: `uv run python -m engine.hook off` / `on` (or `CTX_HOOK=off` in the environment). `status` shows the state and registered repos. The hook never blocks a prompt: if anything fails it adds nothing. Its log (`logs/hook.log`) has timings and a hash of the prompt, never the prompt.
Connecting it to Claude Code is a separate, approved step: see `config/claude-settings.example.json` and `config/mcp.example.json`.

## 7. If something goes wrong
| Message | Fix |
|---|---|
| `not running: qdrant` / `postgres` | `docker compose up -d` |
| Hook adds nothing / is slow | `uv run python -m engine.hook test "<prompt>" --cwd <repo>` prints the reason; check `logs/hook.log`; is the repo registered and synced? |
| `not running: ollama` | `open -a Ollama`, wait a few seconds |
| Files `blocked` or `redacted` in step 1 | Working as intended (a secret or personal data was found). Remove it from the repo; do not work around it. |
| `not indexed` when querying | Run the sync for that branch first |

Remember: switching the embedding model means re-vectorizing everything. Keep different projects in different collections.
