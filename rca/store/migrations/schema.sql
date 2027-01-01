CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT,
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS edges (
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    kind TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (source, target, kind)
);

CREATE TABLE IF NOT EXISTS source_revisions (
    revision_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    revision_number INTEGER NOT NULL,
    ingest_status TEXT NOT NULL,
    path TEXT NOT NULL,
    ingest_name TEXT NOT NULL,
    title TEXT NOT NULL,
    file_sha256 TEXT,
    content_sha256 TEXT NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE (source_id, revision_number)
);

-- What the user keeps about a paper, and the summary they asked for (step 66). Not in `nodes`:
-- reading the file again writes that row anew.
CREATE TABLE IF NOT EXISTS paper_work (
    source_id TEXT PRIMARY KEY,
    reading_status TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    summary TEXT,
    notes_at TEXT, -- added in step 72a; empty for notes written before
    reference TEXT -- added in step 74a: authors, year and the like, as JSON (rca/contracts/reference.py)
);

-- Words the user marked in a paper (step 66a-2). The place is the one they were marked at, and is
-- never changed: where they are now is worked out from the words (rca/extractors/marks.py).
CREATE TABLE IF NOT EXISTS highlights (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    text_before TEXT NOT NULL,
    text_after TEXT NOT NULL,
    alike INTEGER NOT NULL,
    version TEXT NOT NULL,
    first_page INTEGER NOT NULL,
    first_word INTEGER NOT NULL,
    last_page INTEGER NOT NULL,
    last_word INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- The names the user can choose from and change (step 66a-3): highlight categories, reading
-- statuses, and the statuses of each kind of entry. What has one holds its ID. `means`: of an
-- entry, what the status counts as. One that is removed keeps its row, else the ones RCA comes
-- with would be added again (rca/store/labels.py).
CREATE TABLE IF NOT EXISTS labels (
    list TEXT NOT NULL,
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    colour TEXT NOT NULL DEFAULT '',
    means TEXT NOT NULL DEFAULT '',
    place INTEGER NOT NULL,
    is_removed INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT '', -- of a template for notes (step 72d)
    PRIMARY KEY (list, id)
);

-- Texts a note had before (step 72d). `at`: when that text was saved; `kept_at`: when it was replaced.
CREATE TABLE IF NOT EXISTS note_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    text TEXT NOT NULL,
    at TEXT NOT NULL,
    kept_at TEXT NOT NULL
);

-- What the model said of a note when it was asked to (step 72e): "lines", the kind of each, or
-- "order", its pieces under topics. RCA's work and not the user's words, so nothing searches it.
CREATE TABLE IF NOT EXISTS note_help (
    source_id TEXT NOT NULL,
    what TEXT NOT NULL,
    body TEXT NOT NULL,
    text_sha256 TEXT NOT NULL, -- of the text it is about
    PRIMARY KEY (source_id, what)
);

-- What was asked and answered. Of a deleted conversation only the row stays, without its words.
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    about TEXT NOT NULL,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deletion TEXT,
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    place INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    id TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE (conversation_id, id)
);

-- What the user keeps that is not about one paper: saved answers, each a copy that stays when its
-- conversation or its papers go (step 72a), and questions, ideas and decisions (step 72b).
-- `origin`: where it was saved from. `updated_at`: when the words were last changed.
CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    about TEXT NOT NULL DEFAULT '', -- the words of a paper that a question was about
    text TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',
    body TEXT NOT NULL,
    origin TEXT UNIQUE,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '', -- added in step 72b, with the next
    updated_at TEXT,
    label TEXT NOT NULL DEFAULT '' -- added in step 66a-3: which status; `status` is what it means
);

-- What a question, idea or decision rests on. `item`: as in `tags`, or "source:" (a paper or an
-- experiment). `seen`: what it was when it was linked, for when it is gone.
CREATE TABLE IF NOT EXISTS links (
    entry TEXT NOT NULL,
    item TEXT NOT NULL,
    seen TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (entry, item)
);

-- An outline (step 72c) is a tree of sections, itself the one without a parent. `text`: what the
-- section is to say. `place`: its order among those with the same parent.
CREATE TABLE IF NOT EXISTS sections (
    id TEXT PRIMARY KEY,
    parent TEXT,
    title TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    place INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

-- What stands in a section. `item`: as in `links`. `seen`: what it was when it was put there; the
-- triggers below write into it what it was at the end, when it is removed.
CREATE TABLE IF NOT EXISTS placed (
    section TEXT NOT NULL,
    item TEXT NOT NULL,
    seen TEXT NOT NULL,
    place INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (section, item)
);

-- What was added after an open question was asked, and searched for an answer to it. `at`: when
-- that was added. `score`: how well it may answer; empty when it does not, or was turned down.
CREATE TABLE IF NOT EXISTS looks (
    entry TEXT NOT NULL,
    source_id TEXT NOT NULL,
    at TEXT NOT NULL,
    score REAL,
    PRIMARY KEY (entry, source_id)
);

-- What was done and when, of things that keep only their last date or none (step 73). Triggers write
-- it, so an earlier RCA does too. `item`: "entry:", "source:" (a paper), "note:" (the notes on it),
-- "highlight:" (the note on it) or "section:". `what`: "made", "changed", "notes", "placed" or "status". Only of a status: `list`,
-- `before` and `label` as in `labels`, and `status`, what it means, empty for a paper.
CREATE TABLE IF NOT EXISTS happened (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item TEXT NOT NULL,
    what TEXT NOT NULL,
    list TEXT NOT NULL DEFAULT '',
    before TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00')
);
CREATE INDEX IF NOT EXISTS idx_happened_item ON happened(item, what, at);

-- `item`: "highlight:", "note:" (on a paper), "file:" (a note added as a file), "answer:" or
-- "entry:" (a question, idea or decision), and its ID. `key`: the tag without capitals and accents.
CREATE TABLE IF NOT EXISTS tags (
    item TEXT NOT NULL,
    key TEXT NOT NULL,
    tag TEXT NOT NULL,
    PRIMARY KEY (item, key)
);

-- Tags go with what they are on, whoever removes it.
CREATE TRIGGER IF NOT EXISTS highlights_tags AFTER DELETE ON highlights BEGIN
    DELETE FROM tags WHERE item = 'highlight:' || old.id;
END;
CREATE TRIGGER IF NOT EXISTS paper_work_tags AFTER DELETE ON paper_work BEGIN
    DELETE FROM tags WHERE item = 'note:' || old.source_id;
END;
-- Notes that are emptied are gone; what is written there later is something else.
CREATE TRIGGER IF NOT EXISTS paper_work_emptied AFTER UPDATE OF notes ON paper_work
WHEN trim(new.notes, char(9, 10, 11, 12, 13, 32)) = '' BEGIN
    DELETE FROM tags WHERE item = 'note:' || new.source_id;
END;
CREATE TRIGGER IF NOT EXISTS entries_tags AFTER DELETE ON entries BEGIN
    DELETE FROM tags WHERE item = 'answer:' || old.id;
END;
CREATE TRIGGER IF NOT EXISTS entries_links AFTER DELETE ON entries BEGIN
    DELETE FROM tags WHERE item = 'entry:' || old.id;
    DELETE FROM links WHERE entry = old.id;
END;
CREATE TRIGGER IF NOT EXISTS entries_looks AFTER DELETE ON entries BEGIN
    DELETE FROM looks WHERE entry = old.id;
END;
CREATE TRIGGER IF NOT EXISTS sections_placed AFTER DELETE ON sections BEGIN
    DELETE FROM placed WHERE section = old.id;
END;
-- A text is saved while it is typed: one row for five minutes is enough, and no midnight anywhere is
-- within them. It has the last time.
CREATE TRIGGER IF NOT EXISTS happened_once BEFORE INSERT ON happened
WHEN new.what IN ('changed', 'notes', 'placed') AND EXISTS (
    SELECT 1 FROM happened WHERE item = new.item AND what = new.what AND at <= new.at
    AND at >= substr(new.at, 1, 14) || printf('%02d', substr(new.at, 15, 2) / 5 * 5)
) BEGIN
    UPDATE happened SET at = new.at WHERE item = new.item AND what = new.what AND at <= new.at
        AND at >= substr(new.at, 1, 14) || printf('%02d', substr(new.at, 15, 2) / 5 * 5);
    SELECT RAISE(IGNORE);
END;
CREATE TRIGGER IF NOT EXISTS entries_made AFTER INSERT ON entries WHEN new.kind <> 'answer' BEGIN
    INSERT INTO happened (item, what) VALUES ('entry:' || new.id, 'made');
    INSERT INTO happened (item, what, list, label, status)
    SELECT 'entry:' || new.id, 'status', new.kind, coalesce(nullif(new.label, ''), new.status),
        new.status
    WHERE new.status <> 'open';
END;
CREATE TRIGGER IF NOT EXISTS entries_changed AFTER UPDATE OF title, text ON entries
WHEN new.kind <> 'answer' AND (new.title <> old.title OR new.text <> old.text) BEGIN
    INSERT INTO happened (item, what) VALUES ('entry:' || new.id, 'changed');
END;
-- Another kind has other labels: that alone changes no status.
CREATE TRIGGER IF NOT EXISTS entries_status AFTER UPDATE ON entries
WHEN new.kind <> 'answer' AND (new.status <> old.status OR (new.kind = old.kind
    AND coalesce(nullif(new.label, ''), new.status) <> coalesce(nullif(old.label, ''), old.status)))
BEGIN
    INSERT INTO happened (item, what, list, before, label, status)
    VALUES ('entry:' || new.id, 'status', new.kind, coalesce(nullif(old.label, ''), old.status),
        coalesce(nullif(new.label, ''), new.status), new.status);
END;
CREATE TRIGGER IF NOT EXISTS paper_work_made AFTER INSERT ON paper_work BEGIN
    INSERT INTO happened (item, what, list, label)
    SELECT 'source:' || new.source_id, 'status', 'reading', new.reading_status
    WHERE new.reading_status <> '';
    INSERT INTO happened (item, what)
    SELECT 'note:' || new.source_id, 'notes' WHERE new.notes <> '';
END;
CREATE TRIGGER IF NOT EXISTS paper_work_status AFTER UPDATE OF reading_status ON paper_work
WHEN new.reading_status <> old.reading_status BEGIN
    INSERT INTO happened (item, what, list, before, label)
    VALUES ('source:' || new.source_id, 'status', 'reading', old.reading_status,
        new.reading_status);
END;
CREATE TRIGGER IF NOT EXISTS paper_work_notes AFTER UPDATE OF notes ON paper_work
WHEN new.notes <> old.notes BEGIN
    INSERT INTO happened (item, what) VALUES ('note:' || new.source_id, 'notes');
END;
-- A note on a highlight is one on its paper; it goes with the highlight.
CREATE TRIGGER IF NOT EXISTS highlights_notes AFTER UPDATE OF note ON highlights
WHEN new.note <> old.note BEGIN
    INSERT INTO happened (item, what) VALUES ('highlight:' || new.id, 'notes');
END;
CREATE TRIGGER IF NOT EXISTS sections_made AFTER INSERT ON sections BEGIN
    INSERT INTO happened (item, what)
    VALUES ('section:' || new.id, CASE WHEN new.parent IS NULL THEN 'made' ELSE 'changed' END);
END;
CREATE TRIGGER IF NOT EXISTS sections_changed AFTER UPDATE OF title, text ON sections
WHEN new.title <> old.title OR new.text <> old.text BEGIN
    INSERT INTO happened (item, what) VALUES ('section:' || new.id, 'changed');
END;
CREATE TRIGGER IF NOT EXISTS placed_made AFTER INSERT ON placed BEGIN
    INSERT INTO happened (item, what) VALUES ('section:' || new.section, 'placed');
END;
CREATE TRIGGER IF NOT EXISTS entries_happened AFTER DELETE ON entries BEGIN
    DELETE FROM happened WHERE item = 'entry:' || old.id;
END;
CREATE TRIGGER IF NOT EXISTS paper_work_happened AFTER DELETE ON paper_work BEGIN
    DELETE FROM happened WHERE item IN ('source:' || old.source_id, 'note:' || old.source_id);
END;
CREATE TRIGGER IF NOT EXISTS highlights_happened AFTER DELETE ON highlights BEGIN
    DELETE FROM happened WHERE item = 'highlight:' || old.id;
END;
-- The work in a section was work on its outline, and stays that.
CREATE TRIGGER IF NOT EXISTS sections_happened AFTER DELETE ON sections BEGIN
    UPDATE happened SET item = 'section:' || old.parent WHERE item = 'section:' || old.id
        AND EXISTS (SELECT 1 FROM sections WHERE id = old.parent);
    DELETE FROM happened WHERE item = 'section:' || old.id;
END;
-- What stands in a section keeps the words it had last, whoever removes it. (Of an entry:
-- `Notebook.remove_entry`, because its sources come from what it rests on.)
CREATE TRIGGER IF NOT EXISTS highlights_last BEFORE DELETE ON highlights BEGIN
    UPDATE placed SET seen = json_set(seen, '$.highlight_kind', old.kind)
    WHERE item = 'highlight:' || old.id;
END;
CREATE TRIGGER IF NOT EXISTS paper_work_last BEFORE DELETE ON paper_work
WHEN trim(old.notes, char(9, 10, 11, 12, 13, 32)) <> '' BEGIN
    UPDATE placed SET seen = json_set(seen, '$.text', substr(old.notes, 1, 1000))
    WHERE item = 'note:' || old.source_id;
END;
CREATE TRIGGER IF NOT EXISTS paper_work_emptied_last BEFORE UPDATE OF notes ON paper_work
WHEN trim(new.notes, char(9, 10, 11, 12, 13, 32)) = ''
AND trim(old.notes, char(9, 10, 11, 12, 13, 32)) <> '' BEGIN
    UPDATE placed SET seen = json_set(seen, '$.text', substr(old.notes, 1, 1000))
    WHERE item = 'note:' || old.source_id;
END;
CREATE TRIGGER IF NOT EXISTS nodes_last BEFORE DELETE ON nodes
WHEN old.kind IN ('paper', 'experiment', 'note') BEGIN
    UPDATE placed SET seen = json_set(seen, '$.titles[0]', old.title)
    WHERE item IN ('source:' || old.id, 'file:' || old.id, 'note:' || old.id)
    OR (item LIKE 'highlight:%' AND json_extract(seen, '$.sources[0]') = old.id);
END;
CREATE TRIGGER IF NOT EXISTS notes_tags AFTER DELETE ON nodes WHEN old.kind = 'note' BEGIN
    DELETE FROM tags WHERE item = 'file:' || old.id;
END;

CREATE TRIGGER IF NOT EXISTS notes_versions AFTER DELETE ON nodes WHEN old.kind = 'note' BEGIN
    DELETE FROM note_versions WHERE source_id = old.id;
END;
CREATE TRIGGER IF NOT EXISTS notes_help AFTER DELETE ON nodes WHEN old.kind = 'note' BEGIN
    DELETE FROM note_help WHERE source_id = old.id;
END;

CREATE INDEX IF NOT EXISTS idx_note_versions_source_id ON note_versions(source_id);
CREATE INDEX IF NOT EXISTS idx_links_item ON links(item);
CREATE INDEX IF NOT EXISTS idx_placed_item ON placed(item);
CREATE INDEX IF NOT EXISTS idx_tags_key ON tags(key);
CREATE INDEX IF NOT EXISTS idx_highlights_source_id ON highlights(source_id);
CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target);
CREATE INDEX IF NOT EXISTS idx_source_revisions_source_id ON source_revisions(source_id);
CREATE INDEX IF NOT EXISTS idx_source_revisions_file_sha256 ON source_revisions(file_sha256);
CREATE INDEX IF NOT EXISTS idx_source_revisions_content_sha256 ON source_revisions(content_sha256);
CREATE INDEX IF NOT EXISTS idx_source_revisions_ingest_name ON source_revisions(ingest_name);
CREATE INDEX IF NOT EXISTS idx_source_revisions_path ON source_revisions(path);

CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(
    title,
    text,
    content='nodes',
    content_rowid='rowid',
    tokenize = "unicode61 tokenchars '._-+'"
);

CREATE TRIGGER IF NOT EXISTS nodes_ai AFTER INSERT ON nodes BEGIN
    INSERT INTO nodes_fts(rowid, title, text)
    VALUES (new.rowid, new.title, coalesce(new.text, ''));
END;

CREATE TRIGGER IF NOT EXISTS nodes_ad AFTER DELETE ON nodes BEGIN
    INSERT INTO nodes_fts(nodes_fts, rowid, title, text)
    VALUES ('delete', old.rowid, old.title, coalesce(old.text, ''));
END;

CREATE TRIGGER IF NOT EXISTS nodes_au AFTER UPDATE ON nodes BEGIN
    INSERT INTO nodes_fts(nodes_fts, rowid, title, text)
    VALUES ('delete', old.rowid, old.title, coalesce(old.text, ''));
    INSERT INTO nodes_fts(rowid, title, text)
    VALUES (new.rowid, new.title, coalesce(new.text, ''));
END;
