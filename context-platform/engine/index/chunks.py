"""Turn analyzer facts + released (redacted) file text into embeddable code chunks: one per function, method or class."""
from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass, field

from ..scanners import scan_injection, scan_secrets

MAX_FUNCTION_CHARS = 6000
MAX_CLASS_CHARS = 3000
TRUNC = "\n# [... truncated by the indexer; see the file for the rest ...]"


@dataclass
class Chunk:
    symbol_id: str
    kind: str
    name: str
    qualname: str
    module: str
    layer: str
    file: str
    line: int
    end_line: int
    body_sha: str
    text: str                 # exact source (redacted), what the user sees
    embed_text: str           # header + source, what the model sees (no line numbers: moving code is not a change)
    truncated: bool = False
    suspicious: bool = False
    routes: list[str] = field(default_factory=list)

    @property
    def chunk_sha(self) -> str:
        return hashlib.sha256(self.embed_text.encode()).hexdigest()


def _starts(text: str) -> dict[tuple[str, int], int]:
    """(name, def line) -> first line including decorators."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out[(n.name, n.lineno)] = min([d.lineno for d in n.decorator_list] + [n.lineno])
    return out


def build_chunks(facts: dict, texts: dict[str, str]) -> tuple[list[Chunk], dict]:
    """Returns (chunks, stats). A chunk whose text still looks like a secret is withheld, never embedded."""
    routes_by_handler: dict[str, list[str]] = {}
    for r in facts["routes"]:
        routes_by_handler.setdefault(r["handler"], []).append(f"{r['method']} {r['path']}")
    starts: dict[str, dict] = {}
    chunks, stats = [], {"symbols": 0, "withheld_secret": 0, "missing_text": 0, "truncated": 0, "suspicious": 0}
    seen: set[str] = set()
    dart_syms = (facts.get("dart") or {}).get("symbols", [])
    for s in [*facts["symbols"], *({**d, "module": d["file"]} for d in dart_syms)]:
        stats["symbols"] += 1
        ev = s["evidence"]
        text = texts.get(ev["file"])
        if text is None:
            stats["missing_text"] += 1
            continue
        st = starts.setdefault(ev["file"], {} if ev["file"].endswith(".dart") else _starts(text))
        first = st.get((s["name"], ev["line"]), ev["line"])
        lines = text.split("\n")
        body = "\n".join(lines[first - 1:ev["end_line"]])
        limit = MAX_CLASS_CHARS if s["kind"] == "class" else MAX_FUNCTION_CHARS
        trunc = len(body) > limit
        if trunc:
            body = body[:limit].rsplit("\n", 1)[0] + TRUNC
            stats["truncated"] += 1
        if scan_secrets(body):
            stats["withheld_secret"] += 1
            continue
        sus = bool(scan_injection(body))
        stats["suspicious"] += sus
        rts = sorted(routes_by_handler.get(s["id"], []))
        head = [f"file: {ev['file']}", f"module: {s['module']}  layer: {s['layer']}  kind: {s['kind']}  name: {s['qualname']}"]
        if s.get("signature"):
            head.append(f"signature: {s['name']}{s['signature']}")
        if rts:
            head.append("serves: " + "; ".join(rts))
        if s["id"] in seen:       # ids are unique per commit; guard anyway
            continue
        seen.add(s["id"])
        chunks.append(Chunk(s["id"], s["kind"], s["name"], s["qualname"], s["module"], s["layer"], ev["file"], first, ev["end_line"],
                            s["body_sha"], body, "\n".join(head) + "\n\n" + body, trunc, sus, rts))
    return chunks, stats
