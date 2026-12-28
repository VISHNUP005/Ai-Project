"""Flutter/Dart facts: widgets, BLoC/Cubits, repositories, API client calls, and the links between them.

Pure Python over the syntax facts from ``extract.dart``; nothing here executes Dart. Conventions (all stated per fact):

  role widget      extends StatelessWidget / StatefulWidget / ...          (high: literal superclass)
  role bloc        extends Cubit / Bloc                                      (high: literal superclass)
  role repository  class name ends with ``Repository``                       (medium: naming)
  role api_client  class with >= 2 of get/post/put/patch/delete methods      (medium: structure)
  role model       class with toJson / fromJson                              (medium: structure)

Links (every one has file:line and a confidence):
  widget_uses_bloc   a type argument names the bloc (BlocBuilder<X,_>, context.read<X>(), BlocProvider<X>)     high
  provides_bloc      BlocProvider(create: ... => X(...)) inside another class                                    high
  injects            a field/parameter is declared with the class's type                                         high
  instantiates       `Foo(...)` is constructed in a method                                                       medium
  calls_method       `field.method()` where the field's declared type has that method                            high
  calls_endpoint     `client.post('/x/$id')` on a field typed as an api_client, matched to ONE backend route      high / medium

An endpoint call that cannot be matched to exactly one route (non-literal path, no such route, wrong verb, several candidates)
is *reported*, never linked.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from urllib.parse import urlparse

WIDGET_BASES = {"StatelessWidget", "StatefulWidget", "ConsumerWidget", "ConsumerStatefulWidget", "HookWidget"}
STATE_BASES = {"State", "ConsumerState"}
BLOC_BASES = {"Cubit", "Bloc", "HydratedCubit", "HydratedBloc"}
HTTP_VERBS = ("get", "post", "put", "patch", "delete")
CONTEXT_READ = re.compile(r"^context\.(read|watch)<(\w+)>\(\)$")


def _base(t: str | None) -> str | None:
    if not t:
        return None
    m = re.match(r"\s*([A-Za-z_]\w*)", t.replace("?", ""))
    return m.group(1) if m else None


def _hash_lines(lines: list[str], a: int, b: int) -> str:
    return hashlib.sha256("\n".join(x.strip() for x in lines[a - 1:b]).encode()).hexdigest()[:16]


def cid(path: str, cls: str) -> str:
    return f"dcls:{path}::{cls}"


def mid(path: str, cls: str | None, name: str) -> str:
    return f"dfn:{path}::{cls + '.' if cls else ''}{name or '<new>'}"


# --------------------------------------------------------------------------------------------- route matching
def norm(path: str) -> tuple:
    segs = [s for s in path.split("?")[0].split("/") if s]
    return tuple("{}" if "{" in s else s for s in segs)


def _route_matches(call: tuple, route: tuple) -> int | None:
    """None = no match; otherwise the number of places where a literal call segment fills a route parameter (lower = more exact)."""
    if len(call) != len(route):
        return None
    loose = 0
    for c, r in zip(call, route):
        if r == "{}":
            loose += c != "{}"
        elif c != r:
            return None             # a call parameter cannot stand in for a literal route segment
    return loose


def match_route(verb: str, path: str, prefix: str | None, routes: list[dict]) -> dict:
    """Result: {"status": "matched"|"no_route"|"ambiguous", ...}. Never picks among equally good candidates."""
    call = norm((prefix or "") + path)
    pool = [r for r in routes if r["method"] == verb]
    scored = [(s, r) for r in pool if (s := _route_matches(call, norm(r["path"]))) is not None]
    basis = "base URL prefix + path" if prefix else "path"
    conf = "high"
    if not scored and not prefix:                         # no base URL known: allow the route to end with the call's path
        short = norm(path)
        scored = [(s, r) for r in pool if len(norm(r["path"])) >= len(short) and
                  (s := _route_matches(short, norm(r["path"])[-len(short):])) is not None] if short else []
        conf, basis = "medium", "path matches the end of the route (no base URL found in the client)"
    if not scored:
        near = [(s, r["method"]) for r in routes if (s := _route_matches(call, norm(r["path"]))) is not None]
        best_other = min((s for s, _ in near), default=0)            # only the verbs that fit best: `me` filling {id} is a weak hint
        return {"status": "no_route", "other_methods": sorted({m for s, m in near if s == best_other})}
    best = min(s for s, _ in scored)
    top = [r for s, r in scored if s == best]
    if len(top) != 1:
        return {"status": "ambiguous", "candidates": sorted(r["id"] for r in top)}
    return {"status": "matched", "route": top[0]["id"], "confidence": conf if best == 0 else "medium", "basis": basis}


# --------------------------------------------------------------------------------------------- analysis
def analyze_dart(texts: dict[str, str], routes: list[dict], raw: dict) -> dict:
    lines = {p: t.split("\n") for p, t in texts.items()}
    symbols: list[dict] = []
    edges: list[dict] = []
    unresolved: list[dict] = []
    endpoint_calls: list[dict] = []
    for path, why in sorted(raw.get("failed", {}).items()):
        unresolved.append({"kind": "dart_file_not_parsed", "file": path, "reason": why})
    for path, f in sorted(raw["files"].items()):
        for e in f["syntax_errors"][:5]:
            unresolved.append({"kind": "dart_syntax_error", "file": path, "line": e["line"], "reason": e["message"]})

    # ---- class table
    classes: dict[str, list[dict]] = defaultdict(list)
    for path, f in sorted(raw["files"].items()):
        for c in f["classes"]:
            c["_file"], c["_id"] = path, cid(path, c["name"])
            classes[c["name"]].append(c)
    uniq = {n: v[0] for n, v in classes.items() if len(v) == 1}
    for n, v in classes.items():
        if len(v) > 1:
            unresolved.append({"kind": "ambiguous_class_name", "name": n, "files": sorted(c["_file"] for c in v),
                               "reason": "several classes share this name, so links to it are not made"})

    def role(c: dict) -> tuple[str, str, str]:
        sup = (c["extends"] or {}).get("name")
        if sup in WIDGET_BASES:
            return "widget", "high", f"extends {sup}"
        if sup in STATE_BASES:
            return "widget_state", "high", f"extends {sup}"
        if sup in BLOC_BASES:
            return "bloc", "high", f"extends {sup}"
        if c["kind"] == "class" and c["name"].endswith("Repository"):
            return "repository", "medium", "class name ends with Repository"
        verbs = {m["name"] for m in c["methods"]} & set(HTTP_VERBS)
        if len(verbs) >= 2:
            return "api_client", "medium", f"defines HTTP verb methods {sorted(verbs)}"
        if {"toJson", "fromJson"} & {m["name"] for m in c["methods"]}:
            return "model", "medium", "has toJson/fromJson"
        return ("enum" if c["kind"] == "enum" else "class"), "high", ""

    for v in classes.values():
        for c in v:
            c["_role"], c["_roleconf"], c["_rolebasis"] = role(c)
    client_types = {n for n, c in uniq.items() if c["_role"] == "api_client"} | {"Dio"}
    prefix, prefix_ev = None, None
    for n in sorted(client_types & set(uniq)):
        for fld in uniq[n]["fields"]:
            u = fld.get("string_value")
            if fld["static"] and u and u.startswith("http") and "{" not in u:
                prefix, prefix_ev = urlparse(u).path.rstrip("/") or None, {"file": uniq[n]["_file"], "line": fld["line"], "note": f"base URL {u}"}
                break

    def field_types(c: dict) -> dict[str, str]:
        out = {f["name"]: _base(f["type"]) for f in c["fields"] if f["type"] and not f["static"]}
        for m in c["methods"]:
            if m.get("constructor"):
                for p in m["params"]:
                    if p["this_field"] and p["name"] in out:
                        continue
                    if p["type"] and not p["this_field"]:
                        for fi in m["field_inits"]:
                            if fi["from"] == p["name"] and fi["field"] not in out:
                                out[fi["field"]] = _base(p["type"])
        return {k: v for k, v in out.items() if v}

    def sig(m: dict) -> str:
        ps = ", ".join(((("this." if p["this_field"] else "") + (p["name"] or "?")) if not p["type"] else f"{p['type']} {p['name']}") for p in m["params"])
        return f"({ps})" + (f" -> {m['return_type']}" if m.get("return_type") else "")

    def ev(path, line, end=None, note=""):
        e = {"file": path, "line": line, "end_line": end or line}
        if note:
            e["note"] = note
        return e

    def add_edge(src, dst, kind, evidence, conf, **props):
        edges.append({"src": src, "dst": dst, "kind": kind, "evidence": evidence, "confidence": conf, "props": props})

    seen_edge: set = set()

    def link(src, dst, kind, evidence, conf, **props):
        k = (src, dst, kind)
        if k not in seen_edge:
            seen_edge.add(k)
            add_edge(src, dst, kind, evidence, conf, **props)

    # ---- symbols
    method_ids: dict[tuple, str] = {}
    for path, f in sorted(raw["files"].items()):
        ln = lines.get(path, [])
        for c in f["classes"]:
            sid = c["_id"]
            symbols.append({"id": sid, "kind": "class", "name": c["name"], "qualname": c["name"], "file": path, "layer": c["_role"], "role": c["_role"],
                            "role_basis": c["_rolebasis"], "extends": (c["extends"] or {}).get("name"), "extends_args": (c["extends"] or {}).get("args", []),
                            "implements": [i["name"] for i in c["implements"]], "enum_values": c["enum_values"],
                            "fields": [{"name": x["name"], "type": x["type"], "line": x["line"]} for x in c["fields"]],
                            "body_sha": _hash_lines(ln, c["line"], c["end_line"]),
                            "evidence": ev(path, c["line"], c["end_line"]), "confidence": c["_roleconf"]})
            for m in c["methods"]:
                mi = mid(path, c["name"], m["name"] if not m.get("constructor") else f"<new>{m['name']}")
                method_ids[(path, c["name"], m["name"], bool(m.get("constructor")))] = mi
                symbols.append({"id": mi, "kind": "method", "name": m["name"] or c["name"], "qualname": f"{c['name']}.{m['name'] or '<new>'}",
                                "class": c["name"], "file": path, "layer": c["_role"], "signature": sig(m), "is_async": m["is_async"],
                                "constructor": bool(m.get("constructor")), "body_sha": _hash_lines(ln, m["line"], m["end_line"]),
                                "evidence": ev(path, m["line"], m["end_line"]), "confidence": "high"})
                edges.append({"src": sid, "dst": mi, "kind": "dart_contains", "evidence": ev(path, m["line"], m["end_line"]), "confidence": "high", "props": {}})
        for fn in f["functions"]:
            mi = mid(path, None, fn["name"])
            symbols.append({"id": mi, "kind": "function", "name": fn["name"], "qualname": fn["name"], "class": None, "file": path, "layer": "other",
                            "signature": sig(fn), "is_async": fn["is_async"], "body_sha": _hash_lines(ln, fn["line"], fn["end_line"]),
                            "evidence": ev(path, fn["line"], fn["end_line"]), "confidence": "high"})

    # ---- links
    state_of: dict[str, dict] = {}                       # a State<W> class acts for its widget W
    for c in (x for v in classes.values() for x in v):
        if c["_role"] == "widget_state":
            w = ((c["extends"] or {}).get("args") or [None])[0]
            if w in uniq and uniq[w]["_role"] == "widget":
                state_of[c["_id"]] = uniq[w]
    stats = defaultdict(int)
    for path, f in sorted(raw["files"].items()):
        for c in f["classes"]:
            ftypes = field_types(c)
            owner = state_of.get(c["_id"], c)                          # attribute State's links to its widget
            for fname, t in sorted(ftypes.items()):
                tgt = uniq.get(t)
                if tgt and tgt["_id"] != c["_id"] and tgt["_role"] in ("repository", "api_client", "bloc"):
                    fld = next((x for x in c["fields"] if x["name"] == fname), None)
                    line = fld["line"] if fld else c["line"]
                    link(c["_id"], tgt["_id"], "injects", ev(path, line, note=f"field `{fname}` is declared as {t}"), "high", field=fname)
            for m in c["methods"]:
                src = method_ids[(path, c["name"], m["name"], bool(m.get("constructor")))]
                widget_src = owner["_id"]
                for call in m["calls"]:
                    name, target, line = call["name"], call["target"], call["line"]
                    e1 = ev(path, line)
                    # widget -> bloc: a type argument names the bloc
                    if owner["_role"] == "widget":
                        for t in call["type_args"]:
                            if t in uniq and uniq[t]["_role"] == "bloc":
                                link(widget_src, uniq[t]["_id"], "widget_uses_bloc", {**e1, "note": f"{name}<{', '.join(call['type_args'])}> names {t}"}, "high")
                    # provides / instantiates
                    if name in uniq and (call.get("new") or (target is None and name[:1].isupper())):
                        t = uniq[name]
                        if t["_role"] == "bloc" and c["_role"] not in ("bloc",):
                            link(c["_id"], t["_id"], "provides_bloc", {**e1, "note": f"{name}(...) is created here"}, "high")
                        elif t["_role"] in ("repository", "api_client"):
                            link(src, t["_id"], "instantiates", {**e1, "note": f"{name}(...) is created here"}, "medium")
                    # context.read<B>().method(...)
                    mt = CONTEXT_READ.match(target or "")
                    recv_type = None
                    if mt and mt.group(2) in uniq:
                        recv_type = mt.group(2)
                    elif target in ftypes:
                        recv_type = ftypes[target]
                    elif target and target.startswith("this.") and target[5:] in ftypes:
                        recv_type = ftypes[target[5:]]
                    rc = uniq.get(recv_type) if recv_type else None
                    # client call?
                    if recv_type in client_types and name in HTTP_VERBS and target in ftypes | {f"this.{k}": v for k, v in ftypes.items()}:
                        stats["client_calls"] += 1
                        a0 = call["args"][0] if call["args"] else None
                        if a0 is None or a0["kind"] != "string":
                            unresolved.append({"kind": "endpoint_path_not_literal", "file": path, "line": line, "in": src,
                                               "call": f"{target}.{name}({a0['text'] if a0 else ''})",
                                               "reason": "the path is computed at run time, so no route is linked"})
                            continue
                        res = match_route(name.upper(), a0["value"], prefix, routes)
                        callfact = {"id": f"call:{path}:{line}", "in": src, "http_method": name.upper(), "path_template": a0["value"], "client": recv_type,
                                    "evidence": ev(path, line, note=f"{target}.{name}('{a0['value']}')"), "match": res}
                        endpoint_calls.append(callfact)
                        if res["status"] == "matched":
                            link(src, res["route"], "calls_endpoint", callfact["evidence"], res["confidence"], http_method=name.upper(),
                                 path_template=a0["value"], basis=res["basis"], base_url_prefix=prefix)
                        else:
                            unresolved.append({"kind": f"endpoint_{res['status']}", "file": path, "line": line, "in": src,
                                               "call": f"{name.upper()} {a0['value']}", **{k: v for k, v in res.items() if k != "status"},
                                               "reason": {"no_route": "no backend route matches this method and path",
                                                          "ambiguous": "several routes match equally well"}[res["status"]]})
                        continue
                    # call to another method of the same class: `load()` / `this.load()`
                    if target in (None, "this") and not call.get("new") and name in {x["name"] for x in c["methods"] if not x.get("constructor")}:
                        dst = method_ids.get((path, c["name"], name, False))
                        if dst and dst != src:
                            link(src, dst, "calls_method", {**e1, "note": f"{name}() on the same class"}, "high")
                        continue
                    # method call on a known class
                    if rc and name in {x["name"] for x in rc["methods"]}:
                        dst = method_ids.get((rc["_file"], rc["name"], name, False))
                        if dst and dst != src:
                            link(src, dst, "calls_method", {**e1, "note": f"{target}.{name}()"}, "high")

    calls_out = endpoint_calls
    stats.update(files=len(raw["files"]), classes=sum(len(v) for v in classes.values()), symbols=len(symbols),
                 widgets=sum(1 for v in classes.values() for c in v if c["_role"] == "widget"),
                 blocs=sum(1 for v in classes.values() for c in v if c["_role"] == "bloc"),
                 repositories=sum(1 for v in classes.values() for c in v if c["_role"] == "repository"),
                 endpoint_calls_matched=sum(1 for c in calls_out if c["match"]["status"] == "matched"), unresolved=len(unresolved))
    return {"extractor_version": raw.get("extractor_version"), "files": sorted(raw["files"]), "base_url_prefix": prefix, "base_url_evidence": prefix_ev,
            "symbols": sorted(symbols, key=lambda s: s["id"]), "edges": edges, "endpoint_calls": calls_out, "unresolved": unresolved, "stats": dict(stats)}

