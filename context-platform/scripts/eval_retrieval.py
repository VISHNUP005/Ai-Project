"""Measure the context pack: does it contain the right code, at what token cost, and does it stay silent when it should?

  uv run python scripts/eval_retrieval.py ../hrms --ref main [--collection hrms_code] [--out docs/benchmarks/x.json]

Ground truth as in benchmark.py (hand-written paraphrases = set B; requirement text + graph-proven implementers = set A).
Per query and budget we check whether each correct function is in the pack: as CODE (snippet) or at least MENTIONED (contract
handler, dependency chain, rule owner).  Baselines estimate what Claude would read without the pack: the whole app source, and the
files that contain the correct functions (a good manual exploration, lower bound).  Negative prompts must inject nothing.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.analyze import analyze_repo                      # noqa: E402
from engine.graph.loader import load_ref                     # noqa: E402
from engine.graph.store import GraphStore                    # noqa: E402
from engine.index.indexer import default_collection, index_ref   # noqa: E402
from engine.retrieve.pack import retrieve                    # noqa: E402
from engine.retrieve.tokens import estimate_tokens           # noqa: E402
from scripts.benchmark import requirement_queries            # noqa: E402

NEGATIVE = ["recipe for chocolate cake", "what is the weather in paris", "fix the typo in the readme", "translate this sentence to french",
            "send an invoice email to the customer", "how do I center a div in css", "explain how photosynthesis works",
            "what time is it in tokyo", "write a poem about the sea", "hi", "thanks", "run the tests"]
BUDGETS = [1500, 3000, 6000]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--ref", default="main")
    ap.add_argument("--collection")
    ap.add_argument("--queries", default=str(ROOT / "bench" / "hrms_queries.json"))
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    col = a.collection or default_collection(a.repo)
    store = GraphStore()
    store.init_schema()
    load_ref(store, a.repo, a.ref)
    index_ref(a.repo, a.ref, col)
    facts, texts = analyze_repo(a.repo, a.ref, None, with_texts=True)
    file_tokens = {p: estimate_tokens(t) for p, t in texts.items() if p.endswith(".py") and "/tests/" not in p and not p.startswith("tests/")}
    sym_file = {s["id"]: s["evidence"]["file"] for s in facts["symbols"]}
    repo_tokens = sum(file_tokens.values())
    sets = {"B paraphrased": json.loads(Path(a.queries).read_text()), "A from-requirements": requirement_queries(facts)[0]}
    configs = {"vector snippets only": dict(use_graph=False, use_exact=False), "full (exact + vector + graph)": dict()}
    out: dict = {"repo": a.repo, "ref": a.ref, "app_source_tokens": repo_tokens, "results": {}}
    print(f"{a.repo} @ {a.ref}: app source = {repo_tokens} tokens (estimate)")
    for sname, qs in sets.items():
        manual = statistics.mean(sum(file_tokens.get(f, 0) for f in {sym_file[r] for r in q["relevant"]}) for q in qs)
        print(f"\n== set {sname} ({len(qs)} queries). Baseline: reading the files that contain the right code = {manual:.0f} tokens on average; whole app = {repo_tokens}")
        print(f"  {'config':32} {'budget':>6} {'injected':>8} {'code recall':>11} {'any recall':>10} {'all found':>9} {'avg tokens':>10} {'vs files':>9}")
        for cname, kw in configs.items():
            for b in BUDGETS:
                rc, ra, full, toks, inj = [], [], [], [], 0
                for q in qs:
                    r = retrieve(a.repo, a.ref, q["query"], b, col, store=store, gate=False, cache=False, **kw)
                    rel = set(q["relevant"])
                    inj += r["inject"]
                    toks.append(r["tokens_estimate"])
                    sn, anyp = set(r["snippet_symbols"]), set(r["included_symbols"]) | set(r["snippet_symbols"])
                    rc.append(len(rel & sn) / len(rel))
                    ra.append(len(rel & anyp) / len(rel))
                    full.append(rel <= anyp)
                m = lambda v: sum(v) / len(v)
                res = {"injected": inj / len(qs), "code_recall": round(m(rc), 3), "any_recall": round(m(ra), 3), "all_found": round(m(full), 3),
                       "avg_tokens": round(m(toks)), "tokens_vs_reading_files": round(m(toks) / manual, 2)}
                out["results"].setdefault(sname, {}).setdefault(cname, {})[b] = res
                print(f"  {cname:32} {b:6} {res['injected']:8.2f} {res['code_recall']:11.2f} {res['any_recall']:10.2f} {res['all_found']:9.2f} {res['avg_tokens']:10} {res['tokens_vs_reading_files']:8.2f}x")
    print("\n== negative prompts (must inject nothing)")
    gated = unsure = 0
    leaks = []
    for n in NEGATIVE:
        r = retrieve(a.repo, a.ref, n, 3000, col, store=store, cache=False)
        gated += not r["inject"]
        if r["inject"]:
            leaks.append(n)
    print(f"  {gated}/{len(NEGATIVE)} produced no injection" + (f"; injected for: {leaks}" if leaks else ""))
    out["negative"] = {"total": len(NEGATIVE), "silent": gated, "leaks": leaks}
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1))
        print(f"\nwrote {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
