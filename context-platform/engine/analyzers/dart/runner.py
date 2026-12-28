"""Run the parse-only Dart extractor (``extract.dart``) on file texts that already passed the safety scan.

The extractor only parses: repository code is never compiled into the process, imported or executed.
A compiled kernel is cached in ``.build/`` (git-ignored) so repeat runs are fast.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
KERNEL = HERE / ".build" / "extract.dill"
TIMEOUT_S = 180


class DartUnavailable(Exception):
    """The Dart SDK or the extractor's packages are missing: Dart files cannot be analysed."""


def _env() -> dict:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", ""),
            "PUB_CACHE": os.environ.get("PUB_CACHE", str(Path.home() / ".pub-cache")), "LC_ALL": "C"}


def _dart() -> str:
    exe = shutil.which("dart")
    if not exe:
        raise DartUnavailable("the `dart` command was not found on PATH")
    return exe


def _ensure_kernel() -> Path:
    src = [HERE / "extract.dart", HERE / "pubspec.yaml"]
    if KERNEL.exists() and all(KERNEL.stat().st_mtime >= s.stat().st_mtime for s in src):
        return KERNEL
    KERNEL.parent.mkdir(exist_ok=True)
    for cmd in (["pub", "get", "--offline"], ["pub", "get"]):          # offline first: nothing is downloaded if the cache has it
        if subprocess.run([_dart(), *cmd], cwd=HERE, env=_env(), capture_output=True, timeout=TIMEOUT_S).returncode == 0:
            break
    else:
        raise DartUnavailable("`dart pub get` failed for the extractor (package:analyzer 7.6.0 is needed)")
    p = subprocess.run([_dart(), "compile", "kernel", "extract.dart", "-o", str(KERNEL)], cwd=HERE, env=_env(), capture_output=True, text=True,
                       timeout=TIMEOUT_S)
    if p.returncode != 0:
        raise DartUnavailable("could not compile the Dart extractor: " + (p.stdout + p.stderr)[-300:])
    return KERNEL


def run_extractor(files: dict[str, str]) -> dict:
    """{path: text} -> {"files": {path: syntax facts}, "failed": {path: reason}, "extractor_version": str}"""
    kernel = _ensure_kernel()
    p = subprocess.run([_dart(), str(kernel)], input=json.dumps({"files": files}), capture_output=True, text=True, cwd=HERE, env=_env(),
                       timeout=TIMEOUT_S)
    if p.returncode != 0:
        raise DartUnavailable("the Dart extractor failed: " + p.stderr[-300:])
    return json.loads(p.stdout)
