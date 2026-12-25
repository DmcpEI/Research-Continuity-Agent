"""Business logic for ingesting artifacts into local stores."""

from __future__ import annotations

import bisect
import hashlib
import itertools
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from rca.config.settings import Settings, get_settings
from rca.contracts.ids import make_chunk_id, make_source_id, normalize_identifier
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.contracts.revisions import IngestStatus, SourceRevision
from rca.extractors.experiment_extractor import ExperimentExtractor
from rca.extractors.git_extractor import GitExtractor
from rca.extractors.note_extractor import NoteExtractor
from rca.extractors.pdf_extractor import PDFExtractor
from rca.extractors.sections import chunk_section, section_spans
from rca.store.graph_store import GraphStore
from rca.store.vector_store import VectorStore

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _valid_unicode(value: Any) -> Any:
    """Every string of an extracted payload (content, title, metadata) made encodable as UTF-8.

    pypdf can return a math character (𝑥, 𝒜) as two UTF-16 halves, or only one, and a JSON
    experiment file can hold an escaped half. Pairs become the character; a lone half becomes
    a space, so the words around it stay apart. Without this the first encode (the content
    hash, or the graph write) failed and the file could not be added.
    """
    if isinstance(value, str):
        joined = value.encode("utf-16", "surrogatepass").decode("utf-16", "surrogatepass")
        return _LONE_SURROGATE.sub(" ", joined)
    if isinstance(value, dict):
        return {key: _valid_unicode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_valid_unicode(item) for item in value]
    return value


class EmptyDocumentError(ValueError):
    """The file has no text to index (no letter or digit), so nothing is written."""

    def __init__(self, file_name: str, kind: str | None, page_count: int | None) -> None:
        self.kind = kind
        self.page_count = page_count
        super().__init__(self.for_file(file_name))

    def for_file(self, file_name: str) -> str:
        """The message, naming the file as the user knows it (an upload is stored renamed)."""
        if self.kind == "pdf":
            pages = self.page_count or 0
            return (
                f"No text found in {file_name} ({pages} page{'s' if pages != 1 else ''}). "
                "It may be a scanned PDF: RCA reads a PDF's text layer and has no OCR."
            )
        return f"No text found in {file_name}."


class IngestResult(BaseModel):
    source_id: str
    chunk_ids: list[str] = Field(default_factory=list)
    node_count: int = 0
    edge_count: int = 0
    revision_id: str | None = None
    ingest_status: IngestStatus = IngestStatus.created
    metadata: dict[str, Any] = Field(default_factory=dict)


def _file_name(path: str | Path) -> str:
    """A file's name as people compare names: macOS may spell "é" in two ways, and keeps one file
    for "Log.md" and "log.md"."""
    return unicodedata.normalize("NFC", Path(path).name).casefold()


def _is_gone(path: str) -> bool:
    """Whether a file was removed or renamed. Not when that cannot be told: a path relative to a
    folder nobody noted, or one whose own folder is not there (a drive that is not connected)."""
    file = Path(path)
    try:
        return file.is_absolute() and file.parent.is_dir() and not file.exists()
    except (OSError, ValueError):
        return False


def _is_another_file(seen_at: str, source_path: Path, kind: str) -> bool:
    """Whether the file a source was last read from is still there, and is not this one.

    Not for a note or a run of the same name when a folder is not known: a browser does not say
    where an upload is from, and old libraries noted relative paths. Then it is a newer version."""
    if seen_at == str(source_path):
        return False
    if kind != "pdf" and _file_name(seen_at) == _file_name(source_path):
        if _is_upload(seen_at) or _is_upload(source_path) or not Path(seen_at).is_absolute():
            return False
    try:
        if os.path.samefile(seen_at, source_path):  # by a link, or "Notes" for "notes"
            return False
    except OSError:
        pass  # one is not there
    return not _is_gone(seen_at)


def _is_upload(path: str | Path) -> bool:
    """RCA's own copy of a file added in the browser."""
    return Path(path).parent.parts[-2:] == (".rca", "uploads")


@dataclass(slots=True)
class ResolvedSource:
    source_id: str
    ingest_status: IngestStatus
    matched_by: str
    matched_revision: SourceRevision | None = None
    record_revision: bool = True
    older_copy: bool = False  # a copy of an older version: the library keeps its current text


class IngestFlow:
    """Ingest deterministic source material into graph and vector stores."""

    def __init__(
        self,
        settings: Settings | None = None,
        graph_store: GraphStore | None = None,
        vector_store: VectorStore | None = None,
        note_extractor: NoteExtractor | None = None,
        pdf_extractor: PDFExtractor | None = None,
        git_extractor: GitExtractor | None = None,
        experiment_extractor: ExperimentExtractor | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_runtime_directories()
        self.graph_store = graph_store or GraphStore(self.settings.graph_db_path)
        self.vector_store = vector_store or VectorStore(
            self.settings.vector_dir, self.settings.default_collection
        )
        self.note_extractor = note_extractor or NoteExtractor()
        self.pdf_extractor = pdf_extractor or PDFExtractor()
        self.git_extractor = git_extractor or GitExtractor()
        self.experiment_extractor = experiment_extractor or ExperimentExtractor()

    def ingest_path(self, path: str | Path, source_id: str | None = None) -> IngestResult:
        """Add a file, or the newer version of one. `source_id` says which source it belongs to
        when the caller knows; otherwise its path, name and text tell."""
        source_path = Path(os.path.abspath(path))  # to be found again from any folder
        payload = self._extract(source_path)
        payload = _valid_unicode(payload)
        if not any(char.isalnum() for char in payload["content"]):
            metadata = payload["metadata"]
            raise EmptyDocumentError(
                source_path.name, metadata.get("kind"), metadata.get("page_count")
            )
        ingest_name = self._normalize_ingest_name(source_path)
        file_sha256 = self._file_sha256(source_path)
        content_sha256 = self._content_sha256(payload.get("identity_text", payload["content"]))
        resolution = self._resolve_source(
            source_path=source_path,
            kind=payload["metadata"]["kind"],
            ingest_name=ingest_name,
            file_sha256=file_sha256,
            # Step 41t (6c051f6) stored the hash of the text with its headers rebuilt.
            text_hashes=(content_sha256, self._content_sha256(payload["content"])),
            text_extractor=payload["metadata"].get("text_extractor"),
            known_id=source_id,
        )
        if (
            resolution.ingest_status is IngestStatus.unchanged
            and not resolution.older_copy
            and self.graph_store.source_is_incomplete(resolution.source_id)
        ):
            # A failed ingest left other content in the graph than this committed file, so
            # "unchanged" would keep it: rewrite the source and commit a new revision.
            resolution.ingest_status = IngestStatus.updated
            resolution.record_revision = True
        source_id = resolution.source_id
        if payload["title"] == source_path.stem and not _is_upload(source_path):
            plain_id = make_source_id(payload["metadata"]["kind"], ingest_name)
            other = self._seen_at(plain_id) if plain_id != source_id else None
            if other and _file_name(other) == _file_name(source_path):
                payload["title"] = f"{source_path.parent.name}/{source_path.stem}"
        source_kind = self._source_kind(payload["metadata"]["kind"])
        existing_source = self.graph_store.get_node(source_id)
        pending_revision = self._build_pending_revision(
            source_id=source_id,
            source_path=source_path,
            payload=payload,
            ingest_name=ingest_name,
            file_sha256=file_sha256,
            content_sha256=content_sha256,
            resolution=resolution,
        )
        active_revision = pending_revision or resolution.matched_revision
        revision_id = active_revision.revision_id if active_revision is not None else None

        chunk_ids: list[str] = []
        if resolution.ingest_status is not IngestStatus.unchanged:
            source_preview = self._source_text_preview(payload["content"])
            source_node = Node(
                id=source_id,
                kind=source_kind,
                title=self._resolve_source_title(payload, existing_source),
                text=source_preview or None,
                metadata=self._merge_source_metadata(
                    payload=payload,
                    existing_source=existing_source,
                    revision_id=revision_id,
                    file_sha256=file_sha256,
                    content_sha256=content_sha256,
                    ingest_name=ingest_name,
                    source_path=source_path,
                ),
            )

            chunk_nodes: list[Node] = []
            chunk_edges: list[Edge] = []
            vector_ids: list[str] = []
            vector_documents: list[str] = []
            vector_metadatas: list[dict[str, Any]] = []

            page_starts = self._page_starts(payload)
            spans = section_spans(payload["content"].strip())
            for index, (chunk_text, start, end) in enumerate(
                self._chunk_content(payload["content"])
            ):
                chunk_id = make_chunk_id(source_id, index)
                pages = self._pages_of(page_starts, start, end) if page_starts else {}
                section = chunk_section(spans, chunk_text, start, end)
                chunk_ids.append(chunk_id)

                chunk_nodes.append(
                    Node(
                        id=chunk_id,
                        kind=NodeKind.chunk,
                        title=f"{source_node.title} #{index + 1}",
                        text=chunk_text,
                        metadata={
                            "source_id": source_id,
                            "chunk_index": index,
                            "kind": payload["metadata"]["kind"],
                            "revision_id": revision_id,
                            **pages,
                            **({"section": section} if section else {}),
                        },
                    )
                )

                chunk_edges.append(
                    Edge(
                        source=source_id,
                        target=chunk_id,
                        kind=EdgeKind.contains,
                        metadata={"sequence": index, "revision_id": revision_id},
                    )
                )

                vector_ids.append(chunk_id)
                vector_documents.append(chunk_text)
                vector_metadatas.append(
                    {
                        "source_id": source_id,
                        "title": source_node.title,
                        "revision_id": revision_id,
                    }
                )

            # The revision row is the commit record. The graph is written first (one
            # transaction), then the vectors, then the revision row last, with no transaction
            # across the stores. If anything between fails, the source names a
            # current_revision_id with no row (GraphStore.source_is_incomplete), and the next
            # ingest of the same file finds no revision for it, resolves as `updated` and
            # rewrites everything, so it converges.
            old_chunk_ids = self.graph_store.replace_source_chunks_atomic(
                source_id=source_id,
                source_node=source_node,
                chunk_nodes=chunk_nodes,
                chunk_edges=chunk_edges,
            )

            if old_chunk_ids:
                self.vector_store.delete_texts(old_chunk_ids)

            if vector_ids:
                self.vector_store.upsert_texts(vector_ids, vector_documents, vector_metadatas)
        elif pending_revision is not None and existing_source is not None:
            self.graph_store.upsert_node(
                Node(
                    id=existing_source.id,
                    kind=existing_source.kind,
                    title=existing_source.title,
                    text=existing_source.text,
                    metadata=self._merge_source_metadata(
                        payload=payload,
                        existing_source=existing_source,
                        revision_id=revision_id,
                        file_sha256=file_sha256,
                        content_sha256=content_sha256,
                        ingest_name=ingest_name,
                        source_path=source_path,
                    ),
                    created_at=existing_source.created_at,
                )
            )
            chunk_ids = self.graph_store.list_source_chunk_ids(source_id)
        else:
            chunk_ids = self.graph_store.list_source_chunk_ids(source_id)

        if pending_revision is not None:
            self.graph_store.insert_source_revision(pending_revision)

        return IngestResult(
            source_id=source_id,
            chunk_ids=chunk_ids,
            node_count=1 + len(chunk_ids),
            edge_count=len(chunk_ids),
            revision_id=revision_id,
            ingest_status=resolution.ingest_status,
            metadata={
                "title": self._resolve_source_title(payload, existing_source),
                "kind": payload["metadata"]["kind"],
            },
        )

    def _extract(self, source_path: Path) -> dict[str, Any]:
        if source_path.is_dir():
            return self.git_extractor.extract(source_path)

        suffix = source_path.suffix.lower()
        if suffix == ".pdf":
            return self.pdf_extractor.extract(source_path)
        if suffix in {".md", ".txt"}:
            return self.note_extractor.extract(source_path)
        if suffix in {".json", ".yaml", ".yml"}:
            return self.experiment_extractor.extract(source_path)
        raise ValueError(f"Unsupported ingest path: {source_path}")

    def _source_kind(self, raw_kind: str) -> NodeKind:
        mapping = {
            "note": NodeKind.note,
            "pdf": NodeKind.paper,
            "experiment": NodeKind.experiment,
            "git": NodeKind.source,
        }
        return mapping.get(raw_kind, NodeKind.source)

    def _build_pending_revision(
        self,
        source_id: str,
        source_path: Path,
        payload: dict[str, Any],
        ingest_name: str,
        file_sha256: str | None,
        content_sha256: str,
        resolution: ResolvedSource,
    ) -> SourceRevision | None:
        if not resolution.record_revision:
            return None

        seen_at = self._seen_at(source_id)
        renamed = seen_at and seen_at != str(source_path) and _is_gone(seen_at)
        return SourceRevision(
            source_id=source_id,
            revision_number=self.graph_store.next_revision_number(source_id),
            ingest_status=resolution.ingest_status,
            path=str(source_path),
            ingest_name=ingest_name,
            title=payload["title"],
            file_sha256=file_sha256,
            content_sha256=content_sha256,
            metadata={
                "matched_by": resolution.matched_by,
                **payload["metadata"],
                **({"renamed_from": seen_at} if renamed else {}),
            },
        )

    def _resolve_source(
        self,
        source_path: Path,
        kind: str,
        ingest_name: str,
        file_sha256: str | None,
        text_hashes: tuple[str, ...],
        text_extractor: str | None = None,
        known_id: str | None = None,
    ) -> ResolvedSource:
        source_path_str = str(source_path)
        if known_id is not None:
            history = self.graph_store.list_source_revisions(known_id)
            own, matched_by = history[-1] if history else None, "source_id"
        else:
            own, matched_by = self._own_revision(source_path, ingest_name, kind)

        # The same bytes or text. A file with a source of its own is only compared with that
        # one: another note may have said the same, and this file's text still belongs here.
        source_id = own.source_id if own is not None else known_id

        def is_this(match: SourceRevision) -> bool:
            if source_id is not None:
                return match.source_id == source_id
            return self._is_same_document(match, source_path, kind)

        file_match = self.graph_store.find_revision_by_file_hash(file_sha256, kind, is_this)
        if file_match is not None:
            should_record = (
                self._seen_at(file_match.source_id) != source_path_str
                or file_match.ingest_name != ingest_name
            )
            return self._resolve_known_text(
                file_match,
                "file_hash",
                source_path_str,
                ingest_name,
                kind,
                text_hashes,
                text_extractor,
                should_record,
            )

        for text_hash in text_hashes:
            content_match = self.graph_store.find_revision_by_content_hash(text_hash, is_this)
            if content_match is not None:
                return self._resolve_known_text(
                    content_match,
                    "content_hash",
                    source_path_str,
                    ingest_name,
                    kind,
                    text_hashes,
                    text_extractor,
                    True,
                )

        if source_id is not None:
            return ResolvedSource(
                source_id=source_id,
                ingest_status=IngestStatus.updated,
                matched_by=matched_by,
                matched_revision=own,
                record_revision=True,
            )

        # The id its name gives, unless another file has it ("C++ notes" and "C# notes").
        digest = hashlib.sha256(_file_name(source_path).encode("utf-8")).hexdigest()[:8]
        names = itertools.chain(
            [ingest_name, f"{ingest_name}-{digest}"],
            (f"{ingest_name}-{digest}-{number}" for number in itertools.count(2)),
        )
        for name in names:
            candidate = make_source_id(kind, name)
            existing = self.graph_store.get_node(candidate)
            if existing is None:
                return ResolvedSource(
                    source_id=candidate,
                    ingest_status=IngestStatus.created,
                    matched_by="new_source",
                    record_revision=True,
                )
            seen_at = self._seen_at(candidate) or existing.metadata.get("path")
            if not isinstance(seen_at, str) or (
                _file_name(seen_at) == _file_name(source_path)
                and not _is_another_file(seen_at, source_path, kind)
            ):
                return ResolvedSource(
                    source_id=candidate,
                    ingest_status=IngestStatus.updated,
                    matched_by="legacy_source_id",
                    record_revision=True,
                )
        raise AssertionError("unreachable: the numbers do not end")

    def _own_revision(
        self, source_path: Path, ingest_name: str, kind: str
    ) -> tuple[SourceRevision | None, str]:
        """The latest revision read from this file, or from one of its name and kind that was moved
        here from another folder. One that is still there is another file ("run1/metrics.json").

        A note or a run has none when that source has since become another file's: this one was
        renamed and a new one took its name, or an older version merged two whose names look alike
        or are the same.
        """
        name = _file_name(source_path)
        own, matched_by = self.graph_store.find_revision_by_path(str(source_path)), "path"
        if own is None:
            matched_by = "ingest_name"
            own = self.graph_store.find_revision_by_file_name(
                ingest_name,
                kind,
                lambda revision: (
                    _file_name(revision.path) == name
                    and not self._is_anothers(revision.source_id, source_path, kind)
                ),
            )
        if own is not None and kind == "pdf":
            if self._was_replaced(own, source_path):
                return None, matched_by
            # A paper's copies share its source, and the next version of any of them is the paper's.
            # Not after a rename: then a new file has this name.
            for later in self.graph_store.list_source_revisions(own.source_id):
                renamed_from = later.metadata.get("renamed_from")
                if (
                    later.revision_number > own.revision_number
                    and renamed_from
                    and _file_name(renamed_from) == name
                ):
                    return None, matched_by
        elif own is not None:
            if self._is_anothers(own.source_id, source_path, kind):
                return None, matched_by
        return own, matched_by

    def _is_anothers(self, source_id: str, source_path: Path, kind: str) -> bool:
        seen_at = self._seen_at(source_id)
        return seen_at is not None and _is_another_file(seen_at, source_path, kind)

    def _was_replaced(self, own: SourceRevision, source_path: Path) -> bool:
        """Whether an older version took another paper of this name for this one's next version."""
        return any(
            later.revision_number > own.revision_number
            and later.metadata.get("matched_by") == "ingest_name"
            and not later.metadata.get("renamed_from")
            and _is_another_file(later.path, source_path, "pdf")
            for later in self.graph_store.list_source_revisions(own.source_id)
        )

    def _seen_at(self, source_id: str) -> str | None:
        """The file a source was last read from, also when that changed nothing (a renamed one)."""
        revisions = self.graph_store.list_source_revisions(source_id)
        if revisions:
            return revisions[-1].path
        node = self.graph_store.get_node(source_id)
        return node.metadata.get("latest_path") if node else None

    def _is_same_document(self, match: SourceRevision, source_path: Path, kind: str) -> bool:
        """Whether a file with no source of its own is the one its text was found in.

        A second download of a paper is that paper. A note or a run under another name is another
        one, even with the same text (a template): the first may change or go, and this text with
        it. Unless the first file is gone, and its text is still the current one: it was renamed.
        Or its whole folder is not there, and this one has its name too: the folder was moved.
        A paper and a note made of its text are two sources."""
        if not match.source_id.startswith(f"src:{kind}/"):
            return False
        if kind == "pdf":
            return match.path != str(source_path) or not self._was_replaced(match, source_path)
        latest = self.graph_store.find_latest_revision_for_source(match.source_id)
        if latest is None:
            return True
        same_name = _file_name(latest.path) == _file_name(source_path)
        return latest.content_sha256 == match.content_sha256 and (
            _is_gone(latest.path) or (same_name and not os.path.exists(latest.path))
        )

    def _resolve_known_text(
        self,
        match: SourceRevision,
        matched_by: str,
        source_path: str,
        ingest_name: str,
        kind: str,
        text_hashes: tuple[str, ...],
        text_extractor: str | None,
        record_unchanged: bool,
    ) -> ResolvedSource:
        """How to add a file whose bytes or text match a revision already recorded.

        An older revision: the same file (the path the current text was read from, or the name of
        the latest revision, when that file is gone) going back to earlier text (A -> B -> A) is a
        revert: read it again. A copy of the old text kept elsewhere (a backup) changes nothing and
        records nothing, so the library keeps the live file's text. The current one is read again
        if its text came from another extractor for this kind of file (every PDF before step 24,
        whose words could run together), and is unchanged otherwise. A revision whose source was
        removed (a late commit after a delete) is never current."""
        revisions = self.graph_store.list_source_revisions(match.source_id)
        latest = revisions[-1] if revisions else match  # removed since the match was read
        # An "unchanged" revision is another file with the same text; it wrote nothing.
        written = [r for r in revisions if r.ingest_status is not IngestStatus.unchanged]
        writer = written[-1] if written else latest
        source = self.graph_store.get_node(match.source_id)
        older_copy = False
        # The match may hold another extractor's hash of the text that is current now.
        if source is not None and latest.content_sha256 in (match.content_sha256, *text_hashes):
            read_again = (
                writer.metadata.get("kind") == kind
                and writer.metadata.get("text_extractor") != text_extractor
            )
            record = read_again or record_unchanged
        else:
            read_again = record = (
                source is None
                or kind != "pdf"  # matched in its own source only, so never a copy
                or source_path == writer.path
                or (
                    ingest_name == latest.ingest_name
                    and not _is_another_file(latest.path, Path(source_path), kind)
                )
            )
            if not read_again:
                match = latest
                # Unless a failed ingest left this very text in the graph: then finish that one.
                older_copy = source.metadata.get("content_sha256") not in text_hashes
        return ResolvedSource(
            source_id=match.source_id,
            ingest_status=IngestStatus.updated if read_again else IngestStatus.unchanged,
            matched_by=matched_by,
            matched_revision=match,
            record_revision=record,
            older_copy=older_copy,
        )

    @staticmethod
    def _normalize_ingest_name(source_path: Path) -> str:
        raw_name = source_path.stem if source_path.is_file() else source_path.name
        normalized = normalize_identifier(raw_name)
        return normalized or "source"

    @staticmethod
    def _normalize_content(content: str) -> str:
        return re.sub(r"\s+", " ", content).strip()

    def _content_sha256(self, content: str) -> str:
        normalized = self._normalize_content(content)
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def _file_sha256(source_path: Path) -> str | None:
        if not source_path.is_file():
            return None

        digest = hashlib.sha256()
        with source_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _resolve_source_title(payload: dict[str, Any], existing_source: Node | None) -> str:
        if existing_source is not None and payload["metadata"].get("kind") == "pdf":
            return payload.get("printed_title") or existing_source.title
        return payload["title"]

    @staticmethod
    def _merge_source_metadata(
        payload: dict[str, Any],
        existing_source: Node | None,
        revision_id: str | None,
        file_sha256: str | None,
        content_sha256: str,
        ingest_name: str,
        source_path: Path,
    ) -> dict[str, Any]:
        metadata = dict(existing_source.metadata) if existing_source is not None else {}
        metadata.update(payload["metadata"])
        metadata.update(
            {
                "current_revision_id": revision_id,
                "file_sha256": file_sha256,
                "content_sha256": content_sha256,
                "latest_path": str(source_path),
                "ingest_name": ingest_name,
            }
        )
        return metadata

    def _chunk_content(self, content: str) -> list[tuple[str, int, int]]:
        """(text, start, end) of each chunk; offsets index the stripped content, text excluded."""
        normalized = content.strip()
        if not normalized:
            return []

        window = max(200, self.settings.chunk_size)
        overlap = min(self.settings.chunk_overlap, window // 2)
        cursor = 0
        chunks: list[tuple[str, int, int]] = []

        while cursor < len(normalized):
            limit = min(len(normalized), cursor + window)
            split = limit
            if limit < len(normalized):
                for marker in ("\n\n", "\n", " "):
                    candidate = normalized.rfind(marker, cursor, limit)
                    if candidate > cursor + (window // 2):
                        split = candidate + len(marker)
                        break

            raw = normalized[cursor:split]
            chunk = raw.strip()
            if chunk:
                start = cursor + len(raw) - len(raw.lstrip())
                chunks.append((chunk, start, start + len(chunk)))

            if split >= len(normalized):
                break

            next_cursor = max(split - overlap, cursor + 1)
            cursor = next_cursor

        return chunks

    @staticmethod
    def _page_starts(payload: dict[str, Any]) -> list[tuple[int, int]] | None:
        """(offset, page number) where each PDF page starts in the stripped content.

        None unless the page sections join to the content as the extractor joined them, so a page
        range is never a guess. Whitespace at the very start (a lone UTF-16 half becomes a space)
        is stripped from the content, so offsets move back by that much; a page of nothing but
        such whitespace starts where the next one does.
        """
        sections = payload.get("sections") or []
        if not sections or not all(isinstance(section.get("page"), int) for section in sections):
            return None
        joined = "\n\n".join(section["text"] for section in sections)
        if joined.strip() != payload["content"].strip():
            return None
        lead = len(joined) - len(joined.lstrip())
        starts, offset = [], 0
        for section in sections:
            starts.append((max(0, offset - lead), section["page"]))
            offset += len(section["text"]) + 2
        return starts

    @staticmethod
    def _pages_of(starts: list[tuple[int, int]], start: int, end: int) -> dict[str, int]:
        offsets = [offset for offset, _page in starts]
        first = starts[bisect.bisect_right(offsets, start) - 1][1]
        last = starts[bisect.bisect_right(offsets, end - 1) - 1][1]
        return {"page_start": first, "page_end": last}

    def _source_text_preview(self, content: str) -> str:
        normalized = content.strip()
        if not normalized:
            return ""

        limit = max(1000, self.settings.chunk_size)
        if len(normalized) <= limit:
            return normalized

        for marker in ("\n\n", "\n", " "):
            candidate = normalized.rfind(marker, 0, limit)
            if candidate >= max(200, limit // 2):
                return normalized[:candidate].strip()

        return normalized[:limit].strip()
