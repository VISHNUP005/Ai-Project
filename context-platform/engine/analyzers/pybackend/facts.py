"""Shared conventions for analyzer facts.

Every fact is a plain dict (JSON-ready, deterministic order) that carries:
  evidence    {file, line, end_line, note?}   where the fact was seen
  confidence  high    proven directly by the syntax tree (literal values, resolved imports)
              medium  follows a naming/structure convention (e.g. layer from file name, require_* factories)
              low     textual hint only (e.g. a rule-ID range in a docstring)
Anything the analyzer cannot prove is listed under ``unresolved`` instead of being guessed.
"""
from __future__ import annotations

import ast

SCHEMA_VERSION = 1
ANALYZER_VERSION = "0.1.0"


def evidence(path: str, node: ast.AST, note: str = "") -> dict:
    e = {"file": path, "line": getattr(node, "lineno", 0), "end_line": getattr(node, "end_lineno", getattr(node, "lineno", 0))}
    if note:
        e["note"] = note
    return e


def unparse(node: ast.AST | None) -> str | None:
    return None if node is None else ast.unparse(node)


class _Unresolved:
    def __repr__(self):
        return "UNRESOLVED"


UNRESOLVED = _Unresolved()


def literal(node: ast.AST | None):
    """Literal value of a node, or UNRESOLVED when it is not a plain literal."""
    if node is None:
        return UNRESOLVED
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return UNRESOLVED


def fn_id(mod: str, qual: str) -> str:
    return f"fn:{mod}.{qual}"


def cls_id(mod: str, name: str) -> str:
    return f"cls:{mod}.{name}"


def clip(text: str | None, n: int = 400) -> str | None:
    if text is None:
        return None
    text = " ".join(text.split()) if len(text) > n else text
    return text if len(text) <= n else text[: n - 1] + "…"
