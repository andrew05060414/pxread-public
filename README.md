# pxread-public

A sanitized, self-contained **research sample** of the PXRead personal
library's database architecture — the same schema shape, incremental sync,
and dual retrieval design — rebuilt from scratch against a corpus of
public-domain English classics (Project Gutenberg via the GITenberg mirror).

It exists to be shown: the schema and every retrieval mechanism are real and
queryable end to end, but the repository carries no private texts, private
domain vocabulary, credentials, or deployment details, and its Git history is
new.

## Quickstart

```bash
docker compose up --build
# open http://localhost:8000
```

On first boot the container creates the schema, ingests the bundled corpus
(12 public-domain novels), builds the FTS5 index and the vector sidecars,
then serves a small demo page that runs both retrieval paths side by side.
By default, Docker runs the app as a non-root user (`app`), binds port `8000`
only to `127.0.0.1` on the host, and keeps `POST /api/sync` disabled.

Local, without Docker:

```bash
python -m venv .venv && . .venv/bin/activate   # or .venv\Scripts\activate
pip install -r requirements.txt
python -m app.seed      # build data/pxread.db + storage/ + vectors/
python -m app.serve     # http://127.0.0.1:8000 (override via PXREAD_PUBLIC_HOST / PXREAD_PUBLIC_PORT)
```

## What to try

- **Same query, two engines** — the demo page sends every query to both
  `/api/search/fts` (SQLite FTS5 over ~2,000 body chunks, bm25-ranked, with
  snippets) and `/api/search/vector` (centered-cosine neighbor search in the
  `titles`/`tags` `.pxvec` sidecars).
- **Incremental sync** — `POST /api/sync` is **disabled by default** (returns
  HTTP `403`, and the "Run sync" button in the demo page stays disabled) so a
  running demo starts read-only. Set `PXREAD_PUBLIC_ENABLE_SYNC=1` (in
  `docker-compose.yml` or before `python -m app.serve`) to opt in; first-boot
  container seeding and `python -m app.seed` do not require it. Once enabled,
  `POST /api/sync` re-scans the corpus. Unchanged
  files produce no new revisions; edit a corpus text and sync again to watch
  one new `Revision` appear under the same `Edition`, its HEAD pointer move,
  and the ledger record the delta. Byte-only drift (CRLF vs LF, a BOM) is
  `unchanged`. Remove a manifest entry and the work is archived, never
  deleted. A file that can't be read (e.g. not UTF-8) is rolled back on its
  own and listed as `failed` in the ledger; the other works still sync and
  the run reports `"status": "failed"`.
- **Incremental vector rebuild** — each `.pxvec` row stores a `text_hash` of
  its embedding input; only new or changed rows are re-embedded on rebuild
  (the sync report prints `reused` vs `embedded` counts).

## Layout

```
app/
  schema.sql     DDL: works/editions/revisions + satellites + sync ledger
  db.py          connection, schema bootstrap, UTC clock
  sync.py        incremental corpus sync + ledger writes
  chapters.py    heading-heuristic chapter split + FTS chunking
  search.py      FTS5 and vector query paths
  vectors.py     .pxvec sidecar format, centered index, incremental rebuild
  embeddings.py  built-in hashing embedder; optional OpenAI-compatible remote
  api.py         FastAPI read models + POST /api/sync
corpus/          manifest.json + public-domain texts
demo/            static side-by-side search page
scripts/         corpus fetcher + export self-check
docs/ARCHITECTURE.md
```

## Embeddings

Default is a deterministic built-in hashing embedder — zero dependencies,
works fully offline, and exercises the entire vector pipeline. It is a
*lexical* stand-in: it will not discover synonyms. For real semantic
embeddings, point `PXREAD_PUBLIC_EMBEDDING_URL` /
`PXREAD_PUBLIC_EMBEDDING_MODEL` at any OpenAI-compatible embeddings endpoint
and re-run sync; the `.pxvec` files carry the model name and rebuild
automatically when it changes.

## License

Code: MIT (see `LICENSE`). Corpus texts are public domain (Project
Gutenberg / GITenberg); `manifest.json` retains each book's Gutenberg ID.
