from app import search, vectors


def test_fts_returns_snippet(seeded, conn):
    results = search.fts_search(conn, "whale")
    titles = {r["title"] for r in results}
    assert "Whale Dreams" in titles
    assert "«whale" in results[0]["snippet"].lower() or "whale" in results[0]["snippet"].lower()


def test_fts_no_leak_from_archived(seeded, conn):
    conn.execute(
        "UPDATE works SET archived_at = '2026-01-01', archive_reason='x' "
        "WHERE title = 'Whale Dreams'")
    conn.commit()
    assert all(r["title"] != "Whale Dreams" for r in search.fts_search(conn, "whale"))


def test_vector_search_finds_own_title(seeded, conn, data_dir):
    embedder = __import__("app.embeddings", fromlist=["x"]).get_embedder(None, "builtin-hash-v1")
    out = search.vector_search(conn, data_dir / "vectors", embedder, "Whale Dreams")
    assert not out["degraded"]
    assert out["results"][0]["title"] == "Whale Dreams"


def test_vector_missing_file_degrades(conn, tmp_path):
    embedder = __import__("app.embeddings", fromlist=["x"]).get_embedder(None, "builtin-hash-v1")
    out = search.vector_search(conn, tmp_path / "empty", embedder, "anything")
    assert out["degraded"] and out["results"] == []


def test_pxvec_roundtrip_and_incremental(seeded, conn, data_dir):
    vs = vectors.load_vector_set(data_dir / "vectors", "titles")
    assert vs is not None and len(vs.entries) == 2
    # change one work's embed text by retagging → only that row re-embeds
    conn.execute("INSERT INTO tags (name, created_at) VALUES ('newtag', 'now')")
    tag_id = conn.execute("SELECT id FROM tags WHERE name='newtag'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM works WHERE title='Whale Dreams'").fetchone()[0]
    conn.execute("INSERT INTO work_tags (work_id, tag_id) VALUES (?, ?)",
                 (work_id, tag_id))
    conn.commit()
    from app import embeddings as emb
    from app import sync
    report = sync.rebuild_vectors(conn, data_dir / "vectors",
                                  emb.get_embedder(None, "builtin-hash-v1"))
    titles_report = next(r for r in report if r["kind"] == "titles")
    assert titles_report["reused"] == 1 and titles_report["embedded"] == 1
    tags_report = next(r for r in report if r["kind"] == "tags")
    assert tags_report["embedded"] == 1  # only 'newtag' is new
