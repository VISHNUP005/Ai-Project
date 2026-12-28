# Sync instructions: what to do when a BRD, feature or code changes

> Developers: see `context-platform/docs/DEVELOPER_GUIDE.md` for the plain step-by-step version.

Rule for Claude Code in this project: **whenever the user adds a new BRD/requirement document, changes a feature,
or adds/changes code, bring the platform's stores up to date by running the sync steps below, then report what happened.**
Do not skip steps silently, and never index secrets or patient/production data.

## The one thing to run (target)
```bash
cd context-platform
uv run python scripts/sync.py <path-to-repo-or-doc> --ref <branch> [--collection <name>]
```
`sync.py` runs every step below in order, stops on the first failure, and prints a status line per step.
**Status: built.** Examples: `sync.py ../hrms --ref main` (steps 0-3), `sync.py ../hrms/REQUIREMENTS.md --collection hrms_requirements` (steps 0, 4),
`--docs a.md b.md` adds step 4 to a repo run. Step 5 (code vectors) runs for repo targets; `--skip-embed` skips steps 4-5; `--code-collection` names the code collection. The manual steps below remain valid.

## What each trigger needs
| What changed | Steps that must run |
|---|---|
| New or edited BRD / requirements `.md` | 1 safety check, 4 vectorize the document |
| New feature, edited code, new commit or branch | 1 safety check, 2 analyze, 3 store graph/dependencies, 5 vectorize code |
| Both | all five steps |

## Steps (what they do and why)
| # | Step | Command | Result | Status |
|---|---|---|---|---|
| 0 | Services up | `docker compose up -d` (in `context-platform/`), Ollama running | Postgres 5432, Qdrant 6333, Ollama 11434 respond | works |
| 1 | Safety check | `uv run python -m engine.scan <repo> --ref <branch>` | Secrets, `.env`, patient data, generated files excluded or redacted; every read audited | works (Phase 2) |
| 2 | Analyze | `uv run python -m engine.analyze <repo> --ref <branch>` | Routes, schemas, tables, rules, call/dependency edges, each with file:line evidence. Repos with Flutter/Dart under `lib/` also get widgets, blocs, repositories and their links to backend routes (needs the Dart SDK on PATH) | works (Phase 3, Dart in Phase 9) |
| 3 | Store graph and dependencies | `uv run python -m engine.graph load <repo> --ref <branch>` | Facts saved per branch+commit in Postgres (nodes, edges, evidence) | works (Phase 4) |
| 4 | Vectorize a BRD/doc | `uv run python scripts/ingest_markdown.py <doc.md> --collection <name>` | Doc split into chunks (one per rule row), embedded by Qwen3 via Ollama, stored in Qdrant; re-running replaces that file's old chunks | works |
| 5 | Vectorize code | `uv run python -m engine.index <repo> --ref <branch> [--collection N]` (search: `--search "text"`, status: `--status`) | Code chunked by function/class/method; only chunks whose content changed are re-embedded; stored in Qdrant tagged with the commits they exist in; old commits and deleted code cleaned up | works (Phase 5) |

## Manual steps (what `sync.py` runs for you)
1. Make sure services are up (step 0).
2. BRD changed: run step 4 on the file. Check: `curl -s localhost:6333/collections/<name> | jq .result.points_count`.
3. Code or feature changed: run steps 1 and 2, then step 3 when it exists. Report the counts, anything blocked or redacted, and any
   requirement that is not referenced in code.
4. Tell the user which steps ran, and what is out of date (committed code only is indexed; uncommitted edits are not).

## Rules that always apply
* Read-only toward application repos: never commit, push, merge, check out or modify them from these steps.
* If the safety check blocks or redacts a file, report it; do not work around it.
* A different embedding model means re-embedding everything (vectors from different models cannot be compared).
* Keep unrelated projects in separate Qdrant collections.
* After any change to this platform's own code or docs: run the tests (`uv run pytest -q`), commit, push, update `STATUS.md`.
