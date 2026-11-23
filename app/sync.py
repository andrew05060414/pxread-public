"""Incremental corpus sync.

The corpus directory holds ``manifest.json`` plus one text file per work.
A sync run:

1. records a row in ``sync_runs`` (the audit ledger — every automated pass is
   reconstructable afterwards, including per-item outcomes);
2. for each manifest entry hashes the file and compares it with the edition
   HEAD's ``file_hash``:
   - new ``external_id``          → Work + Edition + first Revision
   - same hash                    → ``unchanged``, nothing rewritten
   - different hash               → a *new* Revision on the same Edition,
                                    HEAD pointer moves, derived satellites
                                    (chapters, chunks, FTS) are rebuilt for
                                    the new HEAD only;
   - DB work missing from the manifest → archived, never deleted;
3. rebuilds the vector sidecars incrementally: rows whose embedding input did
   not change keep their stored vector.

Revisions are immutable commits — a changed file never mutates a previous
revision row.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import chapters, embeddings, textnorm, vectors
from .db import utcnow


@dataclass(frozen=True)
class CorpusEntry:
    source_id: str
    external_source: str
    external_id: str
    file: str
    title: str
    author: str | None
    published_year: int | None
    tags: tuple[str, ...]
    description: str | None


def load_manifest(corpus_dir: Path) -> list[CorpusEntry]:
    manifest = json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = []
    for w in manifest["works"]:
        source_id = w["source_id"]
        source, _, ext_id = source_id.partition(":")
        entries.append(
            CorpusEntry(
                source_id=source_id,
                external_source=source or "local",
                external_id=ext_id or source_id,
                file=w["file"],
                title=w["title"],
                author=w.get("author"),
                published_year=w.get("published_year"),
                tags=tuple(w.get("tags", ())),
                description=w.get("description"),
            )
        )
    return entries


def _find_or_create_author(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute(
        "SELECT id FROM authors WHERE display_name = ?", (name,)
    ).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO authors (display_name, created_at) VALUES (?, ?)",
        (name, utcnow()),
    )
    return cur.lastrowid


def _find_or_create_tag(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO tags (name, created_at) VALUES (?, ?)", (name, utcnow())
    )
    return cur.lastrowid


def _set_work_tags(conn: sqlite3.Connection, work_id: int, tag_names: tuple[str, ...]) -> None:
    conn.execute("DELETE FROM work_tags WHERE work_id = ?", (work_id,))
    for name in tag_names:
        tag_id = _find_or_create_tag(conn, name)
        conn.execute(
            "INSERT OR IGNORE INTO work_tags (work_id, tag_id) VALUES (?, ?)",
            (work_id, tag_id),
        )


def _head_revision(conn: sqlite3.Connection, edition_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT r.* FROM editions e
           JOIN revisions r ON r.id = e.head_revision_id
           WHERE e.id = ?""",
        (edition_id,),
    ).fetchone()


def _write_storage(storage_dir: Path, file_hash: str, raw: bytes) -> Path:
    storage_dir.mkdir(parents=True, exist_ok=True)
    path = storage_dir / f"{file_hash}.txt"
    if not path.exists():
        path.write_bytes(raw)
    return path


def _build_satellites(
    conn: sqlite3.Connection,
    edition_id: int,
    revision_id: int,
    reader_text: str,
) -> None:
    """Rebuild derived rows for the new HEAD: one active chapter segmentation
    plus FTS chunks. Older segmentations stay in place, inactive."""
    conn.execute(
        "UPDATE chapter_segmentations SET is_active = 0 WHERE edition_id = ?",
        (edition_id,),
    )
    seg_id = conn.execute(
        """INSERT INTO chapter_segmentations
           (edition_id, revision_id, method, is_active, created_at)
           VALUES (?, ?, 'heading-heuristic-v1', 1, ?)""",
        (edition_id, revision_id, utcnow()),
    ).lastrowid
    heads = chapters.split_chapters(reader_text)
    bounds = [start for _, start in heads] + [len(reader_text)]
    for i, (title, start) in enumerate(heads):
        body = reader_text[start : bounds[i + 1]]
        conn.execute(
            """INSERT INTO chapters
               (segmentation_id, ord, title, char_start, word_count)
               VALUES (?, ?, ?, ?, ?)""",
            (seg_id, i, title, start, textnorm.word_count(body)),
        )
    conn.execute(
        """DELETE FROM chunks_fts WHERE rowid IN
           (SELECT id FROM chunks WHERE revision_id = ?)""",
        (revision_id,),
    )
    conn.execute("DELETE FROM chunks WHERE revision_id = ?", (revision_id,))
    for i, (char_start, body) in enumerate(chapters.split_chunks(reader_text)):
        chunk_id = conn.execute(
            "INSERT INTO chunks (revision_id, ord, char_start, body) VALUES (?, ?, ?, ?)",
            (revision_id, i, char_start, body),
        ).lastrowid
        conn.execute(
            "INSERT INTO chunks_fts (rowid, body) VALUES (?, ?)", (chunk_id, body)
        )


def _apply_revision(
    conn: sqlite3.Connection,
    storage_dir: Path,
    work_id: int,
    edition_id: int,
    parent_revision_id: int | None,
    entry: CorpusEntry,
    raw: bytes,
) -> int:
    file_hash = textnorm.sha256_bytes(raw)
    reader_text = textnorm.normalize_reader_text(raw.decode("utf-8"))
    _write_storage(storage_dir, file_hash, raw)
    revision_id = conn.execute(
        """INSERT INTO revisions
           (edition_id, parent_revision_id, file_hash, file_size, format,
            text_encoding, original_filename, word_count, reader_text_hash,
            author_source, message, created_at)
           VALUES (?, ?, ?, ?, 'txt', 'utf-8', ?, ?, ?, 'import', 'corpus sync', ?)""",
        (
            edition_id,
            parent_revision_id,
            file_hash,
            len(raw),
            entry.file,
            textnorm.word_count(reader_text),
            textnorm.sha256_text(reader_text),
            utcnow(),
        ),
    ).lastrowid
    conn.execute(
        "UPDATE editions SET head_revision_id = ?, updated_at = ? WHERE id = ?",
        (revision_id, utcnow(), edition_id),
    )
    conn.execute(
        "UPDATE works SET updated_at = ? WHERE id = ?", (utcnow(), work_id)
    )
    _build_satellites(conn, edition_id, revision_id, reader_text)
    return revision_id


def _work_tags(conn: sqlite3.Connection, work_id: int) -> list[str]:
    return [
        r["name"]
        for r in conn.execute(
            """SELECT t.name FROM work_tags wt JOIN tags t ON t.id = wt.tag_id
               WHERE wt.work_id = ? ORDER BY t.name""",
            (work_id,),
        )
    ]


def rebuild_vectors(
    conn: sqlite3.Connection,
    vectors_dir: Path,
    embedder: embeddings.Embedder,
) -> list[dict]:
    """Refresh both sidecar kinds from the live tables (incremental)."""
    tag_entries = [
        (r["id"], r["name"], r["name"])
        for r in conn.execute("SELECT id, name FROM tags ORDER BY id")
    ]
    title_entries = []
    for r in conn.execute(
        """SELECT w.id, w.title, w.description, a.display_name AS author
           FROM works w LEFT JOIN authors a ON a.id = w.author_id
           WHERE w.archived_at IS NULL ORDER BY w.id"""
    ):
        tags = " ".join(_work_tags(conn, r["id"]))
        embed_text = " ".join(
            part
            for part in (r["title"], r["author"] or "", tags, r["description"] or "")
            if part
        )
        title_entries.append((r["id"], r["title"], embed_text))
    return [
        vectors.rebuild_kind(vectors_dir, "tags", tag_entries, embedder),
        vectors.rebuild_kind(vectors_dir, "titles", title_entries, embedder),
    ]


def run_sync(
    conn: sqlite3.Connection,
    corpus_dir: Path,
    storage_dir: Path,
    vectors_dir: Path,
    embedder: embeddings.Embedder,
) -> dict:
    entries = load_manifest(corpus_dir)
    run_id = conn.execute(
        "INSERT INTO sync_runs (corpus_dir, started_at) VALUES (?, ?)",
        (str(corpus_dir), utcnow()),
    ).lastrowid
    counts = {"added": 0, "changed": 0, "unchanged": 0, "removed": 0}
    try:
        seen_external_ids: set[str] = set()
        for entry in entries:
            seen_external_ids.add(entry.external_id)
            outcome = _sync_one(conn, corpus_dir, storage_dir, entry)
            counts[outcome] += 1
            conn.execute(
                "INSERT INTO sync_run_items (run_id, source_id, outcome) VALUES (?, ?, ?)",
                (run_id, entry.source_id, outcome),
            )
        for row in conn.execute(
            """SELECT id, external_source, external_id FROM works
               WHERE external_source != 'local' AND archived_at IS NULL"""
        ).fetchall():
            if row["external_id"] and row["external_id"] not in seen_external_ids:
                conn.execute(
                    """UPDATE works SET archived_at = ?,
                       archive_reason = 'removed_from_corpus', updated_at = ?
                       WHERE id = ?""",
                    (utcnow(), utcnow(), row["id"]),
                )
                counts["removed"] += 1
                conn.execute(
                    """INSERT INTO sync_run_items (run_id, source_id, outcome, detail)
                       VALUES (?, ?, 'removed', 'archived: not in manifest')""",
                    (run_id, f"{row['external_source']}:{row['external_id']}"),
                )
        conn.execute(
            """UPDATE sync_runs SET finished_at = ?, works_seen = ?, added = ?,
               changed = ?, unchanged = ?, removed = ?, status = 'success'
               WHERE id = ?""",
            (
                utcnow(),
                len(entries),
                counts["added"],
                counts["changed"],
                counts["unchanged"],
                counts["removed"],
                run_id,
            ),
        )
        conn.commit()
    except Exception:
        conn.execute(
            "UPDATE sync_runs SET finished_at = ?, status = 'failed' WHERE id = ?",
            (utcnow(), run_id),
        )
        conn.commit()
        raise
    vector_report = rebuild_vectors(conn, vectors_dir, embedder)
    return {"run_id": run_id, "works_seen": len(entries), **counts,
            "vectors": vector_report}


def _sync_one(
    conn: sqlite3.Connection,
    corpus_dir: Path,
    storage_dir: Path,
    entry: CorpusEntry,
) -> str:
    raw = (corpus_dir / entry.file).read_bytes()
    file_hash = textnorm.sha256_bytes(raw)
    work = conn.execute(
        "SELECT * FROM works WHERE external_source = ? AND external_id = ?",
        (entry.external_source, entry.external_id),
    ).fetchone()
    now = utcnow()
    if work is None:
        author_id = (
            _find_or_create_author(conn, entry.author) if entry.author else None
        )
        work_id = conn.execute(
            """INSERT INTO works
               (title, description, author_id, external_source, external_id,
                published_year, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                entry.title,
                entry.description,
                author_id,
                entry.external_source,
                entry.external_id,
                entry.published_year,
                now,
                now,
            ),
        ).lastrowid
        edition_id = conn.execute(
            """INSERT INTO editions (work_id, label, kind, created_at, updated_at)
               VALUES (?, 'Original', 'original', ?, ?)""",
            (work_id, now, now),
        ).lastrowid
        conn.execute(
            "UPDATE works SET active_edition_id = ? WHERE id = ?",
            (edition_id, work_id),
        )
        _set_work_tags(conn, work_id, entry.tags)
        _apply_revision(
            conn, storage_dir, work_id, edition_id, None, entry, raw
        )
        return "added"

    work_id = work["id"]
    if work["archived_at"] is not None:
        conn.execute(
            """UPDATE works SET archived_at = NULL, archive_reason = NULL,
               updated_at = ? WHERE id = ?""",
            (now, work_id),
        )
    edition = conn.execute(
        "SELECT * FROM editions WHERE id = ?", (work["active_edition_id"],)
    ).fetchone()
    if edition is None:
        edition = conn.execute(
            "SELECT * FROM editions WHERE work_id = ? ORDER BY id LIMIT 1",
            (work_id,),
        ).fetchone()
    head = _head_revision(conn, edition["id"])
    # Metadata drift (title/author/tags/description) is reconciled every run;
    # it does not by itself create a revision.
    author_id = (
        _find_or_create_author(conn, entry.author) if entry.author else work["author_id"]
    )
    conn.execute(
        """UPDATE works SET title = ?, description = ?, author_id = ?,
           published_year = ?, updated_at = ? WHERE id = ?""",
        (entry.title, entry.description, author_id, entry.published_year, now, work_id),
    )
    _set_work_tags(conn, work_id, entry.tags)
    if head is not None and head["file_hash"] == file_hash:
        return "unchanged"
    _apply_revision(
        conn, storage_dir, work_id, edition["id"], head["id"] if head else None,
        entry, raw,
    )
    return "changed"
