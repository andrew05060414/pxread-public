import json
import sqlite3


def test_seed_creates_three_layers(seeded, conn):
    assert seeded["added"] == 2 and seeded["unchanged"] == 0
    works = conn.execute("SELECT COUNT(*) FROM works").fetchone()[0]
    editions = conn.execute("SELECT COUNT(*) FROM editions").fetchone()[0]
    revisions = conn.execute("SELECT COUNT(*) FROM revisions").fetchone()[0]
    assert (works, editions, revisions) == (2, 2, 2)
    head = conn.execute(
        """SELECT r.file_hash FROM editions e
           JOIN revisions r ON r.id = e.head_revision_id LIMIT 1"""
    ).fetchone()
    assert head and len(head[0]) == 64


def test_second_sync_is_unchanged(seeded, conn, corpus_dir, data_dir, embedder):
    from app import sync

    report = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                           data_dir / "vectors", embedder)
    assert report["unchanged"] == 2 and report["added"] == 0
    assert conn.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 2


def test_changed_file_makes_new_revision(seeded, conn, corpus_dir, data_dir, embedder):
    from app import sync

    (corpus_dir / "book-a.txt").write_text(
        (corpus_dir / "book-a.txt").read_text() + "\n\nA new paragraph appears.\n",
        encoding="utf-8",
    )
    report = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                           data_dir / "vectors", embedder)
    assert report["changed"] == 1 and report["unchanged"] == 1
    revisions = conn.execute(
        "SELECT COUNT(*) FROM revisions").fetchone()[0]
    assert revisions == 3
    row = conn.execute(
        """SELECT e.head_revision_id, r.parent_revision_id FROM editions e
           JOIN revisions r ON r.id = e.head_revision_id
           WHERE r.message = 'corpus sync' ORDER BY r.id DESC LIMIT 1"""
    ).fetchone()
    assert row["parent_revision_id"] is not None


def test_removed_manifest_entry_archives_work(seeded, conn, corpus_dir, data_dir, embedder):
    from app import sync

    manifest = json.loads((corpus_dir / "manifest.json").read_text())
    manifest["works"] = manifest["works"][:1]
    (corpus_dir / "manifest.json").write_text(json.dumps(manifest))
    report = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                           data_dir / "vectors", embedder)
    assert report["removed"] == 1
    archived = conn.execute(
        "SELECT archive_reason FROM works WHERE archived_at IS NOT NULL"
    ).fetchone()
    assert archived["archive_reason"] == "removed_from_corpus"


def test_sync_run_ledger(seeded, conn):
    run = conn.execute("SELECT * FROM sync_runs WHERE id = ?",
                       (seeded["run_id"],)).fetchone()
    assert run["status"] == "success" and run["added"] == 2
    items = conn.execute(
        "SELECT COUNT(*) FROM sync_run_items WHERE run_id = ?",
        (seeded["run_id"],)).fetchone()[0]
    assert items == 2


def test_chapters_and_chunks_built(seeded, conn):
    chapters = conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0]
    chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    fts = conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
    assert chapters >= 3 and chunks == fts and chunks > 0
