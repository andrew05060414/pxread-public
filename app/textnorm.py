"""Text normalization and hashing.

``reader_text_hash`` fingerprints what the reader would see (normalized text),
so cosmetic byte differences — UTF-8 BOM, CRLF/CR vs LF, trailing whitespace,
blank-line runs, Unicode compatibility forms — do not produce new revisions
(sync compares it whenever ``file_hash`` differs). ``file_hash`` fingerprints
the raw bytes on disk. Input must be UTF-8; other encodings fail the item.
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


def decode_reader_text(raw: bytes) -> str:
    """Strict UTF-8 (a leading BOM is dropped) → normalized reader text."""
    return normalize_reader_text(raw.decode("utf-8-sig"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def word_count(text: str) -> int:
    return len(_WORD.findall(text))
