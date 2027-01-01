"""FastAPI application for RCA endpoints."""

from __future__ import annotations

import asyncio
import copy
import errno
import hashlib
import io
import itertools
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from rca.agent.loop import AgentLoop
from rca.api.note_changes import changes_between
from rca.api.note_help import HelpKind, HelpStoppedError, HelpUnderWayError, NoteHelpers
from rca.api.open_questions import OpenQuestions
from rca.api.outlines import outline_routes
from rca.api.references import reference_routes
from rca.api.scheduler import IngestQueueFull, Scheduler
from rca.api.written_notes import (
    LONGEST,
    NoteChangedError,
    NoteMissingError,
    WrittenNotes,
    as_kept,
)
from rca.config.saved import SavedSettings, SettingsChange, SettingsNotSaved
from rca.config.settings import Settings, get_settings
from rca.contracts.nodes import NodeKind
from rca.contracts.reference import Reference
from rca.contracts.revisions import IngestStatus
from rca.extractors.marks import PaperWords, Place, file_version, letters, paper_words, place_now
from rca.extractors.pdf_extractor import UnreadablePDFError
from rca.extractors.pdf_pages import locate, page_png, page_sizes, page_words
from rca.extractors.plain_files import UnreadableFileError
from rca.flows.fetch_flow import FetchedPaper, FetchError, fetch_paper
from rca.flows.generate_flow import GeneratedAnswer, GenerateFlow, SelectedText, text_sha256
from rca.flows.ingest_flow import EmptyDocumentError, IngestFlow, IngestResult
from rca.flows.note_help_flow import NoteHelpError
from rca.flows.reference_flow import look_up
from rca.flows.retrieve_flow import RetrieveFlow
from rca.flows.summary_flow import SummaryError, summarise
from rca.llm.models import (
    agent_model_choices,
    build_llm_for_model,
    build_model_options,
    fetch_available_model_names,
    fetch_available_model_tags,
    probe_tool_calling_capability_detailed,
    tool_capability,
    tool_refusal_reason,
)
from rca.retrieval.entries import entry_passages, is_entry
from rca.retrieval.own_notes import Scope, kept_passages, paper_of, source_of
from rca.retrieval.runs import RunQuery, joined, shown
from rca.store.backup import write_backup
from rca.store.conversations import (
    ConversationStore,
    DeletedConversationError,
    UnknownConversationError,
)
from rca.store.graph_store import (
    GraphStore,
    KeyTakenError,
    NotesChangedError,
    ReferenceChangedError,
)
from rca.store.home import HomeStore
from rca.store.labels import (
    Colour,
    LabelChangedError,
    LabelError,
    LabelInUseError,
    LabelList,
    LabelStore,
    Meaning,
    UnknownLabelError,
)
from rca.store.notebook import (
    EntryChangedError,
    EntryKind,
    Kind,
    NotebookStore,
    StatusFilter,
    UnknownItemError,
)
from rca.store.outlines import OutlineStore
from rca.store.vector_store import VectorStore, backend_status

logger = logging.getLogger(__name__)


class FetchRequest(BaseModel):
    identifier: str


class PassageRef(BaseModel):
    node_id: str = Field(max_length=300)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PassageCheckRequest(BaseModel):
    # One answer cites a handful; the cap bounds the graph reads of one request.
    passages: list[PassageRef] = Field(max_length=200)


# What the Library can add: papers, notes and experiments.
UPLOADS = {".pdf", ".md", ".txt", ".json", ".yaml", ".yml"}


class LocateRequest(BaseModel):
    source_id: str = Field(max_length=300)
    # The passage as the answer kept it, and the sentence of it to mark.
    text: str = Field(max_length=20_000)
    quote: str = Field(default="", max_length=20_000)
    page: int | None = Field(default=None, ge=1)


def _whole_characters(value: object) -> object:
    """Half an emoji, left where a text is cut, cannot be stored: every save would fail."""
    if not isinstance(value, str):
        return value
    return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


# Of a category or a status. Whether there is one with it, the store says.
LabelId = Annotated[str, Field(max_length=100)]


class PaperWorkChange(BaseModel):
    """What the user keeps about a paper; what is left out stays as it is (step 66)."""

    reading_status: LabelId | None = None  # "": none
    notes: str | None = Field(default=None, max_length=100_000)
    # What the notes were when typing began. Notes that differ from it are not replaced.
    notes_before: str | None = Field(default=None, max_length=100_000)

    _whole = field_validator("notes", "notes_before", mode="before")(_whole_characters)


def _as_kept(value: object) -> object:
    return as_kept(_whole_characters(value)) if isinstance(value, str) else value


class NoteHelpRequest(BaseModel):
    source_id: str
    what: HelpKind


class NoteHelpStop(BaseModel):
    source_id: str


class LineKind(BaseModel):
    """What the user says a line of a note is; null for none of them."""

    text: str
    kind: Literal["result", "decision", "todo", "question"] | None


class NoteText(BaseModel):
    """The text of a note written in RCA (step 72d)."""

    text: str
    # What the note was when typing began. Another text is not replaced.
    before: str
    # Keep what is replaced as an earlier version, whenever the last one was kept.
    keep: bool = False

    _kept = field_validator("text", "before", mode="before")(_as_kept)


class HighlightPlace(BaseModel):
    """The first and the last word: a page from 1, and a word of it from 0 (/source-words)."""

    first_page: int = Field(ge=1, le=100_000)
    first_word: int = Field(ge=0, le=1_000_000)
    last_page: int = Field(ge=1, le=100_000)
    last_word: int = Field(ge=0, le=1_000_000)


class NewHighlight(BaseModel):
    source_id: str = Field(max_length=300)
    kind: LabelId
    place: HighlightPlace
    # The words as the reader saw them. The PDF may have changed since.
    text: str = Field(min_length=1, max_length=4000)


class HighlightChange(BaseModel):
    """What is left out stays as it is."""

    kind: LabelId | None = None
    note: str | None = Field(default=None, max_length=10_000)
    note_before: str | None = Field(default=None, max_length=10_000)

    _whole = field_validator("note", "note_before", mode="before")(_whole_characters)


class NewLabel(BaseModel):
    """A highlight category with its colour, a status, one of the Notebook with what it means, or a
    template with its text."""

    name: str = Field(max_length=1000)
    colour: Colour | Literal[""] = ""
    means: Meaning | Literal[""] = ""
    text: str = Field(default="", max_length=1_000_000)

    _whole = field_validator("name", mode="before")(_whole_characters)
    _kept = field_validator("text", mode="before")(_as_kept)


class LabelChange(BaseModel):
    """What is left out stays as it is; `place`: in its list, from 0."""

    name: str | None = Field(default=None, max_length=1000)
    colour: Colour | None = None
    place: int | None = Field(default=None, ge=0, le=1000)
    text: str | None = Field(default=None, max_length=1_000_000)
    # What the text was when typing began. Another one is not replaced.
    text_before: str | None = Field(default=None, max_length=1_000_000)

    _whole = field_validator("name", mode="before")(_whole_characters)
    _kept = field_validator("text", "text_before", mode="before")(_as_kept)


class SummaryRequest(BaseModel):
    source_id: str = Field(max_length=300)


class RereadRequest(BaseModel):
    source_id: str = Field(max_length=300)


ConversationId = Annotated[str, PathParam(max_length=200)]


class KeptMessage(BaseModel):
    """A message as the app shows it; the app reads the rest of it again itself."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1, max_length=200)
    role: Literal["user", "assistant", "system"]
    content: str

    _whole = field_validator("content", mode="before")(_whole_characters)


class KeptAbout(BaseModel):
    """What the app knows of a conversation: its title, when it was last asked, its choices."""

    model_config = ConfigDict(extra="allow")

    title: str
    timestamp: str
    # The user's own name for it. Not sent: not changed (see ConversationStore.keep); empty: none.
    name: str = Field(default="", max_length=200)

    _whole = field_validator("title", "name", mode="before")(_whole_characters)


class ConversationChange(BaseModel):
    """What changed in a conversation (step 67a); see ConversationStore.keep."""

    about: KeptAbout | None = None
    messages: list[KeptMessage] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    is_whole: bool = False
    is_old: bool = False


class ConversationDeletion(BaseModel):
    """The messages that were shown when it was deleted; see ConversationStore.delete."""

    seen: list[str]
    key: str = Field(min_length=1, max_length=200)


class SavedAnswer(BaseModel):
    """An answer to keep in the notebook, and the question it was given to (step 72a)."""

    conversation_id: str = Field(min_length=1, max_length=200)
    question: KeptMessage | None = None
    answer: KeptMessage


ItemId = Annotated[str, BeforeValidator(_whole_characters), Field(min_length=1, max_length=500)]
EntryTitle = Annotated[str, Field(min_length=1, max_length=500)]
EntryText = Annotated[str, Field(max_length=20_000)]


class AskedIn(BaseModel):
    """The message that did not answer a question, and when that was asked."""

    conversation_id: ItemId
    message_id: ItemId
    asked_at: AwareDatetime | None = None


class NewEntry(BaseModel):
    """A question, an idea or a decision, and what it rests on (step 72b)."""

    # From the app: an entry sent again after a reply that was lost is not a second one.
    id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")
    kind: EntryKind
    title: EntryTitle
    text: EntryText = ""
    status: LabelId = "open"
    links: list[ItemId] = Field(default_factory=list, max_length=200)
    asked_in: AskedIn | None = None

    _whole = field_validator("title", "text", mode="before")(_whole_characters)


class EntryChange(BaseModel):
    """What changes in an entry; `seen`: the `updated_at` with which its words were read."""

    kind: EntryKind | None = None
    title: EntryTitle | None = None
    text: EntryText | None = None
    status: LabelId | None = None
    seen: str | None = None

    _whole = field_validator("title", "text", mode="before")(_whole_characters)


class TurnedDown(BaseModel):
    entry: ItemId
    sources: list[ItemId] = Field(max_length=1000)


class LinksChange(BaseModel):
    entry: ItemId
    add: list[ItemId] = Field(default_factory=list, max_length=200)
    remove: list[ItemId] = Field(default_factory=list, max_length=200)


class TagsChange(BaseModel):
    item: str = Field(max_length=400)
    add: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=50)
    remove: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=50)

    _whole = field_validator("add", mode="before")(
        lambda tags: [_whole_characters(tag) for tag in tags] if isinstance(tags, list) else tags
    )


class ChatRequest(BaseModel):
    query: str
    conversation_id: str | None = None
    model: str | None = None
    messages: list[dict[str, str]] = Field(default_factory=list)
    # Step 34: None means the server's default (Settings.answer_length).
    answer_length: Literal["concise", "balanced", "detailed"] | None = None
    # Step 64: answer from these sources only; None means all. Empty is refused, so a client that
    # lost its choice does not search everything.
    source_ids: list[Annotated[str, Field(max_length=300)]] | None = Field(
        default=None, min_length=1, max_length=2000
    )
    # Step 66b: only papers, or only what the user wrote; None means both.
    scope: Scope | None = None
    # Step 66a: the words of that one source the question is about.
    selection: SelectedText | None = None

    @model_validator(mode="after")
    def _selection_has_its_source(self) -> ChatRequest:
        if self.selection is not None and len(self.source_ids or []) != 1:
            raise ValueError("a selection needs source_ids with the one source it was made in")
        if self.scope is not None and self.source_ids is not None:
            raise ValueError("choose sources, or a scope, not both")
        return self


class RunsRequest(BaseModel):
    query: Annotated[
        RunQuery,
        BeforeValidator(
            lambda query: json.loads(_whole_characters(json.dumps(query, ensure_ascii=False)))
        ),
    ]
    # Those the question was asked of; None: every run.
    source_ids: list[Annotated[str, Field(max_length=300)]] | None = Field(
        default=None, min_length=1, max_length=2000
    )


def _chosen_kwargs(payload: ChatRequest) -> dict[str, Any]:
    """Only what the request names, so the flow's own defaults apply otherwise."""
    chosen = {
        "answer_length": payload.answer_length,
        "source_ids": payload.source_ids,
        "selection": payload.selection,
        "scope": payload.scope,
    }
    return {name: value for name, value in chosen.items() if value is not None}


class AgentRequest(BaseModel):
    # Single-shot: each task runs on its own. Older clients also sent `messages` and `model`;
    # they were always ignored, and extra fields still are.
    query: str


class ModelSelectionRequest(BaseModel):
    model: str


def _follow_uploads(store: GraphStore, upload_dir: Path) -> None:
    """A library put back in another folder (a new computer) names its uploads where they were:
    point each at the file of its name here, if that is the file that was read."""
    notes = store.note_files()  # those that were never read too: they have no revision
    is_note = {source_id for source_id, _, _ in notes}
    for source_id, path, file_sha256 in [*store.list_files(), *notes]:
        if not path:
            continue
        stored, here = Path(path), upload_dir / Path(path).name
        if stored.parent.parts[-2:] != (".rca", "uploads") or stored.parent == upload_dir:
            continue
        try:
            # By its bytes: another paper's file can have the name, and would go when this one is
            # removed. A paper read before these were kept is listed without its PDF instead.
            # The file of a note can have been changed since it was read (step 72d): it is the
            # note's when no other one has it.
            last = store.find_revision_by_path(str(here)) if source_id in is_note else None
            is_own = source_id in is_note and (last is None or last.source_id == source_id)
            if here.is_file() and (
                is_own or (file_sha256 and IngestFlow._file_sha256(here) == file_sha256)
            ):
                store.move_file(source_id, path, str(here))
        except (OSError, sqlite3.Error) as exc:  # the library still opens
            logger.warning("Could not look for %s in %s: %s", stored.name, upload_dir, exc)


def create_app(
    settings: Settings | None = None,
    graph_store: GraphStore | None = None,
    vector_store: VectorStore | None = None,
    retrieve_flow: RetrieveFlow | None = None,
    generate_flow: GenerateFlow | None = None,
    ingest_flow: IngestFlow | None = None,
    agent_loop: AgentLoop | None = None,
    paper_fetcher: Callable[[str], FetchedPaper] | None = None,
    reference_finder: Callable[[str], Reference] | None = None,
) -> FastAPI:
    """Create the RCA FastAPI application."""

    cfg = settings or get_settings()
    # Before anything is built from the settings.
    saved = SavedSettings(cfg)
    picking_model = threading.Lock()
    saved.load()
    store = graph_store or GraphStore(cfg.graph_db_path)
    vectors = vector_store or VectorStore(cfg.vector_dir, cfg.default_collection)
    retrieve = retrieve_flow or RetrieveFlow(
        settings=cfg,
        graph_store=store,
        vector_store=vectors,
    )
    generator = generate_flow or GenerateFlow(
        settings=cfg,
        retrieve_flow=retrieve,
    )
    fetcher = paper_fetcher or fetch_paper
    find_reference = reference_finder or look_up
    ingester = ingest_flow or IngestFlow(
        settings=cfg,
        graph_store=store,
        vector_store=vectors,
    )
    agent = agent_loop or AgentLoop(settings=cfg, retrieve_flow=retrieve)

    def rerankers() -> list[Any]:
        found = {}
        for flow in (retrieve, getattr(generator, "retrieve_flow", None)):
            reranker = getattr(flow, "_reranker", None)
            if reranker is not None:
                found[id(reranker)] = reranker
        return list(found.values())

    def load_rerankers() -> None:
        # At startup, so a missing model shows in /status before the first question.
        for reranker in rerankers():
            load = getattr(reranker, "load", None)
            if callable(load):
                load()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await asyncio.to_thread(load_rerankers)
        yield

    app = FastAPI(title="Research Continuity Agent API", lifespan=lifespan)
    # create_site mounts this app, and a mounted app's startup does not run; it calls this.
    app.state.load_rerankers = load_rerankers
    app.state.agent_tool_capability_cache = {}
    # Answers and ingests share the machine; ingests wait for answers (step 33).
    scheduler = app.state.scheduler = Scheduler()
    router = APIRouter()
    # The only files RCA stores itself: uploads and papers added by identifier. Removing a source
    # deletes its file only here; anything added from disk belongs to the user.
    upload_dir = (cfg.filesystem_root / ".rca" / "uploads").absolute()
    _follow_uploads(store, upload_dir)
    notes = app.state.notes = WrittenNotes(store, ingester, scheduler, upload_dir)
    notes.catch_up()
    note_helpers = app.state.note_helpers = NoteHelpers(
        store, notes, scheduler, lambda: generator.llm
    )

    @contextmanager
    def answering() -> Iterator[None]:
        """An answer is being written; what the user just wrote in a note is read before it."""
        notes.read_now()
        with scheduler.answering():
            yield

    @router.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    def on_disk(raw_path: str) -> Path:
        """Where a stored path points; a relative one is looked for in both roots."""
        path = Path(raw_path).expanduser()
        if path.is_absolute():
            return path.resolve()
        workspace, files = (
            (root / path).expanduser().resolve()
            for root in (cfg.workspace_root, cfg.filesystem_root)
        )
        return files if files.exists() and not workspace.exists() else workspace

    def file_missing(summary: dict[str, Any]) -> bool:
        """A paper whose PDF is not where RCA read it, or where another paper is now: its pages
        cannot be shown."""
        path = summary["metadata"].get("latest_path") or summary["metadata"].get("path")
        is_there = isinstance(path, str) and is_file(path) and not summary["file_is_anothers"]
        return summary["kind"] == "paper" and not is_there

    def is_file(raw_path: str) -> bool:
        """False also for a path that cannot be looked at: a folder without permission, a link to
        itself. One such paper must not take the whole list with it."""
        try:
            return on_disk(raw_path).is_file()
        except (OSError, RuntimeError, ValueError):
            return False

    def outdated(summary: dict[str, Any], missing: bool) -> bool:
        """A paper another version of the PDF reader read, which reading again would improve."""
        reader = getattr(getattr(ingester, "pdf_extractor", None), "name", None)
        return (
            summary["kind"] == "paper"
            and not missing
            and reader is not None
            and summary["text_extractor"] != reader
        )

    @router.get("/sources")
    def list_sources() -> list[dict[str, Any]]:
        rows = [(summary, file_missing(summary)) for summary in store.list_source_summaries()]
        return [
            {
                "id": summary["id"],
                "title": summary["title"],
                "kind": summary["kind"],
                "chunk_count": summary["chunk_count"],
                "latest_path": summary["metadata"].get("latest_path"),
                "content_sha256": summary["metadata"].get("content_sha256"),
                "latest_revision_created_at": summary["latest_revision_created_at"],
                "added_at": summary["created_at"],
                "incomplete": summary["incomplete"],
                "file_missing": missing,
                "outdated": outdated(summary, missing),
                "page_count": summary["metadata"].get("page_count"),
                "pages_without_text": summary["metadata"].get("pages_without_text"),
                "reading_status": summary["reading_status"],
                "has_notes": summary["has_notes"],
                "highlight_count": summary["highlight_count"],
                "reference": summary["reference"],
                "can_be_edited": summary["kind"] == "note"
                and not summary["file_is_anothers"]
                and notes.file_of(summary["metadata"].get("latest_path")) is not None,
            }
            for summary, missing in rows
        ]

    def source_pdf(source_id: str) -> Path:
        """The PDF a source was read from, or the HTTP error that says why it cannot be shown."""
        node = store.get_node(source_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Source not found")

        if node.kind == NodeKind.chunk:
            parent_id = str(node.metadata.get("source_id", ""))
            if not parent_id:
                raise HTTPException(status_code=404, detail="Source not found")
            parent = store.get_node(parent_id)
            if parent is None:
                raise HTTPException(status_code=404, detail="Source not found")
            node = parent

        latest_path = node.metadata.get("latest_path")
        legacy_path = node.metadata.get("path")

        raw_path: str | None = None
        is_legacy_path = False
        if isinstance(latest_path, str) and latest_path:
            raw_path = latest_path
        elif isinstance(legacy_path, str) and legacy_path:
            raw_path = legacy_path
            is_legacy_path = True

        if not raw_path:
            raise HTTPException(status_code=404, detail="PDF path not available")

        try:
            path = on_disk(raw_path)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="PDF file not found on disk") from exc
        if not is_legacy_path:
            root = cfg.filesystem_root.resolve()
            # A paper added from another folder is shown too: its revisions name the file RCA read.
            read = {revision.path for revision in store.list_source_revisions(node.id)}
            if not path.is_relative_to(root) and raw_path not in read:
                raise HTTPException(status_code=403, detail="Path outside allowed root")

        last = store.find_revision_by_path(raw_path)
        is_anothers = last is not None and last.source_id != node.id
        if path.suffix.lower() != ".pdf" or is_anothers or not is_file(raw_path):
            raise HTTPException(status_code=404, detail="PDF file not found on disk")
        return path

    @contextmanager
    def readable(path: Path) -> Iterator[None]:
        try:
            yield
        except UnreadablePDFError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/sources/{source_id:path}/pdf")
    def get_source_pdf(source_id: str) -> FileResponse:
        path = source_pdf(source_id)
        return FileResponse(
            path=path,
            media_type="application/pdf",
            filename=path.name,
            content_disposition_type="inline",
        )

    @router.get("/sources/{source_id:path}/pages/{number}")
    def get_source_page(
        source_id: str, number: int, scale: int = Query(default=2, ge=1, le=4)
    ) -> Response:
        """One page of a paper as a picture, sharper with a higher scale."""
        path = source_pdf(source_id)
        with readable(path):
            picture = page_png(path, number, scale)
        if picture is None:
            raise HTTPException(status_code=404, detail="Page not found")
        return Response(picture, media_type="image/png")

    # Not under /sources/{id}, and neither is the text: a note can be called "pages" or "text".
    @router.get("/source-pages/{source_id:path}")
    def get_source_pages(source_id: str) -> dict[str, Any]:
        """The size of every page, as /passages/locate gives it, with nothing found."""
        path = source_pdf(source_id)
        with readable(path):
            return {"pages": page_sizes(path), "found": []}

    @router.get("/source-words/{source_id:path}")
    def get_source_words(source_id: str, page: int = Query(ge=1)) -> dict[str, Any]:
        """The words of one page of a paper and where they stand; none on a scanned page."""
        path = source_pdf(source_id)
        with readable(path):
            version = file_version(path)
            words = page_words(path, page)
        if words is None:
            raise HTTPException(status_code=404, detail="Page not found")
        return {"words": words, "file_version": version}

    @router.get("/source-text/{source_id:path}")
    def get_source_text(source_id: str) -> dict[str, Any]:
        """The text of a source as RCA read it, put together from its passages."""
        node = store.get_node(source_id)
        if node is None or node.kind == NodeKind.chunk:
            raise HTTPException(status_code=404, detail="Source not found")
        if node.kind is NodeKind.note:
            # An export has what was written a moment ago.
            notes.read_now(source_id=source_id)
        text = ""
        for chunk_id in store.list_source_chunk_ids(node.id):
            chunk = store.get_node(chunk_id)
            text = joined(text, chunk.text or "", cfg.chunk_overlap) if chunk else text
        path = str(node.metadata.get("latest_path") or "").lower()
        return {
            "id": node.id,
            "title": node.title,
            "kind": node.kind.value,
            "text": text,
            "is_markdown": node.kind == NodeKind.note and path.endswith(".md"),
        }

    @contextmanager
    def note_errors() -> Iterator[None]:
        try:
            yield
        except NoteMissingError as exc:
            detail = "This note is no longer in your library, or cannot be changed here."
            raise HTTPException(status_code=404, detail=detail) from exc
        except NoteChangedError as exc:
            detail = "This note was changed in another window."
            raise HTTPException(status_code=409, detail=detail) from exc
        except UnreadableFileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/note-text/{source_id:path}")
    def get_note_text(source_id: str) -> dict[str, Any]:
        """The text of a note as it was saved, to go on writing it."""
        with note_errors():
            return notes.text(source_id)

    @router.put("/note-text/{source_id:path}")
    def save_note_text(source_id: str, note: NoteText) -> dict[str, Any]:
        """Save a note. With an ID that is not there yet, "src:note/note-" and 32 hexadecimal
        digits, and nothing `before`, it is a new one."""
        if len(note.text.encode()) > LONGEST:
            detail = "A note can have at most a million characters. Go on in a new one."
            raise HTTPException(status_code=422, detail=detail)
        with note_errors():
            return notes.save(source_id, note.text, note.before, note.keep)

    @router.get("/note-versions/{source_id:path}")
    def get_note_versions(source_id: str) -> dict[str, Any]:
        return {"versions": store.note_versions(source_id)}

    @router.get("/note-version/{version_id}/{source_id:path}")
    def get_note_version(
        version_id: Annotated[int, PathParam(le=2**63 - 1)], source_id: str
    ) -> dict[str, str]:
        text = store.note_version(source_id, version_id)
        if text is None:
            raise HTTPException(status_code=404, detail="This version is no longer there.")
        return {"text": text}

    @router.get("/note-changes/{version_id}/{source_id:path}")
    def get_note_changes(
        version_id: Annotated[int, PathParam(le=2**63 - 1)], source_id: str
    ) -> dict[str, Any]:
        """What changed in a note since an earlier version."""
        before = get_note_version(version_id, source_id)["text"]
        return {"changes": changes_between(before, get_note_text(source_id)["text"])}

    @router.get("/note-help/{source_id:path}")
    def get_note_help(source_id: str) -> dict[str, Any]:
        """What the model said of a note, whether that is about the text of now, and how far it is
        when it is reading the note."""
        with note_errors():
            return note_helpers.shown(source_id)

    @router.post("/note-help")
    def ask_note_help(payload: NoteHelpRequest) -> dict[str, Any]:
        """Has the default model read a note, and keeps what it said in place of the last."""
        try:
            with note_errors():
                return note_helpers.run(payload.source_id, payload.what)
        except HTTPException:
            raise
        except HelpUnderWayError as exc:
            detail = "RCA is reading this note already."
            raise HTTPException(status_code=409, detail=detail) from exc
        except HelpStoppedError:
            return get_note_help(payload.source_id)
        except NoteHelpError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("Help with %s failed", payload.source_id, exc_info=True)
            detail = f"The note could not be read: {_exception_message(exc)}"
            raise HTTPException(status_code=502, detail=detail) from exc

    @router.post("/note-help/stop")
    def stop_note_help(payload: NoteHelpStop) -> dict[str, str]:
        note_helpers.stop(payload.source_id)
        return {"id": payload.source_id}

    @router.patch("/note-help/{source_id:path}")
    def change_note_help(source_id: str, line: LineKind) -> dict[str, Any]:
        with note_errors():
            return note_helpers.say_kind(source_id, line.text, line.kind)

    @router.get("/sources/{source_id:path}")
    def get_source(source_id: str) -> dict[str, Any]:
        node = store.get_node(source_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Source not found")

        revisions = [
            revision.model_dump(mode="json") for revision in store.list_source_revisions(node.id)
        ]

        return {
            "id": node.id,
            "title": node.title,
            "kind": node.kind.value,
            "text": node.text,
            "metadata": node.metadata,
            "created_at": node.created_at.isoformat(),
            "chunk_count": len(store.list_source_chunk_ids(node.id)),
            "revisions": revisions,
            "incomplete": store.source_is_incomplete(node.id),
        }

    @router.delete("/sources/{source_id:path}")
    def delete_source(source_id: str) -> dict[str, Any]:
        # Not while a file is being added: a newer version of this very note may be under way.
        with scheduler.between_ingests(), notes.lock:
            return remove_source(source_id)

    def remove_source(source_id: str) -> dict[str, Any]:
        node = store.get_node(source_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Source not found")

        # Every file the source was read from, not only the latest: an upload followed by the same
        # paper added from disk leaves the upload in an older revision.
        paths = {revision.path for revision in store.list_source_revisions(source_id)}
        latest_path = node.metadata.get("latest_path")
        if isinstance(latest_path, str) and latest_path:
            paths.add(latest_path)

        # Vectors first, then the graph: if either fails, the source is still in the library and
        # removing it again finishes the job. Graph first left orphaned vectors when the vector
        # step failed, and the source could no longer be removed (404).
        chunk_ids = store.list_source_chunk_ids(source_id)
        # Flag the source as not fully indexed first: if the graph step then fails, the source is
        # listed without vectors, and the flag makes the UI say so and the next add rewrite it.
        store.set_metadata_field(source_id, "current_revision_id", "removal-in-progress")
        if chunk_ids:
            vectors.delete_texts(chunk_ids)
        store.delete_source(source_id)

        uploads = upload_dir.resolve()
        file_deleted = False
        for path in sorted(paths):
            stored = Path(path).expanduser().absolute()
            # A real file directly in the uploads folder, which no other source was read from;
            # a link is never followed, wherever it points.
            if (
                stored.parent.resolve() == uploads
                and stored.is_file()
                and not stored.is_symlink()
                and store.find_revision_by_path(path) is None
            ):
                stored.unlink(missing_ok=True)
                file_deleted = True

        return {"deleted": source_id, "file_deleted": file_deleted}

    def chat_flow(payload: ChatRequest) -> tuple[Any, str]:
        """The flow and model for one chat request; a different model is request-scoped."""
        if not payload.query.strip():
            raise HTTPException(status_code=400, detail="Query must not be empty")
        default_model = (
            cfg.openai_chat_model
            if cfg.llm_backend == "openai_compatible"
            else cfg.generation_model
        )
        model = payload.model or default_model
        flow = generator
        if payload.model and payload.model != default_model:
            # Request-scoped: a copy with its own client, so neither the shared flow nor the
            # default model changes, and an overlapping request keeps its own model.
            flow = copy.copy(generator)
            flow.llm = build_llm_for_model(cfg, payload.model)
            if getattr(generator, "rewrite_llm", None) is generator.llm:
                flow.rewrite_llm = flow.llm
        return flow, model

    @router.get("/runs")
    def list_runs() -> dict[str, Any]:
        """The experiment runs and their values, to choose from (step 68)."""
        runs = generator.runs()
        if runs is None:
            return {"runs": [], "fields": []}
        measures = set(runs.measures)
        return {
            "runs": [
                {
                    "id": run.id,
                    "name": run.name,
                    "measures": {
                        name: shown(value) for name, value in run.values.items() if name in measures
                    },
                }
                for run in runs.runs
            ],
            "fields": [
                {
                    "name": name,
                    "values": [shown(value) for value in values[:50]],
                    "is_measure": name in measures,
                }
                for name, values in runs.fields.items()
            ],
        }

    @router.post("/runs/compare")
    def compare_runs(payload: RunsRequest) -> dict[str, Any]:
        """The answer to what the user asks of the runs, in the shape of /chat; no model."""
        runs = generator.runs(payload.source_ids)
        if runs is None:
            raise HTTPException(status_code=404, detail="These runs are no longer in the library")
        return _chat_payload(generator.compare_runs(payload.query, runs), "")

    @router.post("/chat")
    def chat(payload: ChatRequest) -> dict[str, Any]:
        flow, model = chat_flow(payload)
        try:
            with answering():
                result = flow.generate_answer(
                    payload.query,
                    conversation_messages=payload.messages,
                    **_chosen_kwargs(payload),
                )
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Generation failed for model {model}: {_exception_message(exc)}",
            ) from exc
        return _chat_payload(result, model)

    @router.post("/chat/stream")
    async def chat_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
        """Server-sent events: `stage` while working, `token` pieces of the draft answer while
        the model writes it, then one `final` (the /chat payload) or one `error`. A client that
        disconnects stops the request at the next stage or token."""
        flow, model = chat_flow(payload)
        loop = asyncio.get_running_loop()
        events: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        stopped = threading.Event()
        started = time.perf_counter()

        def emit(name: str, data: dict[str, Any]) -> None:
            # From the worker thread to the event loop, without a second thread polling.
            loop.call_soon_threadsafe(events.put_nowait, (name, data))

        def on_stage(name: str) -> None:
            if stopped.is_set():
                raise _ChatStopped
            emit(
                "stage", {"stage": name, "elapsed_ms": int((time.perf_counter() - started) * 1000)}
            )

        def on_token(text: str) -> None:
            # Raising here leaves the model's read loop, which closes its connection.
            if stopped.is_set():
                raise _ChatStopped
            if text:
                emit("token", {"text": text})

        def work() -> None:
            try:
                with answering():
                    result = flow.generate_answer(
                        payload.query,
                        conversation_messages=payload.messages,
                        on_stage=on_stage,
                        on_token=on_token,
                        **_chosen_kwargs(payload),
                    )
                emit("final", _chat_payload(result, model))
            except _ChatStopped:
                emit("stopped", {})
            except Exception as exc:
                detail = f"Generation failed for model {model}: {_exception_message(exc)}"
                emit("error", {"detail": detail})

        async def stream():
            # ponytail: one default-executor thread per stream for the whole generation; after a
            # stop, a rewrite or facts-check call already running still finishes (the answer call
            # streams and ends at its next token).
            worker = loop.run_in_executor(None, work)
            try:
                while True:
                    try:
                        name, data = await asyncio.wait_for(events.get(), timeout=0.5)
                    except TimeoutError:
                        name, data = "", {}
                    if name == "stopped":
                        return
                    if name:
                        yield f"event: {name}\ndata: {json.dumps(data)}\n\n"
                        if name in ("final", "error"):
                            return
                    # After every event too: while tokens flow, the wait above never times out.
                    if await request.is_disconnected():
                        return
            finally:
                # Disconnect, cancellation or the end: the next stage callback raises.
                stopped.set()
                del worker

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/agent")
    def agent_chat(payload: AgentRequest) -> dict[str, Any]:
        if not payload.query.strip():
            raise HTTPException(status_code=400, detail="Query must not be empty")

        cache: dict[str, dict[str, Any]] = app.state.agent_tool_capability_cache
        # Never switch models behind the user's back: say what is wrong and let them pick.
        if tool_capability(cfg, cache, cfg.agent_model) is False:
            reason = tool_refusal_reason(cfg, cache, cfg.agent_model)
            raise HTTPException(
                status_code=409,
                detail=(
                    f"The agent model {cfg.agent_model} cannot call tools"
                    f"{f' (Ollama: {reason})' if reason else ''}. "
                    "Pick another model in the model picker."
                ),
            )

        with answering():
            result = agent.run(payload.query)
        return {
            "answer": result.answer,
            "trace": result.trace.model_dump(mode="json"),
            "error": result.error,
            "model": result.trace.model,
        }

    @router.get("/models")
    def list_models() -> dict[str, Any]:
        current_model = (
            cfg.openai_chat_model
            if cfg.llm_backend == "openai_compatible"
            else cfg.generation_model
        )
        names = fetch_available_model_names(cfg, current_model)
        options = build_model_options(cfg, names, current_model)
        return {
            "models": [option.name for option in options],
            "current": current_model,
            "recommended": [
                option.model_dump(mode="json") for option in options if option.recommended
            ],
            "other": [
                option.model_dump(mode="json") for option in options if not option.recommended
            ],
        }

    @router.post("/models/select")
    def select_model(payload: ModelSelectionRequest) -> dict[str, Any]:
        selected = payload.model.strip()
        if not selected:
            raise HTTPException(status_code=400, detail="Model must not be empty")

        previous = (
            cfg.openai_chat_model
            if cfg.llm_backend == "openai_compatible"
            else cfg.generation_model
        )

        # Kept and used in one step: of two picks at once, the one saved is the one that answers.
        with picking_model:
            if cfg.llm_backend == "openai_compatible":
                saved.change(openai_chat_model=selected)
            else:
                saved.change(generation_model=selected)
            # Rewrites follow the answer model unless a separate rewrite model was set up;
            # otherwise the startup model stays loaded beside the new one.
            rewrites_follow = getattr(generator, "rewrite_llm", None) is generator.llm
            generator.llm = build_llm_for_model(cfg, selected)
            if rewrites_follow:
                generator.rewrite_llm = generator.llm

        current = (
            cfg.openai_chat_model
            if cfg.llm_backend == "openai_compatible"
            else cfg.generation_model
        )
        _log_ollama_processes(cfg, f"models/select {previous} -> {current}")
        return {"model": current}

    def current_settings() -> dict[str, Any]:
        return {
            **{name: getattr(cfg, name) for name in SettingsChange.model_fields},
            "backend": cfg.llm_backend,
            "files_folder": str(cfg.filesystem_root.resolve()),
            "data_folder": str(cfg.data_dir.resolve()),
        }

    @app.exception_handler(SettingsNotSaved)
    def not_saved(_request: Request, exc: SettingsNotSaved) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=500)

    @router.get("/settings")
    def read_settings() -> dict[str, Any]:
        return current_settings()

    @router.patch("/settings")
    def change_settings(payload: SettingsChange) -> dict[str, Any]:
        """Change what is given, now and for the next start (step 62)."""
        changes = payload.model_dump(exclude_unset=True)
        if changes:
            saved.change(**changes)
        if "llm_keep_alive" in changes:
            # The one value a client keeps for itself; the others are read at each use.
            for client in (
                getattr(generator, "llm", None),
                getattr(generator, "rewrite_llm", None),
                getattr(agent, "llm", None),
                getattr(vectors, "embedding_client", None),
            ):
                if hasattr(client, "keep_alive"):
                    client.keep_alive = cfg.llm_keep_alive
        return current_settings()

    @router.get("/agent/models")
    def list_agent_models(refresh: bool = False) -> dict[str, Any]:
        cache: dict[str, dict[str, Any]] = app.state.agent_tool_capability_cache
        if refresh:
            cache.clear()
        return {
            "models": agent_model_choices(cfg),
            "current": cfg.agent_model,
            "current_capable": tool_capability(cfg, cache, cfg.agent_model),
        }

    @router.get("/agent/models/diagnostics")
    def list_agent_models_diagnostics() -> dict[str, Any]:
        # Probes every installed model on request; the pickers never do this.
        tag_map: dict[str, dict[str, Any]] = {}
        for entry in fetch_available_model_tags(cfg):
            name = entry.get("name")
            if isinstance(name, str):
                tag_map[name] = {
                    "id": entry.get("digest") or entry.get("model") or entry.get("id"),
                    "size": entry.get("size"),
                    "modified_at": entry.get("modified_at"),
                }

        records: list[dict[str, Any]] = []
        for name in agent_model_choices(cfg):
            probe = probe_tool_calling_capability_detailed(cfg, name)
            records.append(
                {
                    "name": name,
                    "present_in_ollama_tags": name in tag_map,
                    "ollama_tag": tag_map.get(name, {}),
                    "capable": bool(probe.get("capable")),
                    "probed_tag": probe.get("probed_tag"),
                    "http_status": probe.get("http_status"),
                    "error_message": probe.get("error_message", ""),
                    "error_body": probe.get("error_body", ""),
                    "cached": False,
                    "probe_path": probe.get("probe_path", "tool_probe"),
                }
            )

        return {
            "backend": cfg.llm_backend,
            "current_model": cfg.agent_model,
            "tool_capable_models": [record["name"] for record in records if record["capable"]],
            "records": records,
        }

    @router.post("/agent/models/reprobe")
    def reprobe_agent_models() -> dict[str, Any]:
        cache: dict[str, dict[str, Any]] = app.state.agent_tool_capability_cache
        cache.clear()
        return {
            "current": cfg.agent_model,
            "current_capable": tool_capability(cfg, cache, cfg.agent_model),
            "models": agent_model_choices(cfg),
            "reprobed": [cfg.agent_model],
        }

    @router.post("/agent/models/select")
    def select_agent_model(payload: ModelSelectionRequest) -> dict[str, Any]:
        selected = payload.model.strip()
        if not selected:
            raise HTTPException(status_code=400, detail="Model must not be empty")

        previous = cfg.agent_model

        cache: dict[str, dict[str, Any]] = app.state.agent_tool_capability_cache
        if tool_capability(cfg, cache, selected) is False:
            raise HTTPException(
                status_code=400,
                detail="Selected model is not tool-calling capable for agent mode",
            )

        with picking_model:
            saved.change(agent_model=selected)
            agent.llm = build_llm_for_model(cfg, selected)

        _log_ollama_processes(cfg, f"agent/models/select {previous} -> {cfg.agent_model}")

        return {"model": cfg.agent_model}

    @router.get("/agent/status")
    def agent_status() -> dict[str, Any]:
        cache: dict[str, dict[str, Any]] = app.state.agent_tool_capability_cache
        return {
            "model": cfg.agent_model,
            # None: Ollama could not be asked right now.
            "tool_calling_capable": tool_capability(cfg, cache, cfg.agent_model),
            "backend": cfg.llm_backend,
            "ollama_connected": _is_ollama_connected(cfg),
        }

    @contextmanager
    def ingest_turn() -> Iterator[None]:
        """This ingest's turn (step 33); a full queue is a 429 the Library shows per file."""
        try:
            with scheduler.ingesting():
                yield
        except IngestQueueFull as exc:
            raise HTTPException(
                status_code=429,
                detail="RCA is busy adding other papers. Try this file again in a moment.",
                headers={"Retry-After": "10"},
            ) from exc

    def store_and_ingest(read: Callable[[int], bytes], original_name: str) -> IngestResult:
        """Store a file in the uploads folder and ingest it; shared by upload and fetch.

        A note or an experiment of the same name is a newer version of that file: it takes the
        place of the stored one, and of its text in the library. Two PDFs of one name can be two
        papers, so both are kept.
        """
        suffix = Path(original_name).suffix.lower()
        upload_dir.mkdir(parents=True, exist_ok=True)

        # Hash the upload before it gets a name, so the same file is never stored twice.
        incoming = upload_dir / f".incoming-{uuid.uuid4().hex}{suffix}"
        digest = hashlib.sha256()
        try:
            with incoming.open("wb") as handle:
                for block in iter(lambda: read(1024 * 1024), b""):
                    digest.update(block)
                    handle.write(block)
            with ingest_turn():
                return replace_and_ingest(incoming, original_name, digest.hexdigest())
        finally:
            incoming.unlink(missing_ok=True)

    def replace_and_ingest(incoming: Path, original_name: str, file_sha256: str) -> IngestResult:
        """Give a stored file its name and ingest it. All in one turn: nothing else may read,
        replace or remove the file between its move and the ingest, or its way back."""
        suffix = incoming.suffix
        restore: Path | None = None
        if suffix == ".pdf":
            # Already stored (possibly by an ingest that failed half-way): ingest that file
            # again, which repairs an incomplete source and is a no-op otherwise. Only if it
            # still holds these bytes: a file edited on disk since must not replace the upload.
            existing = store.find_source_by_file_hash(file_sha256)
            stored = existing.metadata.get("latest_path") if existing else None
            if isinstance(stored, str) and stored:
                stored_path = Path(stored)
                if not is_file(stored):
                    # A stored upload that is gone gets these bytes back under its own name, so
                    # the source is repaired instead of a second one being created.
                    restore = stored_path if stored_path.parent == upload_dir else None
                elif IngestFlow._file_sha256(stored_path) == file_sha256:
                    return ingester.ingest_path(stored_path)

        stem = Path(original_name).stem
        candidates = itertools.chain(
            [restore] if restore else [],
            [upload_dir / f"{stem}{suffix}"],
            (upload_dir / f"{stem}-{n}{suffix}" for n in itertools.count(1)),
        )
        earlier: Path | None = None
        is_placed = False
        for candidate in candidates:
            if suffix != ".pdf" and candidate.is_file() and not candidate.is_symlink():
                earlier = upload_dir / f".earlier-{uuid.uuid4().hex}{suffix}"
                break
            try:
                # Claim the name atomically, so nothing already there is overwritten.
                os.close(os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except FileExistsError:
                continue

        def undo() -> None:
            if is_placed and candidate.is_file():
                if IngestFlow._file_sha256(candidate) != file_sha256:
                    return  # changed in RCA meanwhile: that is the note now
            if earlier is None:
                candidate.unlink(missing_ok=True)
            elif is_placed:
                os.replace(earlier, candidate)

        try:
            try:
                with notes.lock:  # no save between the look at the old text and its end
                    if earlier is not None:
                        shutil.copy2(candidate, earlier)
                        notes.keep_replaced(candidate, by=incoming)
                    os.replace(incoming, candidate)
                    is_placed = True
                result = ingester.ingest_path(candidate)
            except Exception:
                # Keep the file only if the graph already points at it (a later step failed);
                # uploading it again then repairs the source.
                written = store.find_source_by_file_hash(file_sha256)
                if written is None or written.metadata.get("latest_path") != str(candidate):
                    with notes.lock:
                        undo()
                raise
        finally:
            if earlier is not None:
                earlier.unlink(missing_ok=True)
        unchanged = result.ingest_status == IngestStatus.unchanged
        if unchanged and store.find_revision_by_path(str(candidate)) is None:
            # A copy of an older version records nothing: no source points at this file, so
            # removing the source would leave it behind.
            candidate.unlink(missing_ok=True)
        return result

    @router.post("/sources/ingest")
    def ingest_source(file: UploadFile = File(...)) -> dict[str, Any]:
        if not file.filename:
            raise HTTPException(status_code=400, detail="Uploaded file must include a filename")

        # One spelling for an accented name: macOS and browsers send either.
        original_name = unicodedata.normalize("NFC", Path(file.filename).name)
        if Path(original_name).suffix.lower() not in UPLOADS:
            raise HTTPException(
                status_code=400,
                detail=f"{original_name} is not a paper (.pdf), a note (.md, .txt) "
                "or an experiment (.json, .yaml, .yml).",
            )
        try:
            return store_and_ingest(file.file.read, original_name).model_dump(mode="json")
        except (EmptyDocumentError, UnreadableFileError, UnreadablePDFError) as exc:
            raise HTTPException(status_code=422, detail=exc.for_file(original_name)) from exc
        except OSError as exc:
            if exc.errno != errno.ENAMETOOLONG:
                raise
            detail = (
                f"{original_name[:40]}…: the file name is too long. Shorten it and add it again."
            )
            raise HTTPException(status_code=422, detail=detail) from exc

    @router.post("/sources/fetch")
    def fetch_source(payload: FetchRequest) -> dict[str, Any]:
        if not cfg.enable_downloads:
            raise HTTPException(status_code=403, detail="Downloads are turned off in Settings.")
        try:
            paper = fetcher(payload.identifier)
        except FetchError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        try:
            result = store_and_ingest(io.BytesIO(paper.pdf).read, paper.file_name)
        except (EmptyDocumentError, UnreadablePDFError) as exc:
            raise HTTPException(status_code=422, detail=exc.for_file(paper.file_name)) from exc
        # After the ingest, so it is recorded even when the file was already in the library.
        store.set_metadata_field(result.source_id, "origin", paper.origin)
        if store.reference(result.source_id) is None:
            # The paper is there without them too, and they can be asked for later.
            with suppress(FetchError, KeyError, KeyTakenError, ReferenceChangedError):
                found = find_reference(paper.origin["identifier"])
                store.keep_reference(result.source_id, found, before=None)
        return {**result.model_dump(mode="json"), "title": paper.title, "origin": paper.origin}

    @router.post("/sources/reread")
    def reread_source(payload: RereadRequest) -> dict[str, Any]:
        """Read a paper's PDF again, for what this version reads better (step 62)."""
        with ingest_turn():
            # Looked up in its turn: the paper may have been removed while this waited.
            path = source_pdf(payload.source_id)
            node = store.get_node(payload.source_id)
            if node is None or node.kind == NodeKind.chunk:
                raise HTTPException(status_code=404, detail="Source not found")
            read_from = node.metadata.get("file_sha256")
            if read_from and IngestFlow._file_sha256(path) != read_from:
                raise HTTPException(
                    status_code=409,
                    detail=f"{path.name} is not the file this paper was read from: it changed "
                    "since. Add it in the Library if it is a newer version.",
                )
            try:
                # Told which paper it is: one added long ago has no history to find it by.
                result = ingester.ingest_path(path, source_id=payload.source_id)
            except (EmptyDocumentError, UnreadablePDFError) as exc:
                raise HTTPException(status_code=422, detail=exc.for_file(path.name)) from exc
            return result.model_dump(mode="json")

    def paper(source_id: str) -> str:
        node = store.get_node(source_id)
        if node is None or node.kind is not NodeKind.paper:
            raise HTTPException(status_code=404, detail="This paper is not in your library.")
        return node.id

    label_store = LabelStore(store.connect)

    @contextmanager
    def label_errors(gone: int = 422) -> Iterator[None]:
        try:
            yield
        except UnknownLabelError as exc:
            raise HTTPException(status_code=gone, detail=str(exc)) from exc
        except LabelError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except LabelChangedError as exc:
            detail = "This was changed in another window."
            raise HTTPException(status_code=409, detail=detail) from exc
        except LabelInUseError as exc:
            detail = "Something has it by now. Choose what that gets instead."
            raise HTTPException(status_code=409, detail=detail) from exc

    @router.get("/labels")
    def get_labels() -> dict[str, Any]:
        """The highlight categories, the reading statuses and the statuses of questions, ideas and
        decisions, and the templates for notes, each list in its order, and how many things have each (step 66a-3)."""
        return label_store.all()

    @router.post("/labels/{of}")
    def add_label(of: LabelList, new: NewLabel) -> dict[str, str]:
        with label_errors():
            return {"id": label_store.add(of, new.name, new.colour, new.means, new.text)}

    @router.patch("/labels/{of}/{label_id}")
    def change_label(of: LabelList, label_id: str, change: LabelChange) -> dict[str, str]:
        # As for a note: what was typed can then be copied, not saved again.
        with label_errors(gone=404 if of == "template" else 422):
            label_store.change(of, label_id, **change.model_dump(exclude_none=True))
        return {"id": label_id}

    @router.delete("/labels/{of}/{label_id}")
    def remove_label(of: LabelList, label_id: str, to: str | None = None) -> dict[str, str]:
        """`to`: what everything that has it gets instead, in the same moment."""
        with label_errors():
            label_store.remove(of, label_id, to)
        return {"id": label_id}

    summaries_under_way: set[str] = set()
    summaries_lock = threading.Lock()

    @router.get("/paper-work/{source_id:path}")
    def get_paper_work(source_id: str) -> dict[str, Any]:
        """The reading status, notes and summary of a paper, and whether one is being written."""
        # Asked first: a summary that ends in between is then in the answer, or asked for again.
        is_being_summarised = paper(source_id) in summaries_under_way
        return {**store.paper_work(source_id), "is_being_summarised": is_being_summarised}

    @router.patch("/paper-work/{source_id:path}")
    def change_paper_work(source_id: str, change: PaperWorkChange) -> dict[str, Any]:
        values = change.model_dump(exclude_none=True, exclude={"notes_before"})
        paper(source_id)
        try:
            with label_errors():
                is_kept = not values or store.keep_paper_work(
                    source_id, notes_before=change.notes_before, **values
                )
            if not is_kept:
                raise HTTPException(status_code=404, detail="This paper is not in your library.")
        except NotesChangedError as exc:
            detail = "Your notes were changed in another window."
            raise HTTPException(status_code=409, detail=detail) from exc
        return get_paper_work(source_id)

    def words_of(source_id: str) -> PaperWords | None:
        """The words of a paper, or None when its PDF is gone or cannot be read."""
        try:
            return paper_words(source_pdf(source_id))
        except (HTTPException, UnreadablePDFError, OSError):
            return None

    def shown_highlight(row: dict[str, Any], words: PaperWords | None) -> dict[str, Any]:
        """A highlight with the place its words have now: null when they are not found."""
        now = place_now(row, words)
        return {
            **{name: row[name] for name in ("id", "kind", "note", "text", "created_at")},
            "page": now.first_page if now else row["first_page"],
            "place": now._asdict() if now else None,
        }

    @router.get("/highlights/{source_id:path}")
    def get_highlights(source_id: str) -> dict[str, Any]:
        """The words marked in a paper, in reading order."""
        words = words_of(paper(source_id))
        rows = store.highlights(source_id)
        shown = [(shown_highlight(row, words), row) for row in rows]

        def order(item: tuple[dict[str, Any], dict[str, Any]]) -> tuple[int, int]:
            place = item[0]["place"] or item[1]
            return place["first_page"], place["first_word"]

        shown.sort(key=order)
        # Without its PDF nobody can say whether the words are still in it.
        return {
            "highlights": [item for item, _ in shown],
            "is_pdf_read": words is not None,
            # The same as with /source-words, or the places do not go with those words.
            "file_version": words.file if words else None,
        }

    @router.post("/highlights")
    def add_highlight(new: NewHighlight) -> dict[str, Any]:
        path = source_pdf(paper(new.source_id))
        with readable(path):
            words = paper_words(path)
            marked = words.mark(Place(**new.place.model_dump()))
        if not letters(new.text):
            detail = "There is nothing in these words to find them by again."
            raise HTTPException(status_code=422, detail=detail)
        if marked is None or letters(marked.text) != letters(new.text):
            detail = "The PDF of this paper has changed. Open it again and select the words there."
            raise HTTPException(status_code=409, detail=detail)
        # Marked before, perhaps in an older version of the paper: it only gets the new kind.
        for row in store.highlights(new.source_id):
            if shown_highlight(row, words)["place"] == new.place.model_dump():
                with label_errors():
                    store.change_highlight(row["id"], kind=new.kind)
                return shown_highlight(row | {"kind": new.kind}, words)
        kept = {
            "text": marked.text,
            "text_before": marked.before,
            "text_after": marked.after,
            "alike": marked.alike,
            "version": marked.version,
            **new.place.model_dump(),
        }
        with label_errors():
            highlight_id = store.add_highlight(new.source_id, new.kind, kept)
        row = store.highlight(highlight_id) if highlight_id else None
        if row is None:
            raise HTTPException(status_code=404, detail="This paper is not in your library.")
        return shown_highlight(row, words)

    @router.patch("/highlight/{highlight_id}")
    def change_highlight(highlight_id: str, change: HighlightChange) -> dict[str, Any]:
        values = change.model_dump(exclude_none=True, exclude={"note_before"})
        try:
            if values:
                with label_errors():
                    store.change_highlight(highlight_id, note_before=change.note_before, **values)
        except NotesChangedError as exc:
            detail = "This note was changed in another window."
            raise HTTPException(status_code=409, detail=detail) from exc
        row = store.highlight(highlight_id)
        if row is None:
            raise HTTPException(status_code=404, detail="This highlight was removed.")
        return {name: row[name] for name in ("id", "kind", "note")}

    @router.delete("/highlight/{highlight_id}")
    def remove_highlight(highlight_id: str) -> dict[str, Any]:
        """Also fine when it is gone already: two windows can remove the same one."""
        store.remove_highlight(highlight_id)
        return {"id": highlight_id}

    @router.post("/paper-summary")
    def write_summary(payload: SummaryRequest) -> dict[str, Any]:
        """Write the summary of a paper with the default model, and keep it in place of the last."""
        source_id = paper(payload.source_id)
        with summaries_lock:
            if source_id in summaries_under_way:
                detail = "The summary of this paper is already being written."
                raise HTTPException(status_code=409, detail=detail)
            summaries_under_way.add(source_id)
        try:
            with scheduler.answering():
                summary = summarise(generator.retrieve_flow, generator.llm, source_id)
            if not store.keep_paper_work(source_id, summary=summary.model_dump_json()):
                raise LookupError(source_id)
        except LookupError as exc:
            detail = "This paper was removed from your library."
            raise HTTPException(status_code=404, detail=detail) from exc
        except SummaryError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("The summary of %s failed", source_id, exc_info=True)
            detail = f"The summary could not be written: {_exception_message(exc)}"
            raise HTTPException(status_code=502, detail=detail) from exc
        finally:
            with summaries_lock:
                summaries_under_way.discard(source_id)
        return summary.model_dump(mode="json")

    conversations = ConversationStore(store.connect)

    @router.get("/conversations")
    def get_conversations(request: Request) -> Response:
        """All of them with their messages; nothing (304) when none changed since `ETag`."""
        headers = {"Cache-Control": "no-store"}  # no second copy of them in the browser's cache
        if request.headers.get("if-none-match") == f'"{conversations.state()}"':
            return Response(status_code=304, headers=headers)
        state, found = conversations.read_all()
        headers["ETag"] = f'"{state}"'
        return Response(found, media_type="application/json", headers=headers)

    def changed(states: tuple[str, str]) -> dict[str, str]:
        """The ETag before and after, so a window knows whether it has seen all but its own."""
        before, after = states
        return {"before": f'"{before}"', "after": f'"{after}"'}

    @router.put("/conversations/{conversation_id}")
    def keep_conversation(
        conversation_id: ConversationId, change: ConversationChange
    ) -> dict[str, str]:
        about = change.about
        try:
            return changed(
                conversations.keep(
                    conversation_id,
                    about=about.model_dump(mode="json", exclude_unset=True) if about else None,
                    messages=[message.model_dump(mode="json") for message in change.messages],
                    removed=change.removed,
                    is_whole=change.is_whole,
                    is_old=change.is_old,
                )
            )
        except DeletedConversationError as exc:
            detail = "This conversation was deleted."
            raise HTTPException(status_code=410, detail=detail) from exc
        except UnknownConversationError as exc:
            detail = "This conversation is not in the library: send it with all its messages."
            raise HTTPException(status_code=404, detail=detail) from exc
        except ValueError as exc:  # NaN
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/conversations/{conversation_id}")
    def delete_conversation(
        conversation_id: ConversationId, deletion: ConversationDeletion | None = None
    ) -> dict[str, str]:
        what = (deletion.seen, deletion.key) if deletion else ()
        return changed(conversations.delete(conversation_id, *what))

    notebook = NotebookStore(store.connect)
    open_questions = OpenQuestions(notebook, retrieve, scheduler)
    home = HomeStore(notebook)
    router.include_router(outline_routes(OutlineStore(notebook)))
    router.include_router(
        reference_routes(store, source_pdf, find_reference, lambda: cfg.enable_downloads)
    )

    @router.get("/notebook")
    def get_notebook(
        q: str = Query(default="", max_length=1000),
        kind: Kind | None = None,
        source_id: str | None = None,
        tag: str | None = None,
        status: StatusFilter | None = None,
        label: str | None = Query(default=None, max_length=100),
        item: str | None = None,
        section: str | None = None,
        start: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100_000),
        evidence: bool = False,
    ) -> dict[str, Any]:
        """All that is kept and holds every word of `q`, newest first; `item`: only that one;
        `section`: what stands in this one of an outline, or in those in it;
        `evidence`: after these, what they rest on."""
        if kind in (None, "note"):
            notes.read_now(0.3)  # each letter of `q` asks: not longer while a paper is added
        return notebook.find(
            q,
            kind=kind,
            source_id=source_id,
            tag=tag,
            status=status,
            label=label,
            item_id=item,
            section=section,
            start=start,
            limit=limit,
            with_evidence=evidence,
        )

    @router.get("/home")
    def get_home(since: datetime) -> dict[str, Any]:
        """What happened since then, by the dates that were kept; where the user worked last; and
        the questions, ideas and decisions that are open."""
        notes.read_now(0.3)
        return home.look(since)

    @contextmanager
    def entry_errors() -> Iterator[None]:
        try:
            yield
        except UnknownItemError as exc:
            what = "This" if exc.args[0].startswith("entry:") else "What you chose"
            detail = f"{what} is no longer in your notebook or library."
            raise HTTPException(status_code=404, detail=detail) from exc
        except EntryChangedError as exc:
            detail = "This was changed in another window."
            raise HTTPException(status_code=409, detail=detail) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/notebook/entries")
    def add_entry(new: NewEntry) -> dict[str, str]:
        with entry_errors():
            asked = new.asked_in
            return {
                "id": notebook.add_entry(
                    new.kind,
                    new.title,
                    new.text,
                    new.status,
                    new.links,
                    origin=(asked.conversation_id, asked.message_id) if asked else None,
                    asked_at=asked.asked_at if asked else None,
                    own=new.id,
                )
            }

    @router.patch("/notebook/entries/{item_id}")
    def change_entry(item_id: str, change: EntryChange) -> dict[str, str]:
        values = change.model_dump(exclude_none=True)
        with entry_errors():
            notebook.change_entry(item_id, **values)
        return {"id": item_id}

    @router.delete("/notebook/entries/{item_id}")
    def remove_entry(item_id: str) -> dict[str, str]:
        """Also fine when it is gone already: two windows can remove the same one."""
        notebook.remove_entry(item_id)
        return {"id": item_id}

    @router.get("/notebook/offers")
    def get_offers() -> dict[str, Any]:
        """Open questions that something added since may answer, and whether RCA is still looking,
        or tries again later.
        Asking for them is what starts it, so also what `rca-ingest` added is found."""
        is_looking = open_questions.look()  # first: what it finds meanwhile is asked for again
        return {
            "offers": notebook.offers(),
            "is_looking": is_looking,
            "is_waiting": open_questions.is_waiting,
        }

    @router.patch("/notebook/offers")
    def turn_down_offers(offer: TurnedDown) -> dict[str, str]:
        notebook.turn_down(offer.entry, offer.sources)
        return {"id": offer.entry}

    @router.patch("/notebook/links")
    def change_links(change: LinksChange) -> dict[str, str]:
        with entry_errors():
            notebook.change_links(change.entry, change.add, change.remove)
        return {"id": change.entry}

    @router.get("/notebook/answers")
    def get_saved_answers() -> dict[str, Any]:
        """Which answers are kept, and which questions that were not answered."""
        return {"answers": notebook.saved_answers(), "questions": notebook.kept_questions()}

    @router.post("/notebook/answers")
    def save_answer(new: SavedAnswer) -> dict[str, str]:
        question = new.question.model_dump(mode="json") if new.question else None
        try:
            answer = new.answer.model_dump(mode="json")
            return {"id": notebook.save_answer(new.conversation_id, question, answer)}
        except ValueError as exc:  # NaN
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/notebook/answers/{item_id}")
    def remove_saved_answer(item_id: str) -> dict[str, str]:
        """Also fine when it is gone already: two windows can remove the same one."""
        notebook.remove_answer(item_id)
        return {"id": item_id}

    @router.patch("/notebook/tags")
    def change_tags(change: TagsChange) -> dict[str, Any]:
        try:
            return {"tags": notebook.change_tags(change.item, change.add, change.remove)}
        except UnknownItemError as exc:
            detail = "This was removed from your notebook."
            raise HTTPException(status_code=404, detail=detail) from exc

    @router.get("/library/backup")
    def back_up_library() -> StreamingResponse:
        """The library and the settings as one zip, with how to put them back."""
        name = f"rca-backup-{datetime.now():%Y-%m-%d}"
        made = tempfile.TemporaryFile(prefix="rca-backup-")  # noqa: SIM115 (gone once closed)
        try:
            # In an ingest's turn, so the three stores are copied as one library.
            with ingest_turn(), vectors.held_still():
                write_backup(made, cfg, upload_dir, name)
            size = made.tell()
            made.seek(0)
        except BaseException as exc:
            made.close()
            if isinstance(exc, (OSError, sqlite3.Error)):
                detail = f"The backup could not be made: {exc}"
                raise HTTPException(status_code=507, detail=detail) from exc
            raise

        def pieces() -> Iterator[bytes]:
            with made:
                while piece := made.read(1 << 20):
                    yield piece

        return StreamingResponse(
            pieces(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{name}.zip"',
                "Content-Length": str(size),
            },
        )

    @router.post("/passages/locate")
    def locate_passage(payload: LocateRequest) -> dict[str, Any]:
        """The pages a passage stands on and where; `found` is empty when it is not in the PDF."""
        path = source_pdf(payload.source_id)
        with readable(path):
            return locate(path, payload.text, payload.quote, payload.page)

    @router.post("/passages/check")
    def check_passages(payload: PassageCheckRequest) -> dict[str, Any]:
        """Whether each cited passage still reads as it did when the answer cited it.

        Compared by text, not revision: a re-read that leaves the passage alone is `same`, and so
        is a revert to the cited text. `changed`: the id now holds other text (ids are positions,
        reused on a re-read). `removed`: no such passage now.
        """
        # What the user kept about these papers has no passage of its own (step 66b).
        papers = {paper_of(p.node_id) for p in payload.passages if p.node_id != paper_of(p.node_id)}
        kept = kept_passages(*store.kept_about_papers(papers), with_plain=True) if papers else []
        texts = {passage["id"]: passage["text"] for passage in kept}
        if any(is_entry(ref.node_id) for ref in payload.passages):
            entries = entry_passages(notebook.entries(), with_open=True)
            texts |= {passage["id"]: passage["own"] for passage in entries}
        results = []
        for ref in payload.passages:
            text = texts.get(ref.node_id)
            if text is None and (node := store.get_node(ref.node_id)) is not None:
                text = node.text or ""
            if text is None:
                status = "removed"
            elif text_sha256(text) == ref.text_sha256:
                status = "same"
            else:
                status = "changed"
            results.append({"node_id": ref.node_id, "status": status})
        return {"results": results}

    @router.get("/status")
    def status() -> dict[str, Any]:
        with store.connect() as connection:
            papers = int(
                connection.execute("SELECT COUNT(*) FROM nodes WHERE kind = 'paper'").fetchone()[0]
            )
            chunks = int(
                connection.execute("SELECT COUNT(*) FROM nodes WHERE kind = 'chunk'").fetchone()[0]
            )

        model = cfg.generation_model
        if cfg.llm_backend == "openai_compatible":
            model = cfg.openai_chat_model

        # Describe the stores the flows actually use; injected flows may hold their own.
        vector_backend, warnings = backend_status(
            [
                vectors,
                getattr(retrieve, "vector_store", None),
                getattr(getattr(generator, "retrieve_flow", None), "vector_store", None),
                getattr(ingester, "vector_store", None),
            ]
        )

        warnings += [
            f"Cross-encoder reranker unavailable: {reranker.error.splitlines()[0].rstrip('.')}. "
            "Results are not reranked "
            "and the no-match gate is off."
            for reranker in rerankers()
            if getattr(reranker, "error", None)
        ]

        return {
            "papers": papers,
            "chunks": chunks,
            "backend": cfg.llm_backend,
            "model": model,
            "ollama_connected": _is_ollama_connected(cfg),
            "vector_backend": vector_backend,
            "warnings": warnings,
            # Step 34: the chat's length picker shows it until the reader picks a length.
            "answer_length": cfg.answer_length,
        }

    app.include_router(router)
    app.add_event_handler("shutdown", agent.close)
    return app


class _ChatStopped(Exception):
    """Raised from a stage callback after the client went away."""


def _chat_payload(result: GeneratedAnswer, model: str) -> dict[str, Any]:
    return {
        "answer": result.answer,
        "citations": [citation.model_dump(mode="json") for citation in result.citations],
        "outcome": result.outcome.value,
        "grounded": result.grounded,
        "trace": result.trace.model_dump(mode="json") if result.trace else None,
        "failure_labels": result.failure_labels,
        "cut_off": result.cut_off,
        "named_paper": result.named_paper.model_dump() if result.named_paper else None,
        "missing_papers": result.missing_papers,
        "runs_query": result.runs_query.model_dump() if result.runs_query else None,
        "active_source_ids": _active_source_ids(result),
        "model": result.trace.model if result.trace and result.trace.model else model,
    }


def _active_source_ids(generated: GeneratedAnswer) -> list[str]:
    source_ids = [source_of(citation.source_id) for citation in generated.citations]
    if generated.trace is not None:
        source_ids.extend(source_of(node_id) for node_id in generated.trace.context_node_ids)
        source_ids.extend(source_of(hit.node_id) for hit in generated.trace.provenance[:8])
    return list(dict.fromkeys(source_id for source_id in source_ids if source_id))


def _exception_message(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return f"HTTP {exc.code} {exc.reason}: {body}".strip()
    return str(exc)


def _is_ollama_connected(settings: Settings) -> bool:
    if settings.llm_backend != "ollama":
        return False

    url = settings.llm_base_url.rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=1.5) as response:
            return 200 <= response.status < 300
    except Exception:
        return False


def _log_ollama_processes(settings: Settings, context: str) -> None:
    if settings.llm_backend != "ollama":
        return

    url = settings.llm_base_url.rstrip("/") + "/api/ps"
    try:
        with urllib.request.urlopen(url, timeout=2.0) as response:
            payload = response.read().decode("utf-8")
        logger.info("ollama /api/ps after %s: %s", context, payload)
    except Exception as exc:
        logger.warning("ollama /api/ps failed after %s: %s", context, exc)


app = create_app()


def create_site(api: FastAPI | None = None, frontend_dist: Path | None = None) -> FastAPI:
    """Serve the API under /api and the built React app at /, as the Vite dev proxy does.

    For single-process deployments such as the demo. Unknown paths return index.html so
    client-side routes (/library, /agent, ...) survive a reload.
    """
    dist = (frontend_dist or get_settings().frontend_dist).resolve()
    if not (dist / "index.html").is_file():
        raise FileNotFoundError(f"frontend build not found at {dist}; run `npm run build`")
    target = api or app

    @asynccontextmanager
    async def lifespan(_site: FastAPI):
        load = getattr(target.state, "load_rerankers", None)
        if callable(load):
            await asyncio.to_thread(load)
        yield

    site = FastAPI(
        title="Research Continuity Agent", docs_url=None, openapi_url=None, lifespan=lifespan
    )
    site.mount("/api", target)

    @site.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        try:
            candidate = (dist / path).resolve()
        except (OSError, ValueError):  # e.g. an embedded null byte
            raise HTTPException(status_code=404, detail="Not found") from None
        if candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate)
        if Path(path).suffix:  # a missing asset, not a client-side route
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(dist / "index.html")

    return site
