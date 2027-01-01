"""SQLite-backed graph storage for nodes and edges."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Collection, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from rca.contracts.nodes import Edge, Node
from rca.contracts.reference import Reference, new_key
from rca.contracts.revisions import SourceRevision
from rca.retrieval.terms import is_identifier, query_terms
from rca.store import labels

STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "does",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "what",
    "which",
    "with",
}


class ReferenceChangedError(RuntimeError):
    """The details of a reference were changed elsewhere since they were shown."""


class KeyTakenError(ValueError):
    """Another paper has this citation key."""


class NotesChangedError(RuntimeError):
    """The notes of a paper were changed elsewhere since they were shown."""


def read_experiment_passages(
    connection: sqlite3.Connection,
) -> dict[str, tuple[str, list[tuple[str, str]]]]:
    """Title and passages (ID and text, in order) of every experiment, by its source ID."""
    found: dict[str, tuple[str, list[tuple[str, str]]]] = {}
    for source_id, title, chunk_id, text in connection.execute(
        """
        SELECT n.id, n.title, c.id, c.text
        FROM nodes AS n
        JOIN edges AS e ON e.source = n.id AND e.kind = 'contains'
        JOIN nodes AS c ON c.id = e.target
        WHERE n.kind = 'experiment'
        ORDER BY n.id, c.id
        """
    ):
        found.setdefault(source_id, (title, []))[1].append((chunk_id, text or ""))
    return found


class GraphStore:
    """Persist nodes and edges in a local SQLite database."""

    def __init__(self, db_path: str | Path, schema_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.schema_path = (
            Path(schema_path)
            if schema_path
            else Path(__file__).with_name("migrations") / "schema.sql"
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.create_schema()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    # Not in the tables of a library made by an earlier version.
    _ADDED_COLUMNS = (
        ("paper_work", "notes_at", "TEXT"),  # step 72a
        ("entries", "status", "TEXT NOT NULL DEFAULT ''"),  # step 72b
        ("entries", "updated_at", "TEXT"),
        ("entries", "label", "TEXT NOT NULL DEFAULT ''"),  # step 66a-3
        ("labels", "text", "TEXT NOT NULL DEFAULT ''"),  # step 72d
        ("paper_work", "reference", "TEXT"),  # step 74a
    )
    _FTS_OBJECTS = ("nodes_fts", "nodes_ai", "nodes_ad", "nodes_au")

    def create_schema(self) -> None:
        schema_sql = self.schema_path.read_text(encoding="utf-8")
        with self.connect() as connection:
            present = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE name IN (?, ?, ?, ?)", self._FTS_OBJECTS
                )
            }
            connection.executescript(schema_sql)
            for table, column, as_what in self._ADDED_COLUMNS:
                rows = connection.execute(f"PRAGMA table_info({table})")
                if column in {row["name"] for row in rows}:
                    continue
                try:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {as_what}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc):  # another process added it just now
                        raise
            labels.add_defaults(connection)
            labels.repair(connection)
            self._keep_known_dates(connection)
            # The triggers keep the index current on every write, so a full rebuild (6.8 s at
            # 2,492 papers) is only needed when the table or a trigger was missing, or the index
            # no longer holds exactly the nodes' rowids (damaged, or restored from a dump).
            if present != set(self._FTS_OBJECTS) or not self._fts_index_complete(connection):
                self._sync_fts_index(connection)

    # Of each: its item in `happened`, what it was, when, where that stands, and the row that tells
    # that it is known.
    _KNOWN_DATES = (
        (
            "entry",
            "id",
            "changed",
            "updated_at",
            "entries AS t WHERE updated_at > created_at",
            "made",
        ),
        ("entry", "id", "made", "created_at", "entries AS t WHERE 1", "made"),
        ("note", "source_id", "notes", "notes_at", "paper_work AS t WHERE notes_at <> ''", "notes"),
        ("section", "id", "made", "created_at", "sections AS t WHERE parent IS NULL", "made"),
        ("section", "id", "changed", "created_at", "sections AS t WHERE parent <> ''", "changed"),
        (
            "section",
            "section",
            "placed",
            "created_at",
            "placed AS t WHERE created_at <> ''",
            "placed",
        ),
    )

    def _keep_known_dates(self, connection: sqlite3.Connection) -> None:
        """Of what is older than `happened`, the dates that are known: the next change would write
        over them. Nothing is written, and no lock taken, when all are there."""
        missing = [
            f"SELECT '{kind}:' || t.{own}, '{what}', t.{at} FROM {rows} AND NOT EXISTS "
            f"(SELECT 1 FROM happened WHERE item = '{kind}:' || t.{own} AND what = '{known}')"
            + " AND kind <> 'answer'"
            * (kind == "entry")
            for kind, own, what, at, rows, known in self._KNOWN_DATES
        ]
        if any(connection.execute(f"{query} LIMIT 1").fetchone() for query in missing):
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")  # which waits for another that writes
            for query in missing:
                connection.execute(f"INSERT INTO happened (item, what, at) {query}")

    def upsert_node(self, node: Node) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO nodes (id, kind, title, text, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    kind = excluded.kind,
                    title = excluded.title,
                    text = excluded.text,
                    metadata = excluded.metadata
                """,
                (
                    node.id,
                    node.kind.value,
                    node.title,
                    node.text,
                    json.dumps(node.metadata, sort_keys=True),
                    node.created_at.isoformat(),
                ),
            )

    def upsert_edge(self, edge: Edge) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO edges (source, target, kind, weight, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, target, kind) DO UPDATE SET
                    weight = excluded.weight,
                    metadata = excluded.metadata
                """,
                (
                    edge.source,
                    edge.target,
                    edge.kind.value,
                    edge.weight,
                    json.dumps(edge.metadata, sort_keys=True),
                    edge.created_at.isoformat(),
                ),
            )

    def get_node(self, node_id: str) -> Node | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT id, kind, title, text, metadata, created_at FROM nodes WHERE id = ?",
                (node_id,),
            ).fetchone()
        if row is None:
            return None
        return Node.model_validate(
            {
                "id": row["id"],
                "kind": row["kind"],
                "title": row["title"],
                "text": row["text"],
                "metadata": json.loads(row["metadata"]),
                "created_at": row["created_at"],
            }
        )

    def source_is_incomplete(self, source_id: str) -> bool:
        """The source names a revision that was never committed: an ingest wrote the graph and
        then failed before its revision row (the commit record, see IngestFlow.ingest_path).
        Sources from before revision tracking name none and are not flagged."""
        node = self.get_node(source_id)
        revision_id = node.metadata.get("current_revision_id") if node else None
        if not revision_id:
            return False
        with self.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM source_revisions WHERE revision_id = ?", (revision_id,)
            ).fetchone()
        return row is None

    def set_metadata_field(self, node_id: str, key: str, value: Any) -> None:
        """Set one metadata key in a single statement, so a concurrent write to the node's
        other keys (an ingest) is not overwritten with stale values."""
        with self.connect() as connection:
            connection.execute(
                "UPDATE nodes SET metadata = json_set(metadata, ?, json(?)) WHERE id = ?",
                (f"$.{key}", json.dumps(value), node_id),
            )

    def find_source_by_file_hash(self, file_sha256: str) -> Node | None:
        """The source whose current file has this SHA-256, committed or not."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT id FROM nodes
                WHERE (kind < 'chunk' OR kind > 'chunk')  -- not a chunk, via idx_nodes_kind
                    AND json_extract(metadata, '$.file_sha256') = ?
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (file_sha256,),
            ).fetchone()
        return self.get_node(row["id"]) if row else None

    @staticmethod
    def _row_to_revision(row: sqlite3.Row | None) -> SourceRevision | None:
        if row is None:
            return None
        return SourceRevision.model_validate(
            {
                "revision_id": row["revision_id"],
                "source_id": row["source_id"],
                "revision_number": row["revision_number"],
                "ingest_status": row["ingest_status"],
                "path": row["path"],
                "ingest_name": row["ingest_name"],
                "title": row["title"],
                "file_sha256": row["file_sha256"],
                "content_sha256": row["content_sha256"],
                "metadata": json.loads(row["metadata"]),
                "created_at": row["created_at"],
            }
        )

    def list_edges(self, node_id: str) -> list[Edge]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT source, target, kind, weight, metadata, created_at
                FROM edges
                WHERE source = ? OR target = ?
                ORDER BY created_at ASC
                """,
                (node_id, node_id),
            ).fetchall()
        return [
            Edge.model_validate(
                {
                    "source": row["source"],
                    "target": row["target"],
                    "kind": row["kind"],
                    "weight": row["weight"],
                    "metadata": json.loads(row["metadata"]),
                    "created_at": row["created_at"],
                }
            )
            for row in rows
        ]

    def next_revision_number(self, source_id: str) -> int:
        with self.connect() as connection:
            value = connection.execute(
                "SELECT coalesce(MAX(revision_number), 0) + 1 FROM source_revisions WHERE source_id = ?",
                (source_id,),
            ).fetchone()[0]
        return int(value)

    def insert_source_revision(self, revision: SourceRevision) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO source_revisions (
                    revision_id,
                    source_id,
                    revision_number,
                    ingest_status,
                    path,
                    ingest_name,
                    title,
                    file_sha256,
                    content_sha256,
                    metadata,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    revision.revision_id,
                    revision.source_id,
                    revision.revision_number,
                    revision.ingest_status.value,
                    revision.path,
                    revision.ingest_name,
                    revision.title,
                    revision.file_sha256,
                    revision.content_sha256,
                    json.dumps(revision.metadata, sort_keys=True),
                    revision.created_at.isoformat(),
                ),
            )

    def list_source_revisions(self, source_id: str) -> list[SourceRevision]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    revision_id,
                    source_id,
                    revision_number,
                    ingest_status,
                    path,
                    ingest_name,
                    title,
                    file_sha256,
                    content_sha256,
                    metadata,
                    created_at
                FROM source_revisions
                WHERE source_id = ?
                ORDER BY revision_number ASC
                """,
                (source_id,),
            ).fetchall()
        return [revision for row in rows if (revision := self._row_to_revision(row)) is not None]

    def find_latest_revision_for_source(self, source_id: str) -> SourceRevision | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    revision_id,
                    source_id,
                    revision_number,
                    ingest_status,
                    path,
                    ingest_name,
                    title,
                    file_sha256,
                    content_sha256,
                    metadata,
                    created_at
                FROM source_revisions
                WHERE source_id = ?
                ORDER BY revision_number DESC
                LIMIT 1
                """,
                (source_id,),
            ).fetchone()
        return self._row_to_revision(row)

    def list_files(self) -> list[tuple[str, str, str | None]]:
        """Every file read: its source, its path, and the hash of what was last read there."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT source_id, path, file_sha256, max(revision_number)"
                " FROM source_revisions GROUP BY source_id, path"
            ).fetchall()
        return [(row["source_id"], row["path"], row["file_sha256"]) for row in rows]

    def move_file(self, source_id: str, old: str, new: str) -> None:
        """The file a source was read from is now at another path."""
        with self.connect() as connection:
            connection.execute(
                "UPDATE source_revisions SET path = ? WHERE source_id = ? AND path = ?",
                (new, source_id, old),
            )
            for name in ("$.path", "$.latest_path"):
                connection.execute(
                    "UPDATE nodes SET metadata = json_set(metadata, ?, ?)"
                    " WHERE id = ? AND json_extract(metadata, ?) = ?",
                    (name, new, source_id, name, old),
                )

    def find_revision_by_file_hash(
        self,
        file_sha256: str | None,
        kind: str | None = None,
        accept: Callable[[SourceRevision], bool] = lambda _revision: True,
    ) -> SourceRevision | None:
        """The latest revision with these bytes that `accept` takes; several sources can hold them."""
        if not file_sha256:
            return None
        return next(filter(accept, self._find_revisions("file_sha256", file_sha256, kind)), None)

    def find_revision_by_content_hash(
        self,
        content_sha256: str,
        accept: Callable[[SourceRevision], bool] = lambda _revision: True,
    ) -> SourceRevision | None:
        """As by file hash, for the text."""
        found = self._find_revisions("content_sha256", content_sha256)
        return next(filter(accept, found), None)

    def find_revision_by_path(self, path: str) -> SourceRevision | None:
        return next(self._find_revisions("path", path), None)

    def find_revisions_by_ingest_name(
        self, ingest_name: str, kind: str
    ) -> Iterator[SourceRevision]:
        """Of files of this kind whose name gives this ingest name, latest first. It says little by
        itself: "C++ notes" and "C# notes" share one."""
        return self._find_revisions("ingest_name", ingest_name, kind)

    def _find_revisions(
        self, column: str, value: str, kind: str | None = None
    ) -> Iterator[SourceRevision]:
        """Revisions with this value, latest first; `kind` narrows them."""
        query = f"SELECT * FROM source_revisions WHERE {column} = ?"  # noqa: S608 (own names)
        values = [value]
        if kind is not None:
            query += " AND source_id GLOB 'src:' || ? || '/*'"
            values.append(kind)
        with self.connect() as connection:
            # By time: revision numbers of two sources do not say which came later.
            rows = connection.execute(
                query + " ORDER BY created_at DESC, revision_number DESC", values
            ).fetchall()
        return (revision for row in rows if (revision := self._row_to_revision(row)))

    def list_source_summaries(self) -> list[dict[str, Any]]:
        """Every source (non-chunk node), newest first, with what the library list shows, in one
        statement: /sources made five per source (12,437 at 2,492 papers)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    n.id,
                    n.title,
                    n.kind,
                    n.metadata,
                    n.created_at,
                    (
                        SELECT COUNT(*) FROM edges AS e
                        WHERE e.source = n.id AND e.kind = 'contains'
                    ) AS chunk_count,
                    (
                        SELECT r.created_at FROM source_revisions AS r
                        WHERE r.source_id = n.id
                        ORDER BY r.revision_number DESC
                        LIMIT 1
                    ) AS latest_revision_created_at,
                    -- What the current text was read with; an "unchanged" revision wrote none.
                    (
                        SELECT json_extract(r.metadata, '$.text_extractor')
                        FROM source_revisions AS r
                        WHERE r.source_id = n.id
                        ORDER BY r.ingest_status = 'unchanged', r.revision_number DESC
                        LIMIT 1
                    ) AS text_extractor,
                    -- The source last read from its file: another paper may have been saved there.
                    (
                        SELECT r.source_id FROM source_revisions AS r
                        WHERE r.path = COALESCE(
                            json_extract(n.metadata, '$.latest_path'),
                            json_extract(n.metadata, '$.path')
                        )
                        ORDER BY r.created_at DESC, r.revision_number DESC
                        LIMIT 1
                    ) AS file_owner,
                    EXISTS (
                        SELECT 1 FROM source_revisions AS r
                        WHERE r.revision_id = json_extract(n.metadata, '$.current_revision_id')
                    ) AS revision_committed,
                    w.reading_status,
                    w.reference,
                    -- Not the notes: they can be long, and the list only says that there are some.
                    trim(w.notes, char(9, 10, 11, 12, 13, 32)) <> '' AS has_notes,
                    (
                        SELECT count(*) FROM highlights AS h WHERE h.source_id = n.id
                    ) AS highlight_count
                FROM nodes AS n
                LEFT JOIN paper_work AS w ON w.source_id = n.id
                -- Not a chunk, written as two ranges so idx_nodes_kind is used: != scans every
                -- node, chunk text included (550 MB at 2,492 papers).
                WHERE n.kind < 'chunk' OR n.kind > 'chunk'
                ORDER BY n.created_at DESC
                """
            ).fetchall()
        summaries = []
        for row in rows:
            metadata = json.loads(row["metadata"])
            created = row["latest_revision_created_at"]
            summaries.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "kind": row["kind"],
                    "metadata": metadata,
                    "created_at": row["created_at"],
                    "chunk_count": row["chunk_count"],
                    "text_extractor": row["text_extractor"],
                    "latest_revision_created_at": (
                        datetime.fromisoformat(created).isoformat() if created else None
                    ),
                    "file_is_anothers": row["file_owner"] not in (None, row["id"]),
                    # As source_is_incomplete: names a revision that has no row.
                    "incomplete": bool(metadata.get("current_revision_id"))
                    and not row["revision_committed"],
                    "reading_status": row["reading_status"] or "",
                    "has_notes": bool(row["has_notes"]),
                    "highlight_count": row["highlight_count"],
                    "reference": json.loads(row["reference"]) if row["reference"] else None,
                }
            )
        return summaries

    def list_source_chunk_ids(self, source_id: str) -> list[str]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT target
                FROM edges
                WHERE source = ? AND kind = 'contains'
                ORDER BY target ASC
                """,
                (source_id,),
            ).fetchall()
        return [row["target"] for row in rows]

    def experiment_versions(self) -> list[tuple[str, str, str]]:
        """ID, title and metadata of every experiment: another list when one was added, removed or
        read again (the metadata names the revision), without reading what they hold."""
        with self.connect() as connection:
            return [
                tuple(row)
                for row in connection.execute(
                    "SELECT id, title, metadata FROM nodes WHERE kind = 'experiment' ORDER BY id"
                )
            ]

    def experiment_passages(self) -> dict[str, tuple[str, list[tuple[str, str]]]]:
        """Title and passages (ID and text, in order) of every experiment, by its source ID."""
        with self.connect() as connection:
            return read_experiment_passages(connection)

    def delete_source_chunks(self, source_id: str) -> list[str]:
        chunk_ids = self.list_source_chunk_ids(source_id)
        if not chunk_ids:
            return []

        placeholders = ", ".join("?" for _ in chunk_ids)
        with self.connect() as connection:
            connection.execute(
                f"""
                DELETE FROM edges
                WHERE source IN ({placeholders}) OR target IN ({placeholders})
                """,
                [*chunk_ids, *chunk_ids],
            )
            connection.execute(
                f"DELETE FROM nodes WHERE id IN ({placeholders})",
                chunk_ids,
            )
        return chunk_ids

    def replace_source_chunks_atomic(
        self,
        source_id: str,
        source_node: Node,
        chunk_nodes: list[Node],
        chunk_edges: list[Edge],
    ) -> list[str]:
        """Replace all source chunks and their edges in a single transaction."""

        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT target
                FROM edges
                WHERE source = ? AND kind = 'contains'
                ORDER BY target ASC
                """,
                (source_id,),
            ).fetchall()
            old_chunk_ids = [row["target"] for row in rows]

            if old_chunk_ids:
                placeholders = ", ".join("?" for _ in old_chunk_ids)
                connection.execute(
                    f"""
                    DELETE FROM edges
                    WHERE source IN ({placeholders}) OR target IN ({placeholders})
                    """,
                    [*old_chunk_ids, *old_chunk_ids],
                )
                connection.execute(
                    f"DELETE FROM nodes WHERE id IN ({placeholders})",
                    old_chunk_ids,
                )

            connection.execute(
                """
                INSERT INTO nodes (id, kind, title, text, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    kind = excluded.kind,
                    title = excluded.title,
                    text = excluded.text,
                    metadata = excluded.metadata
                """,
                (
                    source_node.id,
                    source_node.kind.value,
                    source_node.title,
                    source_node.text,
                    json.dumps(source_node.metadata, sort_keys=True),
                    source_node.created_at.isoformat(),
                ),
            )

            for chunk_node in chunk_nodes:
                connection.execute(
                    """
                    INSERT INTO nodes (id, kind, title, text, metadata, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        kind = excluded.kind,
                        title = excluded.title,
                        text = excluded.text,
                        metadata = excluded.metadata
                    """,
                    (
                        chunk_node.id,
                        chunk_node.kind.value,
                        chunk_node.title,
                        chunk_node.text,
                        json.dumps(chunk_node.metadata, sort_keys=True),
                        chunk_node.created_at.isoformat(),
                    ),
                )

            for edge in chunk_edges:
                connection.execute(
                    """
                    INSERT INTO edges (source, target, kind, weight, metadata, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source, target, kind) DO UPDATE SET
                        weight = excluded.weight,
                        metadata = excluded.metadata
                    """,
                    (
                        edge.source,
                        edge.target,
                        edge.kind.value,
                        edge.weight,
                        json.dumps(edge.metadata, sort_keys=True),
                        edge.created_at.isoformat(),
                    ),
                )

        return old_chunk_ids

    def delete_source(self, source_id: str) -> list[str]:
        chunk_ids = self.delete_source_chunks(source_id)

        with self.connect() as connection:
            connection.execute(
                "DELETE FROM edges WHERE source = ? OR target = ?",
                (source_id, source_id),
            )
            connection.execute("DELETE FROM nodes WHERE id = ?", (source_id,))
            connection.execute(
                "DELETE FROM source_revisions WHERE source_id = ?",
                (source_id,),
            )
            connection.execute("DELETE FROM paper_work WHERE source_id = ?", (source_id,))
            connection.execute("DELETE FROM highlights WHERE source_id = ?", (source_id,))

        return chunk_ids

    def set_title(self, source_id: str, title: str) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE nodes SET title = ? WHERE id = ?", (title, source_id))

    def note_files(self) -> list[tuple[str, str | None, str | None]]:
        """ID, path and hash of the file that each note was read from."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, json_extract(metadata, '$.latest_path'), "
                "json_extract(metadata, '$.file_sha256') FROM nodes WHERE kind = 'note' ORDER BY id"
            ).fetchall()
        return [tuple(row) for row in rows]

    # ponytail: nothing goes but with its note; six an hour of 25 KB each are 150 KB of writing.
    def keep_note_version(self, source_id: str, text: str, at: datetime) -> None:
        """Keeps a text a note had. One it had twice is kept once, as the later one."""
        now = datetime.now(UTC).isoformat()
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM note_versions WHERE source_id = ? AND text = ?", (source_id, text)
            )
            connection.execute(
                "INSERT INTO note_versions (source_id, text, at, kept_at) VALUES (?, ?, ?, ?)",
                (source_id, text, at.isoformat(), now),
            )

    def last_note_version_at(self, source_id: str) -> datetime | None:
        """When a version was kept last."""
        with self.connect() as connection:
            (at,) = connection.execute(
                "SELECT max(kept_at) FROM note_versions WHERE source_id = ?", (source_id,)
            ).fetchone()
        return datetime.fromisoformat(at) if at else None

    def note_versions(self, source_id: str) -> list[dict[str, Any]]:
        """The texts a note had, the last first, each with its length in place of itself."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, at, length(text) AS characters FROM note_versions "
                "WHERE source_id = ? ORDER BY id DESC",
                (source_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def note_version(self, source_id: str, version_id: int) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT text FROM note_versions WHERE source_id = ? AND id = ?",
                (source_id, version_id),
            ).fetchone()
        return row["text"] if row else None

    def note_help(self, source_id: str) -> dict[str, dict[str, Any]]:
        """What the model said of a note, by what it was asked for."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT what, body, text_sha256 FROM note_help WHERE source_id = ?", (source_id,)
            ).fetchall()
        return {
            row["what"]: {**json.loads(row["body"]), "text_sha256": row["text_sha256"]}
            for row in rows
        }

    def keep_note_help(self, source_id: str, what: str, body: str, text_sha256: str) -> bool:
        """In place of the last one. False when the note is not in the library any more."""
        with self.connect() as connection:
            kept = connection.execute(
                "INSERT OR REPLACE INTO note_help (source_id, what, body, text_sha256) "
                "SELECT id, ?, ?, ? FROM nodes WHERE id = ?",
                (what, body, text_sha256, source_id),
            )
        return kept.rowcount > 0

    def paper_work(self, source_id: str) -> dict[str, Any]:
        """The reading status, notes and summary kept of a paper; empty ones when there are none."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT reading_status, notes, summary FROM paper_work WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        return {
            "reading_status": row["reading_status"] if row else "",
            "notes": row["notes"] if row else "",
            "summary": json.loads(row["summary"]) if row and row["summary"] else None,
        }

    def keep_paper_work(
        self, source_id: str, *, notes_before: str | None = None, **values: str
    ) -> bool:
        """Set any of reading_status, notes and summary (JSON), leaving the others. False when the
        source is not in the library: it can be removed while its summary is being written.
        NotesChangedError when the notes are neither `notes_before` nor the new ones already, and
        UnknownLabelError when the reading status was removed."""
        names = list(values)
        if not names or not set(names) <= {"reading_status", "notes", "summary"}:
            raise ValueError(f"not kept about a paper: {names}")
        if "notes" in values:
            values["notes_at"] = datetime.now(UTC).isoformat()
            names = list(values)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")  # nobody writes between the look and the save
            if values.get("reading_status"):
                labels.check(connection, "reading", values["reading_status"])
            if notes_before is not None and "notes" in values:
                row = connection.execute(
                    "SELECT notes FROM paper_work WHERE source_id = ?", (source_id,)
                ).fetchone()
                if (row["notes"] if row else "") not in (notes_before, values["notes"]):
                    raise NotesChangedError(source_id)
            kept = connection.execute(
                f"INSERT INTO paper_work (source_id, {', '.join(names)}) "
                f"SELECT id, {', '.join('?' * len(names))} FROM nodes WHERE id = ? "
                "ON CONFLICT (source_id) DO UPDATE SET "
                + ", ".join(f"{name} = excluded.{name}" for name in names),
                (*values.values(), source_id),
            )
        return kept.rowcount > 0

    def reference(self, source_id: str) -> dict[str, Any] | None:
        """The details that a reference to a paper needs, or None when none are kept."""
        with self.connect() as connection:
            return self._reference(connection, source_id)

    @staticmethod
    def _reference(connection: sqlite3.Connection, source_id: str) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT reference FROM paper_work WHERE source_id = ?", (source_id,)
        ).fetchone()
        return json.loads(row["reference"]) if row and row["reference"] else None

    def keep_reference(
        self, source_id: str, new: Reference, *, before: Reference | None
    ) -> dict[str, Any] | None:
        """Keep these details in place of `before`, and give them as they are kept: with a key, which
        stays when they change. None when they are empty: then nothing is kept. KeyError when the
        paper is gone, KeyTakenError when the key is that of another one, and ReferenceChangedError
        when what is kept is neither `before` nor the new ones already."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            query = "SELECT title FROM nodes WHERE id = ? AND kind = 'paper'"
            paper = connection.execute(query, (source_id,)).fetchone()
            if paper is None:
                raise KeyError(source_id)
            now = self._reference(connection, source_id)
            key = new.key or (now or {}).get("key", "")
            wanted = new.model_copy(update={"key": key})
            # As this version writes it, so one more field some day is not a change of the user.
            if now is not None and Reference(**now).model_dump() not in (
                wanted.model_dump(),
                before.model_dump() if before else None,
            ):
                raise ReferenceChangedError(source_id)
            others = {
                row["key"].lower(): row["title"]
                for row in connection.execute(
                    "SELECT json_extract(w.reference, '$.key') AS key, n.title FROM paper_work AS w "
                    "JOIN nodes AS n ON n.id = w.source_id "
                    "WHERE w.reference IS NOT NULL AND w.source_id <> ?",
                    (source_id,),
                )
            }
            if key.lower() in others:
                raise KeyTakenError(f"“{key}” is the key of “{others[key.lower()]}”.")
            if not key:
                wanted.key = new_key(new, paper["title"], others)
            kept = None if new.is_empty() else wanted.model_dump()
            connection.execute(
                "INSERT INTO paper_work (source_id, reference) VALUES (?, ?) "
                "ON CONFLICT (source_id) DO UPDATE SET reference = excluded.reference",
                (source_id, json.dumps(kept, ensure_ascii=False) if kept else None),
            )
        return kept

    def highlights(self, source_id: str) -> list[dict[str, Any]]:
        """The words marked in a paper, as they were kept."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM highlights WHERE source_id = ? ORDER BY created_at, id", (source_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def kept_about_papers(
        self, within: Collection[str] | None = None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The highlights and the notes the user kept, with the paper's title, newest first; with
        `within`, only about these papers."""
        chosen = "" if within is None else "AND n.id IN (SELECT value FROM json_each(?))"
        values = [] if within is None else [json.dumps(list(within))]
        with self.connect() as connection:
            highlights = connection.execute(
                f"SELECT h.*, {self._KIND_NAME}, n.title "
                "FROM highlights AS h JOIN nodes AS n ON n.id = h.source_id "
                f"WHERE 1 {chosen} ORDER BY h.updated_at DESC, h.id",
                values,
            ).fetchall()
            notes = connection.execute(
                "SELECT w.source_id, w.notes, n.title FROM paper_work AS w "
                f"JOIN nodes AS n ON n.id = w.source_id WHERE w.notes != '' {chosen} "
                "ORDER BY w.source_id",
                values,
            ).fetchall()
        return [dict(row) for row in highlights], [dict(row) for row in notes]

    _KIND_NAME = (
        "(SELECT name FROM labels WHERE list = 'highlight' AND labels.id = h.kind) AS kind_name"
    )

    def highlight(self, highlight_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT h.*, {self._KIND_NAME} FROM highlights AS h WHERE id = ?", (highlight_id,)
            ).fetchone()
        return dict(row) if row else None

    def add_highlight(self, source_id: str, kind: str, marked: dict[str, Any]) -> str | None:
        """Keep marked words, and give their id; that of the same words marked before, which get
        this kind, when the request came twice. None when the source is not in the library;
        UnknownLabelError when the category was removed."""
        now = datetime.now(UTC).isoformat()
        same = " AND ".join(f"{name} = ?" for name in marked)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")  # the second of two waits for the first
            labels.check(connection, "highlight", kind)
            row = connection.execute(
                f"SELECT id FROM highlights WHERE source_id = ? AND {same}",
                (source_id, *marked.values()),
            ).fetchone()
            if row:
                connection.execute(
                    "UPDATE highlights SET kind = ?, updated_at = ? WHERE id = ?",
                    (kind, now, row["id"]),
                )
                return row["id"]
            values = {"id": uuid4().hex, "kind": kind, "created_at": now, "updated_at": now}
            values |= marked
            added = connection.execute(
                f"INSERT INTO highlights (source_id, {', '.join(values)}) "
                f"SELECT id, {', '.join('?' * len(values))} FROM nodes WHERE id = ?",
                (*values.values(), source_id),
            )
        return values["id"] if added.rowcount else None

    def change_highlight(
        self, highlight_id: str, *, note_before: str | None = None, **values: str
    ) -> bool:
        """Set the kind or the note, leaving the other. False when it was removed;
        NotesChangedError when the note is neither `note_before` nor the new one already, and
        UnknownLabelError when the category was removed."""
        if not values or not set(values) <= {"kind", "note"}:
            raise ValueError(f"not kept about a highlight: {list(values)}")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT note FROM highlights WHERE id = ?", (highlight_id,)
            ).fetchone()
            if row is None:
                return False
            if "kind" in values:
                labels.check(connection, "highlight", values["kind"])
            if "note" in values and note_before is not None:
                if row["note"] not in (note_before, values["note"]):
                    raise NotesChangedError(highlight_id)
            connection.execute(
                f"UPDATE highlights SET {', '.join(f'{name} = ?' for name in values)}, "
                "updated_at = ? WHERE id = ?",
                (*values.values(), datetime.now(UTC).isoformat(), highlight_id),
            )
        return True

    def remove_highlight(self, highlight_id: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM highlights WHERE id = ?", (highlight_id,))

    @staticmethod
    def _escape_like(token: str) -> str:
        """Escape SQL LIKE special characters so _ and % are treated as literals."""
        return token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @staticmethod
    def _tokenize_query(query: str) -> list[str]:
        return query_terms(query, STOPWORDS)

    @staticmethod
    def _rows_to_nodes(rows: list[sqlite3.Row]) -> list[Node]:
        return [
            Node.model_validate(
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "title": row["title"],
                    "text": row["text"],
                    "metadata": json.loads(row["metadata"]),
                    "created_at": row["created_at"],
                }
            )
            for row in rows
        ]

    @staticmethod
    def _fts_index_complete(connection: sqlite3.Connection) -> bool:
        """The index holds one document per node, under the node's rowid. FTS5 keeps a docsize row
        per document; comparing count, sum and max of the rowids also catches a dump-and-restore,
        which numbers the nodes 1..N again while the index keeps the old rowids (11 ms at 146,810
        nodes, via idx_nodes_kind). In one statement: what another process adds in between would
        look like a damaged index."""
        query = (
            "SELECT (SELECT COUNT(*), SUM(rowid), MAX(rowid) FROM nodes) "
            "IS (SELECT COUNT(*), SUM(id), MAX(id) FROM nodes_fts_docsize)"
        )
        return bool(connection.execute(query).fetchone()[0])

    @staticmethod
    def _sync_fts_index(connection: sqlite3.Connection) -> None:
        # Rebuild is idempotent and ensures older databases created before the
        # FTS5 table/triggers existed are fully indexed for BM25 baseline runs.
        connection.execute("INSERT INTO nodes_fts(nodes_fts) VALUES ('rebuild')")

    def search_nodes_like(self, query: str, limit: int = 10) -> list[Node]:
        tokens = self._tokenize_query(query)
        if not tokens:
            tokens = [query.lower().strip()]

        score_clauses = []
        score_params: list[str] = []
        where_clauses = []
        where_params: list[str] = []

        for token in tokens:
            pattern = f"%{self._escape_like(token)}%"
            score_clauses.append(
                "(CASE WHEN lower(title) LIKE ? ESCAPE '\\' THEN 3 ELSE 0 END + "
                "CASE WHEN lower(coalesce(text, '')) LIKE ? ESCAPE '\\' THEN 1 ELSE 0 END)"
            )
            score_params.extend([pattern, pattern])
            where_clauses.append(
                "(lower(title) LIKE ? ESCAPE '\\' OR lower(coalesce(text, '')) LIKE ? ESCAPE '\\')"
            )
            where_params.extend([pattern, pattern])

        score_sql = " + ".join(score_clauses)
        where_sql = " OR ".join(where_clauses)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT id, kind, title, text, metadata, created_at
                FROM nodes
                WHERE {where_sql}
                ORDER BY {score_sql} DESC, created_at DESC
                LIMIT ?
                """,
                [*where_params, *score_params, limit],
            ).fetchall()
        return self._rows_to_nodes(rows)

    def list_source_titles(self) -> dict[str, str]:
        """Title of every source (src: ID), for matching a paper a question names."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, title FROM nodes WHERE id >= 'src:' AND id < 'src;'"
            ).fetchall()
        return {row["id"]: row["title"] for row in rows}

    def count_sources_mentioning(self, word: str, cap: int) -> int:
        """How many sources have a chunk containing word (up to cap): many means a common term
        rather than one paper's name (step 38a)."""
        if not re.fullmatch(r"[A-Za-z0-9]+", word):
            return 0
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT DISTINCT json_extract(n.metadata, '$.source_id')
                    FROM nodes_fts JOIN nodes AS n ON n.rowid = nodes_fts.rowid
                    WHERE nodes_fts MATCH ? AND n.kind = 'chunk'
                    LIMIT ?
                )
                """,
                (f'"{word}"', cap),
            ).fetchone()
        return int(row[0])

    @staticmethod
    def _passages_of(within: Collection[str] | None) -> tuple[str, list[str]]:
        """The condition that a node `n` is a passage of one of these sources, and its value; none
        without them. "chk:pdf/a:0012" without its number is "src:pdf/a" but for the ends."""
        if within is None:
            return "", []
        ids = "SELECT 'chk:' || substr(value, 5) || ':' FROM json_each(?)"
        return f"AND rtrim(n.id, '0123456789') IN ({ids})", [json.dumps(list(within))]

    def is_introduced(self, name: str, within: Collection[str] | None = None) -> bool:
        """Whether name looks like some source's own: in 3 of its chunks with one of them among the
        first two, or in 15. The paper that proposes MoMa-LLM may not say so in its title (step 55).
        With `within`, only these sources count."""
        quoted = name.replace('"', '""')
        # The tokenizer keeps "." in a word, so "MoMa-LLM." is another word.
        forms = f'"{quoted}" OR "{quoted}."'
        chosen, values = self._passages_of(within)
        with self.connect() as connection:
            row = connection.execute(
                f"""
                SELECT 1 FROM nodes_fts JOIN nodes AS n ON n.rowid = nodes_fts.rowid
                WHERE nodes_fts MATCH ? AND n.kind = 'chunk' {chosen}
                GROUP BY json_extract(n.metadata, '$.source_id')
                HAVING COUNT(*) >= 15
                    OR (COUNT(*) >= 3 AND MIN(json_extract(n.metadata, '$.chunk_index')) < 2)
                LIMIT 1
                """,
                (f"text:({forms})", *values),
            ).fetchone()
        return row is not None

    def search_nodes(
        self, query: str, limit: int = 10, within: Collection[str] | None = None
    ) -> list[Node]:
        """Nodes holding a word of the query, best BM25 score first; with `within`, only the
        passages of these sources (steps 45 and 64)."""
        tokens = self._tokenize_query(query)
        if not tokens:
            stripped = query.strip()
            if not stripped:
                return []
            # A quote would end the phrase, a NUL the whole expression.
            tokens = [stripped.lower().replace('"', '""').replace("\x00", " ")]

        # Identifiers as prefixes: the index keeps "._-+" inside tokens, so "V4+DMA" and a
        # sentence-final "V4." are tokens of their own that the phrase "v4" does not find.
        match_query = " OR ".join(
            f'"{token}"*' if is_identifier(token) else f'"{token}"' for token in tokens
        )
        chosen, values = self._passages_of(within)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT n.id, n.kind, n.title, n.text, n.metadata, n.created_at
                FROM nodes_fts
                JOIN nodes AS n ON n.rowid = nodes_fts.rowid
                WHERE nodes_fts MATCH ? {chosen}
                ORDER BY bm25(nodes_fts), n.created_at DESC
                LIMIT ?
                """,
                (match_query, *values, limit),
            ).fetchall()
        return self._rows_to_nodes(rows)
