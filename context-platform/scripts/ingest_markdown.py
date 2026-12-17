"""Chunk a markdown document and load it into Qdrant (Phase 0/1 helper).

Usage:  uv run python scripts/ingest_markdown.py <file.md> [--collection NAME] [--dry-run]

- Business-rule table rows (first cell like ATT-08) become one chunk each.
- Everything else is chunked by heading section (split further if long).
- Re-running replaces all points of the same source file (no stale chunks).
- Standard library only. Reads settings from .env (OLLAMA_URL, EMBED_MODEL, QDRANT_PORT).
"""
import argparse, hashlib, json, re, sys, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent
NS = uuid.UUID("6f1c2a10-0000-4000-8000-0000c0de0001")
RULE_ID = re.compile(r"^[A-Z]{2,5}-\d{2}$")
MAX_CHARS = 3000


def load_env():
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def http(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(url, data=data, method=method, headers={"content-type": "application/json"})
    with request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def split_cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def chunk_markdown(text, source):
    chunks, heads, buf = [], {}, []

    def section_path():
        return " > ".join(heads[k] for k in sorted(heads))

    def top_type():
        top = heads.get(2, "")
        m = re.match(r"(\d+)\.", top)
        n = int(m.group(1)) if m else 0
        return {3: "business_rule", 4: "data_model", 5: "api_contract", 6: "job", 7: "nfr",
                9: "stub", 10: "testbed"}.get(n, "spec")

    def flush():
        body = "\n".join(buf).strip()
        buf.clear()
        # drop table separator/header noise when judging size
        meaningful = re.sub(r"[|\-\s:]", "", body)
        if len(meaningful) < 40:
            return
        parts, cur = [], ""
        for block in re.split(r"\n\s*\n", body):
            if cur and len(cur) + len(block) > MAX_CHARS:
                parts.append(cur)
                cur = ""
            cur += ("\n\n" if cur else "") + block
        if cur:
            parts.append(cur)
        for p in parts:
            chunks.append({"type": top_type(), "section": section_path(), "rule_id": None,
                           "text": f"{section_path()}\n\n{p}"})

    for line in text.splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            flush()
            lvl = len(m.group(1))
            heads = {k: v for k, v in heads.items() if k < lvl}
            heads[lvl] = m.group(2).strip()
            continue
        if line.startswith("|"):
            cells = split_cells(line)
            if cells and RULE_ID.match(cells[0]):
                rid = cells[0]
                chunks.append({"type": "business_rule", "section": section_path(), "rule_id": rid,
                               "text": f"{section_path()}\n\nRule {rid}: " + " | ".join(cells[1:])})
                continue
        buf.append(line)
    flush()
    for i, c in enumerate(chunks):
        c["source"] = source
        c["chunk_index"] = i
        c["sha256"] = hashlib.sha256(c["text"].encode()).hexdigest()
    return chunks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--collection", default="hrms_requirements")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    env = load_env()
    ollama = env.get("OLLAMA_URL", "http://localhost:11434")
    model = env.get("EMBED_MODEL", "qwen3-embedding:0.6b")
    qdrant = f"http://localhost:{env.get('QDRANT_PORT', '6333')}"

    path = Path(a.file).resolve()
    chunks = chunk_markdown(path.read_text(), path.name)
    by_type = {}
    for c in chunks:
        by_type[c["type"]] = by_type.get(c["type"], 0) + 1
    print(f"{path.name}: {len(chunks)} chunks  {by_type}")
    if a.dry_run:
        for c in chunks[:5]:
            print("---", c["type"], c["rule_id"], "|", c["section"], "|", len(c["text"]), "chars")
        return

    # embed in batches
    t0, vectors = time.time(), []
    for i in range(0, len(chunks), 16):
        batch = [c["text"] for c in chunks[i:i + 16]]
        vectors += http("POST", f"{ollama}/api/embed", {"model": model, "input": batch})["embeddings"]
    dim = len(vectors[0])
    print(f"embedded {len(vectors)} chunks, dim={dim}, {time.time() - t0:.1f}s")

    # collection
    cols = [c["name"] for c in http("GET", f"{qdrant}/collections")["result"]["collections"]]
    if a.collection not in cols:
        http("PUT", f"{qdrant}/collections/{a.collection}", {"vectors": {"size": dim, "distance": "Cosine"}})
        http("PUT", f"{qdrant}/collections/{a.collection}/index",
             {"field_name": "source", "field_schema": "keyword"})
        http("PUT", f"{qdrant}/collections/{a.collection}/index",
             {"field_name": "type", "field_schema": "keyword"})
        http("PUT", f"{qdrant}/collections/{a.collection}/index",
             {"field_name": "rule_id", "field_schema": "keyword"})
    # replace all points of this source
    http("POST", f"{qdrant}/collections/{a.collection}/points/delete?wait=true",
         {"filter": {"must": [{"key": "source", "match": {"value": path.name}}]}})
    now = datetime.now(timezone.utc).isoformat()
    points = [{"id": str(uuid.uuid5(NS, f"{c['source']}:{c['chunk_index']}")),
               "vector": v,
               "payload": {**c, "embed_model": model, "indexed_at": now}}
              for c, v in zip(chunks, vectors)]
    for i in range(0, len(points), 64):
        http("PUT", f"{qdrant}/collections/{a.collection}/points?wait=true", {"points": points[i:i + 64]})
    n = http("POST", f"{qdrant}/collections/{a.collection}/points/count", {"exact": True})["result"]["count"]
    print(f"stored. collection '{a.collection}' now has {n} points")


if __name__ == "__main__":
    sys.exit(main())
