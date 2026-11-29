"""Seed entry point: create the schema, run one corpus sync, print the ledger.

Usage: ``python -m app.seed`` (env vars from app.config select dirs/embedder).
"""
from __future__ import annotations

import json

from . import db, embeddings, sync
from .config import load_settings


def main() -> int:
    settings = load_settings()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    settings.vectors_dir.mkdir(parents=True, exist_ok=True)
    conn = db.connect(settings.database_path)
    db.init_schema(conn)
    embedder = embeddings.get_embedder(settings.embedding_url, settings.embedding_model)
    report = sync.run_sync(
        conn, settings.corpus_dir, settings.storage_dir, settings.vectors_dir, embedder
    )
    print(json.dumps(report, indent=2))
    conn.close()
    # Failed entries are listed in the ledger (GET /api/sync/runs); signal
    # them to scripts instead of exiting 0 on a partial seed.
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
