"""PostgreSQL graph store. One immutable snapshot per (repo, commit, analyzer version, safety rules version).

Branch names are only labels (``snapshot_refs``): two branches at the same commit share one snapshot, and
different commits are never mixed. Re-loading an unchanged commit is a no-op.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

import psycopg
from psycopg.types.json import Jsonb

from ..analyzers.pybackend import facts as facts_mod
from ..audit import AuditLog, AuditUnavailable
from ..config import pg_connect_args
from ..gitread import GitRepo
from .build import build_graph

_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")

DDL = """
CREATE SCHEMA IF NOT EXISTS {s};

CREATE TABLE IF NOT EXISTS {s}.repos (
    repo_id  SERIAL PRIMARY KEY,
    path     TEXT NOT NULL UNIQUE,
    name     TEXT NOT NULL,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {s}.snapshots (
    snapshot_id           BIGSERIAL PRIMARY KEY,
    repo_id               INT NOT NULL REFERENCES {s}.repos(repo_id),
    commit_sha            TEXT NOT NULL,
    analyzer_version      TEXT NOT NULL,
    safety_rules_version  TEXT NOT NULL,
    scan_run_id           UUID,
    facts_sha256          TEXT NOT NULL,
    stats                 JSONB NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (repo_id, commit_sha, analyzer_version, safety_rules_version)
);

CREATE TABLE IF NOT EXISTS {s}.snapshot_refs (
    snapshot_id BIGINT NOT NULL REFERENCES {s}.snapshots(snapshot_id) ON DELETE CASCADE,
    ref         TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (snapshot_id, ref, observed_at)
);

CREATE TABLE IF NOT EXISTS {s}.nodes (
    snapshot_id BIGINT NOT NULL REFERENCES {s}.snapshots(snapshot_id) ON DELETE CASCADE,
    node_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    name        TEXT NOT NULL,
    module      TEXT,
    file        TEXT,
    line        INT,
    end_line    INT,
    layer       TEXT,
    confidence  TEXT NOT NULL,
    sig         TEXT NOT NULL,
    props       JSONB NOT NULL,
    PRIMARY KEY (snapshot_id, node_id)
);
CREATE INDEX IF NOT EXISTS nodes_kind ON {s}.nodes (snapshot_id, kind);
CREATE INDEX IF NOT EXISTS nodes_name ON {s}.nodes (snapshot_id, name);

CREATE TABLE IF NOT EXISTS {s}.edges (
    edge_id     BIGSERIAL PRIMARY KEY,
    snapshot_id BIGINT NOT NULL REFERENCES {s}.snapshots(snapshot_id) ON DELETE CASCADE,
    src         TEXT NOT NULL,
    dst         TEXT NOT NULL,
    kind        TEXT NOT NULL,
    file        TEXT NOT NULL,
    line        INT NOT NULL,
    end_line    INT,
    note        TEXT,
    confidence  TEXT NOT NULL,
    props       JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS edges_src  ON {s}.edges (snapshot_id, src, kind);
CREATE INDEX IF NOT EXISTS edges_dst  ON {s}.edges (snapshot_id, dst, kind);

CREATE TABLE IF NOT EXISTS {s}.verifications (
    verification_id BIGSERIAL PRIMARY KEY,
    snapshot_id     BIGINT NOT NULL REFERENCES {s}.snapshots(snapshot_id) ON DELETE CASCADE,
    source_kind     TEXT NOT NULL,
    source_sha256   TEXT NOT NULL,
    ok              BOOLEAN NOT NULL,
    routes_compared INT NOT NULL,
    verified_routes JSONB NOT NULL,
    failed_routes   JSONB NOT NULL,
    details         JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def _canon(facts: dict) -> str:
    f = {k: v for k, v in facts.items() if k != "meta"}   # run ids/paths vary between runs; content does not
    return hashlib.sha256(json.dumps(f, sort_keys=True, default=str).encode()).hexdigest()


class GraphStore:
    def __init__(self, schema: str = "graph", connect_args: dict | None = None):
        if not _SCHEMA_RE.match(schema):
            raise ValueError(f"bad schema name: {schema!r}")
        self.schema = schema
        try:
            self._args = connect_args or pg_connect_args()
        except KeyError as e:
            raise AuditUnavailable(f"missing database setting {e} in .env") from e

    def connect(self) -> psycopg.Connection:
        try:
            return psycopg.connect(**self._args)
        except psycopg.Error as e:
            raise AuditUnavailable(f"cannot reach the graph database: {type(e).__name__}") from e

    def sql(self, text: str) -> str:
        return text.replace("{s}", self.schema)

    def init_schema(self) -> None:
        with self.connect() as c:
            c.execute(self.sql(DDL))

    def repo_id(self, conn, repo_path: str) -> int:
        path = os.path.abspath(repo_path)
        row = conn.execute(self.sql("INSERT INTO {s}.repos (path, name) VALUES (%s, %s) ON CONFLICT (path) DO UPDATE "
                                    "SET path = EXCLUDED.path RETURNING repo_id"), (path, os.path.basename(path))).fetchone()
        return row[0]

    def store_snapshot(self, repo_path: str, ref: str, facts: dict, audit: AuditLog | None = None) -> dict:
        """Store the facts as a graph. Returns {snapshot_id, created, commit, nodes, edges}."""
        nodes, edges, bstats = build_graph(facts)
        meta = facts["meta"]
        digest = _canon(facts)
        with self.connect() as conn:
            rid = self.repo_id(conn, repo_path)
            row = conn.execute(self.sql("SELECT snapshot_id, facts_sha256 FROM {s}.snapshots WHERE repo_id=%s AND commit_sha=%s "
                                        "AND analyzer_version=%s AND safety_rules_version=%s"),
                               (rid, meta["commit"], facts["analyzer_version"], meta["safety_rules_version"])).fetchone()
            created = row is None
            if created:
                sid = conn.execute(self.sql(
                    "INSERT INTO {s}.snapshots (repo_id, commit_sha, analyzer_version, safety_rules_version, scan_run_id, "
                    "facts_sha256, stats) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING snapshot_id"),
                    (rid, meta["commit"], facts["analyzer_version"], meta["safety_rules_version"], meta["scan_run_id"], digest,
                     Jsonb({"facts": facts["stats"], "graph": bstats}))).fetchone()[0]
                with conn.cursor() as cur:
                    cur.executemany(self.sql(
                        "INSERT INTO {s}.nodes (snapshot_id,node_id,kind,name,module,file,line,end_line,layer,confidence,sig,props) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"),
                        [(sid, n["node_id"], n["kind"], n["name"], n["module"], n["file"], n["line"], n["end_line"], n["layer"],
                          n["confidence"], n["sig"], Jsonb(n["props"], dumps=lambda o: json.dumps(o, default=str))) for n in nodes])
                    cur.executemany(self.sql(
                        "INSERT INTO {s}.edges (snapshot_id,src,dst,kind,file,line,end_line,note,confidence,props) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"),
                        [(sid, e["src"], e["dst"], e["kind"], e["file"], e["line"], e["end_line"], e["note"], e["confidence"],
                          Jsonb(e["props"], dumps=lambda o: json.dumps(o, default=str))) for e in edges])
            else:
                sid = row[0]
            conn.execute(self.sql("INSERT INTO {s}.snapshot_refs (snapshot_id, ref) VALUES (%s,%s)"), (sid, ref))
        if audit:
            audit.event(AuditLog.new_run_id(), "graph_snapshot_created" if created else "graph_snapshot_reused",
                        os.path.abspath(repo_path), ref, meta["commit"])
        return {"snapshot_id": sid, "created": created, "commit": meta["commit"], "nodes": len(nodes), "edges": len(edges),
                "dangling_edges_dropped": bstats["dangling_edges_dropped"]}

    # ---- snapshot lookup -------------------------------------------------
    def latest_snapshots(self, conn, repo_path: str) -> list[dict]:
        """Newest snapshot per ref name (a ref's snapshot may be older than the ref's current head)."""
        rows = conn.execute(self.sql(
            "SELECT DISTINCT ON (r.ref) r.ref, s.snapshot_id, s.commit_sha, r.observed_at, s.analyzer_version "
            "FROM {s}.snapshot_refs r JOIN {s}.snapshots s USING (snapshot_id) JOIN {s}.repos p USING (repo_id) "
            "WHERE p.path = %s ORDER BY r.ref, r.observed_at DESC, s.snapshot_id DESC"), (os.path.abspath(repo_path),)).fetchall()
        return [{"ref": a, "snapshot_id": b, "commit": c, "observed_at": d, "analyzer_version": e} for a, b, c, d, e in rows]

    def snapshot_for_ref(self, conn, repo_path: str, ref: str) -> dict:
        """The snapshot of the commit ``ref`` points to *now*; raises if that commit was never indexed."""
        commit = GitRepo(repo_path).resolve(ref)
        row = conn.execute(self.sql(
            "SELECT s.snapshot_id, s.commit_sha FROM {s}.snapshots s JOIN {s}.repos p USING (repo_id) "
            "WHERE p.path=%s AND s.commit_sha=%s ORDER BY s.created_at DESC LIMIT 1"), (os.path.abspath(repo_path), commit)).fetchone()
        if row is None:
            raise LookupError(f"{ref} @ {commit[:10]} is not indexed; run: python -m engine.graph load {repo_path} --ref {ref}")
        return {"snapshot_id": row[0], "commit": row[1], "ref": ref}

    def freshness(self, repo_path: str, ref: str) -> dict:
        """Is the stored snapshot for ``ref`` the commit the branch points at now?"""
        head = GitRepo(repo_path).resolve(ref)
        with self.connect() as c:
            snap = next((s for s in self.latest_snapshots(c, repo_path) if s["ref"] == ref), None)
        if snap is None:
            return {"ref": ref, "head": head, "indexed": False, "stale": True, "reason": "never indexed"}
        stale = snap["commit"] != head
        return {"ref": ref, "head": head, "snapshot_commit": snap["commit"], "indexed": True, "stale": stale,
                "reason": "branch moved since it was indexed" if stale else "up to date"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
