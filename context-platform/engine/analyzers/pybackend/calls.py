"""Call/reference edges between project functions and classes, and endpoint -> table chains.

Edges are only emitted when the target is proven by resolving imports and definitions. Calls on
local variables (e.g. ``db.add(x)``) or library objects are counted, never turned into guessed edges.
"""
from __future__ import annotations

import ast
import builtins
from collections import Counter, deque

from .facts import cls_id, evidence, fn_id
from .project import Project, dotted, iter_functions

_BUILTINS = set(dir(builtins))
_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
CHAIN_KINDS = {"calls", "instantiates", "references", "depends_on"}


def extract_edges(project: Project, table_by_class: dict, enum_ids: set, schema_ids: set):
    edges: list[dict] = []
    stats: dict[str, Counter] = {}
    seen: set = set()

    def add(src, dst, kind, mod, node, note="", conf="high"):
        key = (src, dst, kind, node.lineno)
        if key in seen:
            return
        seen.add(key)
        e = {"src": src, "dst": dst, "kind": kind, "evidence": evidence(mod.path, node, note), "confidence": conf}
        edges.append(e)

    for mod in project.modules.values():
        funcs = list(iter_functions(mod))
        nested_by_parent: dict[str, dict[str, str]] = {}
        for q, node, cls, parent in funcs:
            if parent:
                nested_by_parent.setdefault(parent, {})[node.name] = q
        for qual, fn, cls, parent in funcs:
            src = fn_id(mod.name, qual)
            st = stats.setdefault(src, Counter())
            locals_ = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
            if fn.args.vararg:
                locals_.add(fn.args.vararg.arg)
            if fn.args.kwarg:
                locals_.add(fn.args.kwarg.arg)
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    locals_.add(n.id)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    pass
            visible_nested = {}
            p = qual
            while True:   # nested defs visible from this function: its own children and its ancestors' children
                visible_nested.update(nested_by_parent.get(p, {}))
                if "." not in p:
                    break
                p = p.rpartition(".")[0]
            cls_t = project.resolve(mod, [cls]) if cls and cls in mod.defs else None

            def classify(t, parts, node, as_call):
                if t is None:
                    st["builtin" if parts[0] in _BUILTINS and parts[0] not in locals_ else
                       "dynamic" if parts[0] in locals_ else "unknown"] += 1
                    return
                if t[0] == "external":
                    st["external"] += 1
                    return
                if t[0] == "function":
                    add(src, fn_id(t[1], t[2]), "calls" if as_call else "references", mod, node, ".".join(parts))
                elif t[0] == "class":
                    cid = cls_id(t[1], t[2])
                    if as_call:
                        add(src, cid, "instantiates", mod, node, ".".join(parts))
                    kind = ("uses_enum" if cid in enum_ids else "references_model" if cid in table_by_class
                            else "references_schema" if cid in schema_ids else "references_class")
                    if not as_call or kind == "references_model":
                        add(src, cid, kind, mod, node, ".".join(parts))
                elif t[0] == "var":
                    st["dynamic"] += 1

            def resolve_chain(parts):
                if parts[0] in ("self", "cls") and cls_t and len(parts) > 1:
                    return project.find_method(cls_t, parts[1]) if len(parts) == 2 else None
                if parts[0] in visible_nested and len(parts) == 1:
                    q = visible_nested[parts[0]]
                    return ("function", mod.name, q, next(n for qq, n, *_ in funcs if qq == q))
                if parts[0] in locals_ and parts[0] not in mod.defs:
                    return None
                return project.resolve(mod, parts)

            def scan(node):
                if isinstance(node, _FUNC) or isinstance(node, ast.ClassDef):
                    return
                if isinstance(node, ast.Call):
                    parts = dotted(node.func)
                    if parts:
                        classify(resolve_chain(parts), parts, node, True)
                    else:
                        st["dynamic"] += 1
                        scan(node.func)
                    for a in node.args:
                        scan(a)
                    for k in node.keywords:
                        scan(k.value)
                    return
                if isinstance(node, (ast.Name, ast.Attribute)):
                    parts = dotted(node)
                    if parts is None:
                        for c in ast.iter_child_nodes(node):
                            scan(c)
                        return
                    if isinstance(getattr(node, "ctx", None), ast.Store):
                        return
                    for i in range(len(parts), 0, -1):   # longest resolvable prefix: Class.attr -> Class
                        t = resolve_chain(parts[:i])
                        if t is not None:
                            if t[0] in ("function", "class"):
                                classify(t, parts[:i], node, False)
                            break
                    return
                if isinstance(node, ast.AnnAssign):
                    if node.value is not None:
                        scan(node.value)
                    return
                for c in ast.iter_child_nodes(node):
                    scan(c)

            for stmt in fn.body:
                scan(stmt)

    edges.sort(key=lambda e: (e["src"], e["evidence"]["line"], e["dst"], e["kind"]))
    return edges, {k: dict(v) for k, v in sorted(stats.items()) if v}


def build_chains(routes: list[dict], edges: list[dict], layers: dict, table_by_class: dict, rules_by_fn: dict,
                 validations_by_fn: dict, max_depth: int = 10, max_nodes: int = 250) -> dict:
    adj: dict[str, list[dict]] = {}
    for e in edges:
        if e["kind"] in CHAIN_KINDS:
            adj.setdefault(e["src"], []).append(e)
    model_refs: dict[str, list[dict]] = {}
    for e in edges:
        if e["kind"] in ("references_model", "instantiates") and e["dst"] in table_by_class:
            model_refs.setdefault(e["src"], []).append(e)

    chains = {}
    for r in routes:
        start = r["handler"]
        for d in r.get("dependencies", []):   # dependencies hang off the handler as depends_on edges
            if d.get("target", "") and d["target"].startswith("fn:"):
                adj.setdefault(start, [])
                if not any(x["dst"] == d["target"] and x["kind"] == "depends_on" for x in adj[start]):
                    adj[start].append({"src": start, "dst": d["target"], "kind": "depends_on", "evidence": d["evidence"],
                                       "confidence": d["confidence"]})
        hops = [{"function": start, "depth": 0, "layer": layers.get(start, "other"), "via": None}]
        seen = {start}
        q = deque([(start, 0)])
        while q and len(hops) < max_nodes:
            cur, depth = q.popleft()
            if depth >= max_depth:
                continue
            for e in adj.get(cur, []):
                if e["dst"] in seen or not e["dst"].startswith("fn:"):
                    continue
                seen.add(e["dst"])
                hops.append({"function": e["dst"], "depth": depth + 1, "layer": layers.get(e["dst"], "other"),
                             "via": {"from": cur, "kind": e["kind"], "file": e["evidence"]["file"],
                                     "line": e["evidence"]["line"], "confidence": e["confidence"]}})
                q.append((e["dst"], depth + 1))
        tables = {}
        for h in hops:
            for e in model_refs.get(h["function"], []):
                t = table_by_class[e["dst"]]
                access = "constructs" if e["kind"] == "instantiates" else "references"
                cur = tables.setdefault(t, {"table": t, "access": set(), "via": []})
                cur["access"].add(access)
                cur["via"].append({"function": h["function"], "line": e["evidence"]["line"], "file": e["evidence"]["file"]})
        rule_ids = sorted({i for h in hops for i in rules_by_fn.get(h["function"], [])})
        chains[r["id"]] = {
            "route": r["id"], "handler": start, "hops": hops,
            "tables": [{"table": t["table"], "access": sorted(t["access"]), "via": t["via"][:6],
                        "confidence": "medium",
                        "basis": "function in the chain references/constructs the table's model class (read vs write not proven)"}
                       for t in sorted(tables.values(), key=lambda x: x["table"])],
            "rule_ids": rule_ids,
            "validation_count": sum(validations_by_fn.get(h["function"], 0) for h in hops),
            "truncated": len(hops) >= max_nodes,
        }
    return chains
