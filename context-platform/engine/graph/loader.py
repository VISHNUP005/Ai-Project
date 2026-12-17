"""Analyze a ref (through the safety layer) and store the result as a graph snapshot."""
from __future__ import annotations

from ..analyze import analyze_repo
from ..audit import AuditLog
from .store import GraphStore


def load_ref(store: GraphStore, repo_path: str, ref: str, audit: AuditLog | None = None) -> dict:
    facts = analyze_repo(repo_path, ref, audit)
    result = store.store_snapshot(repo_path, ref, facts, audit)
    result["ref"] = ref
    result["stats"] = facts["stats"]
    return result
