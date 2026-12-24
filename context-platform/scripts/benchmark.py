"""Retrieval benchmark: how well does each method find the right code for a requirement-style query?

  uv run python scripts/benchmark.py ../hrms --ref main [--model qwen3-embedding:0.6b ...] [--out docs/benchmarks/x.json]

Methods compared: BM25 keyword baseline (no model), each embedding model (optionally with a query instruction),
and hybrid (reciprocal rank fusion of BM25 + the best vector run).  Ground truth never comes from the retrievers:
 * set A "from-requirements": the requirement's own text is the query; relevant = functions the graph shows
   implementing it (behavior annotations / validations that enforce it).  Shares vocabulary with the code comments: easier.
 * set B "paraphrased": hand-written queries that avoid the code's vocabulary; labels written by hand (bench/hrms_queries.json).
Read-only. Embeddings are cached in data/bench_cache (git-ignored). Only chunks that passed the safety scan are embedded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.analyze import analyze_repo          # noqa: E402
from engine.graph.build import build_graph       # noqa: E402
from engine.index.chunks import build_chunks     # noqa: E402
from engine.index.vec import _http               # noqa: E402
from engine.config import load_env               # noqa: E402

CACHE = ROOT / "data" / "bench_cache"
INSTRUCT = "Instruct: Given a software feature requirement, retrieve the code that implements it\nQuery: "
# per-model prompt conventions (query prefix, document prefix); unknown models get none
PREFIXES = {"nomic-embed-text": ("search_query: ", "search_document: "), "mxbai-embed-large": ("Represent this sentence for searching relevant passages: ", "")}


def tokens(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1]


class BM25:
    def __init__(self, docs: list[str], k1=1.5, b=0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(tokens(d)) for d in docs]
        self.len = [sum(c.values()) for c in self.docs]
        self.avg = sum(self.len) / len(self.len)
        df = Counter(t for c in self.docs for t in c)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        q = tokens(query)
        out = []
        for c, ln in zip(self.docs, self.len):
            s = 0.0
            for t in q:
                if t in c:
                    s += self.idf[t] * c[t] * (self.k1 + 1) / (c[t] + self.k1 * (1 - self.b + self.b * ln / self.avg))
            out.append(s)
        return out


def cosine_rank(qv, dvs) -> list[float]:
    qn = math.sqrt(sum(x * x for x in qv)) or 1.0
    out = []
    for d in dvs:
        dn = math.sqrt(sum(x * x for x in d)) or 1.0
        out.append(sum(a * b for a, b in zip(qv, d)) / (qn * dn))
    return out


def ranked(scores: list[float]) -> list[int]:
    return sorted(range(len(scores)), key=lambda i: (-scores[i], i))


def rrf(*rankings: list[int], k=60) -> list[int]:
    sc: dict[int, float] = defaultdict(float)
    for r in rankings:
        for pos, i in enumerate(r):
            sc[i] += 1.0 / (k + pos + 1)
    return sorted(sc, key=lambda i: (-sc[i], i))


def metrics(rank_lists: dict[str, list[str]], relevant: dict[str, set]) -> dict:
    r5, r10, mrr, h1, h5 = [], [], [], [], []
    for qid, ids in rank_lists.items():
        rel = relevant[qid]
        r5.append(len(rel & set(ids[:5])) / len(rel))
        r10.append(len(rel & set(ids[:10])) / len(rel))
        first = next((i + 1 for i, x in enumerate(ids) if x in rel), None)
        mrr.append(1 / first if first else 0.0)
        h1.append(1.0 if first == 1 else 0.0)
        h5.append(1.0 if first and first <= 5 else 0.0)
    m = lambda v: round(sum(v) / len(v), 3)
    return {"queries": len(rank_lists), "hit@1": m(h1), "hit@5": m(h5), "recall@5": m(r5), "recall@10": m(r10), "MRR": m(mrr)}


# ------------------------------------------------------------------ embeddings
def embed(model: str, texts: list[str], url: str) -> tuple[list[list[float]], float]:
    """Returns (vectors, seconds spent in the model for the uncached part). Cached by model+text."""
    CACHE.mkdir(parents=True, exist_ok=True)
    out: list = [None] * len(texts)
    todo = []
    for i, t in enumerate(texts):
        f = CACHE / (hashlib.sha256((model + "\0" + t).encode()).hexdigest() + ".json")
        if f.exists():
            out[i] = json.loads(f.read_text())
        else:
            todo.append((i, t, f))
    spent = 0.0
    for j in range(0, len(todo), 16):
        batch = todo[j:j + 16]
        t0 = time.time()
        vecs = _http("POST", f"{url}/api/embed", {"model": model, "input": [t for _, t, _ in batch]}, timeout=600)["embeddings"]
        spent += time.time() - t0
        for (i, _, f), v in zip(batch, vecs):
            out[i] = v
            f.write_text(json.dumps(v))
    return out, spent


def query_latency(model: str, queries: list[str], url: str, n: int = 20) -> dict:
    """Uncached single-query latency (what the hook pays per prompt)."""
    times = []
    for q in queries[:n]:
        t0 = time.time()
        _http("POST", f"{url}/api/embed", {"model": model, "input": [q + f" {time.time()}"]}, timeout=120)
        times.append((time.time() - t0) * 1000)
    times.sort()
    return {"median_ms": round(statistics.median(times)), "p95_ms": round(times[max(0, int(len(times) * 0.95) - 1)])}


def memory(model: str, url: str) -> dict:
    out = {}
    try:
        for m in _http("GET", f"{url}/api/ps").get("models", []):
            if m["name"].startswith(model.split(":")[0]):
                out = {"loaded_mb": round(m.get("size", 0) / 1e6), "vram_mb": round(m.get("size_vram", 0) / 1e6)}
    except Exception:
        pass
    ps = subprocess.run(["ps", "-axo", "rss,comm"], capture_output=True, text=True).stdout
    out["ollama_process_rss_mb"] = round(sum(int(l.split()[0]) for l in ps.splitlines()[1:] if "ollama" in l.lower()) / 1024)
    return out


# ------------------------------------------------------------------ ground truth
def requirement_queries(facts: dict) -> tuple[list[dict], dict]:
    nodes, edges, _ = build_graph(facts)
    kinds = {n["node_id"]: n["kind"] for n in nodes}
    impl: dict[str, set] = defaultdict(set)
    val_owner = {e["dst"]: e["src"] for e in edges if e["kind"] == "has_validation"}
    for e in edges:
        if e["kind"] == "annotated_with" and e["dst"].startswith("req:") and kinds.get(e["src"]) in ("function", "method") \
                and (e["props"] or {}).get("ref_kind") == "behavior":
            impl[e["dst"][4:]].add(e["src"])
        if e["kind"] == "enforces" and e["dst"].startswith("req:") and e["src"] in val_owner:
            impl[e["dst"][4:]].add(val_owner[e["src"]])
    qs = []
    for r in facts["requirements"]:
        rel = sorted(impl.get(r["id"], ()))
        if rel:
            qs.append({"id": r["id"], "query": re.sub(r"[`*]", "", r["text"]), "relevant": rel})
    return qs, {"requirements": len(facts["requirements"]), "with_implementation": len(qs)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--ref", default="main")
    ap.add_argument("--model", action="append", help="Ollama embedding model (repeatable); default qwen3-embedding:0.6b")
    ap.add_argument("--queries", default=str(ROOT / "bench" / "hrms_queries.json"))
    ap.add_argument("--out")
    ap.add_argument("--no-latency", action="store_true")
    a = ap.parse_args(argv)
    models = a.model or ["qwen3-embedding:0.6b"]
    url = load_env().get("OLLAMA_URL", "http://localhost:11434")

    facts, texts = analyze_repo(a.repo, a.ref, None, with_texts=True)
    chunks, cstats = build_chunks(facts, texts)
    ids = [c.symbol_id for c in chunks]
    docs = [c.embed_text for c in chunks]
    sets = {"B paraphrased": json.loads(Path(a.queries).read_text())}
    sets["A from-requirements"], astats = requirement_queries(facts)
    known = set(ids)
    for name, qs in sets.items():
        for q in qs:
            missing = [r for r in q["relevant"] if r not in known]
            assert not missing, f"label for unknown symbol {missing} in {name}/{q['id']}"
    print(f"{a.repo} @ {a.ref}: {len(chunks)} chunks ({cstats['withheld_secret']} withheld); sets: " +
          ", ".join(f"{n} = {len(q)} queries" for n, q in sets.items()) + f"  [requirements with a proven implementation: {astats}]")

    results: dict = {"repo": a.repo, "ref": a.ref, "commit": facts["meta"]["commit"], "chunks": len(chunks), "runs": {}}
    bm = BM25(docs)
    runs: dict[str, dict] = {"keyword BM25 (no model)": {"rank": lambda q, qs=None: ranked(bm.scores(q))}}
    vec_state: dict[str, dict] = {}
    for model in models:
        qp, dp = PREFIXES.get(model.split(":")[0], ("", ""))
        t0 = time.time()
        dvs, spent = embed(model, [dp + d for d in docs], url)
        print(f"embedded {len(docs)} chunks with {model}: {spent:.1f}s in-model (cached part free), total {time.time() - t0:.1f}s")
        variants = [("", qp)] if not model.startswith("qwen3-embedding") else [("", ""), (" + instruction", INSTRUCT)]
        for suffix, prefix in variants:
            label = f"{model}{suffix}"
            qv_cache: dict[str, list[float]] = {}
            allq = [q["query"] for qs in sets.values() for q in qs]
            qvs, _ = embed(model, [prefix + q for q in allq], url)
            qv_cache = dict(zip(allq, qvs))
            runs[label] = {"rank": (lambda q, qs=None, qc=qv_cache, d=dvs: ranked(cosine_rank(qc[q], d))), "model": model, "prefix": prefix}
        vec_state[model] = {"mem": memory(model, url), "dim": len(dvs[0]),
                            "embed_docs_seconds": round(spent, 1),
                            "latency": None if a.no_latency else query_latency(model, [q["query"] for q in sets["B paraphrased"]], url)}
    best_vec = max((l for l in runs if "model" in runs[l]), key=lambda l: 0, default=None)

    def evaluate(label, fn):
        out = {}
        for sname, qs in sets.items():
            rl = {q["id"]: [ids[i] for i in fn(q["query"])] for q in qs}
            out[sname] = metrics(rl, {q["id"]: set(q["relevant"]) for q in qs})
            out[sname]["_ranks"] = rl
        return out

    for label, r in runs.items():
        results["runs"][label] = evaluate(label, r["rank"])
    for label in [l for l in runs if "model" in runs[l]]:
        results["runs"][f"hybrid: BM25 + {label}"] = evaluate(
            "h", lambda q, l=label: rrf(runs["keyword BM25 (no model)"]["rank"](q), runs[l]["rank"](q)))
    results["models"] = vec_state

    for sname in sets:
        print(f"\n== set {sname}")
        print(f"  {'method':58} {'hit@1':>6} {'hit@5':>6} {'rec@5':>6} {'rec@10':>7} {'MRR':>6}")
        for label, res in results["runs"].items():
            m = res[sname]
            print(f"  {label:58} {m['hit@1']:6.2f} {m['hit@5']:6.2f} {m['recall@5']:6.2f} {m['recall@10']:7.2f} {m['MRR']:6.2f}")
    print("\n== models")
    for m, s in vec_state.items():
        print(f"  {m}: dim {s['dim']}, embedding the corpus {s['embed_docs_seconds']}s (0 = cached), query latency {s['latency']}, memory {s['mem']}")
    # misses of the best paraphrase run, for diagnosis
    pb = results["runs"]
    cand = [l for l in pb if "model" in runs.get(l, {})]
    if cand:
        best = max(cand, key=lambda l: pb[l]["B paraphrased"]["MRR"])
        print(f"\n== paraphrase queries where '{best}' missed the top 5")
        for q in sets["B paraphrased"]:
            top = pb[best]["B paraphrased"]["_ranks"][q["id"]][:5]
            if not set(q["relevant"]) & set(top):
                print(f"  - {q['query']!r}\n      wanted {[r[7:] for r in q['relevant']]}\n      got    {[t[7:] for t in top[:3]]}")
    if a.out:
        for r in results["runs"].values():
            for s in r.values():
                s.pop("_ranks", None)
        Path(a.out).write_text(json.dumps(results, indent=1))
        print(f"\nwrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
