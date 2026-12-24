"""Read-only git access.

The platform must never change a repository it analyses. Every git call goes
through ``GitRepo._run``, which:

* allows only a fixed set of read-only subcommands (no commit/push/checkout/...),
* rejects any argument that could make git write a file (``--output`` ...),
* disables hooks, fsmonitor, pager, system/global config and network protocols,
  because repository content is untrusted and its config must not run code,
* never uses a shell.

Reads are done against a ref (branch/commit) straight from the object store, so
no checkout is ever needed and the working tree is never touched.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import Callable

ALLOWED_SUBCOMMANDS = frozenset(
    {"rev-parse", "ls-tree", "cat-file", "log", "for-each-ref", "diff-tree", "merge-base"}
)
_FORBIDDEN_ARG_PREFIXES = ("--output", "-o", "--ext-diff", "--textconv", "--exec", "--upload-pack")
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@^~{}\-]*$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")

# Config forced on every call so a hostile repo config cannot execute anything.
_SAFE_CONFIG = (
    "core.fsmonitor=false",
    "core.hooksPath=/dev/null",
    "core.pager=cat",
    "core.untrackedCache=false",
    "protocol.allow=never",
    "diff.external=",
)

GIT_TIMEOUT_S = 60


class GitPolicyError(Exception):
    """Raised when something tries to use git in a way the platform forbids."""


@dataclass(frozen=True)
class TreeEntry:
    mode: str
    type: str   # blob | commit (submodule) | tree
    sha: str
    size: int   # -1 when not a blob
    path: str

    @property
    def is_symlink(self) -> bool:
        return self.mode == "120000"

    @property
    def is_submodule(self) -> bool:
        return self.type == "commit"


AccessHook = Callable[[str, str | None, str | None, str | None], None]


class GitRepo:
    def __init__(self, path: str, on_access: AccessHook | None = None, memo: bool = False):
        """``memo=True`` remembers ref resolutions and ancestry answers for the life of this object. Use it only for one
        short operation (e.g. building one context pack): a long-lived memoised object would report stale branch heads."""
        self.path = os.path.abspath(path)
        self._on_access = on_access
        self._memo: dict | None = {} if memo else None
        if not os.path.isdir(self.path):
            raise GitPolicyError(f"not a directory: {self.path}")
        self._run("rev-parse", "--git-dir")  # fails if not a git repository

    # -- low level ---------------------------------------------------------
    def _exec(self, sub: str, *args: str) -> subprocess.CompletedProcess:
        if sub not in ALLOWED_SUBCOMMANDS:
            raise GitPolicyError(f"git subcommand not allowed (read-only layer): {sub}")
        for a in args:
            if a.startswith(_FORBIDDEN_ARG_PREFIXES):
                raise GitPolicyError(f"git argument not allowed: {a}")
        cmd = ["git", "-C", self.path]
        for kv in _SAFE_CONFIG:
            cmd += ["-c", kv]
        cmd += [sub, *args]
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
        return subprocess.run(cmd, capture_output=True, env=env, timeout=GIT_TIMEOUT_S, shell=False)

    def _run(self, sub: str, *args: str) -> bytes:
        proc = self._exec(sub, *args)
        if proc.returncode != 0:
            raise GitPolicyError(f"git {sub} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return proc.stdout

    def _note(self, action: str, ref: str | None = None, path: str | None = None, sha: str | None = None):
        if self._on_access:
            self._on_access(action, ref, path, sha)

    @staticmethod
    def _check_ref(ref: str) -> str:
        if not _REF_RE.match(ref) or ".." in ref:
            raise GitPolicyError(f"unsafe ref: {ref!r}")
        return ref

    # -- queries -----------------------------------------------------------
    def resolve(self, ref: str) -> str:
        """Full commit SHA for a branch/tag/commit; raises if it does not exist."""
        self._check_ref(ref)
        if self._memo is not None and ("r", ref) in self._memo:
            return self._memo[("r", ref)]
        out = self._run("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        sha = out.decode().strip()
        self._note("resolve_ref", ref, None, sha)
        if self._memo is not None:
            self._memo[("r", ref)] = sha
        return sha

    def branches(self) -> list[tuple[str, str]]:
        out = self._run("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads", "refs/remotes")
        self._note("list_branches")
        return [tuple(line.split(" ", 1)) for line in out.decode().splitlines() if line]  # type: ignore[misc]

    def list_files(self, ref: str) -> list[TreeEntry]:
        sha = self.resolve(ref)
        out = self._run("ls-tree", "-r", "-l", "-z", sha)
        entries: list[TreeEntry] = []
        for rec in out.split(b"\0"):
            if not rec:
                continue
            meta, _, path = rec.decode("utf-8", "surrogateescape").partition("\t")
            mode, typ, osha, size = meta.split()
            entries.append(TreeEntry(mode, typ, osha, -1 if size == "-" else int(size), path))
        self._note("list_files", ref, None, sha)
        return entries

    def read_blob(self, sha: str, *, ref: str | None = None, path: str | None = None) -> bytes:
        if not _SHA_RE.match(sha):
            raise GitPolicyError(f"not an object id: {sha!r}")
        data = self._run("cat-file", "blob", sha)
        self._note("read_blob", ref, path, sha)
        return data

    def log(self, ref: str, limit: int = 20) -> list[dict]:
        sha = self.resolve(ref)
        out = self._run("log", f"-n{int(limit)}", "--no-color", "--format=%H%x1f%aI%x1f%an%x1f%s", sha)
        self._note("read_log", ref, None, sha)
        rows = []
        for line in out.decode("utf-8", "replace").splitlines():
            h, when, who, subject = line.split("\x1f", 3)
            rows.append({"commit": h, "date": when, "author": who, "subject": subject})
        return rows

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """True when ``ancestor`` is contained in ``descendant``'s history (read-only ``merge-base --is-ancestor``:
        exit 0 = yes, 1 = no, anything else is an error)."""
        a, b = self.resolve(ancestor), self.resolve(descendant)
        if self._memo is not None and ("a", a, b) in self._memo:       # commit ids never change, so this answer is permanent
            return self._memo[("a", a, b)]
        proc = self._exec("merge-base", "--is-ancestor", a, b)
        if proc.returncode not in (0, 1):
            raise GitPolicyError(f"git merge-base failed: {proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
        self._note("check_ancestry", f"{ancestor}<={descendant}", None, a)
        if self._memo is not None:
            self._memo[("a", a, b)] = proc.returncode == 0
        return proc.returncode == 0

    def changed_files(self, old: str, new: str) -> list[tuple[str, str]]:
        """(status, path) between two refs, for incremental indexing later."""
        a, b = self.resolve(old), self.resolve(new)
        out = self._run("diff-tree", "-r", "--name-status", "--no-renames", "-z", a, b)
        self._note("diff_refs", f"{old}..{new}")
        parts = out.decode("utf-8", "surrogateescape").split("\0")
        return [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]
