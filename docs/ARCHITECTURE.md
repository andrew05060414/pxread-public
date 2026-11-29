# Architecture

> Created: 2026-11-23 · Updated: 2026-11-23 · v1

pxread-public reimplements the *load-bearing* design of the upstream PXRead
library database in miniature. The corpus and every code path are public;
the design decisions below are the ones that carried over verbatim.

## The three-layer model

```
works        the conceptual book            ── like a git repository
editions     a semantic branch of it        ── like a git branch
revisions    one immutable file commit      ── like a git commit
```

- A **Work** owns identity: title, author (a separate `authors` entity —
  names live on `display_name`, never denormalized onto the work), optional
  series link, and the `active_edition_id` pointer.
- An **Edition** owns a branch: a user-facing `label`, a `kind`
  (`original` / `rewrite` / `other`), and `head_revision_id`. Content facts —
  file size, word count, format — are *not* on the edition; they live on the
  HEAD revision and move when HEAD moves.
- A **Revision** is immutable. A changed file never mutates a revision row:
  sync appends a new revision with `parent_revision_id` pointing at the old
  HEAD, then moves `head_revision_id`. `file_hash` doubles as the storage
  object name (`storage/{file_hash}.txt`), so content addressing makes the
  store self-deduplicating.

Foreign keys deliberately skip the `works → editions → revisions` cycle:
`works.active_edition_id` and `editions.head_revision_id` are plain integers,
mirroring the upstream choice to let the service layer own that CAS.

One truth per fact: a normalized reader text is hashed once into
`reader_text_hash`; sync compares it whenever `file_hash` differs, so
byte-only drift (CRLF/LF, a UTF-8 BOM, trailing whitespace) doesn't mint new
revisions;
a human-edited field is recorded once in `locked_fields` (JSON array) so
automation can ask "is this field locked" instead of duplicating lock flags.

## Derived data is satellite data — always rebuildable

Nothing a reader sees is irreplaceable except the revision chain itself.

| Satellite | Rebuilt from | Trigger |
|---|---|---|
| `chapter_segmentations` + `chapters` | revision text | HEAD move; old segmentations stay inactive, not deleted |
| `chunks` + `chunks_fts` (FTS5) | revision text | HEAD move; ~4 kB paragraph-aligned chunks |
| `vectors/*.pxvec` | names/descriptors of live rows | sync finish; rows keep vectors when `text_hash` matches |
| `tags` embeddings | `tags.name` | same |

This is why the vector store is a *file beside the database*, not a table:
dropping `vectors/` costs one sync to rebuild, and the file can be shipped or
regenerated independently of the DB.

## Incremental sync (`sync.py`)

```
manifest.json + corpus/*.txt
        │
        ▼  sha256(file bytes)  ── same as HEAD file_hash?        → "unchanged"
        │  sha256(reader text) ── same as HEAD reader_text_hash? → "unchanged"
   external_id match?
        │ new        │ changed            │ missing from manifest
        ▼            ▼                    ▼
  work+edition   new revision,        archive work
  +revision #1   HEAD pointer CAS,    (never delete)
                 rebuild satellites
        │
        ▼
sync_runs + sync_run_items      every run is auditable after the fact
vectors rebuild (incremental)   text_hash diff ⇒ only changed rows re-embed
```

Outcomes (`added`/`changed`/`unchanged`/`removed`/`failed`) are written per
item into `sync_run_items`; the parent `sync_runs` row aggregates counters.
Each entry runs inside its own SQLite savepoint: an entry that raises (missing
file, not UTF-8, …) is rolled back completely — no work, edition or revision
without content survives — and recorded as `failed` with the error in
`detail`. The other entries still commit, the counters match the committed
rows, and the run ends with `status = 'failed'`. An error outside the
per-entry loop rolls back the whole pass and leaves a `failed` run with zero
counters plus one `*` item carrying the error.
Upstream, the same ledger pattern (`background_job_runs` +
`background_job_run_items`) records every batch mutation.

## Dual retrieval, two versions side by side

| | FTS path | Vector path |
|---|---|---|
| store | `chunks_fts` (SQLite FTS5, porter tokenizer) inside the DB | `titles.pxvec` / `tags.pxvec` outside the DB |
| query | `MATCH` + bm25 rank + `snippet()` | embed query → centered index → z-thresholded neighbors |
| strength | exact term, position, phrase | synonyms/themes, "books like this" |
| failure mode | empty result | missing file or dead embedding service ⇒ `degraded: true`, app keeps serving literal search |

### `.pxvec` file format (`pxread-vectors/1`, little-endian)

```
"PXVEC1\n" │ u32 header_len │ header JSON │ float32 × count × dim
```

Header: `format`, `kind` (`tags`/`titles`), `model`, `dim`, `prefix`,
`generated_at`, `count`, `entries[] = {id, name, text_hash}`.
Writes go through a `*.tmp` file + `os.replace` — readers never see a
half-written index. Model name is part of the file: switch embedders and the
whole set rebuilds instead of silently mixing spaces.

### Centered cosine + z-score threshold

Short-text embeddings share a dominant direction: raw cosine between two
unrelated names can reach ~0.8, sometimes *above* genuinely related pairs.
The index subtracts the corpus mean vector once at load, then scores each
query against the centered rows. The acceptance threshold is expressed in
standard scores (`z`) of *that query's* own score distribution, so "show
neighbors" means "outliers for this query", not one absolute cosine for all.

### Embeddings are pluggable

- `HashingEmbedder` (default): signed feature hashing over word uni/bigrams —
  deterministic, offline, zero secrets. A lexical stand-in that exercises the
  real pipeline end to end.
- `RemoteEmbedder`: OpenAI-compatible endpoint, batches of 4 — the same
  contract the upstream deployment's embedding service speaks.
  `PXREAD_PUBLIC_EMBEDDING_URL` swaps it in; the stored `model` field makes
  mixed-space accidents impossible.

## Known deltas vs upstream (deliberate)

- FTS5 on body text is *added* here: upstream indexes only names in memory
  (CJK titles defeat trigram FTS anyway) and deferred body FTS; an English
  classics corpus makes FTS5 a clean demo of the second retrieval version.
- Upstream's SQLAlchemy models, EPUB pipeline, reader UI, auth, private
  profiles and sync-to-NAS paths are out of scope by design.
- The built-in embedder is honest about being lexical; upstream uses a real
  embedding model — swap via env var and the architecture is unchanged.
