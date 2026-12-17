"""Scan a repository ref and decide, file by file, what may be released for indexing.

    uv run python -m engine.scan ../hrms --ref main
    uv run python -m engine.scan ../hrms --all-branches --show blocked

Statuses
  allowed   content may be indexed as is
  redacted  content may be indexed with hard-coded secret values replaced by [REDACTED]
  excluded  skipped by a path rule or content type; content was NOT read when the
            rule is path-based (e.g. .env, keys)
  blocked   content was read but must not be released (real secret or personal data)

The scan only reads git objects. It never writes to the repository.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field

from . import rules, untrusted
from .audit import AuditLog, AuditUnavailable, utcnow
from .gitread import GitPolicyError, GitRepo, TreeEntry
from .scanners import Finding, redact, scan_injection, scan_pii, scan_secrets, sensitive_name


@dataclass
class Decision:
    path: str
    status: str
    category: str
    reason: str
    blob_sha: str
    size: int
    findings: list[Finding] = field(default_factory=list)
    text: str | None = field(default=None, repr=False)   # released (redacted) text, allowed/redacted only


@dataclass
class ScanResult:
    repo: str
    ref: str
    commit: str
    decisions: list[Decision]
    rules_version: str = rules.RULES_VERSION
    run_id: str | None = None

    @property
    def counts(self) -> dict:
        c = Counter(d.status for d in self.decisions)
        return {"total": len(self.decisions), "allowed": c["allowed"], "redacted": c["redacted"],
                "excluded": c["excluded"], "blocked": c["blocked"]}


def evaluate(entry: TreeEntry, read_blob, *, keep_text: bool = False) -> Decision:
    def d(status, category, reason, findings=None, text=None):
        return Decision(entry.path, status, category, reason, entry.sha, entry.size, findings or [],
                        text if keep_text else None)

    hit = rules.path_rule(entry.path, entry.mode, entry.type, entry.size)
    if hit:
        return d("excluded", *hit)
    if sensitive_name(entry.path):
        return d("excluded", "sensitive_data", "file_name_suggests_patient_or_production_data")

    data = read_blob(entry)
    if b"\0" in data[:8192]:
        return d("excluded", "binary", "binary_content")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return d("excluded", "binary", "not_valid_utf8")

    secrets = scan_secrets(text)
    pii, pii_block = scan_pii(text)
    injection = scan_injection(text)
    findings = secrets + pii + injection

    if any(f.severity == "high" and f.category == "secret" for f in secrets):
        return d("blocked", "secret", "high_confidence_secret_detected", findings)
    if pii_block:
        return d("blocked", "sensitive_data", "personal_or_patient_data_suspected", findings)
    medium = [f for f in secrets if f.severity == "medium"]
    if medium:
        return d("redacted", "secret", "hardcoded_secret_values_redacted", findings, redact(text, medium))
    return d("allowed", "clean" if not injection else "instruction_like_text", "passed_all_checks", findings, text)


def scan_repo(repo_path: str, ref: str, audit: AuditLog | None = None, *, keep_text: bool = False) -> ScanResult:
    access: list[dict] = []

    def on_access(action, r, path, sha):
        access.append({"action": action, "ref": r, "path": path, "sha": sha})

    started = utcnow()
    repo = GitRepo(repo_path, on_access=on_access)
    run_id = AuditLog.new_run_id()
    commit = repo.resolve(ref)
    if audit:   # log intent first; if this fails we never touch the repo contents
        audit.event(run_id, "scan_started", repo.path, ref, commit)

    entries = repo.list_files(ref)
    decisions = [evaluate(e, lambda ent: repo.read_blob(ent.sha, ref=ref, path=ent.path), keep_text=keep_text)
                 for e in entries]
    result = ScanResult(repo.path, ref, commit, decisions, run_id=str(run_id))
    if audit:
        audit.record_scan(run_id, started, repo.path, ref, commit, rules.RULES_VERSION,
                          result.counts, decisions, access)
    return result


class Blocked(Exception):
    pass


def read_safe(repo_path: str, ref: str, path: str, audit: AuditLog | None = None) -> str:
    """Return one file's content ready for Claude/embedding: redacted and wrapped as untrusted data."""
    access: list[dict] = []
    repo = GitRepo(repo_path, on_access=lambda a, r, p, s: access.append({"action": a, "ref": r, "path": p, "sha": s}))
    commit = repo.resolve(ref)
    entry = next((e for e in repo.list_files(ref) if e.path == path), None)
    if entry is None:
        raise Blocked(f"{path}: not found at {ref}")
    run_id = AuditLog.new_run_id()
    if audit:
        audit.event(run_id, "read_safe", repo.path, ref, commit, path)
    dec = evaluate(entry, lambda ent: repo.read_blob(ent.sha, ref=ref, path=ent.path), keep_text=True)
    if dec.status not in ("allowed", "redacted") or dec.text is None:
        raise Blocked(f"{path}: {dec.status} ({dec.reason})")
    suspicious = any(f.category == "injection" for f in dec.findings)
    n_red = sum(1 for f in dec.findings if f.span)
    return untrusted.wrap(dec.text, source=path, ref=ref, commit=commit, suspicious=suspicious, redacted=n_red)


# ---- CLI -------------------------------------------------------------------
def _print(result: ScanResult, show: str) -> None:
    c = result.counts
    print(f"\n{result.repo}  ref={result.ref}  commit={result.commit[:10]}  rules={result.rules_version}")
    print(f"  total {c['total']}   allowed {c['allowed']}   redacted {c['redacted']}   "
          f"excluded {c['excluded']}   blocked {c['blocked']}")
    why = Counter(f"{d.category}" for d in result.decisions if d.status == "excluded")
    if why:
        print("  excluded by: " + ", ".join(f"{k}={v}" for k, v in why.most_common()))
    inj = [d for d in result.decisions if any(f.category == "injection" for f in d.findings)]
    if inj:
        print(f"  instruction-like text in {len(inj)} file(s) (kept, flagged as suspicious): "
              + ", ".join(d.path for d in inj[:5]))
    wanted = {"all": ("allowed", "redacted", "excluded", "blocked"), "none": ()}.get(show, (show,))
    for d in result.decisions:
        if d.status in wanted:
            lines = sorted({f.line for f in d.findings if f.category != "injection"})
            extra = f"  lines {lines[:8]}" if lines and d.status in ("blocked", "redacted") else ""
            print(f"    {d.status:<8} {d.path}  [{d.reason}]{extra}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="engine.scan", description="Read-only repository safety scan")
    ap.add_argument("repo")
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--all-branches", action="store_true", help="scan every local branch")
    ap.add_argument("--show", default="blocked", choices=["none", "allowed", "redacted", "excluded", "blocked", "all"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-audit", action="store_true", help="skip the audit log (dry run; prints a warning)")
    args = ap.parse_args(argv)

    audit = None
    if args.no_audit:
        print("WARNING: audit log disabled for this run (nothing is recorded)", file=sys.stderr)
    else:
        try:
            audit = AuditLog()
            audit.init_schema()
        except AuditUnavailable as e:
            print(f"refusing to read the repository without an audit log: {e}\n"
                  "start the database (docker compose up -d) or pass --no-audit for a dry run", file=sys.stderr)
            return 2

    try:
        refs = [args.ref]
        if args.all_branches:
            refs = [n for n, _ in GitRepo(args.repo).branches() if "/" not in n or not n.startswith("origin/HEAD")]
        out = []
        for r in refs:
            res = scan_repo(args.repo, r, audit)
            out.append(res)
            if not args.json:
                _print(res, args.show)
    except (GitPolicyError, AuditUnavailable) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([{**{k: getattr(r, k) for k in ("repo", "ref", "commit", "rules_version", "run_id")},
                           "counts": r.counts,
                           "files": [{"path": d.path, "status": d.status, "category": d.category, "reason": d.reason,
                                      "findings": [f.to_dict() for f in d.findings]} for d in r.decisions]}
                          for r in out], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
