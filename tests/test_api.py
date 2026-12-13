"""HTTP surface tests: sync opt-in guard, query limit bounds, and demo route."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import api
from app.config import Settings, load_settings


@pytest.fixture()
def client(seeded, corpus_dir, data_dir, embedder, monkeypatch):
    def _configure(*, enable_sync: bool = False) -> TestClient:
        monkeypatch.setattr(
            api,
            "settings",
            Settings(
                data_dir=data_dir,
                corpus_dir=corpus_dir,
                embedding_url=None,
                embedding_model="builtin-hash-v1",
                enable_sync=enable_sync,
            ),
        )
        monkeypatch.setattr(api, "embedder", embedder)
        return TestClient(api.app)

    return _configure


def test_sync_disabled_by_default(client, conn):
    tc = client(enable_sync=False)

    health = tc.get("/api/health")
    assert health.status_code == 200
    assert health.json()["sync_enabled"] is False

    runs_before = conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0]
    resp = tc.post("/api/sync")
    assert resp.status_code == 403
    assert "PXREAD_PUBLIC_ENABLE_SYNC" in resp.json()["detail"]
    runs_after = conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0]
    assert runs_after == runs_before


def test_sync_enabled_via_env(seeded, corpus_dir, data_dir, embedder, conn, monkeypatch):
    monkeypatch.setenv("PXREAD_PUBLIC_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PXREAD_PUBLIC_CORPUS_DIR", str(corpus_dir))
    monkeypatch.setenv("PXREAD_PUBLIC_ENABLE_SYNC", "1")
    monkeypatch.setattr(api, "settings", load_settings())
    monkeypatch.setattr(api, "embedder", embedder)

    tc = TestClient(api.app)
    health = tc.get("/api/health")
    assert health.status_code == 200
    assert health.json()["sync_enabled"] is True

    runs_before = conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0]
    resp = tc.post("/api/sync")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "success"
    assert body["unchanged"] == 2
    runs_after = conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0]
    assert runs_after == runs_before + 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, False),
        ("", False),
        ("0", False),
        ("false", False),
        ("no", False),
        ("1", True),
        ("true", True),
        ("TRUE", True),
        (" yes ", True),
        ("on", True),
    ],
)
def test_enable_sync_env_parsing(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("PXREAD_PUBLIC_ENABLE_SYNC", raising=False)
    else:
        monkeypatch.setenv("PXREAD_PUBLIC_ENABLE_SYNC", raw)
    assert load_settings().enable_sync is expected


@pytest.mark.parametrize(
    "path",
    [
        "/api/search/fts?q=whale",
        "/api/search/vector?q=whale",
        "/api/sync/runs?",
    ],
)
@pytest.mark.parametrize("bad_limit", [0, -1, 101, 1000])
def test_limit_out_of_bounds_returns_422(client, path, bad_limit):
    tc = client()
    sep = "" if path.endswith("?") else "&"
    resp = tc.get(f"{path}{sep}limit={bad_limit}")
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "path",
    [
        "/api/search/fts?q=whale",
        "/api/search/vector?q=whale",
        "/api/sync/runs?",
    ],
)
@pytest.mark.parametrize("ok_limit", [1, 10, 100])
def test_limit_within_bounds_returns_200(client, path, ok_limit):
    tc = client()
    sep = "" if path.endswith("?") else "&"
    resp = tc.get(f"{path}{sep}limit={ok_limit}")
    assert resp.status_code == 200


def test_index_serves_demo_page(client):
    tc = client()
    resp = tc.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "PXREAD_PUBLIC_ENABLE_SYNC" in resp.text


def test_default_bind_host_is_loopback(monkeypatch):
    monkeypatch.delenv("PXREAD_PUBLIC_HOST", raising=False)
    monkeypatch.delenv("PXREAD_PUBLIC_PORT", raising=False)
    s = load_settings()
    assert s.host == "127.0.0.1"
    assert s.port == 8000

    monkeypatch.setenv("PXREAD_PUBLIC_HOST", "")
    monkeypatch.setenv("PXREAD_PUBLIC_PORT", "")
    s_empty = load_settings()
    assert s_empty.host == "127.0.0.1"
    assert s_empty.port == 8000

