"""Business logic for ingesting artifacts into local stores."""

from __future__ import annotations

import bisect
import hashlib
import itertools
import os
import re
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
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
from rca.extractors.note_sections import heading_paths, note_sections, period_starts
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


def _is_upload(path: str | Path) -> bool:
    """RCA's own copy of a file added in the browser."""
    return Path(path).parent.parts[-2:] == (".rca", "uploads")


def _is_same_file(noted: str, source_path: Path, by_name: bool) -> bool:
    """Whether a noted path is this file: the same path, one that leads to it (a link, or "Notes"
    for "notes"), or the end of its path (old libraries noted relative ones).

    With `by_name` also when one of the two was uploaded and they have one name: a browser does not
    say which folder a file is from, so it is taken for a newer version."""
    if noted == str(source_path):
        return True
    path = Path(noted)
    if not path.is_absolute():
        return source_path.parts[-len(path.parts) :] == path.parts
    if by_name and (_is_upload(noted) or _is_upload(source_path)):
        if _file_name(noted) == _file_name(source_path):
            return True
    try:
        return os.path.samefile(noted, source_path)
    except (OSError, ValueError):
        return False  # one is not there


_LEAST_IN_COMMON = 0.5


def _is_version_of(texts: tuple[str, ...], stored: str) -> bool:
    """Whether a paper is a version of the one stored: half of all their runs of 8 letters are in
    both. Versions had 0.92 and 0.98 of them; of 3.1 million pairs of different papers none had
    more than 0.38 (step 63f). Spaces do not count: old extractors lost them.

    `texts` is the paper as read and with its table headers rebuilt: either may be stored."""

    def runs(whole: str) -> set[str]:
        letters = re.sub(r"\W+", "", whole.lower())
        return {letters[at : at + 8] for at in range(max(1, len(letters) - 7))}

    held = runs(stored)
    return any(
        len(ours & held) >= _LEAST_IN_COMMON * len(ours | held) for ours in map(runs, set(texts))
    )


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

    def ingest_path(
        self, path: str | Path, source_id: str | None = None, may_be_empty: bool = False
    ) -> IngestResult:
        """Add a file, or the newer version of one. `source_id` says which source it belongs to
        when the caller knows; otherwise its path, name and text tell. A note that was emptied in
        RCA `may_be_empty`: it stays, without passages."""
        source_path = Path(os.path.abspath(path))  # to be found again from any folder
        # The hash says which bytes the text is from. When the file is saved meanwhile it is read
        # again; if that does not end, the older hash has it read once more next time.
        for _ in range(3):
            file_sha256 = self._file_sha256(source_path)
            payload = self._extract(source_path)
            if self._file_sha256(source_path) == file_sha256:
                break
        payload = _valid_unicode(payload)
        if not may_be_empty and not any(char.isalnum() for char in payload["content"]):
            metadata = payload["metadata"]
            raise EmptyDocumentError(
                source_path.name, metadata.get("kind"), metadata.get("page_count")
            )
        ingest_name = self._normalize_ingest_name(source_path)
        # Step 41t (6c051f6) stored the hash of the text with its headers rebuilt.
        texts = (payload.get("identity_text", payload["content"]), payload["content"])
        text_hashes = tuple(map(self._content_sha256, texts))
        content_sha256 = text_hashes[0]
        resolution = self._resolve_source(
            source_path=source_path,
            kind=payload["metadata"]["kind"],
            ingest_name=ingest_name,
            file_sha256=file_sha256,
            text_hashes=text_hashes,
            texts=texts,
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
        if payload["title"] in (source_path.stem, source_path.name):
            payload["title"] = self._title_from_name(payload["title"], source_path, source_id)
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
            whole = payload["content"].strip()
            headings = note_sections(whole) if source_kind is NodeKind.note else []
            borders = period_starts(whole, headings)
            chunks = self._chunk_content(payload["content"], borders)
            paths = heading_paths(whole, headings, [start for _, start, _ in chunks])
            for index, ((chunk_text, start, end), path) in enumerate(
                zip(chunks, paths, strict=True)
            ):
                chunk_id = make_chunk_id(source_id, index)
                pages = self._pages_of(page_starts, start, end) if page_starts else {}
                section = chunk_section(spans, chunk_text, start, end)
                # Its title is said already.
                under = " › ".join(path[path[:1] == [source_node.title] :])
                chunk_ids.append(chunk_id)

                chunk_nodes.append(
                    Node(
                        id=chunk_id,
                        kind=NodeKind.chunk,
                        title=" › ".join(
                            filter(None, [f"{source_node.title} #{index + 1}", under])
                        ),
                        text=chunk_text,
                        metadata={
                            "source_id": source_id,
                            "chunk_index": index,
                            "kind": payload["metadata"]["kind"],
                            "revision_id": revision_id,
                            **pages,
                            **({"section": section} if section else {}),
                            **({"under": under} if under else {}),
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
                vector_documents.append(f"{under}\n{chunk_text}" if under else chunk_text)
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
            # From now on it can be found: open questions go by this time (step 72b).
            pending_revision.created_at = datetime.now(UTC)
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
        texts: tuple[str, ...],
        text_extractor: str | None = None,
        known_id: str | None = None,
    ) -> ResolvedSource:
        source_path_str = str(source_path)
        if known_id is not None:
            history = self.graph_store.list_source_revisions(known_id)
            own, matched_by = history[-1] if history else None, "source_id"
        else:
            own = self._read_here_before(source_path, ingest_name, kind, text_hashes, texts)
            matched_by = "path"
        source_id = own.source_id if own is not None else known_id

        def same_text(
            accept: Callable[[SourceRevision], bool],
        ) -> tuple[SourceRevision, str] | None:
            """The latest revision with these bytes, or else this text."""
            found = self.graph_store.find_revision_by_file_hash(file_sha256, kind, accept)
            if found is not None:
                return found, "file_hash"
            for text_hash in text_hashes:
                found = self.graph_store.find_revision_by_content_hash(text_hash, accept)
                if found is not None:
                    return found, "content_hash"
            return None

        def is_now(revision: SourceRevision, same_name: bool) -> bool:
            return self._is_same_document(revision, source_path, kind, text_hashes, same_name)

        if own is not None and kind != "pdf" and _is_upload(source_path):
            # A browser does not say which folder it is from: of the files of this name, it is the
            # one that has this text.
            same = same_text(lambda revision: is_now(revision, True))
            source_id = same[0].source_id if same is not None else source_id

        if source_id is not None:
            # Only compared with its own source: another note may have said the same, and this
            # file's text still belongs here.
            match = same_text(lambda revision: revision.source_id == source_id)
        else:
            # Not read from here before: a file moved here, a second copy of a paper, or an older
            # version of one.
            match = same_text(lambda revision: is_now(revision, True)) or same_text(
                lambda revision: is_now(revision, False)
            )
            if match is None and kind == "pdf":
                match = same_text(lambda revision: revision.source_id.startswith("src:pdf/"))
        if match is not None:
            revision, how = match
            resolved = self._resolve_known_text(
                revision,
                how,
                source_path_str,
                ingest_name,
                kind,
                text_hashes,
                texts,
                text_extractor,
                how == "content_hash"
                or self._seen_at(revision.source_id) != source_path_str
                or revision.ingest_name != ingest_name,
            )
            if resolved is not None:
                return resolved
            own, source_id = None, known_id  # the text it matched was another paper's
        if source_id is None:
            own = self._moved_and_changed(source_path, ingest_name, kind, texts)
            matched_by = "ingest_name"
            source_id = own.source_id if own is not None else None
        if source_id is not None:
            return ResolvedSource(
                source_id=source_id,
                ingest_status=IngestStatus.updated,
                matched_by=matched_by,
                matched_revision=own,
                record_revision=True,
            )

        # The id its name gives, unless another file has it ("C++ notes" and "C# notes").
        digests = [
            hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
            for seed in (_file_name(source_path), source_path_str)
        ]
        names = itertools.chain(
            (ingest_name, f"{ingest_name}-{digests[0]}"),
            (f"{ingest_name}-{digests[1]}-{number}" for number in itertools.count(1)),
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
            if self.graph_store.list_source_revisions(candidate):
                continue
            if self._is_unrevised_source_of(existing, source_path, kind, text_hashes, texts):
                return ResolvedSource(
                    source_id=candidate,
                    ingest_status=IngestStatus.updated,
                    matched_by="legacy_source_id",
                    record_revision=True,
                )
        raise AssertionError("unreachable: the numbers do not end")

    def _is_unrevised_source_of(
        self,
        source: Node,
        source_path: Path,
        kind: str,
        text_hashes: tuple[str, ...],
        texts: tuple[str, ...],
    ) -> bool:
        """Whether a source from before revisions were kept, or whose first ingest failed, is this
        file's: only its entry says which file it was."""
        stored = self._text_of(source.id)
        is_same_text = (
            source.metadata.get("content_sha256") in text_hashes
            or self._content_sha256(stored) in text_hashes
        )
        if kind == "pdf" and is_same_text:
            return True
        seen_at = source.metadata.get("latest_path") or source.metadata.get("path")
        if isinstance(seen_at, str):
            if _file_name(seen_at) != _file_name(source_path):
                return False
            if not _is_same_file(seen_at, source_path, by_name=kind != "pdf"):
                if os.path.exists(seen_at):
                    return False
                if kind != "pdf" and not _is_gone(seen_at):  # its folder is not there either
                    return is_same_text
        # Runs share most of their settings, and notes their template: only papers are compared.
        return kind != "pdf" or _is_version_of(texts, stored)

    def _files_of(self, source_id: str) -> dict[str, str]:
        """The files a source was read from, with the hash of the text last read there. Not one that
        was renamed since, nor one that has a source of its own by now."""
        files: dict[str, str] = {}
        for revision in self.graph_store.list_source_revisions(source_id):
            files.pop(revision.metadata.get("renamed_from"), None)
            files[revision.path] = revision.content_sha256
        return {
            path: text
            for path, text in files.items()
            if (last := self.graph_store.find_revision_by_path(path)) is None
            or last.source_id == source_id
        }

    def _other_files_of(self, source_id: str, source_path: Path, by_name: bool) -> list[str]:
        files = self._files_of(source_id)
        return [path for path in files if not _is_same_file(path, source_path, by_name)]

    def _text_of(self, source_id: str) -> str:
        chunks = map(self.graph_store.get_node, self.graph_store.list_source_chunk_ids(source_id))
        return " ".join(chunk.text or "" for chunk in chunks if chunk is not None)

    def _of_this_name(
        self,
        source_path: Path,
        ingest_name: str,
        kind: str,
        accept: Callable[[str], bool] = lambda _path: True,
    ) -> Iterator[SourceRevision]:
        """The latest revision of each source that has a file of this name, at a path that is
        accepted. That is asked first: it costs no look in the library."""
        files: dict[str, dict[str, str]] = {}
        done: set[str] = set()
        for revision in self.graph_store.find_revisions_by_ingest_name(ingest_name, kind):
            source_id = revision.source_id
            if (
                source_id in done
                or _file_name(revision.path) != _file_name(source_path)
                or not accept(revision.path)
            ):
                continue
            if source_id not in files:
                files[source_id] = self._files_of(source_id)
            if revision.path in files[source_id]:
                done.add(source_id)
                yield revision

    def _read_here_before(
        self,
        source_path: Path,
        ingest_name: str,
        kind: str,
        text_hashes: tuple[str, ...],
        texts: tuple[str, ...],
    ) -> SourceRevision | None:
        """The latest revision read from this file, if its source is still this file's.

        A paper's copies share its source, and the next version of any of them is the paper's;
        another paper that was given the name is not. The source of a note or a run is not this
        file's when another of its files is there with its own text: an older version merged files
        of one name, or whose names look alike, or an upload could be either of two files."""
        own = self.graph_store.find_revision_by_path(str(source_path))
        if own is None or str(source_path) not in self._files_of(own.source_id):
            return None  # not read before, or renamed: a new file has this name
        latest = self.graph_store.find_latest_revision_for_source(own.source_id)
        if latest is not None and latest.content_sha256 in text_hashes:
            return own
        if kind == "pdf":
            return own if _is_version_of(texts, self._text_of(own.source_id)) else None
        by_name = not _is_upload(source_path) or not self._is_shared_name(
            source_path, ingest_name, kind
        )
        others = self._other_files_of(own.source_id, source_path, by_name)
        return None if any(map(os.path.exists, others)) else own

    def _is_shared_name(self, source_path: Path, ingest_name: str, kind: str) -> bool:
        found = self._of_this_name(source_path, ingest_name, kind)
        return len(list(itertools.islice(found, 2))) == 2

    def _moved_and_changed(
        self, source_path: Path, ingest_name: str, kind: str, texts: tuple[str, ...]
    ) -> SourceRevision | None:
        """The latest revision of the one source of this name and kind whose files are all gone;
        for a paper, one with much of this text.

        None when there are two: nobody can tell which it is, and a second entry can be removed
        but a text that was replaced cannot be brought back."""
        by_name = kind != "pdf" and not self._is_shared_name(source_path, ingest_name, kind)
        gone = self._of_this_name(
            source_path,
            ingest_name,
            kind,
            lambda path: _is_same_file(path, source_path, by_name) or _is_gone(path),
        )
        found = [
            revision
            for revision in gone
            if all(map(_is_gone, self._other_files_of(revision.source_id, source_path, by_name)))
            and (kind != "pdf" or _is_version_of(texts, self._text_of(revision.source_id)))
        ]
        return found[0] if len(found) == 1 else None

    def _title_from_name(self, title: str, source_path: Path, source_id: str) -> str:
        """A file's name, after as many of its folders as tell it from the others in the library
        ("run2/metrics"). An upload has no folder to show."""
        folders = [] if _is_upload(source_path) else source_path.parent.parts[1:]
        kind = source_id.split("/")[0]
        titles = self.graph_store.list_source_titles().items()
        taken = {other for id_, other in titles if id_ != source_id and id_.split("/")[0] == kind}
        name = title
        for folder in reversed(folders):
            if name not in taken:
                break
            name = f"{folder}/{name}"
        return name

    def _seen_at(self, source_id: str) -> str | None:
        """The file a source was last read from, also when that changed nothing (a renamed one)."""
        revisions = self.graph_store.list_source_revisions(source_id)
        if revisions:
            return revisions[-1].path
        node = self.graph_store.get_node(source_id)
        return node.metadata.get("latest_path") if node else None

    def _is_same_document(
        self,
        match: SourceRevision,
        source_path: Path,
        kind: str,
        text_hashes: tuple[str, ...],
        same_name: bool,
    ) -> bool:
        """Whether a file not read from here before is the one its text was found in, for which
        that must be the text the source has now.

        A second download of a paper is that paper. A note or a run is another one, even with the
        same text (a template): the first may change or go, and this text with it. Unless the
        first file is gone: it was renamed. Under the same name, it is also enough that it is not
        there: its folder was moved, or is on a drive that is not connected.
        A paper and a note made of its text are two sources."""
        if not match.source_id.startswith(f"src:{kind}/"):
            return False
        if same_name and _file_name(match.path) != _file_name(source_path):
            return False
        is_this_file = _is_same_file(match.path, source_path, by_name=True)
        if kind != "pdf" and not is_this_file and os.path.exists(match.path):
            return False  # known without a look in the library, which may hold it 1,000 times
        latest = self.graph_store.find_latest_revision_for_source(match.source_id)
        if latest is not None and latest.content_sha256 not in (match.content_sha256, *text_hashes):
            return False
        if kind == "pdf":
            return True
        others = self._other_files_of(match.source_id, source_path, by_name=True)
        if same_name:
            return not any(map(os.path.exists, others))
        return all(map(_is_gone, others))

    def _resolve_known_text(
        self,
        match: SourceRevision,
        matched_by: str,
        source_path: str,
        ingest_name: str,
        kind: str,
        text_hashes: tuple[str, ...],
        texts: tuple[str, ...],
        text_extractor: str | None,
        record_unchanged: bool,
    ) -> ResolvedSource | None:
        """How to add a file whose bytes or text match a revision already recorded. None: as a new
        source, for the source has another paper's text by now.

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
        elif (
            source is not None
            and kind == "pdf"
            and not _is_version_of(texts, self._text_of(match.source_id))
        ):
            return None
        else:
            read_again = record = (
                source is None
                or kind != "pdf"  # matched in its own source only, so never a copy
                or source_path == writer.path
                or (
                    ingest_name == latest.ingest_name
                    and (
                        _is_same_file(latest.path, Path(source_path), by_name=False)
                        or _is_gone(latest.path)
                    )
                )
            )
            if not read_again:
                # Unless a failed ingest left this very text in the graph: then finish that one.
                older_copy = source.metadata.get("content_sha256") not in text_hashes
                match = latest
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

    def _chunk_content(
        self, content: str, borders: Sequence[int] = ()
    ) -> list[tuple[str, int, int]]:
        """(text, start, end) of each chunk; offsets index the stripped content, text excluded.
        No chunk goes over one of the borders."""
        normalized = content.strip()
        ends = [border for border in borders if 0 < border < len(normalized)] + [len(normalized)]
        return [
            (text, start + first, start + last)
            for start, end in pairwise([0, *ends])
            for text, first, last in self._chunk_part(normalized[start:end])
        ]

    def _chunk_part(self, normalized: str) -> list[tuple[str, int, int]]:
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
