"""Chapter detection and FTS chunking.

Chapter boundaries are detected with a deliberately simple heading heuristic —
public-domain texts mark chapters with ``CHAPTER``/``Book``/``PART``/``Letter``
heading lines. Texts without recognizable headings fall back to one chapter.
"""
from __future__ import annotations

import re

_HEADING = re.compile(
    r"^(?:"
    r"CHAPTER\s+[\divxlcIVXLC]+\.?"
    r"|Chapter\s+\d+\.?"
    r"|BOOK\s+[\divxlcIVXLC]+\.?"
    r"|Book\s+\d+\.?"
    r"|PART\s+[\divxlcIVXLC]+\.?"
    r"|Part\s+\d+\.?"
    r"|STAVE\s+[\divxlcIVXLC]+\.?"
    r"|Stave\s+\d+\.?"
    r"|ACT\s+[\divxlcIVXLC]+\.?"
    r"|Letter\s+\d+\.?"
    r"|Letter\s+to\s+.+"
    r"|EPISTLE\s+.+"
    r")[^\n]{0,120}$",
    re.MULTILINE,
)

CHUNK_TARGET = 4000  # characters, split at paragraph boundaries


def split_chapters(text: str) -> list[tuple[str | None, int]]:
    """Return ``(title, char_start)`` pairs; char_start is where the chapter's
    content begins (after the heading line)."""
    matches = list(_HEADING.finditer(text))
    if len(matches) < 2:
        return [(None, 0)]
    chapters: list[tuple[str | None, int]] = []
    for m in matches:
        title = m.group(0).strip()
        chapters.append((title, m.end()))
    # Content before the first heading (prologue, front matter) is kept only if
    # it carries real text.
    if matches[0].start() > 200 and text[: matches[0].start()].strip():
        chapters.insert(0, (None, 0))
    return chapters


def split_chunks(text: str, target: int = CHUNK_TARGET) -> list[tuple[int, str]]:
    """Split ``text`` into ``(char_start, body)`` chunks near ``target`` chars,
    breaking on paragraph boundaries where possible."""
    chunks: list[tuple[int, str]] = []
    pos = 0
    n = len(text)
    while pos < n:
        end = min(pos + target, n)
        if end < n:
            # prefer to end at a paragraph break inside the last 25% of the window
            window = text[pos:end]
            cut = window.rfind("\n\n", len(window) // 2)
            if cut != -1:
                end = pos + cut + 2
            else:
                nl = window.rfind("\n", len(window) // 2)
                if nl != -1:
                    end = pos + nl + 1
        body = text[pos:end].strip()
        if body:
            chunks.append((pos, body))
        pos = end
    return chunks
