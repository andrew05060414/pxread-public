"""HTTP surface: read models + the sync action, plus the demo page."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from . import db, embeddings, search, sync
from .config import load_settings

settings = load_settings()
embedder = embeddings.get_embedder(settings.embedding_url, settings.embedding_model)

app = FastAPI(title="pxread-public", version="1.0.0")


@contextmanager
def _conn():
    conn = db.connect(settings.database_path)
    try:
        yield conn
    finally:
        conn.close()


@app.get("/")
def index():
    return FileResponse(Path(__file__).resolve().parent.parent / "demo" / "index.html")


@app.get("/api/health")
def health():
    with _conn() as conn:
        counts = {
            t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("works", "editions", "revisions", "chapters", "chunks", "tags")
        }
    return {
        "status": "ok",
        "embedder": embedder.model,
        "sync_enabled": settings.enable_sync,
        "counts": counts,
    }


@app.get("/api/works")
def list_works():
    with _conn() as conn:
        rows = conn.execute(
            """SELECT w.id, w.title, w.published_year, w.description,
                      a.display_name AS author, r.word_count, r.file_size,
                      e.label AS edition_label
               FROM works w
               LEFT JOIN authors a ON a.id = w.author_id
               JOIN editions e ON e.id = w.active_edition_id
               LEFT JOIN revisions r ON r.id = e.head_revision_id
               WHERE w.archived_at IS NULL
               ORDER BY w.title"""
        ).fetchall()
        out = []
        for r in rows:
            tags = [
                t["name"]
                for t in conn.execute(
                    """SELECT t.name FROM work_tags wt JOIN tags t ON t.id = wt.tag_id
                       WHERE wt.work_id = ? ORDER BY t.name""",
                    (r["id"],),
                )
            ]
            out.append({**dict(r), "tags": tags})
        return {"works": out}


@app.get("/api/works/{work_id}")
def work_detail(work_id: int):
    with _conn() as conn:
        work = conn.execute(
            """SELECT w.*, a.display_name AS author
               FROM works w LEFT JOIN authors a ON a.id = w.author_id
               WHERE w.id = ?""",
            (work_id,),
        ).fetchone()
        if work is None:
            raise HTTPException(404, "work not found")
        editions = []
        for e in conn.execute(
            "SELECT * FROM editions WHERE work_id = ? ORDER BY id", (work_id,)
        ):
            revisions = conn.execute(
                """SELECT id, parent_revision_id, file_hash, file_size, format,
                          word_count, reader_text_hash, message, created_at,
                          (id = ?) AS is_head
                   FROM revisions WHERE edition_id = ? ORDER BY id""",
                (e["head_revision_id"], e["id"]),
            ).fetchall()
            chapters_rows = conn.execute(
                """SELECT c.ord, c.title, c.word_count FROM chapters c
                   JOIN chapter_segmentations s ON s.id = c.segmentation_id
                   WHERE s.edition_id = ? AND s.is_active = 1 ORDER BY c.ord""",
                (e["id"],),
            ).fetchall()
            editions.append(
                {**dict(e), "revisions": [dict(x) for x in revisions],
                 "chapters": [dict(x) for x in chapters_rows]}
            )
        return {"work": dict(work), "editions": editions}


@app.get("/api/search/fts")
def fts(q: str = Query(min_length=1), limit: int = Query(default=10, ge=1, le=100)):
    with _conn() as conn:
        try:
            return {"query": q, "results": search.fts_search(conn, q, limit)}
        except sqlite3.OperationalError as exc:
            raise HTTPException(400, f"bad FTS query: {exc}")


@app.get("/api/search/vector")
def vector(q: str = Query(min_length=1), limit: int = Query(default=10, ge=1, le=100)):
    with _conn() as conn:
        return {"query": q, **search.vector_search(conn, settings.vectors_dir, embedder, q, limit)}


@app.post("/api/sync")
def run_sync():
    if not settings.enable_sync:
        raise HTTPException(
            status_code=403,
            detail="POST /api/sync is disabled by default; set PXREAD_PUBLIC_ENABLE_SYNC=1 to enable.",
        )
    with _conn() as conn:
        return sync.run_sync(
            conn, settings.corpus_dir, settings.storage_dir, settings.vectors_dir, embedder
        )


@app.get("/api/sync/runs")
def sync_runs(limit: int = Query(default=10, ge=1, le=100)):
    with _conn() as conn:
        runs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sync_runs ORDER BY id DESC LIMIT ?", (limit,)
            )
        ]
        for r in runs:
            r["items"] = [
                dict(i)
                for i in conn.execute(
                    "SELECT source_id, outcome, detail FROM sync_run_items WHERE run_id = ?",
                    (r["id"],),
                )
            ]
        return {"runs": runs}
