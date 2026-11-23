import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, embeddings, sync  # noqa: E402


BOOK_A = """\
CHAPTER I. The Beginning

It was a bright cold day in April, and the clocks were striking thirteen.
The whale swam quietly beneath the waves, dreaming of distant oceans.

CHAPTER II. The Middle

Years later the lighthouse keeper remembered the storm, the salt, the gulls.
"""

BOOK_B = """\
Chapter 1

The detective examined the footprint with a magnifying glass and smiled.
London fog rolled over the cobblestones as the hansom cab disappeared.
"""


@pytest.fixture()
def corpus_dir(tmp_path):
    d = tmp_path / "corpus"
    d.mkdir()
    (d / "book-a.txt").write_text(BOOK_A, encoding="utf-8")
    (d / "book-b.txt").write_text(BOOK_B, encoding="utf-8")
    manifest = {
        "works": [
            {
                "source_id": "gutenberg:9001",
                "file": "book-a.txt",
                "title": "Whale Dreams",
                "author": "Test Author",
                "published_year": 1901,
                "tags": ["sea", "dream"],
                "description": "A whale dreams of oceans.",
            },
            {
                "source_id": "gutenberg:9002",
                "file": "book-b.txt",
                "title": "Fog Mysteries",
                "author": "Other Author",
                "published_year": 1902,
                "tags": ["detective", "fog"],
                "description": "A detective in the fog.",
            },
        ]
    }
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return d


@pytest.fixture()
def data_dir(tmp_path):
    d = tmp_path / "data"
    (d / "storage").mkdir(parents=True)
    (d / "vectors").mkdir()
    return d


@pytest.fixture()
def conn(data_dir):
    c = db.connect(data_dir / "pxread.db")
    db.init_schema(c)
    yield c
    c.close()


@pytest.fixture()
def embedder():
    return embeddings.get_embedder(None, "builtin-hash-v1")


@pytest.fixture()
def seeded(conn, corpus_dir, data_dir, embedder):
    report = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                           data_dir / "vectors", embedder)
    return report
