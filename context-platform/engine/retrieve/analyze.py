"""Tool 1 logic: understand a requirement without any model: intent gate, rule IDs, identifiers, routes, keywords."""
from __future__ import annotations

import re

RULE_ID = re.compile(r"\b([A-Z]{2,5}-\d{2})\b")
ROUTE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[\w/{}\-.]*)")
BACKTICK = re.compile(r"`([^`\n]{2,80})`")
IDENT = re.compile(r"\b([a-z]+(?:_[a-z0-9]+)+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+|[a-z]+[A-Z][A-Za-z0-9]+)\b")
STOP = set("""a an the and or of to in on for with by from as at is are be been it this that these those we you i should must can could would
will shall when then if else not no do does done make makes making so than into out up down over under per via each every any all some new
also please need needs want wants like just only""".split())
ACTIONS = set("""add create implement build change update modify support allow enable remove delete fix extend show display include track
introduce provide let require restrict validate prevent block limit send generate export import notify record store log calculate compute
integrate expose rename refactor handle process approve reject cancel apply""".split())
MIN_WORDS = 4


def words(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 1]


def analyze_requirement(prompt: str, known_names: set[str] | None = None) -> dict:
    """Facts about the prompt itself. ``known_names`` (optional) are node names from the graph, used to spot identifiers."""
    rule_ids = sorted(set(RULE_ID.findall(prompt)))
    routes = sorted({f"{m} {p.rstrip('.')}" for m, p in ROUTE.findall(prompt)})
    idents = {m for m in BACKTICK.findall(prompt) if " " not in m.strip()} | set(IDENT.findall(prompt))
    idents = sorted(i for i in idents if not RULE_ID.fullmatch(i))
    ws = words(prompt)
    keywords = []
    for w in ws:
        if w not in STOP and w not in keywords:
            keywords.append(w)
    known_hit = sorted({n for n in (known_names or ()) if n.lower() in {w.lower() for w in ws} or n in idents})[:20]
    reasons = []
    if rule_ids:
        reasons.append(f"mentions rule IDs {rule_ids}")
    if routes:
        reasons.append(f"mentions routes {routes}")
    verbs = sorted(set(ws) & ACTIONS)
    if verbs:
        reasons.append(f"action words {verbs[:4]}")
    if known_hit:
        reasons.append(f"names things in the codebase {known_hit[:4]}")
    enough = len(ws) >= MIN_WORDS or bool(rule_ids or routes)
    is_feature = enough and bool(reasons)
    if not is_feature:
        reasons = [f"fewer than {MIN_WORDS} words" if not enough else "no action word, rule ID, route or known name"]
    return {"is_feature_request": is_feature, "reasons": reasons, "rule_ids": rule_ids, "routes": routes,
            "identifiers": idents, "keywords": keywords[:25], "known_names": known_hit}
