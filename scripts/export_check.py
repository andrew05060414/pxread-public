"""Pre-publish self-check: scan the tree for things a public sample must not
carry — machine-local absolute paths, private-network addresses, e-mail
addresses outside an allowlist, and common secret shapes.

The check is deliberately self-contained (no external term lists) so it can
run in a clean clone. Exit 1 on any hit; hits print as ``file:line: kind``.

Usage: python scripts/export_check.py [root]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("windows-user-path", re.compile(r"[A-Za-z]:[\\/]+Users[\\/][^\\/\s'\"]+")),
    ("windows-data-path", re.compile(r"[A-Za-z]:[\\/]+(?:Data|Temp|pxread)[\\/]")),
    ("posix-home-path", re.compile(r"/home/[a-zA-Z0-9_.-]+")),
    ("nas-volume-path", re.compile(r"/vol\d+/")),
    ("tailscale-host", re.compile(r"[a-z0-9-]+\.tail[a-z0-9]+\.ts\.net", re.I)),
    ("lan-ip", re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[opsur]_[A-Za-z0-9]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("bearer-token", re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I)),
]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "gutenberg.org", "pglaf.org", "users.noreply.github.com"}

TEXT_EXT = {
    ".py", ".js", ".ts", ".tsx", ".json", ".md", ".txt", ".sql", ".yml",
    ".yaml", ".toml", ".cfg", ".ini", ".html", ".css", ".sh", ".ps1",
    ".gitignore", ".dockerignore", "",
}

SKIP_DIRS = {".git", "data", "__pycache__", ".venv", ".pytest_cache", "node_modules"}


def iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if path.is_dir() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_EXT:
            continue
        yield path


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    hits = 0
    for path in iter_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
        except (UnicodeDecodeError, OSError):
            continue
        rel = path.relative_to(root)
        for lineno, line in enumerate(text.splitlines(), 1):
            for kind, pat in PATTERNS:
                if pat.search(line):
                    print(f"{rel}:{lineno}: {kind}")
                    hits += 1
            for m in EMAIL.finditer(line):
                if m.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
                    print(f"{rel}:{lineno}: email {m.group(1)}")
                    hits += 1
    print(f"export_check: {hits} hit(s)", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
