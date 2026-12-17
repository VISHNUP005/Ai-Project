"""FastAPI routes: decorators, router prefixes (resolved through include_router chains), parameters,
bodies, responses and dependencies (auth). Static only: the app is never imported."""
from __future__ import annotations

import ast
import re

from .facts import UNRESOLVED, clip, cls_id, evidence, fn_id, literal, unparse
from .project import Module, Project, dotted

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}
ROUTER_CLASSES = {"APIRouter", "FastAPI"}
SECURITY_CLASSES = {"HTTPBearer", "HTTPBasic", "OAuth2PasswordBearer", "OAuth2AuthorizationCodeBearer",
                    "APIKeyHeader", "APIKeyQuery", "APIKeyCookie", "OpenIdConnect", "HTTPDigest"}
PARAM_SOURCES = {"Query": "query", "Path": "path", "Body": "body", "Header": "header", "Cookie": "cookie",
                 "Form": "form", "File": "file"}
SPECIAL_TYPES = {"Request", "Response", "BackgroundTasks", "WebSocket", "HTTPConnection", "SecurityScopes"}
_PATH_VAR = re.compile(r"{([^}:]+)(?::[^}]*)?}")
_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
UNKNOWN = "«?»"   # shown in a path where a prefix/path is not a literal (never guessed)


def _last(node) -> str:
    d = dotted(node)
    return d[-1] if d else ""


def _kw(call: ast.Call) -> dict:
    return {k.arg: k.value for k in call.keywords if k.arg}


def _lit_or_none(node):
    v = literal(node)
    return None if v is UNRESOLVED else v


# ------------------------------------------------------------------ discovery
def _walk(mod: Module, body, scope: str, loopenv: dict, out: list):
    for n in body:
        if isinstance(n, _FUNC):
            q = f"{scope}.{n.name}" if scope else n.name
            out.append(("func", scope, q, n, None))
            _walk(mod, n.body, q, loopenv, out)
        elif isinstance(n, ast.ClassDef):
            _walk(mod, n.body, f"{scope}.{n.name}" if scope else n.name, loopenv, out)
        elif isinstance(n, ast.For):
            env = loopenv
            if isinstance(n.target, ast.Name) and isinstance(n.iter, (ast.Tuple, ast.List)):
                env = {**loopenv, n.target.id: list(n.iter.elts)}
            _walk(mod, n.body, scope, env, out)
            _walk(mod, n.orelse, scope, loopenv, out)
        elif isinstance(n, (ast.If, ast.While, ast.With, ast.Try)):
            for sub in ("body", "orelse", "finalbody"):
                _walk(mod, getattr(n, sub, []) or [], scope, loopenv, out)
            for h in getattr(n, "handlers", []) or []:
                _walk(mod, h.body, scope, loopenv, out)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            out.append(("assign", scope, None, n, loopenv))
        elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
            out.append(("call", scope, None, n.value, loopenv))


def extract_routes(project: Project, schema_ids: set[str]):
    routers: dict[tuple, dict] = {}
    includes: list[dict] = []
    handlers: list[tuple] = []
    unresolved: list[dict] = []

    events: dict[str, list] = {}
    for mod in project.modules.values():
        ev: list = []
        _walk(mod, mod.tree.body, "", {}, ev)
        events[mod.name] = ev
        for kind, scope, q, node, loopenv in ev:
            if kind == "assign":
                value = node.value
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if isinstance(value, ast.Call) and _last(value.func) in ROUTER_CLASSES:
                    for t in targets:
                        if isinstance(t, ast.Name):
                            kw = _kw(value)
                            prefix = _lit_or_none(kw["prefix"]) if "prefix" in kw else ""
                            routers[(mod.name, scope, t.id)] = {
                                "key": (mod.name, scope, t.id), "kind": _last(value.func), "prefix": prefix,
                                "prefix_resolved": prefix is not None, "tags": _lit_or_none(kw["tags"]) if "tags" in kw else [],
                                "dependencies": kw.get("dependencies"), "node": value, "module": mod}
            elif kind == "func":
                handlers.append((mod, scope, q, node))

    def find_router(mod: Module, scope: str, node: ast.AST, loopenv: dict) -> list[tuple]:
        """Router keys that an expression refers to (several when it is a loop variable)."""
        if isinstance(node, ast.Name) and node.id in loopenv:
            keys = []
            for el in loopenv[node.id]:
                keys += find_router(mod, scope, el, {})
            return keys
        parts = dotted(node)
        if not parts:
            return []
        if len(parts) == 1:
            s = scope
            while True:   # nearest enclosing scope first
                if (mod.name, s, parts[0]) in routers:
                    return [(mod.name, s, parts[0])]
                if not s:
                    break
                s = s.rpartition(".")[0]
        t = project.resolve(mod, parts)
        if t and t[0] == "var" and (t[1], "", t[2]) in routers:
            return [(t[1], "", t[2])]
        return []

    # include_router calls
    for mod in project.modules.values():
        for kind, scope, _, node, loopenv in events[mod.name]:
            if kind != "call" or not (isinstance(node.func, ast.Attribute) and node.func.attr == "include_router"):
                continue
            parents = find_router(mod, scope, node.func.value, loopenv)
            child_node = node.args[0] if node.args else _kw(node).get("router")
            children = find_router(mod, scope, child_node, loopenv) if child_node is not None else []
            kw = _kw(node)
            if not parents or not children:
                unresolved.append({"what": "include_router", "expression": unparse(node), "evidence": evidence(mod.path, node),
                                   "reason": "parent or child router could not be resolved statically"})
                continue
            prefix = _lit_or_none(kw["prefix"]) if "prefix" in kw else ""
            for p in parents:
                for c in children:
                    includes.append({"parent": p, "child": c, "prefix": prefix, "prefix_resolved": prefix is not None,
                                     "tags": _lit_or_none(kw["tags"]) if "tags" in kw else [],
                                     "dependencies": kw.get("dependencies"), "module": mod,
                                     "evidence": evidence(mod.path, node, "include_router")})

    parents_of: dict[tuple, list[dict]] = {}
    for inc in includes:
        parents_of.setdefault(inc["child"], []).append(inc)

    def mounts(key, _seen=()):
        """[(base_prefix, [include records], root_kind, resolved_ok)] for each way a router is mounted."""
        if key in _seen:
            return []
        ps = parents_of.get(key)
        if not ps:
            r = routers[key]
            return [("", [], r["kind"], True)]
        out = []
        for inc in ps:
            parent = routers[inc["parent"]]
            for base, chain, root_kind, ok in mounts(inc["parent"], _seen + (key,)):
                pre = parent["prefix"] if parent["prefix"] is not None else UNKNOWN
                inc_pre = inc["prefix"] if inc["prefix"] is not None else UNKNOWN
                out.append((base + pre + inc_pre, chain + [inc], root_kind,
                            ok and parent["prefix_resolved"] and inc["prefix_resolved"]))
        return out

    routes = []
    for mod, scope, qual, fn in handlers:
        for deco in fn.decorator_list:
            if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)):
                continue
            method = deco.func.attr
            if method not in HTTP_METHODS and method != "api_route":
                continue
            keys = find_router(mod, scope, deco.func.value, {})
            if not keys:
                continue    # decorator on something that is not a known router (e.g. a plain object)
            rkey = keys[0]
            router = routers[rkey]
            kw = _kw(deco)
            path_node = deco.args[0] if deco.args else kw.get("path")
            path = _lit_or_none(path_node)
            methods = [method.upper()]
            if method == "api_route":
                ms = _lit_or_none(kw.get("methods"))
                methods = [m.upper() for m in ms] if ms else []
            for http in methods:
                for base, chain, root_kind, ok in mounts(rkey):
                    own = router["prefix"] if router["prefix"] is not None else UNKNOWN
                    full = (base + own + (path if path is not None else UNKNOWN)) or "/"
                    mounted = root_kind == "FastAPI"
                    guessed = UNKNOWN in full
                    conf = "low" if guessed else "high" if (ok and mounted) else "medium"
                    route = {
                        "id": f"route:{http} {full}", "method": http, "path": full, "handler": fn_id(mod.name, qual),
                        "handler_name": fn.name, "module": mod.name, "router": f"{rkey[0]}:{rkey[1] + '.' if rkey[1] else ''}{rkey[2]}",
                        "router_prefix": router["prefix"], "path_in_router": path, "mounted": mounted,
                        "mount_chain": [f"{c['evidence']['file']}:{c['evidence']['line']}" for c in chain],
                        "status_code": _lit_or_none(kw["status_code"]) if "status_code" in kw else None,
                        "response_model": unparse(kw.get("response_model")),
                        "tags": sorted(set((router["tags"] or []) + [t for c in chain for t in (c["tags"] or [])]
                                           + (_lit_or_none(kw["tags"]) or [] if "tags" in kw else []))),
                        "summary": (ast.get_docstring(fn) or "").split("\n")[0] or None,
                        "evidence": evidence(mod.path, deco, f"@{unparse(deco.func)}"), "confidence": conf,
                        "_fn": fn, "_mod": mod, "_deco_kw": kw, "_router": router, "_chain": chain, "_rpath": path}
                    routes.append(route)
                    if guessed:
                        unresolved.append({"what": "dynamic_path_part", "route": route["id"], "evidence": route["evidence"],
                                           "reason": f"a prefix or path is not a literal; shown as {UNKNOWN} instead of guessing"})
                    if not mounted:
                        unresolved.append({"what": "router_not_mounted", "route": route["id"], "evidence": route["evidence"],
                                           "reason": "router is not included in any FastAPI app found in the analysed files"})

    schema_by_name = {s.split(".")[-1]: s for s in schema_ids}
    for r in routes:
        _fill_route_details(project, r, schema_ids, schema_by_name)
    for r in routes:
        for k in ("_fn", "_mod", "_deco_kw", "_router", "_chain", "_rpath"):
            r.pop(k, None)
    routes.sort(key=lambda r: (r["path"], r["method"], r["handler"]))
    return routes, unresolved


# ----------------------------------------------------------- parameters + auth
def _unwrap_annotated(project: Project, mod: Module, ann: ast.AST, depth: int = 0):
    """(type_node, [(module, meta_node)], module_of_type). Follows aliases like `DB = Annotated[Session, Depends(get_db)]`."""
    if ann is None or depth > 6:
        return ann, [], mod
    if isinstance(ann, ast.Subscript) and _last(ann.value) == "Annotated":
        elts = ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice]
        inner, metas, m2 = _unwrap_annotated(project, mod, elts[0], depth + 1)
        return inner, metas + [(mod, e) for e in elts[1:]], m2
    parts = dotted(ann)
    if parts:
        t = project.resolve(mod, parts)
        if t and t[0] == "var":
            val = t[3].value
            if isinstance(val, ast.Subscript) and _last(val.value) == "Annotated":
                return _unwrap_annotated(project, project.modules[t[1]], val, depth + 1)
    return ann, [], mod


def _resolve_dependency(project: Project, mod: Module, call: ast.Call, seen: tuple, depth: int, via: str):
    """Flat list of dependency records for a `Depends(x)` call, following x's own dependencies."""
    arg = call.args[0] if call.args else _kw(call).get("dependency")
    if arg is None:
        return []
    ev = evidence(mod.path, call, via)
    if isinstance(arg, ast.Call):
        target_node, factory_args = arg.func, [unparse(a) for a in arg.args] + [f"{k.arg}={unparse(k.value)}" for k in arg.keywords]
    else:
        target_node, factory_args = arg, None
    parts = dotted(target_node)
    t = project.resolve(mod, parts) if parts else None
    if not t:
        return [{"target": None, "expression": unparse(arg), "depth": depth, "evidence": ev, "confidence": "low",
                 "reason": "dependency target could not be resolved"}]
    if t[0] == "var":
        v = t[3].value
        if isinstance(v, ast.Call) and _last(v.func) in SECURITY_CLASSES:
            return [{"target": f"var:{t[1]}.{t[2]}", "security_scheme": _last(v.func), "depth": depth, "evidence": ev,
                     "confidence": "high"}]
        return [{"target": None, "expression": unparse(arg), "depth": depth, "evidence": ev, "confidence": "low",
                 "reason": "dependency is a variable that is not a known security scheme"}]
    if t[0] == "function":
        rec = {"target": fn_id(t[1], t[2]), "depth": depth, "evidence": ev, "confidence": "high"}
        follow_mod, follow_node = project.modules[t[1]], t[3]
        if factory_args is not None:
            rec["factory_args"] = factory_args
            enum_args = []
            for a in arg.args:
                ad = dotted(a)
                r = project.resolve(mod, ad[:-1]) if ad and len(ad) > 1 else None
                if r and r[0] == "class":
                    enum_args.append(".".join(ad))
            if enum_args:
                rec["enum_args"] = enum_args
            # a factory returns the real dependency: follow `return inner` to the nested function
            inner = _returned_nested_function(t[3])
            if inner is not None:
                rec["returns_nested"] = inner.name
                follow_node = inner
            else:
                follow_node = None
                rec["note"] = "factory return value is not a nested function; its parameters were not followed"
                rec["confidence"] = "medium"
        rec["_mod"], rec["_node"] = follow_mod, follow_node
        out = [rec]
        key = (t[1], t[2])
        if follow_node is not None and key not in seen and depth < 5:
            for _d, _m, meta in _param_dependency_nodes(project, follow_mod, follow_node):
                out += _resolve_dependency(project, meta[0], meta[1], seen + (key,), depth + 1, "nested dependency")
        return out
    return [{"target": None, "expression": unparse(arg), "depth": depth, "evidence": ev, "confidence": "low",
             "reason": "dependency target is not a function"}]


def _returned_nested_function(fn):
    nested = {n.name: n for n in fn.body if isinstance(n, _FUNC)}
    for n in ast.walk(fn):
        if isinstance(n, ast.Return) and isinstance(n.value, ast.Name) and n.value.id in nested:
            return nested[n.value.id]
    return None


def _param_dependency_nodes(project: Project, mod: Module, fn: ast.AST):
    """Depends(...) calls attached to a function's parameters (as default or inside Annotated)."""
    args = fn.args
    pos = args.posonlyargs + args.args
    defaults = [None] * (len(pos) - len(args.defaults)) + list(args.defaults)
    for a, d in list(zip(pos, defaults)) + list(zip(args.kwonlyargs, args.kw_defaults)):
        if isinstance(d, ast.Call) and _last(d.func) in ("Depends", "Security"):
            yield d, mod, (mod, d)
        _, metas, _ = _unwrap_annotated(project, mod, a.annotation)
        for m_mod, meta in metas:
            if isinstance(meta, ast.Call) and _last(meta.func) in ("Depends", "Security"):
                yield meta, m_mod, (m_mod, meta)


def _classify_params(project: Project, mod: Module, fn, path_vars: set[str], schema_ids: set[str], via: str | None):
    params, body = [], None
    args = fn.args
    pos = args.posonlyargs + args.args
    defaults = [None] * (len(pos) - len(args.defaults)) + list(args.defaults)
    for a, d in list(zip(pos, defaults)) + list(zip(args.kwonlyargs, args.kw_defaults)):
        if a.arg in ("self", "cls"):
            continue
        type_node, metas, type_mod = _unwrap_annotated(project, mod, a.annotation)
        is_dep = (isinstance(d, ast.Call) and _last(d.func) in ("Depends", "Security")) or any(
            isinstance(m, ast.Call) and _last(m.func) in ("Depends", "Security") for _, m in metas)
        if is_dep:
            continue
        names = {n.id for n in ast.walk(type_node) if isinstance(n, ast.Name)} if type_node is not None else set()
        if names & SPECIAL_TYPES:
            continue
        source_call = d if isinstance(d, ast.Call) and _last(d.func) in PARAM_SOURCES else next(
            (m for _, m in metas if isinstance(m, ast.Call) and _last(m.func) in PARAM_SOURCES), None)
        kind, alias, required, default_src = None, None, None, None
        if source_call is not None:
            kind = PARAM_SOURCES[_last(source_call.func)]
            kw = _kw(source_call)
            alias = _lit_or_none(kw["alias"]) if "alias" in kw else None
            first = source_call.args[0] if source_call.args else kw.get("default")
            if first is None or (isinstance(first, ast.Constant) and first.value is Ellipsis):
                required = True
            else:
                required, default_src = False, unparse(first)
        elif d is not None:
            required, default_src = False, unparse(d)
        else:
            required = True
        if kind is None:
            if a.arg in path_vars:
                kind, required = "path", True
            else:
                refs = set()
                if type_node is not None:
                    for n in ast.walk(type_node):
                        if isinstance(n, ast.Name):
                            r = project.resolve(type_mod, [n.id])
                            if r and r[0] == "class":
                                refs.add(cls_id(r[1], r[2]))
                kind = "body" if refs & schema_ids else "query"
        if kind == "path":
            required = True
        public = alias or a.arg
        rec = {"name": a.arg, "public_name": public, "in": kind, "annotation": unparse(a.annotation),
               "type": unparse(type_node), "required": required, "default": default_src, "evidence": evidence(mod.path, a),
               "confidence": "high"}
        if via:
            rec["via_dependency"] = via
        params.append(rec)
    return params


def _fill_route_details(project: Project, r: dict, schema_ids: set[str], schema_by_name: dict):
    fn, mod, kw, router, chain = r["_fn"], r["_mod"], r["_deco_kw"], r["_router"], r["_chain"]
    path_vars = set(_PATH_VAR.findall(r["path"]))
    params = _classify_params(project, mod, fn, path_vars, schema_ids, None)

    # dependencies: handler params, route decorator, router(s)
    deps: list[dict] = []
    for call, dmod, _meta in _param_dependency_nodes(project, mod, fn):
        deps += _resolve_dependency(project, dmod, call, (), 0, "handler parameter")
    extra_sources = [(mod, kw.get("dependencies"), "route decorator"), (router["module"], router.get("dependencies"), "router")]
    extra_sources += [(c["module"], c.get("dependencies"), "include_router") for c in r["_chain"]]
    for dmod, node, why in extra_sources:
        if isinstance(node, (ast.List, ast.Tuple)):
            for el in node.elts:
                if isinstance(el, ast.Call) and _last(el.func) in ("Depends", "Security"):
                    deps += _resolve_dependency(project, dmod, el, (), 0, why)
    # params contributed by dependency functions (they show up in the OpenAPI operation)
    seen = set()
    for d in deps:
        node = d.get("_node")
        if node is not None and (d["target"], id(node)) not in seen:
            seen.add((d["target"], id(node)))
            for p in _classify_params(project, d["_mod"], node, set(), schema_ids, d["target"]):
                if p["in"] in ("query", "header", "cookie", "path"):
                    params.append(p)
    for d in deps:
        d.pop("_mod", None)
        d.pop("_node", None)

    r["parameters"] = [p for p in params if p["in"] in ("path", "query", "header", "cookie")]
    bodies = [p for p in params if p["in"] in ("body", "form", "file") and "via_dependency" not in p]
    r["request_body"] = [{"name": p["name"], "in": p["in"], "type": p["type"], "required": p["required"],
                          "schema": next((s for s in _schema_refs(project, mod, p["type"], schema_ids)), None),
                          "evidence": p["evidence"]} for p in bodies] or None
    r["dependencies"] = deps
    schemes = [d for d in deps if d.get("security_scheme")]
    role = next((e.split(".")[-1] for d in deps for e in d.get("enum_args", []) if e.split(".")[0] == "Role"), None)
    r["auth"] = {
        "authenticated": bool(schemes),
        "security_schemes": sorted({d["security_scheme"] for d in schemes}),
        "required_role": role,
        "confidence": "high" if schemes and role is None else "medium" if role else "high",
        "basis": ("security scheme dependency found (same signal FastAPI uses for OpenAPI security)" if schemes
                  else "no security-scheme dependency found on the handler, router or include chain"),
        "role_basis": "dependency factory called with an enum member of Role (naming convention, not proof of enforcement)" if role else None,
    }
    resp = r["response_model"]
    r["response_schemas"] = sorted(set(_schema_refs(project, mod, resp, schema_ids))) if resp else []
    if r["status_code"] is None:
        r["status_code_effective"] = 200
        r["status_code_basis"] = "FastAPI default"
    else:
        r["status_code_effective"] = r["status_code"]
        r["status_code_basis"] = "literal in decorator"
    r["layer"] = mod.layer


def _schema_refs(project: Project, mod: Module, type_src: str | None, schema_ids: set[str]):
    if not type_src:
        return []
    try:
        tree = ast.parse(type_src, mode="eval")
    except SyntaxError:
        return []
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Name):
            t = project.resolve(mod, [n.id])
            if t and t[0] == "class" and cls_id(t[1], t[2]) in schema_ids:
                out.append(cls_id(t[1], t[2]))
    return out
