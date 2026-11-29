"""Regression tests for the pluggable-embedder contract:

- switching to a different-dim embedder rebuilds the .pxvec set at the new
  dimension instead of raising (model change => whole set rebuilds);
- a dead embedding service at query time degrades instead of erroring;
- a stored model that does not match the query embedder degrades instead of
  silently searching a mixed vector space.
"""
from app import embeddings, search, vectors


class StubImpl:
    """Deterministic fake embedder with a chosen dim/model name."""

    def __init__(self, dim, model):
        self.dim = dim
        self.model = model

    def embed(self, texts):
        return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]


class DeadImpl:
    model = "builtin-hash-v1"

    def embed(self, texts):
        raise embeddings.EmbeddingError("connection refused")


def test_model_switch_rebuilds_at_new_dim(seeded, data_dir):
    old = embeddings.Embedder(StubImpl(256, "builtin-hash-v1"))
    entries = [(1, "alpha", "alpha text"), (2, "beta", "beta text")]
    vectors.rebuild_kind(data_dir / "vectors", "titles", entries, old)

    new = embeddings.Embedder(StubImpl(512, "real-model-512"))
    report = vectors.rebuild_kind(data_dir / "vectors", "titles", entries, new)
    assert report["status"] == "rebuilt"
    vs = vectors.load_vector_set(data_dir / "vectors", "titles")
    assert vs.dim == 512 and vs.model == "real-model-512"
    assert len(vs.entries) == 2


def test_vector_search_degrades_on_embed_error(seeded, conn, data_dir):
    out = search.vector_search(
        conn, data_dir / "vectors", embeddings.Embedder(DeadImpl()), "whale"
    )
    assert out["degraded"] and out["results"] == []


def test_vector_search_degrades_on_model_mismatch(seeded, conn, data_dir):
    # seeded sync wrote .pxvec files with model builtin-hash-v1
    other = embeddings.Embedder(StubImpl(256, "completely-different-model"))
    out = search.vector_search(conn, data_dir / "vectors", other, "whale")
    assert out["degraded"] and out["results"] == []


class FlakyImpl:
    """Answers the first ``ok_calls`` embed calls, then the service dies."""

    def __init__(self, dim, model, ok_calls):
        self.dim, self.model, self.left = dim, model, ok_calls

    def embed(self, texts):
        if self.left <= 0:
            raise embeddings.EmbeddingError("connection reset")
        self.left -= 1
        return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]


def test_model_switch_probes_dim_once(data_dir):
    """A model switch probes the remote dimension once; a service that dies
    right after the embed call must not surface from the file write."""
    entries = [(1, "alpha", "alpha text"), (2, "beta", "beta text")]
    vectors.rebuild_kind(data_dir / "vectors", "titles", entries,
                         embeddings.Embedder(StubImpl(256, "builtin-hash-v1")))
    # probe + embed succeed, any third call would fail
    flaky = embeddings.Embedder(FlakyImpl(8, "remote-8d", ok_calls=2))
    report = vectors.rebuild_kind(data_dir / "vectors", "titles", entries, flaky)
    assert report["status"] == "rebuilt" and report["embedded"] == 2
    vs = vectors.load_vector_set(data_dir / "vectors", "titles")
    assert vs.dim == 8 and vs.model == "remote-8d"
