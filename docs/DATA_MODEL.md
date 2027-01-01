# Data Model

All contracts are defined in `rca/contracts/`.

---

## ID scheme

Source: `rca/contracts/ids.py`

### Patterns

| Type | Pattern | Example |
|---|---|---|
| Source node | `src:<namespace>/<slug>` | `src:pdf/jampacker_an_efficient_and_reliable_robotic_bin_packing_system_for_cuboid_objects` |
| Chunk node | `chk:<namespace>/<slug>:<NNNN>` | `chk:pdf/jampacker_an_efficient_and_reliable_robotic_bin_packing_system_for_cuboid_objects:0034` |

- `namespace` — typically `pdf` for ingested documents, `papers` for manually registered entries
- `slug` — lowercase; underscores in the original filename are preserved; spaces and other non-alphanumeric characters (except `.`, `-`, `_`, `/`) are replaced with hyphens
- `NNNN` — 4-digit zero-padded chunk index within the source document

A chunk ID is a position, not an identity: when a file is read again, `NNNN` names whatever text now sits at that position, so an ID kept from an old answer can name other text. Answers therefore keep each cited passage's text and its SHA-256 with the citation, and `POST /passages/check` compares that hash with the library's current text (step 29).

### Helper functions

```python
from rca.contracts.ids import make_source_id, make_chunk_id

source_id = make_source_id("pdf", "my_paper")
# → "src:pdf/my_paper"

chunk_id = make_chunk_id(source_id, 3)
# → "chk:pdf/my_paper:0003"
```

The ingest layer strips file extensions before calling `make_source_id`, so `"my_paper.pdf"` is passed as `"my_paper"`. Passing a name with an extension (e.g. `"my_paper.pdf"`) would produce `src:pdf/my_paper.pdf` — the `.` is a valid slug character and is not stripped automatically.

The part after `src:` is at most 128 characters. A longer name keeps its start and ends in `-` plus the first 8 hex digits of the SHA-256 of the whole normalised name, so it stays unique and stable; names that fit are never changed.

Validation regexes (`SOURCE_ID_PATTERN`, `CHUNK_ID_PATTERN`) are defined in `ids.py` and used by the ingestion and retrieval layers to reject malformed IDs at the boundary.

---

## Node kinds

Source: `rca/contracts/nodes.py` — `NodeKind` enum

| Kind | Description |
|---|---|
| `source` | Top-level document (PDF, note, or other ingested file) |
| `chunk` | Text segment extracted from a source document |
| `note` | Manually authored note or annotation |
| `paper` | Research paper entry (used for PDF-ingested sources post-ingest) |
| `experiment` | Recorded experiment or run result |
| `digest` | Generated summary or digest document |

In practice, PDF ingest materializes `paper` source nodes plus `chunk` nodes most heavily, while note and experiment ingest paths already use the `note` and `experiment` kinds. `digest` remains reserved for future summarization features.

### Node fields

```python
class Node(BaseModel):
    id: str           # unique node ID (src: or chk: scheme)
    kind: NodeKind    # one of the kinds above
    title: str        # human-readable label
    text: str | None  # full extracted text for source nodes; chunk text for chunk nodes
    metadata: dict    # arbitrary key-value pairs (authors, year, venue, etc.)
    created_at: str   # ISO 8601 timestamp
```

Chunk metadata: `source_id`, `chunk_index`, `kind`, `revision_id` (the revision the chunk was written by), and for PDFs read since step 29 `page_start` and `page_end` (1-based, inclusive), set only when the extractor's pages join exactly to the text.

---

## Edge kinds

Source: `rca/contracts/nodes.py` — `EdgeKind` enum

| Kind | Direction | Description |
|---|---|---|
| `contains` | source → chunk | A source document contains a chunk |
| `derived_from` | chunk → source | A chunk was derived from a source |
| `references` | paper → paper | A paper references another paper |
| `cites` | chunk → chunk | A chunk cites content from another chunk |
| `related_to` | any → any | General semantic relation used for graph expansion |
| `produced_by` | experiment/digest → source | An output was produced from a source |

The `contains` edges are created at ingest time for every chunk. `derived_from`, `references`, `cites`, `related_to`, and `produced_by` are available in the contract but are not emitted by the current ingest flow. The parent-expansion relation is `contains`, and `RetrieveFlow._expand_to_sources()` now filters to that edge kind explicitly.

### Edge fields

```python
class Edge(BaseModel):
    source: str     # source node ID
    target: str     # target node ID
    kind: EdgeKind  # one of the kinds above
    weight: float   # relevance weight (default 1.0)
```

---

## Storage layout

```
.rca/
├── graph.sqlite3       # GraphStore: nodes, edges, metadata
├── vectors/            # VectorStore: ChromaDB persistent embeddings
├── telemetry.jsonl     # Telemetry log
└── experiments.sqlite3 # Runs recorded before step 68; kept and backed up, no longer read
```

### SQLite schema (graph.sqlite3)

Four tables plus indices:

```sql
CREATE TABLE nodes (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    text        TEXT,
    metadata    TEXT NOT NULL DEFAULT '{}',   -- JSON stored as TEXT
    created_at  TEXT NOT NULL
);

CREATE TABLE edges (
    source      TEXT NOT NULL,
    target      TEXT NOT NULL,
    kind        TEXT NOT NULL,
    weight      REAL NOT NULL DEFAULT 1.0,
    metadata    TEXT NOT NULL DEFAULT '{}',   -- JSON stored as TEXT
    created_at  TEXT NOT NULL,
    PRIMARY KEY (source, target, kind)
);

CREATE TABLE source_revisions (              -- append-only revision history
    revision_id     TEXT PRIMARY KEY,
    source_id       TEXT NOT NULL,           -- stable logical src: ID
    revision_number INTEGER NOT NULL,
    ingest_status   TEXT NOT NULL,           -- created | updated | unchanged
    path            TEXT NOT NULL,
    ingest_name     TEXT NOT NULL,           -- normalized file name
    title           TEXT NOT NULL,
    file_sha256     TEXT,
    content_sha256  TEXT NOT NULL,           -- hash of normalized extracted text (PDF: before table headers are rebuilt; after, in rows from step 41t)
    metadata        TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    UNIQUE (source_id, revision_number)
);

CREATE TABLE paper_work (                    -- what the user keeps about a paper (step 66)
    source_id       TEXT PRIMARY KEY,        -- no row: nothing kept
    reading_status  TEXT NOT NULL DEFAULT '', -- '' or labels.id (to_read, reading, read, or the user's own)
    notes           TEXT NOT NULL DEFAULT '',
    summary         TEXT,                    -- JSON: fields with their statements and cited passages, model, created_at
    notes_at        TEXT,                    -- when the notes were last saved; empty for those from before step 72a
    reference       TEXT                     -- JSON: type, title, authors, year, venue, ... and key (step 74a, rca/contracts/reference.py); null when nothing is known
);

CREATE TABLE highlights (                    -- words the user marked in a paper (step 66a-2)
    id              TEXT PRIMARY KEY,
    source_id       TEXT NOT NULL,           -- indexed
    kind            TEXT NOT NULL,           -- labels.id (important, method, result, limitation, or the user's own)
    note            TEXT NOT NULL DEFAULT '',
    text            TEXT NOT NULL,           -- the words, as the PDF had them
    text_before     TEXT NOT NULL,           -- up to 30 words before, and after: they tell it from the same words elsewhere
    text_after      TEXT NOT NULL,
    alike           INTEGER NOT NULL,        -- how many places looked like this one then
    version         TEXT NOT NULL,           -- hash of the words of all pages then
    first_page      INTEGER NOT NULL,        -- the place then: page from 1, word of it from 0; never changed
    first_word      INTEGER NOT NULL,
    last_page       INTEGER NOT NULL,
    last_word       INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE entries (                       -- what is kept and is not about one paper: saved answers (step 72a); questions, ideas, decisions (72b)
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,           -- answer | question | idea | decision
    title           TEXT NOT NULL,           -- the question; of the others, the one line that says it
    about           TEXT NOT NULL DEFAULT '', -- the words of a paper that were selected for the question
    text            TEXT NOT NULL,           -- the answer without its citation markers, to be searched; of the others, the details
    sources         TEXT NOT NULL,           -- JSON: [{id, title}] of what it cites, as they were
    body            TEXT NOT NULL,           -- JSON: {question, answer}, the messages as the app had them
    origin          TEXT UNIQUE,             -- JSON: [conversation, message]; saving it twice keeps one
    created_at      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT '', -- open | done | dropped; empty for answers
    updated_at      TEXT                     -- when title or text was last changed; a save says which it read
    label           TEXT NOT NULL DEFAULT '' -- labels.id: which status; `status` is what it means. Empty (before step 66a-3): the one whose id is `status`
);

CREATE TABLE note_versions (                 -- texts a note had before (step 72d); 
CREATE TABLE note_help (                     -- what the model said of a note (step 72e); goes with the note
    source_id   TEXT NOT NULL,
    what        TEXT NOT NULL,               -- 'lines' or 'order'
    body        TEXT NOT NULL,               -- JSON: NoteLines or OrderedNote of rca/flows/note_help_flow.py
    text_sha256 TEXT NOT NULL,               -- of the text it is about: another one says "changed since"
    PRIMARY KEY (source_id, what)
);
a trigger removes them with the note
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id       TEXT NOT NULL,
    text            TEXT NOT NULL,
    at              TEXT NOT NULL,           -- when that text was saved
    kept_at         TEXT NOT NULL            -- when it was replaced
);

CREATE TABLE labels (                        -- the names to choose from, which the user can change (step 66a-3)
    list            TEXT NOT NULL,           -- highlight | reading | question | idea | decision | template
    id              TEXT NOT NULL,
    name            TEXT NOT NULL,
    colour          TEXT NOT NULL DEFAULT '', -- of a highlight category: orange | purple | green | pink | teal | indigo | brown | grey
    means           TEXT NOT NULL DEFAULT '', -- of a question, idea or decision: open | done | dropped
    place           INTEGER NOT NULL,        -- the user's order
    is_removed      INTEGER NOT NULL DEFAULT 0, -- the row stays, else the ones RCA comes with would be added again
    text            TEXT NOT NULL DEFAULT '', -- of a template for notes (step 72d)
    PRIMARY KEY (list, id)
);

CREATE TABLE looks (                         -- what was added after an open question, and searched for an answer to it (step 72b)
    entry           TEXT NOT NULL,           -- entries.id
    source_id       TEXT NOT NULL,           -- nodes.id
    at              TEXT NOT NULL,           -- when that was added; a note or an experiment: its last version
    score           REAL,                    -- how well it may answer; empty: it does not, or "Not now"
    PRIMARY KEY (entry, source_id)
);

CREATE TABLE links (                         -- what a question, idea or decision rests on (step 72b)
    entry           TEXT NOT NULL,           -- entries.id
    item            TEXT NOT NULL,           -- as in tags, or "source:" and the id of a paper or an experiment
    seen            TEXT NOT NULL,           -- JSON: what it was when it was linked, shown when it is gone
    created_at      TEXT NOT NULL,
    PRIMARY KEY (entry, item)
);                                           -- deleted with the entry, not with what it points at

CREATE TABLE sections (                      -- an outline is a tree of these, itself the one without a parent (step 72c)
    id              TEXT PRIMARY KEY,        -- made by the app, so that sending it twice is one section
    parent          TEXT,                    -- sections.id
    title           TEXT NOT NULL,
    text            TEXT NOT NULL DEFAULT '', -- what it is to say, Markdown
    place           INTEGER NOT NULL,        -- its order among those with the same parent
    created_at      TEXT NOT NULL
);

CREATE TABLE happened (                      -- what was done and when, of what keeps only its last date or none (step 73); written by triggers, so by an earlier RCA too
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item            TEXT NOT NULL,           -- "entry:" | "source:" (a paper) | "note:" (the notes on it) | "highlight:" (the note on it) | "section:", and its ID; its rows go with it, those of a section to the one it was in
    what            TEXT NOT NULL,           -- made | changed, notes, placed (each once in five minutes) | status
    list            TEXT NOT NULL,           -- of a status, as the next three: as labels.list
    before          TEXT NOT NULL,           -- labels.id; empty: made with a status, or the paper had none
    label           TEXT NOT NULL,           -- labels.id; empty: the paper has none now
    status          TEXT NOT NULL,           -- what it means (open, done, dropped); empty of a paper
    at              TEXT NOT NULL            -- UTC
);

CREATE TABLE placed (                        -- what stands in a section (step 72c)
    section         TEXT NOT NULL,           -- sections.id
    item            TEXT NOT NULL,           -- as in links; nothing is copied
    seen            TEXT NOT NULL,           -- JSON: what it is; its last words are written here when it is removed (by triggers; of an entry by `remove_entry`)
    place           INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (section, item)
);                                           -- deleted with the section, not with what it points at

CREATE TABLE tags (                          -- in the notebook (step 72a)
    item            TEXT NOT NULL,           -- "highlight:" | "note:" (on a paper) | "file:" (a note) | "answer:" | "entry:", and its id
    key             TEXT NOT NULL,           -- the tag without capitals and accents
    tag             TEXT NOT NULL,
    PRIMARY KEY (item, key)
);                                           -- triggers on the four tables delete the tags of what is deleted, and of notes that are emptied

CREATE INDEX idx_nodes_kind    ON nodes(kind);
CREATE INDEX idx_edges_source  ON edges(source);
CREATE INDEX idx_edges_target  ON edges(target);

CREATE VIRTUAL TABLE nodes_fts USING fts5(
    title,
    text,
    content='nodes',
    content_rowid='rowid',
    tokenize = "unicode61 tokenchars '._-+'"
);

CREATE TRIGGER nodes_ai AFTER INSERT ON nodes ...;
CREATE TRIGGER nodes_ad AFTER DELETE ON nodes ...;
CREATE TRIGGER nodes_au AFTER UPDATE ON nodes ...;
```

`paper_work` and `highlights` stand apart from `nodes`, whose rows every new version of a paper rewrites; removing the paper deletes its rows.

`source_revisions` is additive: existing `nodes`/`edges` are untouched, and it is indexed on `source_id`, `file_sha256`, `content_sha256`, `ingest_name`, and `path` for identity resolution during re-ingest. Source nodes carry `latest_path` and `content_sha256` in metadata.

The production lexical path now uses the FTS5 virtual table (`nodes_fts`) with BM25 ranking. The original token-wise `LIKE` query across `lower(title)` and `lower(coalesce(text, ''))` is still retained in `GraphStore.search_nodes_like()` for reference and regression testing because it documents the earlier production implementation. `RetrieveFlow` still applies exact word-token reranking on the returned lexical candidates to avoid partial-word false positives.

The three triggers keep `nodes_fts` current on every insert, update and delete. Opening a `GraphStore` rebuilds the index only when the table or a trigger was missing before the schema ran, or when the index no longer holds exactly the nodes' rowids (count, sum and max of `nodes.rowid` against `nodes_fts_docsize.id`, one row per indexed document): a damaged index, or a database restored from a dump, which numbers the nodes again; an unconditional rebuild took 6.8 s at 2,492 papers on every open (step 30).

---

## Normalization

`normalize_identifier(name)` in `ids.py` produces consistent slugs from arbitrary filenames or titles:

- Lowercased
- Spaces → hyphen (`-`)
- Non-alphanumeric characters (except `.`, `-`, `_`, `/`) → hyphen
- Multiple consecutive separators collapsed to single hyphen
- Leading and trailing separators stripped

Underscores in the original input are preserved as-is (they are valid slug characters). This is why PDF filenames like `stable_bin_packing_of_non-convex...` retain their underscores while any spaces in a title would become hyphens.
