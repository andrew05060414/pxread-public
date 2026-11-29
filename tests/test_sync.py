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


def test_line_ending_drift_does_not_mint_revision(seeded, conn, corpus_dir, data_dir, embedder):
    """F1: same reader text, only CRLF + BOM differ -> unchanged, no revision."""
    from app import sync

    path = corpus_dir / "book-a.txt"
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(b"\xef\xbb\xbf" + raw.replace(b"\n", b"\r\n"))
    report = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                           data_dir / "vectors", embedder)
    assert report["unchanged"] == 2 and report["changed"] == 0
    assert conn.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 2
    detail = conn.execute(
        """SELECT detail FROM sync_run_items
           WHERE run_id = ? AND source_id = 'gutenberg:9001'""",
        (report["run_id"],)).fetchone()["detail"]
    assert detail and "byte drift" in detail


def test_failed_item_is_isolated_and_ledgered(conn, corpus_dir, data_dir, embedder):
    """F4: one unreadable entry is rolled back and recorded as failed; the
    other entries still commit and the counters match the committed rows."""
    from app import db, sync

    (corpus_dir / "bad.txt").write_bytes("Caf\xe9 society.\n".encode("latin-1"))
    manifest = json.loads((corpus_dir / "manifest.json").read_text())
    manifest["works"].insert(1, {"source_id": "gutenberg:9003", "file": "bad.txt",
                                 "title": "Bad", "author": "Nobody"})
    (corpus_dir / "manifest.json").write_text(json.dumps(manifest))

    report = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                           data_dir / "vectors", embedder)
    assert report["failed"] == 1 and report["added"] == 2
    assert report["status"] == "failed"

    fresh = db.connect(data_dir / "pxread.db")  # what is durably committed
    try:
        run = fresh.execute("SELECT * FROM sync_runs WHERE id = ?",
                            (report["run_id"],)).fetchone()
        assert run["status"] == "failed"
        assert (run["works_seen"], run["added"], run["changed"],
                run["unchanged"]) == (3, 2, 0, 0)
        items = {r["source_id"]: (r["outcome"], r["detail"]) for r in fresh.execute(
            "SELECT source_id, outcome, detail FROM sync_run_items WHERE run_id = ?",
            (report["run_id"],))}
        assert items["gutenberg:9001"][0] == "added"
        assert items["gutenberg:9002"][0] == "added"
        assert items["gutenberg:9003"][0] == "failed"
        assert "UnicodeDecodeError" in items["gutenberg:9003"][1]
        # no half-built work for the failed entry
        assert fresh.execute(
            "SELECT COUNT(*) FROM works WHERE external_id = '9003'").fetchone()[0] == 0
        assert fresh.execute("SELECT COUNT(*) FROM works").fetchone()[0] == 2
        assert fresh.execute("SELECT COUNT(*) FROM editions").fetchone()[0] == 2
        assert fresh.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 2
    finally:
        fresh.close()

    # Fixing the file makes the next pass pick it up as a normal add.
    (corpus_dir / "bad.txt").write_text("Café society.\n", encoding="utf-8")
    again = sync.run_sync(conn, corpus_dir, data_dir / "storage",
                          data_dir / "vectors", embedder)
    assert again["status"] == "success"
    assert (again["added"], again["unchanged"], again["failed"]) == (1, 2, 0)


def test_unexpected_error_rolls_back_whole_pass(conn, corpus_dir, data_dir, embedder,
                                                monkeypatch):
    """An error outside per-entry isolation must not leave the entries that
    already ran committed: the pass rolls back and the ledger says so."""
    import pytest
    from app import db, sync

    real = sync._sync_one_isolated
    calls = {"n": 0}

    def boom(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk on fire")
        return real(*args, **kwargs)

    monkeypatch.setattr(sync, "_sync_one_isolated", boom)
    with pytest.raises(RuntimeError):
        sync.run_sync(conn, corpus_dir, data_dir / "storage",
                      data_dir / "vectors", embedder)

    fresh = db.connect(data_dir / "pxread.db")
    try:
        assert fresh.execute("SELECT COUNT(*) FROM works").fetchone()[0] == 0
        assert fresh.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 0
        run = fresh.execute("SELECT * FROM sync_runs").fetchone()
        assert run["status"] == "failed" and run["added"] == 0
        items = [tuple(r) for r in fresh.execute(
            "SELECT source_id, outcome FROM sync_run_items")]
        assert items == [("*", "failed")]
    finally:
        fresh.close()
