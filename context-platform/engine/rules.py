"""Path-level include/exclude rules.

These decide, *without reading file content*, whether a file may ever be
indexed. Secret-bearing files are excluded here so their content is never even
loaded into memory. ``RULES_VERSION`` is stored with every scan so old audit
rows can be tied to the rules that produced them.
"""
from __future__ import annotations

import fnmatch
from pathlib import PurePosixPath

RULES_VERSION = "2026-12-17.1"
MAX_FILE_BYTES = 512 * 1024

# Directories whose contents are never indexed (build output, dependencies, tooling).
EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox", "build", "dist", "out", "target", ".next", ".nuxt",
    ".dart_tool", ".gradle", ".idea", ".fvm", "Pods", ".symlinks", "DerivedData", "coverage",
    ".expo", ".cache", "site-packages", "vendor",
}

# Credentials, keys, certificates: matched on the file name, content is never read.
SECRET_NAME_PATTERNS = [
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.cer",
    "*.crt", "*.der", "*.p8", "*.mobileprovision", "*.ppk", "id_rsa*", "id_dsa*", "id_ecdsa*",
    "id_ed25519*", "google-services.json", "GoogleService-Info.plist", "key.properties",
    "keystore.properties", "credentials*.json", "service-account*.json", "serviceaccount*.json",
    "secrets.*", "*.secret", "*.secrets", ".npmrc", ".pypirc", ".netrc", ".htpasswd", "*.tfstate",
    "*.tfstate.*", "*.tfvars", ".dockercfg", "kubeconfig", "*.kubeconfig",
]
# Templates with placeholders are fine to read (they are still scanned for real secrets).
SECRET_NAME_ALLOW = [".env.example", ".env.sample", ".env.template", ".env.dist", "*.env.example"]

GENERATED_PATTERNS = [
    "*.g.dart", "*.freezed.dart", "*.gr.dart", "*.mocks.dart", "*.config.dart", "*.pb.dart",
    "*.pbenum.dart", "*.pbgrpc.dart", "*.pbjson.dart", "*.min.js", "*.min.css", "*.map",
    "*_pb2.py", "*_pb2_grpc.py", "generated_plugin_registrant.*", "GeneratedPluginRegistrant.*",
    "pubspec.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
    "Pipfile.lock", "Podfile.lock", "composer.lock", "Cargo.lock",
]

DATA_PATTERNS = [
    "*.db", "*.sqlite", "*.sqlite3", "*.db3", "*.mdb", "*.csv", "*.tsv", "*.xlsx", "*.xls", "*.parquet",
    "*.bak", "*.dump", "*.log", "*dump*.sql", "*backup*.sql", "*.sql.gz",
]

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".icns", ".svgz", ".tiff", ".heic",
    ".mp3", ".mp4", ".mov", ".avi", ".wav", ".m4a", ".ogg", ".webm", ".ttf", ".otf", ".woff", ".woff2",
    ".eot", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".pdf", ".doc", ".docx",
    ".ppt", ".pptx", ".so", ".dylib", ".dll", ".exe", ".o", ".a", ".class", ".jar", ".aar", ".apk",
    ".aab", ".ipa", ".dex", ".pyc", ".pyo", ".whl", ".bin", ".dmg", ".lottie", ".riv",
}

# Only these text types are indexed. Unknown extensions are skipped, not guessed at.
INDEXABLE_EXTENSIONS = {
    ".py", ".dart", ".md", ".markdown", ".txt", ".rst", ".yaml", ".yml", ".toml", ".json", ".ini",
    ".cfg", ".sh", ".html", ".css", ".js", ".ts", ".tsx", ".jsx", ".sql", ".xml", ".gradle", ".kt",
    ".java", ".swift", ".plist", ".mako", ".proto", ".graphql", ".svg",
}
INDEXABLE_NAMES = {
    "Dockerfile", "Makefile", ".gitignore", ".gitattributes", ".dockerignore", ".python-version",
    "README", "LICENSE", "CLAUDE.md", "alembic.ini",
}


def _match(name: str, patterns: list[str]) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, p.lower()) for p in patterns)


def path_rule(path: str, mode: str, entry_type: str, size: int) -> tuple[str, str] | None:
    """Return (category, reason) if the path must be excluded, else None."""
    if entry_type == "commit":
        return ("submodule", "submodule_not_followed")
    if mode == "120000":
        return ("symlink", "symlink_not_followed")
    p = PurePosixPath(path)
    parts = p.parts
    for d in parts[:-1]:
        if d in EXCLUDED_DIRS:
            return ("excluded_dir", f"inside_excluded_dir:{d}")
    name = p.name
    if _match(name, SECRET_NAME_PATTERNS) and not _match(name, SECRET_NAME_ALLOW):
        return ("secret_file", "secret_or_credential_file_name")
    if _match(name, GENERATED_PATTERNS):
        return ("generated", "generated_or_lock_file")
    if _match(name, DATA_PATTERNS):
        return ("data_file", "data_or_database_file")
    ext = p.suffix.lower()
    if ext in BINARY_EXTENSIONS:
        return ("binary", "binary_extension")
    if size > MAX_FILE_BYTES:
        return ("too_large", f"larger_than_{MAX_FILE_BYTES}_bytes")
    if ext not in INDEXABLE_EXTENSIONS and name not in INDEXABLE_NAMES and not _match(name, SECRET_NAME_ALLOW):
        return ("unsupported_type", "extension_not_indexed")
    return None
