"""Container entry point: seed on first run, then serve.

``docker compose up`` on a fresh volume lands here with an empty data dir;
an absent database file means "first boot", so we seed before binding the
HTTP port. Subsequent boots reuse the volume as-is.
"""
from __future__ import annotations

import uvicorn

from . import db, embeddings, sync
from .config import load_settings


def ensure_seeded() -> None:
    settings = load_settings()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    settings.vectors_dir.mkdir(parents=True, exist_ok=True)
    conn = db.connect(settings.database_path)
    db.init_schema(conn)
    count = conn.execute("SELECT COUNT(*) FROM works").fetchone()[0]
    if count == 0:
        embedder = embeddings.get_embedder(
            settings.embedding_url, settings.embedding_model
        )
        report = sync.run_sync(
            conn, settings.corpus_dir, settings.storage_dir,
            settings.vectors_dir, embedder,
        )
        print("seeded:", report)
    conn.close()


if __name__ == "__main__":
    settings = load_settings()
    ensure_seeded()
    uvicorn.run("app.api:app", host=settings.host, port=settings.port)
