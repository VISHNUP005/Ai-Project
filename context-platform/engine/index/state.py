"""Which commit each ref was last indexed at, per collection (Postgres schema ``index``)."""
from __future__ import annotations

import os
import re

import psycopg

from ..audit import AuditUnavailable
from ..config import pg_connect_args

_RE = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


class IndexState:
    def __init__(self, schema: str = "index_state"):
        if not _RE.match(schema):
            raise ValueError("bad schema name")
        self.schema = schema

    def _conn(self):
        try:
            return psycopg.connect(**pg_connect_args())
        except (psycopg.Error, KeyError) as e:
            raise AuditUnavailable(f"cannot reach the database: {type(e).__name__}") from e

    def init_schema(self) -> None:
        with self._conn() as c:
            c.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
            c.execute(f"""CREATE TABLE IF NOT EXISTS {self.schema}.refs (
                collection TEXT NOT NULL, repo TEXT NOT NULL, ref TEXT NOT NULL, commit_sha TEXT NOT NULL,
                embed_model TEXT NOT NULL, chunks INT NOT NULL, indexed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (collection, repo, ref))""")

    def get(self, collection: str, repo: str, ref: str):
        with self._conn() as c:
            return c.execute(f"SELECT commit_sha, embed_model, chunks FROM {self.schema}.refs WHERE collection=%s AND repo=%s AND ref=%s",
                             (collection, os.path.abspath(repo), ref)).fetchone()

    def others_at(self, collection: str, repo: str, commit: str, except_ref: str) -> bool:
        with self._conn() as c:
            return c.execute(f"SELECT 1 FROM {self.schema}.refs WHERE collection=%s AND repo=%s AND commit_sha=%s AND ref<>%s",
                             (collection, os.path.abspath(repo), commit, except_ref)).fetchone() is not None

    def put(self, collection: str, repo: str, ref: str, commit: str, model: str, chunks: int) -> None:
        with self._conn() as c:
            c.execute(f"""INSERT INTO {self.schema}.refs (collection, repo, ref, commit_sha, embed_model, chunks) VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT (collection, repo, ref) DO UPDATE SET commit_sha=EXCLUDED.commit_sha, embed_model=EXCLUDED.embed_model,
                chunks=EXCLUDED.chunks, indexed_at=now()""", (collection, os.path.abspath(repo), ref, commit, model, chunks))

    def all(self, collection: str, repo: str) -> list[tuple]:
        with self._conn() as c:
            return c.execute(f"SELECT ref, commit_sha, chunks FROM {self.schema}.refs WHERE collection=%s AND repo=%s ORDER BY ref",
                             (collection, os.path.abspath(repo))).fetchall()
