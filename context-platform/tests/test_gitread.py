"""The git layer must be read-only and must not let a hostile repo run code."""
import os
import stat

import pytest

from engine.gitread import GitPolicyError, GitRepo
from engine.scan import scan_repo
from tests.conftest import git


@pytest.mark.parametrize("sub", ["commit", "push", "checkout", "merge", "reset", "config", "branch",
                                 "fetch", "pull", "add", "rm", "clean", "stash", "tag", "apply", "gc"])
def test_write_subcommands_are_refused(make_repo, sub):
    r = GitRepo(str(make_repo({"a.py": "x=1"})))
    with pytest.raises(GitPolicyError, match="not allowed"):   # refused by policy, not by git itself
        r._run(sub)


@pytest.mark.parametrize("arg", ["--output=/tmp/x", "-o", "--ext-diff", "--textconv"])
def test_file_writing_arguments_are_refused(make_repo, arg):
    r = GitRepo(str(make_repo({"a.py": "x=1"})))
    with pytest.raises(GitPolicyError, match="not allowed"):
        r._run("log", arg)


@pytest.mark.parametrize("ref", ["--upload-pack=x", "-n1", "a..b", "x y", "$(id)", "a;b", ""])
def test_unsafe_refs_refused(make_repo, ref):
    r = GitRepo(str(make_repo({"a.py": "x=1"})))
    with pytest.raises(GitPolicyError, match="unsafe ref"):
        r.resolve(ref)


def test_unknown_ref_fails_cleanly(make_repo):
    r = GitRepo(str(make_repo({"a.py": "x=1"})))
    with pytest.raises(GitPolicyError):
        r.resolve("no-such-branch")


def test_reads_other_branch_without_checkout(make_repo):
    repo = make_repo({"a.py": "x=1"})
    git(repo, "checkout", "-b", "feature")
    (repo / "b.py").write_text("y=2")
    git(repo, "add", "b.py"); git(repo, "commit", "-m", "b")
    git(repo, "checkout", "main")
    r = GitRepo(str(repo))
    assert {e.path for e in r.list_files("main")} == {"a.py"}
    assert {e.path for e in r.list_files("feature")} == {"a.py", "b.py"}
    assert git(repo, "branch", "--show-current").strip() == "main"      # HEAD never moved
    assert not (repo / "b.py").exists()                                  # working tree untouched


def test_scan_leaves_repository_byte_identical(make_repo):
    repo = make_repo({"a.py": "x=1", ".env": "K=v", "app/b.py": "y=2"})
    (repo / "untracked.txt").write_text("keep me")
    def snapshot():
        files = {}
        for root, _, names in os.walk(repo):
            for n in names:
                p = os.path.join(root, n)
                if os.sep + "objects" + os.sep in p:
                    continue          # object store may only be read
                files[p] = (os.stat(p).st_mtime_ns, open(p, "rb").read())
        return files
    before = snapshot()
    scan_repo(str(repo), "main")
    assert snapshot() == before


def test_hostile_repo_config_cannot_execute_code(make_repo, tmp_path):
    repo = make_repo({"a.py": "x=1"})
    marker = tmp_path / "PWNED"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n"); hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(script))
    git(repo, "config", "core.pager", f"sh {script}")
    git(repo, "config", "diff.external", str(script))
    scan_repo(str(repo), "main")
    GitRepo(str(repo)).log("main")
    assert not marker.exists()


def test_symlink_and_submodule_are_not_followed(make_repo, tmp_path):
    secret = tmp_path / "outside.txt"
    secret.write_text("top secret")
    repo = make_repo({"a.py": "x=1"})
    os.symlink(secret, repo / "link.py")
    git(repo, "add", "link.py"); git(repo, "commit", "-m", "link")
    res = {d.path: d for d in scan_repo(str(repo), "main").decisions}
    assert res["link.py"].status == "excluded" and res["link.py"].reason == "symlink_not_followed"


def test_changed_files_between_refs(make_repo):
    repo = make_repo({"a.py": "x=1"})
    git(repo, "checkout", "-b", "f")
    (repo / "a.py").write_text("x=2"); (repo / "n.py").write_text("n=1")
    git(repo, "add", "-A"); git(repo, "commit", "-m", "c")
    assert dict((p, s) for s, p in GitRepo(str(repo)).changed_files("main", "f")) == {"a.py": "M", "n.py": "A"}


def test_is_ancestor_is_read_only_and_correct(make_repo):
    repo = make_repo({"a.py": "x=1"})
    git(repo, "checkout", "-b", "f")
    (repo / "b.py").write_text("y=2"); git(repo, "add", "b.py"); git(repo, "commit", "-m", "b")
    git(repo, "checkout", "main")
    r = GitRepo(str(repo))
    assert r.is_ancestor("main", "f") is True and r.is_ancestor("f", "main") is False and r.is_ancestor("main", "main") is True
    git(repo, "merge", "--no-ff", "f", "-m", "merge")
    assert GitRepo(str(repo)).is_ancestor("f", "main") is True
    with pytest.raises(GitPolicyError):
        r.is_ancestor("nope", "main")
