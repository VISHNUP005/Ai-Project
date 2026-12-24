"""Which repositories the hook and the MCP tools may read.

Only repos listed in ``config/repos.json`` can be queried, so a tool call cannot be pointed at an arbitrary folder.
The file holds local paths, so it is git-ignored; ``config/repos.example.json`` shows the format.

    {"repos": [{"path": "/abs/path/to/repo", "ref": "main", "budget": 2500, "cwds": ["/abs/path/where/claude/runs"]}]}
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BUDGET = 2500


def registry_path() -> Path:
    return Path(os.environ.get("CTX_REGISTRY") or ROOT / "config" / "repos.json")


def switch_file() -> Path:
    return Path(os.environ.get("CTX_HOOK_SWITCH") or ROOT / "config" / "hook.off")


def load(path: Path | None = None) -> list[dict]:
    p = path or registry_path()
    if not p.exists():
        return []
    data = json.loads(p.read_text())
    out = []
    for r in data.get("repos", []):
        repo = os.path.realpath(r["path"])
        out.append({"path": repo, "ref": r.get("ref", "main"), "collection": r.get("collection"),
                    "budget": int(r.get("budget", DEFAULT_BUDGET)),
                    "cwds": [os.path.realpath(c) for c in (r.get("cwds") or [repo])]})
    return out


def save(repos: list[dict], path: Path | None = None) -> None:
    p = path or registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"repos": repos}, indent=2) + "\n")


def register(repo: str, ref: str = "main", cwds: list[str] | None = None, budget: int = DEFAULT_BUDGET, path: Path | None = None) -> dict:
    repo = os.path.realpath(repo)
    if not os.path.isdir(os.path.join(repo, ".git")):
        raise ValueError(f"{repo} is not a git repository")
    repos = [r for r in load(path) if r["path"] != repo]
    entry = {"path": repo, "ref": ref, "budget": budget, "cwds": [os.path.realpath(c) for c in (cwds or [repo])]}
    repos.append(entry)
    save(repos, path)
    return entry


def unregister(repo: str, path: Path | None = None) -> bool:
    repo = os.path.realpath(repo)
    before = load(path)
    after = [r for r in before if r["path"] != repo]
    save(after, path)
    return len(after) != len(before)


def _inside(child: str, parent: str) -> bool:
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def for_cwd(cwd: str, repos: list[dict] | None = None) -> dict | None:
    """The registered repo whose ``cwds`` contain ``cwd`` (the most specific match), else None."""
    cwd = os.path.realpath(cwd)
    best, best_len = None, -1
    for r in (load() if repos is None else repos):
        for c in r["cwds"]:
            if _inside(cwd, c) and len(c) > best_len:
                best, best_len = r, len(c)
    return best


def get(repo: str | None, repos: list[dict] | None = None) -> dict:
    """Resolve a tool's ``repo`` argument. None is allowed only when exactly one repo is registered."""
    repos = load() if repos is None else repos
    if not repos:
        raise LookupError("no repositories registered; run: python -m engine.hook register <repo> --ref main")
    if repo is None:
        if len(repos) == 1:
            return repos[0]
        raise LookupError("several repositories are registered, pass `repo`: " + ", ".join(r["path"] for r in repos))
    want = os.path.realpath(repo)
    for r in repos:
        if r["path"] == want or os.path.basename(r["path"]) == repo:
            return r
    raise LookupError(f"{repo} is not a registered repository (registered: {', '.join(r['path'] for r in repos)})")
