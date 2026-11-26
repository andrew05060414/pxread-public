"""The two retrieval paths, side by side:

- ``fts_search`` — SQLite FTS5 over text chunks (lexical, exact-term, ranked
  by bm25; snippets come from the external-content table).
- ``vector_search`` — semantic neighbor lookup in the ``titles``/``tags``
  ``.pxvec`` sidecars via the centered index. Missing vector files, a stored
  model that does not match the active embedder, or a dead embedding service
  all degrade to an empty result plus ``degraded: true`` rather than an
  error — the same fallback contract upstream uses when its embedding
  service is offline.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from . import embeddings, vectors


def fts_search(conn: sqlite3.Connection, query: str, limit: int = 10) -> list[dict]:
    rows = conn.execute(
        """SELECT c.id AS chunk_id, c.revision_id, c.ord, c.char_start,
                  snippet(chunks_fts, 0, '«', '»', '…', 24) AS snippet,
                  rank,
                  w.id AS work_id, w.title, a.display_name AS author
           FROM chunks_fts
           JOIN chunks c ON c.id = chunks_fts.rowid
           JOIN revisions r ON r.id = c.revision_id
           JOIN editions e ON e.head_revision_id = r.id
           JOIN works w ON w.id = e.work_id
           LEFT JOIN authors a ON a.id = w.author_id
           WHERE chunks_fts MATCH ? AND w.archived_at IS NULL
           ORDER BY rank
           LIMIT ?""",
        (query, limit),
    ).fetchall()
    return [
        {
            "work_id": r["work_id"],
            "title": r["title"],
            "author": r["author"],
            "revision_id": r["revision_id"],
            "chunk_ord": r["ord"],
            "char_start": r["char_start"],
            "snippet": r["snippet"],
            "bm25_rank": r["rank"],
        }
        for r in rows
    ]


def vector_search(
    conn: sqlite3.Connection,
    vectors_dir: Path,
    embedder: embeddings.Embedder,
    query: str,
    limit: int = 10,
    min_z: float = 0.5,
) -> dict:
    vector_set = vectors.load_vector_set(vectors_dir, "titles")
    if vector_set is None or vector_set.model != embedder.model:
        return {"degraded": True, "results": [], "similar_tags": []}
    try:
        q = embedder.embed([vectors.QUERY_PREFIX + query])[0]
    except embeddings.EmbeddingError:
        return {"degraded": True, "results": [], "similar_tags": []}
    index = vectors.centered_index(vector_set)
    neighbors = index.search(q, limit=limit, min_z=min_z)
    work_ids = [n.entry.id for n in neighbors]
    info = {}
    if work_ids:
        placeholders = ",".join("?" * len(work_ids))
        for r in conn.execute(
            f"""SELECT w.id, w.title, a.display_name AS author
                FROM works w LEFT JOIN authors a ON a.id = w.author_id
                WHERE w.id IN ({placeholders}) AND w.archived_at IS NULL""",
            work_ids,
        ):
            info[r["id"]] = r
    results = [
        {
            "work_id": n.entry.id,
            "title": info[n.entry.id]["title"] if n.entry.id in info else n.entry.name,
            "author": info[n.entry.id]["author"] if n.entry.id in info else None,
            "score": round(n.score, 4),
            "z": round(n.z, 2),
        }
        for n in neighbors
        if n.entry.id in info
    ]
    tag_set = vectors.load_vector_set(vectors_dir, "tags")
    similar_tags: list[dict] = []
    if tag_set is not None and tag_set.model == embedder.model:
        for n in vectors.centered_index(tag_set).search(q, limit=8, min_z=min_z):
            similar_tags.append(
                {"tag": n.entry.name, "score": round(n.score, 4), "z": round(n.z, 2)}
            )
    return {"degraded": False, "results": results, "similar_tags": similar_tags}
