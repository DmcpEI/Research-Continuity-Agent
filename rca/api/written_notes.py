"""Notes written and changed in RCA (step 72d).

The file in the uploads folder is the note, like that of a note that was added. A save writes it at
once; the search has its passages a few seconds after the last save, since reading a long note takes
seconds and typing pauses often. That a note is still to be read is noted nowhere: its file is not
the one that was read. So what a restart, a crash or a restored backup left is read at the start.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from rca.api.scheduler import Scheduler
from rca.contracts.nodes import Node, NodeKind
from rca.extractors.note_extractor import WRITTEN_HERE, title_of
from rca.extractors.plain_files import UnreadableFileError, read_text
from rca.flows.ingest_flow import IngestFlow
from rca.store.graph_store import GraphStore

LOGGER = logging.getLogger(__name__)

LONGEST = 1_000_000  # bytes
_NEW_ID = re.compile(rf"src:note/({WRITTEN_HERE.pattern})")
_KEEP_AFTER = timedelta(minutes=10)
_MANY = 200  # letters: half of fewer than these is no loss worth a version
_AFTER_FAILURE_S = 60.0


def as_kept(text: str) -> str:
    """A text as its file gives it back, or the next save would find another one there."""
    text = text.replace("\0", "").lstrip("\ufeff")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _text_in(path: Path) -> str:
    return as_kept(read_text(path))


class NoteMissingError(LookupError):
    """There is no such note, or its file is not RCA's to change."""


class NoteChangedError(Exception):
    """It is not what the writer had before them: saving now would lose the other text."""


class WrittenNotes:
    def __init__(
        self,
        store: GraphStore,
        ingester: IngestFlow,
        scheduler: Scheduler,
        folder: Path,
        pause_s: float = 5.0,
    ) -> None:
        self._store = store
        self._ingester = ingester
        self._scheduler = scheduler
        self._folder = folder
        self._pause_s = pause_s
        # Held for a look at a note and the change that follows from it; never while one is read.
        self.lock = threading.Lock()
        self._changed = threading.Condition()
        # When each note that was saved is to be read, and its length: the shortest goes first when
        # a question waits, so that one long note does not keep the others from it.
        self._due: dict[str, tuple[float, int]] = {}
        self._is_running = False
        self._reading: str | None = None
        self._is_asked = False  # a question waits for them

    def file_of(self, raw_path: object) -> Path | None:
        """The path of a note's file when it is RCA's own copy and can be changed here. The user's
        own files are never written to; a link leads out of the folder."""
        if not isinstance(raw_path, str) or not raw_path:
            return None
        path = Path(raw_path)
        try:
            is_own = (
                path.suffix.lower() in (".md", ".txt")
                and path.parent == self._folder
                and not path.is_symlink()
                and path.is_file()
                and path.stat().st_size <= LONGEST
            )
        except (OSError, ValueError):
            return None
        return path if is_own else None

    def _find(self, source_id: str) -> tuple[Node, Path]:
        node = self._store.get_node(source_id)
        path = None
        if node is not None and node.kind is NodeKind.note:
            path = self.file_of(node.metadata.get("latest_path"))
            last = self._store.find_revision_by_path(str(path)) if path else None
            if last is not None and last.source_id != source_id:
                path = None  # another note has this file by now
        if node is None or path is None:
            raise NoteMissingError(source_id)
        return node, path

    def text(self, source_id: str) -> dict[str, Any]:
        with self.lock:
            node, path = self._find(source_id)
            return self._shown(node.id, path, _text_in(path))

    @staticmethod
    def _shown(source_id: str, path: Path, text: str) -> dict[str, Any]:
        return {
            "id": source_id,
            "title": title_of(path, text),
            "text": text,
            "is_markdown": path.suffix.lower() == ".md",
        }

    def save(self, source_id: str, text: str, before: str, keep: bool = False) -> dict[str, Any]:
        """Replaces the text `before`, or starts a note when there is none and `before` is empty.
        The replaced text is kept as an earlier version now and then, and always with `keep`."""
        with self.lock:
            new = _NEW_ID.fullmatch(source_id)
            if new and not before and self._store.get_node(source_id) is None:
                path = self._folder / f"{new[1]}.md"
                self._write(path, text)  # first: a note without its file could not be opened
                about = {"kind": "note", "path": str(path), "latest_path": str(path)}
                title = title_of(path, text)
                node = Node(id=source_id, kind=NodeKind.note, title=title, metadata=about)
                self._store.upsert_node(node)
            else:
                node, path = self._find(source_id)
                now = _text_in(path)
                if now not in (before, text):
                    raise NoteChangedError(source_id)
                if now != text:
                    if keep or self._is_worth_keeping(node, now, text):
                        self.keep_version(source_id, now, path)
                    self._write(path, text)
                    self._store.set_title(source_id, title_of(path, text))
            saved = self._shown(source_id, path, text)
        self.read_later(source_id, len(text))
        return saved

    def _is_worth_keeping(self, node: Node, now: str, text: str) -> bool:
        if len(now) >= _MANY and len(text) < len(now) / 2:
            return True
        last = self._store.last_note_version_at(node.id) or node.created_at
        return datetime.now(UTC) - last > _KEEP_AFTER

    def keep_version(self, source_id: str, text: str, path: Path) -> None:
        """Keeps a text that is replaced, with the time its file was saved."""
        if text.strip():
            at = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            self._store.keep_note_version(source_id, text, at)

    def keep_replaced(self, path: Path, by: Path) -> None:
        """Before an added file takes the place of a note: keeps the text that goes."""
        try:
            text = _text_in(path)
        except (OSError, UnreadableFileError):  # never one that was written here
            return
        try:
            if text == _text_in(by):
                return
        except UnreadableFileError:  # it will be refused, and the note put back
            pass
        for source_id, raw_path, _ in self._store.note_files():
            if raw_path == str(path):
                self.keep_version(source_id, text, path)

    def _write(self, path: Path, text: str) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        part = self._folder / f".saving-{uuid4().hex}"
        try:
            with part.open("w", encoding="utf-8", newline="") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)

    def catch_up(self) -> None:
        """Has every note read whose file is not the one that was read."""
        for source_id, raw_path, file_sha256 in self._store.note_files():
            path = self.file_of(raw_path)
            # One without a hash was added by an earlier version, unless it was written here.
            if path is None or not (file_sha256 or _NEW_ID.fullmatch(source_id)):
                continue
            try:
                if IngestFlow._file_sha256(path) != file_sha256:
                    self.read_later(source_id, path.stat().st_size)
            except OSError as exc:
                LOGGER.warning("Could not look at %s: %s", path.name, exc)

    def read_later(self, source_id: str, length: int) -> None:
        with self._changed:
            self._due[source_id] = (monotonic() + self._pause_s, length)
            if not self._is_running:
                threading.Thread(target=self._read_all, daemon=True).start()
                self._is_running = True
            self._changed.notify_all()

    def read_now(self, wait_s: float = 3.0, source_id: str | None = None) -> None:
        """Before an answer: what was just written is read first, if that does not take long.
        `source_id`: only when that note is one of them."""
        with self._changed:
            waiting = {*self._due, self._reading} - {None}
            if source_id in waiting if source_id else waiting:
                self._is_asked = True
                self._scheduler.look_again()
                self._due = {
                    source_id: (0.0, length) for source_id, (_, length) in self._due.items()
                }
                self._changed.notify_all()
                self._changed.wait_for(lambda: not self._is_asked, timeout=wait_s)

    def _read_all(self) -> None:
        while True:
            with self._changed:
                if not self._due:
                    self._is_running = self._is_asked = False
                    self._changed.notify_all()
                    return
                source_id, (due, length) = min(self._due.items(), key=lambda item: item[1])
                wait_s = due - monotonic()
                if wait_s > 0:
                    self._is_asked = False  # those left failed, or were saved since
                    self._changed.notify_all()
                    self._changed.wait(wait_s)
                    continue
                # Taken out before it is read: a save meanwhile puts it back.
                del self._due[source_id]
                self._reading = source_id
            again = None
            try:
                # Reading slows an answer down, but not the question that waits for it.
                self._scheduler.wait_for_answers(unless=lambda: self._is_asked)
                with self._scheduler.between_ingests():
                    self._read(source_id)
            except Exception:  # the disk is full: tried again
                LOGGER.warning("Could not read the note %s", source_id, exc_info=True)
                again = monotonic() + _AFTER_FAILURE_S
            with self._changed:
                self._reading = None
                if again is not None:
                    self._due.setdefault(source_id, (again, length))

    def _read(self, source_id: str) -> None:
        try:
            _, path = self._find(source_id)
        except NoteMissingError:  # removed since
            return
        self._ingester.ingest_path(path, source_id=source_id, may_be_empty=True)
