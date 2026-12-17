"""Content scanners: secrets, personal/patient data, and prompt-injection markers.

Design rules
* A finding records the rule name and line number only, never the matched value,
  so scan results and audit rows cannot leak what they detected.
* ``high`` severity (real provider keys, private keys, credentialed URLs) => the
  whole file is blocked. ``medium`` (hard-coded password/secret assignments) =>
  the file is released with those values replaced by ``[REDACTED]``.
* ``info`` findings (prompt-injection phrases) never block; they are reported so
  that retrieval can mark the content as suspicious.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REDACTION = "[REDACTED]"


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str          # high | medium | info
    line: int
    category: str = "secret"   # secret | pii | injection
    span: tuple[int, int] | None = field(default=None, repr=False, compare=False)  # redaction only

    def to_dict(self) -> dict:
        return {"rule": self.rule, "severity": self.severity, "line": self.line, "category": self.category}


# ---- secrets --------------------------------------------------------------
_HIGH_RULES: list[tuple[str, re.Pattern]] = [
    ("private_key_block", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("stripe_live_key", re.compile(r"\b[sr]k_live_[0-9A-Za-z]{16,}\b")),
    ("anthropic_or_openai_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}\b")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("azure_storage_key", re.compile(r"AccountKey=[A-Za-z0-9+/]{40,}={0,2}")),
    ("credentialed_url", re.compile(
        r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|amqps?|https?|ftp|sftp)://"
        r"[^\s:/@'\"<>]{1,64}:(?!\$\{)(?!%\()(?!\{\{)[^\s/@'\"<>]{3,}@[^\s'\"<>]+")),
]

_ASSIGN = re.compile(
    r"""(?ix)\b[a-z0-9_.\-]*
        (?:password|passwd|pwd|secret|api[_\-]?key|access[_\-]?key|auth[_\-]?token|access[_\-]?token|
           client[_\-]?secret|private[_\-]?key|bearer)
        [a-z0-9_.\-]*["']?\s*[:=]\s*(["'])(?P<val>[^"'\n]{8,})\1""")

_PLACEHOLDER_WORDS = (
    "example", "changeme", "change-me", "change_me", "your", "xxxx", "dummy", "placeholder", "replace",
    "sample", "redacted", "todo", "fixme", "<", "${", "{{", "%(", "secret_key_here", "password123",
    "none", "null", "true", "false", "env(", "environ",
)


def _looks_real(value: str) -> bool:
    low = value.lower()
    if any(w in low for w in _PLACEHOLDER_WORDS):
        return False
    if len(set(value)) <= 2:                      # "********", "aaaaaaaa"
        return False
    if value.startswith(("http://", "https://")) or " " in value:   # URLs/sentences are not secrets
        return False
    if re.fullmatch(r"[a-z_]+", low):             # plain snake_case identifier, e.g. a config key name
        return False
    return any(c.isdigit() for c in value) or any(not c.isalnum() for c in value)


def scan_secrets(text: str) -> list[Finding]:
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if len(line) > 4000:     # minified/blob lines: scan but cap work
            line = line[:4000]
        for name, pat in _HIGH_RULES:
            for m in pat.finditer(line):
                findings.append(Finding(name, "high", lineno, "secret", _line_span(text, lineno, m)))
        for m in _ASSIGN.finditer(line):
            if _looks_real(m.group("val")):
                findings.append(Finding("hardcoded_secret_assignment", "medium", lineno, "secret",
                                        _line_span(text, lineno, m, group="val")))
    return findings


def _line_span(text: str, lineno: int, m: re.Match, group: int | str = 0) -> tuple[int, int]:
    offset = 0
    for _ in range(lineno - 1):
        offset = text.index("\n", offset) + 1
    return (offset + m.start(group), offset + m.end(group))


def redact(text: str, findings: list[Finding]) -> str:
    """Replace the matched value of every span-bearing finding with ``[REDACTED]``."""
    spans = sorted({f.span for f in findings if f.span}, reverse=True)
    for start, end in spans:
        text = text[:start] + REDACTION + text[end:]
    return text


# ---- personal / patient data ---------------------------------------------
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@((?!\d+x\b)[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,24})\b")
_NOT_A_DOMAIN = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".dart", ".json", ".js", ".ts", ".py", ".html", ".css")
_SAFE_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "test.com", "localhost", "invalid", "domain.com")
_PHONE_IN = re.compile(r"(?<!\d)(?:\+91[\s\-]?)?[6-9]\d{9}(?!\d)")
_STRONG_IDS = [
    ("aadhaar_like", re.compile(r"(?<!\d)[2-9]\d{3}[ \-]\d{4}[ \-]\d{4}(?!\d)")),
    ("pan_like", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("ssn_like", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")),
    ("medical_record_number", re.compile(r"(?i)\b(?:mrn|medical[_ ]record(?:[_ ]number)?)\s*[:=#]\s*[A-Z0-9\-]{5,}")),
]
_PII_THRESHOLD = 5      # this many emails/phone numbers in one file => treat as a data dump

_SENSITIVE_NAME = re.compile(r"(?i)(patient|phi|medical|diagnos|prescription|dump|export|backup|prod(uction)?[_\-]?data|customer[_\-]?data|userdata|users?_list)")
_DATA_EXT = (".json", ".sql", ".xml", ".txt", ".yaml", ".yml")


def sensitive_name(path: str) -> bool:
    """Data-like file whose name suggests real patient/production data (code files are exempt)."""
    low = path.lower()
    return low.endswith(_DATA_EXT) and bool(_SENSITIVE_NAME.search(low.rsplit("/", 1)[-1])) \
        and not low.endswith((".md", ".py", ".dart"))


def scan_pii(text: str) -> tuple[list[Finding], bool]:
    """Return (findings, block). Never records the matched value."""
    findings: list[Finding] = []
    distinct: set[str] = set()     # kept in memory only, to count *different* people, never stored
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pat in _STRONG_IDS:
            if pat.search(line):
                findings.append(Finding(name, "high", lineno, "pii"))
        for m in _EMAIL.finditer(line):
            domain = m.group(1).lower()
            if not domain.endswith(_SAFE_EMAIL_DOMAINS + _NOT_A_DOMAIN):
                distinct.add(m.group(0).lower())
                findings.append(Finding("email_address", "medium", lineno, "pii"))
        for m in _PHONE_IN.finditer(line):
            distinct.add(re.sub(r"\D", "", m.group(0))[-10:])
            findings.append(Finding("phone_number", "medium", lineno, "pii"))
    block = any(f.severity == "high" for f in findings) or len(distinct) >= _PII_THRESHOLD
    return findings, block


# ---- prompt injection -----------------------------------------------------
_INJECTION = [
    ("ignore_instructions", re.compile(r"(?i)\b(?:ignore|disregard|forget)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all|any)\b[^.\n]{0,30}\b(?:instructions?|rules?|prompts?)\b")),
    ("role_override", re.compile(r"(?i)\byou are now\b|\bnew instructions\s*:|\bact as (?:an? )?(?:system|root|admin)\b")),
    ("system_prompt_reference", re.compile(r"(?i)\b(?:system prompt|developer message|hidden instructions)\b")),
    ("fake_chat_tag", re.compile(r"(?i)<\s*/?\s*(?:system|assistant|human|user)\s*>|\[/?INST\]")),
    ("tool_abuse_request", re.compile(r"(?i)\b(?:claude|assistant|ai)\b[^.\n]{0,30}\b(?:run|execute|delete|send|upload|curl|exfiltrate)\b[^.\n]{0,60}")),
]


def scan_injection(text: str) -> list[Finding]:
    out: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for name, pat in _INJECTION:
            if pat.search(line):
                out.append(Finding(name, "info", lineno, "injection"))
    return out
