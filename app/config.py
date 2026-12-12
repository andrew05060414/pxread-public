"""Runtime configuration via environment variables.

All paths live under one data directory so a single Docker volume carries the
whole mutable state of the app: the SQLite file, content-addressed storage,
and the rebuildable vector sidecar files.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    corpus_dir: Path
    embedding_url: str | None
    embedding_model: str

    @property
    def database_path(self) -> Path:
        return self.data_dir / "pxread.db"

    @property
    def storage_dir(self) -> Path:
        return self.data_dir / "storage"

    @property
    def vectors_dir(self) -> Path:
        return self.data_dir / "vectors"


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("PXREAD_PUBLIC_DATA_DIR", "data")).resolve()
    corpus_dir = Path(os.environ.get("PXREAD_PUBLIC_CORPUS_DIR", "corpus")).resolve()
    return Settings(
        data_dir=data_dir,
        corpus_dir=corpus_dir,
        embedding_url=os.environ.get("PXREAD_PUBLIC_EMBEDDING_URL") or None,
        embedding_model=os.environ.get("PXREAD_PUBLIC_EMBEDDING_MODEL", "builtin-hash-v1"),
    )
