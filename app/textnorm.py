"""Text normalization and hashing.

``reader_text_hash`` fingerprints what the reader would see (normalized text),
so cosmetic encoding/line-ending differences do not produce new revisions.
``file_hash`` fingerprints the raw bytes on disk.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

_WORD = re.compile(r"[\w']+", re.UNICODE)


def normalize_reader_text(text: str) -> str:
    """Canonical reader text: NFKC, CRLF→LF, trailing space trimmed per line,
    runs of blank lines collapsed."""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    out: list[str] = []
    blank = 0
    for line in lines:
        if line:
            blank = 0
            out.append(line)
        else:
            blank += 1
            if blank <= 1:
                out.append("")
    return "\n".join(out).strip() + "\n"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def word_count(text: str) -> int:
    return len(_WORD.findall(text))
