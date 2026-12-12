"""Vector sidecar files (``.pxvec``) and centered-cosine retrieval.

Vectors are a *rebuildable cache* and deliberately live outside the database,
next to it, in ``vectors/``. Layout (``pxread-vectors/1``, little-endian)::

    b"PXVEC1\\n" | uint32 header length | header JSON | float32 × count × dim

The header carries ``format`` ``kind`` ``model`` ``dim`` ``prefix``
``generated_at`` ``count`` and per-row ``entries`` (``id``, ``name``,
``text_hash``). Vectors are L2-normalized model output; cosine = dot product.

Incremental rebuild: ``rebuild_kind`` compares each desired entry's
``text_hash`` against the stored one and re-embeds only new or changed rows;
unchanged vectors are carried over verbatim.

Centered index: short-name embeddings cluster on a shared direction, so raw
cosine between two unrelated names sits near 0.8 — noise can outrank true
neighbors. Subtracting the corpus mean direction before comparing separates
signal from that bias; the per-query threshold is then expressed in standard
scores (z) rather than one absolute cosine for every query.
"""
from __future__ import annotations

import hashlib
import json
import operator
import os
import struct
import threading
from array import array
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import embeddings
from .db import utcnow

FORMAT = "pxread-vectors/1"
MAGIC = b"PXVEC1\n"
DOCUMENT_PREFIX = "title: none | text: "
QUERY_PREFIX = "task: search result | query: "

VectorKind = Literal["tags", "titles"]


@dataclass(frozen=True)
class VectorEntry:
    id: int
    name: str
    text_hash: str


@dataclass(frozen=True)
class VectorSet:
    kind: str
    model: str
    dim: int
    prefix: str
    generated_at: str
    entries: tuple[VectorEntry, ...]
    values: array  # flat float32: row i occupies values[i*dim:(i+1)*dim]

    def vector(self, row: int) -> array:
        return self.values[row * self.dim : (row + 1) * self.dim]


def text_hash(prefix: str, text: str) -> str:
    """Fingerprint of the embedding input; re-embed only when this changes."""
    return hashlib.sha256((prefix + text).encode("utf-8")).hexdigest()


def vector_path(vectors_dir: Path, kind: VectorKind) -> Path:
    return vectors_dir / f"{kind}.pxvec"


def write_vector_set(path: Path, vector_set: VectorSet) -> None:
    if len(vector_set.values) != len(vector_set.entries) * vector_set.dim:
        raise ValueError("vector rows do not match entries")
    header = json.dumps(
        {
            "format": FORMAT,
            "kind": vector_set.kind,
            "model": vector_set.model,
            "dim": vector_set.dim,
            "prefix": vector_set.prefix,
            "generated_at": vector_set.generated_at,
            "count": len(vector_set.entries),
            "entries": [
                {"id": e.id, "name": e.name, "text_hash": e.text_hash}
                for e in vector_set.entries
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    values = array("f", vector_set.values)
    if values.itemsize != 4:
        raise RuntimeError("float32 array required")
    if struct.pack("=I", 1) != struct.pack("<I", 1):
        values.byteswap()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as handle:
        handle.write(MAGIC)
        handle.write(struct.pack("<I", len(header)))
        handle.write(header)
        values.tofile(handle)
    # Atomic swap: readers may hold the previous file open mid-search.
    os.replace(tmp, path)


def read_vector_set(path: Path) -> VectorSet:
    with path.open("rb") as handle:
        if handle.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path} is not a pxread vector file")
        (header_len,) = struct.unpack("<I", handle.read(4))
        header = json.loads(handle.read(header_len))
        if header.get("format") != FORMAT:
            raise ValueError(f"{path}: unsupported format {header.get('format')!r}")
        dim = int(header["dim"])
        entries = tuple(
            VectorEntry(int(e["id"]), str(e["name"]), str(e["text_hash"]))
            for e in header["entries"]
        )
        values = array("f")
        values.fromfile(handle, len(entries) * dim)
    if struct.pack("=I", 1) != struct.pack("<I", 1):
        values.byteswap()
    return VectorSet(
        kind=str(header["kind"]),
        model=str(header["model"]),
        dim=dim,
        prefix=str(header["prefix"]),
        generated_at=str(header["generated_at"]),
        entries=entries,
        values=values,
    )


_cache_lock = threading.Lock()
_cache: dict[Path, tuple[tuple[int, int], VectorSet]] = {}


def load_vector_set(vectors_dir: Path, kind: VectorKind) -> VectorSet | None:
    """Current vector set, or None when the file is missing/corrupt — callers
    fall back to literal search. Cached by (mtime, size) so the atomic swap
    from a rebuild is picked up on the next call."""
    path = vector_path(vectors_dir, kind)
    try:
        stat = path.stat()
    except OSError:
        return None
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        cached = _cache.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
    try:
        vector_set = read_vector_set(path)
    except (OSError, ValueError, KeyError, EOFError, json.JSONDecodeError):
        return None
    with _cache_lock:
        _cache[path] = (stamp, vector_set)
    return vector_set


@dataclass(frozen=True)
class Neighbor:
    entry: VectorEntry
    score: float  # centered cosine
    z: float      # standard score within this query's score distribution


class CenteredIndex:
    """Retrieval on vectors with the corpus mean direction removed."""

    def __init__(self, vector_set: VectorSet):
        self.vector_set = vector_set
        dim, count = vector_set.dim, len(vector_set.entries)
        values = vector_set.values
        mean = [0.0] * dim
        for row in range(count):
            start = row * dim
            for d, value in enumerate(values[start : start + dim]):
                mean[d] += value
        self.mean = [m / count for m in mean] if count else mean
        centered = array("f")
        for row in range(count):
            centered.extend(_unit(_minus(vector_set.vector(row), self.mean)))
        self.rows = centered

    def center(self, query: Sequence[float]) -> list[float]:
        return _unit(_minus(query, self.mean))

    def search(
        self,
        query: Sequence[float],
        *,
        limit: int,
        min_z: float,
        exclude_ids: Collection[int] = (),
    ) -> list[Neighbor]:
        vector_set = self.vector_set
        dim = vector_set.dim
        if len(query) != dim or not vector_set.entries:
            return []
        q = self.center(query)
        rows = self.rows
        mul = operator.mul
        scores = [
            sum(map(mul, q, rows[start : start + dim]))
            for start in range(0, len(rows), dim)
        ]
        count = len(scores)
        mean = sum(scores) / count
        spread = (sum((s - mean) ** 2 for s in scores) / count) ** 0.5 or 1.0
        floor = mean + min_z * spread
        ranked = sorted(
            (
                (score, row)
                for row, score in enumerate(scores)
                if score >= floor and vector_set.entries[row].id not in exclude_ids
            ),
            reverse=True,
        )[:limit]
        return [
            Neighbor(vector_set.entries[row], score, (score - mean) / spread)
            for score, row in ranked
        ]


def _minus(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [x - y for x, y in zip(a, b)]


def _unit(v: list[float]) -> list[float]:
    norm = sum(x * x for x in v) ** 0.5
    return [x / norm for x in v] if norm else v


_index_lock = threading.Lock()
_index_cache: dict[str, CenteredIndex] = {}


def centered_index(vector_set: VectorSet) -> CenteredIndex:
    """One cached index per kind for the currently loaded file."""
    with _index_lock:
        cached = _index_cache.get(vector_set.kind)
        if cached is not None and cached.vector_set is vector_set:
            return cached
    index = CenteredIndex(vector_set)
    with _index_lock:
        _index_cache[vector_set.kind] = index
    return index


def rebuild_kind(
    vectors_dir: Path,
    kind: VectorKind,
    entries: Sequence[tuple[int, str, str]],
    embedder: embeddings.Embedder,
) -> dict:
    """Incrementally rebuild one ``.pxvec`` file.

    ``entries`` is the desired set of ``(id, name, embed_text)``: ``name`` is
    what a result list displays; ``embed_text`` is what the model sees (with
    ``DOCUMENT_PREFIX`` prepended). For ``tags`` the two are the same; for
    ``titles`` the embed text additionally carries author and tag names so a
    lexical embedder still places a work near its themes. Rows whose
    (id, text_hash) already match the stored file keep their vector — nothing
    is re-embedded. Returns counters so callers can report the incremental
    behavior.
    """
    desired = [
        VectorEntry(id=eid, name=name, text_hash=text_hash(DOCUMENT_PREFIX, etext))
        for eid, name, etext in entries
    ]
    existing = load_vector_set(vectors_dir, kind)
    etext_by_id = {eid: etext for eid, _, etext in entries}
    keep: dict[tuple[int, str], int] = {}
    if existing is not None and existing.model == embedder.model:
        for row, entry in enumerate(existing.entries):
            keep[(entry.id, entry.text_hash)] = row

    values = array("f")
    reused = embedded = 0
    todo: list[tuple[int, VectorEntry]] = []
    new_values: list[array | None] = [None] * len(desired)
    for i, entry in enumerate(desired):
        row = keep.get((entry.id, entry.text_hash))
        if row is not None and existing is not None:
            new_values[i] = existing.vector(row)
            reused += 1
        else:
            todo.append((i, entry))
    # Computed once: a second probe outside the try below could fail and
    # escape as an unhandled error from POST /api/sync.
    dim = existing.dim if existing is not None and not todo else 0
    if todo:
        try:
            dim = _infer_dim(existing, embedder)
            fresh = embedder.embed(
                [DOCUMENT_PREFIX + etext_by_id[e.id] for _, e in todo]
            )
        except embeddings.EmbeddingError:
            if existing is None:
                raise
            # remote service down: keep the old file rather than lose vectors
            return {"kind": kind, "status": "kept-previous", "reused": 0,
                    "embedded": 0, "count": len(existing.entries)}
        for (i, _), vec in zip(todo, fresh):
            arr = array("f", vec)
            if len(arr) != dim:
                raise ValueError("embedder dim mismatch")
            new_values[i] = arr
            embedded += 1
    for v in new_values:
        values.extend(v)
    out = VectorSet(
        kind=kind,
        model=embedder.model,
        dim=dim,
        prefix=DOCUMENT_PREFIX,
        generated_at=utcnow(),
        entries=tuple(desired),
        values=values,
    )
    write_vector_set(vector_path(vectors_dir, kind), out)
    return {
        "kind": kind,
        "status": "rebuilt",
        "reused": reused,
        "embedded": embedded,
        "count": len(desired),
    }


def _infer_dim(existing: VectorSet | None, embedder: embeddings.Embedder) -> int:
    # An empty stored set says nothing about the model's real dimension.
    if existing is not None and existing.model == embedder.model and existing.entries:
        return existing.dim
    probe = embedder.embed(["dimension probe"])
    return len(probe[0])
