"""Pluggable text embedders.

Two backends, one ``embed(texts) -> list[list[float]]`` contract:

- ``HashingEmbedder`` — built-in, deterministic, zero-dependency signed feature
  hashing. This is a *lexical* stand-in: it makes the whole vector pipeline
  (file format, incremental rebuild, centered-cosine retrieval) runnable with
  no network and no secrets. It does not capture synonymy the way a real model
  does.
- ``RemoteEmbedder`` — OpenAI-compatible ``/v1/embeddings`` endpoint, the same
  shape the upstream deployment uses against its own embedding service.
  Selected automatically when ``PXREAD_PUBLIC_EMBEDDING_URL`` is set.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from dataclasses import dataclass

_TOKEN = re.compile(r"[a-z0-9']+")


class EmbeddingError(RuntimeError):
    pass


class HashingEmbedder:
    """Signed feature hashing over word unigrams+bigrams, L2-normalized."""

    def __init__(self, dim: int = 256):
        self.dim = dim
        self.model = "builtin-hash-v1"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def _embed_one(self, text: str) -> list[float]:
        tokens = _TOKEN.findall(text.lower())
        vec = [0.0] * self.dim
        grams = list(tokens)
        grams.extend(f"{a}~{b}" for a, b in zip(tokens, tokens[1:]))
        for gram in grams:
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[bucket] += sign
        norm = sum(v * v for v in vec) ** 0.5
        return [v / norm for v in vec] if norm else vec


class RemoteEmbedder:
    """OpenAI-compatible embeddings endpoint; batches of 4 like upstream."""

    BATCH = 4

    def __init__(self, url: str, model: str, timeout: float = 30.0):
        self.url = url
        self.model = model
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.BATCH):
            batch = texts[start : start + self.BATCH]
            body = json.dumps({"model": self.model, "input": batch}).encode("utf-8")
            req = urllib.request.Request(
                self.url, data=body, headers={"Content-Type": "application/json"}
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read())
            except Exception as exc:
                raise EmbeddingError(str(exc) or type(exc).__name__) from exc
            rows = sorted(data["data"], key=lambda item: item.get("index", 0))
            if len(rows) != len(batch):
                raise EmbeddingError("embedding count mismatch")
            vectors.extend([float(x) for x in r["embedding"]] for r in rows)
        return vectors


@dataclass(frozen=True)
class Embedder:
    """Uniform facade used by the vector store."""

    impl: object

    @property
    def model(self) -> str:
        return getattr(self.impl, "model", "unknown")

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.impl.embed(texts)


def get_embedder(url: str | None, model: str) -> Embedder:
    if url:
        return Embedder(RemoteEmbedder(url, model))
    return Embedder(HashingEmbedder())
