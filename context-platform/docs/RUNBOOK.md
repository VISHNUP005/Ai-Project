# Runbook: running the context platform day to day

Everything runs on your Mac, bound to 127.0.0.1. Commands are run from `context-platform/`.

## 1. Start, stop, check
| Want to | Command |
|---|---|
| Start everything (Docker, Postgres, Qdrant, Ollama) and wait until each answers | `uv run python scripts/ctl.py up` |
| See what is running, which repos are indexed and whether they are current | `uv run python scripts/ctl.py status` |
| Same, plus the command that fixes each problem (exit code 1 if a required piece is broken) | `uv run python scripts/ctl.py doctor` |
| Stop everything (data is kept) | `uv run python scripts/ctl.py down` (add `--keep-docker` to leave Docker Desktop open) |
Memory while running: Postgres up to 0.5 GB, Qdrant up to 1 GB (container limits), Ollama about 1.2 GB with the embedding model loaded, plus Docker Desktop's own VM.
`down` never deletes containers or volumes. **Never run `docker compose down -v`**: it deletes `data/`, including the audit log.

## 2. Routine work
| Situation | What to do |
|---|---|
| A repo has new commits, a new branch, or the requirements changed | `uv run python scripts/sync.py <repo> --ref <branch>` (add `--docs <file.md>` for a BRD). `status` shows stale branches. |
| Add a repo for the hook and tools | `uv run python -m engine.hook register <repo> --ref main [--cwd <folder where Claude runs>]` |
| See what the hook would add to a prompt | `uv run python -m engine.hook test "your prompt" --cwd <repo>` |
| Pause the automatic hook | `uv run python -m engine.hook off` (`on` to resume) |
| Is the hook working? | `tail logs/hook.log`: outcome, reason, milliseconds, a prompt hash (never the prompt). Rotates at 1 MB (`hook.log.1`). |
| Flutter repos | need the Dart SDK on PATH; otherwise only the Python side is analysed and the report says so |

## 3. Backup and restore
What can and cannot be rebuilt:
| Data | Rebuild? |
|---|---|
| Graph, index state, vectors (Qdrant) | Yes: `scripts/sync.py` from git |
| **Audit log** (`audit.*` in Postgres): who/what read which repo, every retrieval and tool call | **No.** Back it up. |
`uv run python scripts/ctl.py backup` streams `pg_dump` into `data/backups/postgres-<time>.sql.gz` (permissions 600, newest 7 kept, a failed dump leaves no file). Do this before upgrades and now and then; copy the file somewhere off the machine if the audit trail matters.
The dump contains file paths and decisions from scans (including the earlier read-only scan of a real app repo in Phase 2), but no file contents and no secret values (checked: no key or token patterns). Treat it as private.
Restore into an **empty** scratch database first to check it (verified: identical audit, graph and snapshot counts):
```bash
U=$(grep ^POSTGRES_USER .env | cut -d= -f2)
docker exec ctx-postgres psql -U $U -d postgres -c "CREATE DATABASE restore_check"
gunzip -c data/backups/postgres-XXXX.sql.gz | docker exec -i ctx-postgres psql -U $U -d restore_check -v ON_ERROR_STOP=1 >/dev/null
docker exec ctx-postgres psql -U $U -d restore_check -Atc "select count(*) from audit.repo_access_log"
docker exec ctx-postgres psql -U $U -d postgres -c "DROP DATABASE restore_check"
```
A real restore is the same with an empty replacement database (stop the hook first); do not restore over a live database.

## 4. Where things are
| What | Where |
|---|---|
| Postgres data, Qdrant data, backups | `context-platform/data/` (git-ignored) |
| Passwords/ports | `context-platform/.env` (git-ignored, never printed) |
| Repos the hook/tools may read | `config/repos.json` (git-ignored) |
| Hook on/off file | `config/hook.off` |
| Claude Code wiring | `../.claude/settings.json` (hook), `../.mcp.json` (MCP server) |
| Logs | `logs/hook.log`; container logs: `docker compose logs` |

## 5. Upgrades
| Change | Consequence |
|---|---|
| New embedding model | vectors from different models cannot be mixed: use a new collection or re-index (the indexer refuses to mix) |
| Analyzer version bump (e.g. 0.1.0 -> 0.2.0 in Phase 9) | new snapshots are created on the next `sync.py`; old ones stay valid |
| Dart extractor changed | its compiled kernel (`engine/analyzers/dart/.build/`) rebuilds automatically |
| Qdrant/Postgres image | back up first (`ctl.py backup`); images are pinned in `docker-compose.yml` |

## 6. Troubleshooting
| Symptom | Likely cause and fix |
|---|---|
| Hook adds nothing | `engine.hook test ...` prints the reason: not a feature prompt, folder not registered, repo not synced, switched off, services down. Services down means it silently adds nothing by design. |
| First prompt after starting Docker/Ollama is skipped | cold start over the 1.8 s limit; the next one is fast |
| `doctor` says model missing | `ollama pull qwen3-embedding:0.6b` (about 0.6 GB) |
| Pack says STALE | the branch moved: run `sync.py` |
| MCP tools not available in Claude Code | the server needs your approval once: run `claude` in the project, `/mcp` |
| `not running: ...` in sync | `ctl.py up` |
| Ports in use | change them in `.env`, then `docker compose up -d` |

## 7. Safety checklist (what the platform guarantees, and what it does not)
* Read-only toward application repos: allow-listed git commands only; it never commits, pushes, merges, checks out or deploys.
* Files with secrets, `.env`, keys, certificates, generated/build folders and high-density personal data are excluded or redacted before analysis or embedding; every read is audited and no audit means no read.
* Repo text reaches Claude only inside an `untrusted` envelope; instructions inside code or comments are data.
* The hook never blocks a prompt and never stores the prompt; tools only read registered repos.
* Not covered: uncommitted edits (never indexed); Dart calls outside the repository/API-client convention; the audit log is append-only in the database but is not tamper-proof against someone with database admin rights.

## 8. Not included, by decision
Azure DevOps integration was dropped (2026-12-31): the platform connects to nothing external. "Merged" status comes from git history only (with its basis shown). GitHub could be used later only if a task needs it and you ask.

## 9. Removing it
1. `uv run python -m engine.hook off`; delete the `hooks` entry from `.claude/settings.json` and `.mcp.json` (or the files).
2. `uv run python scripts/ctl.py backup` if you want to keep the audit log, then `uv run python scripts/ctl.py down`.
3. Delete `context-platform/` (and `docker compose down -v` first if you want the data gone).

## 10. The sample HRMS repo on GitHub
`hrms/` is its own git repo with no remote. Its branches are pushed to the same GitHub repo under the `hrms/` prefix (`hrms/main`, `hrms/feature/geofence`, `hrms/feature/half-day-leave`, `hrms/feature/regularization-api`, `hrms/feature/mobile-client`). To rebuild `hrms/` on a new machine: `git clone -b hrms/main <repo-url> hrms`, then fetch the other `hrms/feature/*` branches and create local branches without the prefix (the tests expect `feature/geofence` etc.). After changing `hrms/` push again with the same refspecs, e.g. `git -C hrms push <repo-url> main:refs/heads/hrms/main`.
