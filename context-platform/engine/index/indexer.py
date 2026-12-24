"""Incremental code indexing: embed only chunks whose content changed; tag every chunk with the commits it exists in.

Points are content-addressed (repo + symbol + hash of the embedded text), so unchanged code is never re-embedded,
not on a new commit and not on another branch. ``commits`` lists the commits (current heads of indexed refs) that
contain the chunk, and ``locations`` records where it sits in each, so branches are never mixed.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

from ..analyze import analyze_repo
from ..audit import AuditLog
from ..gitread import GitRepo
from .chunks import build_chunks
from .state import IndexState
from .vec import Embedder, Qdrant

NS = uuid.UUID("6f1c2a10-0000-4000-8000-0000c0de0002")


def point_id(repo: str, symbol_id: str, chunk_sha: str) -> str:
    return str(uuid.uuid5(NS, f"{os.path.abspath(repo)}|{symbol_id}|{chunk_sha}"))


def default_collection(repo: str) -> str:
    return os.path.basename(os.path.abspath(repo)).lower().replace("-", "_").replace(" ", "_") + "_code"


def index_ref(repo_path: str, ref: str, collection: str | None = None, audit: AuditLog | None = None,
              state: IndexState | None = None, embedder: Embedder | None = None) -> dict:
    repo = os.path.abspath(repo_path)
    collection = collection or default_collection(repo)
    state, emb, qd = state or IndexState(), embedder or Embedder(), Qdrant(collection)
    state.init_schema()
    facts, texts = analyze_repo(repo, ref, audit, with_texts=True)
    commit = facts["meta"]["commit"]
    chunks, cstats = build_chunks(facts, texts)
    now = datetime.now(timezone.utc).isoformat()

    prev = state.get(collection, repo, ref)
    if prev and prev[1] != emb.model:
        raise RuntimeError(f"collection {collection} was embedded with {prev[1]}, not {emb.model}: vectors are not comparable; "
                           "use a new collection (or delete this one) to switch models")
    wanted = {point_id(repo, c.symbol_id, c.chunk_sha): c for c in chunks}
    have = qd.existing(list(wanted)) if qd.exists() else {}

    new_ids = [pid for pid in wanted if pid not in have]
    vectors = emb.embed([wanted[pid].embed_text for pid in new_ids]) if new_ids else []
    loc = lambda c: {"file": c.file, "line": c.line, "end_line": c.end_line}
    if new_ids:
        qd.ensure(len(vectors[0]))
        qd.upsert([{"id": pid, "vector": v, "payload": {
            "repo": repo, "symbol_id": c.symbol_id, "kind": c.kind, "name": c.name, "qualname": c.qualname, "module": c.module,
            "layer": c.layer, "body_sha": c.body_sha, "chunk_sha": c.chunk_sha, "truncated": c.truncated, "suspicious": c.suspicious,
            "serves": c.routes, "text": c.text, "embed_model": emb.model, "indexed_at": now,
            "commits": [commit], "locations": {commit: loc(c)},
            "analyzer_version": facts["analyzer_version"], "safety_rules_version": facts["meta"]["safety_rules_version"]}}
            for pid, v in zip(new_ids, vectors) for c in [wanted[pid]]])
    # existing chunks: record this commit (and where the chunk sits in it)
    updates = []
    for pid, pl in have.items():
        c = wanted[pid]
        if pl.get("locations", {}).get(commit) != loc(c):
            locs = {**pl.get("locations", {}), commit: loc(c)}
            updates.append((pid, {"commits": sorted(locs), "locations": locs}))
    qd.set_payloads(updates)

    # forget the previous commit of this ref unless another indexed ref still points at it
    pruned = removed = 0
    if prev and prev[0] != commit and not state.others_at(collection, repo, prev[0], ref):
        old = prev[0]
        stale = qd.scroll({"must": [{"key": "commits", "match": {"value": old}}]})
        drop, upd = [], []
        for p in stale:
            locs = {k: v for k, v in p["payload"].get("locations", {}).items() if k != old}
            if locs:
                upd.append((p["id"], {"commits": sorted(locs), "locations": locs}))
            else:
                drop.append(p["id"])
        qd.set_payloads(upd)
        qd.delete(drop)
        pruned, removed = len(upd), len(drop)
    state.put(collection, repo, ref, commit, emb.model, len(chunks))
    if audit:
        audit.event(AuditLog.new_run_id(), "index_run", repo, ref, commit)
    return {"collection": collection, "ref": ref, "commit": commit, "chunks": len(chunks), "embedded": len(new_ids),
            "reused": len(have), "tagged_existing": len(updates), "points_untagged_from_old_commit": pruned,
            "points_deleted": removed, "points_total": qd.count() if qd.exists() else 0, **cstats}


def search_raw(repo_path: str, ref: str, query: str, collection: str | None = None, k: int = 5,
               state: IndexState | None = None, embedder: Embedder | None = None) -> dict:
    """Semantic search restricted to the commit ``ref`` was indexed at. Hits are *candidates*, never proof. Text is NOT wrapped."""
    repo = os.path.abspath(repo_path)
    collection = collection or default_collection(repo)
    state, emb, qd = state or IndexState(), embedder or Embedder(), Qdrant(collection)
    row = state.get(collection, repo, ref)
    if row is None:
        raise LookupError(f"{ref} is not indexed in {collection}; run: python -m engine.index {repo_path} --ref {ref}")
    head = GitRepo(repo).resolve(ref)
    commit = row[0]
    qv = emb.embed_query(query) if hasattr(emb, "embed_query") else emb.embed([query])[0]
    hits = qd.search(qv, {"must": [{"key": "commits", "match": {"value": commit}}]}, k)
    return {"ref": ref, "commit": commit, "stale": head != commit, "model": emb.model, "index_commit": commit,
            "hits": [{"score": round(h["score"], 4), "symbol": h["payload"]["symbol_id"], "kind": h["payload"]["kind"],
                      "serves": h["payload"]["serves"], "location": h["payload"]["locations"][commit],
                      "suspicious": h["payload"]["suspicious"], "text": h["payload"]["text"]} for h in hits]}


def chunk_texts(repo_path: str, ref: str, symbol_ids: list[str], collection: str | None = None, state: IndexState | None = None) -> dict[str, dict]:
    """Stored (redacted) source of specific symbols at the commit ``ref`` was indexed at: {symbol_id: {text, location, suspicious}}."""
    repo = os.path.abspath(repo_path)
    collection = collection or default_collection(repo)
    state, qd = state or IndexState(), Qdrant(collection)
    row = state.get(collection, repo, ref)
    if row is None or not symbol_ids:
        return {}
    commit, out = row[0], {}
    for p in qd.scroll({"must": [{"key": "commits", "match": {"value": commit}}, {"key": "symbol_id", "match": {"any": symbol_ids}}]}):
        pl = p["payload"]
        out[pl["symbol_id"]] = {"text": pl["text"], "location": pl["locations"][commit], "suspicious": pl["suspicious"]}
    return out


def search(repo_path: str, ref: str, query: str, collection: str | None = None, k: int = 5,
           state: IndexState | None = None, embedder: Embedder | None = None) -> dict:
    """Like ``search_raw`` but every hit's text is wrapped as untrusted repository content."""
    from ..untrusted import wrap
    r = search_raw(repo_path, ref, query, collection, k, state, embedder)
    for h in r["hits"]:
        h["text"] = wrap(h["text"], source=h["location"]["file"], ref=ref, commit=r["commit"], suspicious=h["suspicious"])
    return r
