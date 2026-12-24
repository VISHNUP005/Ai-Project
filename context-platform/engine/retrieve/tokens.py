"""Local token estimate. Nothing leaves the machine. Deliberately conservative (over-counts), so budgets are not exceeded.

Code and JSON average roughly 3-4 characters per token for Claude tokenizers; we assume 3.2 for code-heavy text.
"""
from __future__ import annotations

import math

CHARS_PER_TOKEN = 3.2


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN) if text else 0
