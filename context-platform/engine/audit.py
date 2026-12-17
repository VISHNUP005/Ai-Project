"""Append-only audit log in PostgreSQL.

Three tables (schema ``audit`` by default):
* ``repo_access_log``     every git operation the platform performs on a repository
* ``scan_runs``           one row per scan: repo, ref, commit, rules version, counts
* ``scan_file_decisions`` one row per file: allowed / redacted / excluded / blocked + reason

UPDATE and DELETE are rejected by triggers, so history cannot be edited through
normal SQL. Rows hold paths, hashes, rule names and line numbers, never file
content and never a matched secret value.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

import psycopg

from .config import pg_connect_args

_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


class AuditUnavailable(Exception):
    """The audit log cannot be written. Callers must stop: no audit, no access."""


DDL = """
CREATE SCHEMA IF NOT EXISTS {s};

CREATE TABLE IF NOT EXISTS {s}.repo_access_log (
    id         BIGSERIAL PRIMARY KEY,
    ts         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor      TEXT NOT NULL,
    run_id     UUID,
    action     TEXT NOT NULL,
    repo       TEXT NOT NULL,
    ref        TEXT,
    commit_sha TEXT,
    path       TEXT,
    blob_sha   TEXT
);
CREATE INDEX IF NOT EXISTS repo_access_log_run ON {s}.repo_access_log (run_id);
CREATE INDEX IF NOT EXISTS repo_access_log_ts  ON {s}.repo_access_log (ts);

CREATE TABLE IF NOT EXISTS {s}.scan_runs (
    run_id        UUID PRIMARY KEY,
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor         TEXT NOT NULL,
    repo          TEXT NOT NULL,
    ref           TEXT NOT NULL,
    commit_sha    TEXT NOT NULL,
    rules_version TEXT NOT NULL,
    total_files   INT NOT NULL,
    allowed       INT NOT NULL,
    redacted      INT NOT NULL,
    excluded      INT NOT NULL,
    blocked       INT NOT NULL
);

CREATE TABLE IF NOT EXISTS {s}.scan_file_decisions (
    run_id   UUID NOT NULL,
    path     TEXT NOT NULL,
    blob_sha TEXT NOT NULL,
    status   TEXT NOT NULL CHECK (status IN ('allowed','redacted','excluded','blocked')),
    category TEXT NOT NULL,
    reason   TEXT NOT NULL,
    findings JSONB NOT NULL DEFAULT '[]',
    PRIMARY KEY (run_id, path)
);

CREATE OR REPLACE FUNCTION {s}.deny_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit tables are append-only (% on %.%)', TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['repo_access_log','scan_runs','scan_file_decisions'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = t || '_append_only'
                       AND tgrelid = ('{s}.' || t)::regclass) THEN
            EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON {s}.%I
                            FOR EACH ROW EXECUTE FUNCTION {s}.deny_change()', t || '_append_only', t);
        END IF;
    END LOOP;
END $$;
"""


class AuditLog:
    def __init__(self, schema: str = "audit", actor: str = "local-cli", connect_args: dict | None = None):
        if not _SCHEMA_RE.match(schema):
            raise ValueError(f"bad schema name: {schema!r}")
        self.schema = schema
        self.actor = actor
        try:
            self._args = connect_args or pg_connect_args()
        except KeyError as e:
            raise AuditUnavailable(f"missing database setting {e} in .env") from e

    def _connect(self) -> psycopg.Connection:
        try:
            return psycopg.connect(**self._args)
        except psycopg.Error as e:
            raise AuditUnavailable(f"cannot reach audit database: {type(e).__name__}") from e

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(DDL.replace("{s}", self.schema))

    @staticmethod
    def new_run_id() -> uuid.UUID:
        return uuid.uuid4()

    def event(self, run_id: uuid.UUID, action: str, repo: str, ref: str | None = None,
              commit: str | None = None, path: str | None = None) -> None:
        """Write one access event immediately (committed before work continues)."""
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO {self.schema}.repo_access_log (actor, run_id, action, repo, ref, commit_sha, path)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (self.actor, run_id, action, repo, ref, commit, path),
            )

    def record_scan(self, run_id: uuid.UUID, started_at: datetime, repo: str, ref: str, commit: str,
                    rules_version: str, counts: dict, decisions: list, access: list[dict]) -> None:
        s = self.schema
        with self._connect() as conn:  # one transaction: all or nothing
            with conn.cursor() as cur:
                cur.execute(
                    f"INSERT INTO {s}.scan_runs (run_id, started_at, actor, repo, ref, commit_sha, rules_version,"
                    " total_files, allowed, redacted, excluded, blocked) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (run_id, started_at, self.actor, repo, ref, commit, rules_version, counts["total"],
                     counts["allowed"], counts["redacted"], counts["excluded"], counts["blocked"]),
                )
                cur.executemany(
                    f"INSERT INTO {s}.scan_file_decisions (run_id, path, blob_sha, status, category, reason, findings)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    [(run_id, d.path, d.blob_sha, d.status, d.category, d.reason,
                      json.dumps([f.to_dict() for f in d.findings])) for d in decisions],
                )
                cur.executemany(
                    f"INSERT INTO {s}.repo_access_log (actor, run_id, action, repo, ref, commit_sha, path, blob_sha)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(self.actor, run_id, a["action"], repo, a.get("ref"), a.get("commit") or commit,
                      a.get("path"), a.get("sha")) for a in access],
                )


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
