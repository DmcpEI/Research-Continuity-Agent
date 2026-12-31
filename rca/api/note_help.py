"""Help with a note when it is asked for (step 72e): one run at a time for each note, with how far
it is, a way to stop it, and what it gave kept until it is made again. The note is never changed."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from typing import Any, Literal

from rca.api.scheduler import Scheduler
from rca.api.written_notes import NoteMissingError, WrittenNotes
from rca.flows.note_help_flow import NoteLines, organise, read_lines, say_kind
from rca.llm.client import LLMClient
from rca.store.graph_store import GraphStore

HelpKind = Literal["lines", "order"]


class HelpUnderWayError(Exception):
    """This note is being read already, for this window or another."""


class HelpStoppedError(Exception):
    """The user stopped it."""


class _Run:
    def __init__(self, what: HelpKind) -> None:
        self.what = what
        self.done, self.of = 0, 1
        self.is_stopped = False

    def progress(self, done: int, of: int) -> None:
        if self.is_stopped:
            raise HelpStoppedError
        self.done, self.of = done, of


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class NoteHelpers:
    def __init__(
        self,
        store: GraphStore,
        notes: WrittenNotes,
        scheduler: Scheduler,
        llm: Callable[[], LLMClient],  # the default model at the time
    ) -> None:
        self._store = store
        self._notes = notes
        self._scheduler = scheduler
        self._llm = llm
        self._runs: dict[str, _Run] = {}
        # Held for a look at what is kept and the change that follows from it.
        self._lock = threading.Lock()

    def shown(self, source_id: str) -> dict[str, Any]:
        # Asked first: a run that ends in between is then in the answer, or asked for again.
        run = self._runs.get(source_id)
        now = _sha256(self._notes.text(source_id)["text"])
        kept = self._store.note_help(source_id)
        for one in kept.values():
            one["is_of_now"] = one.pop("text_sha256") == now
        under_way = vars(run).copy() if run else None
        return {"lines": kept.get("lines"), "order": kept.get("order"), "under_way": under_way}

    def run(self, source_id: str, what: HelpKind) -> dict[str, Any]:
        text = self._notes.text(source_id)["text"]
        run = _Run(what)
        with self._lock:
            if source_id in self._runs:
                raise HelpUnderWayError
            self._runs[source_id] = run
        try:
            with self._scheduler.answering():
                make = read_lines if what == "lines" else organise
                made = make(self._llm(), text, run.progress)
            with self._lock:
                run.progress(run.done, run.of)  # stopped during the last call
                if isinstance(made, NoteLines):
                    # What the user said of a line stays, also when it was said meanwhile.
                    for line in self._store.note_help(source_id).get(what, {}).get("lines", []):
                        if line["by_me"]:
                            say_kind(made.lines, line["text"], line["kind"])
                if not self._store.keep_note_help(
                    source_id, what, made.model_dump_json(), _sha256(text)
                ):
                    raise NoteMissingError(source_id)
        finally:
            with self._lock:
                del self._runs[source_id]
        return self.shown(source_id)

    def stop(self, source_id: str) -> None:
        """It ends once the model has answered what it was asked last. Also fine when it is over."""
        run = self._runs.get(source_id)
        if run:
            run.is_stopped = True

    def say_kind(self, source_id: str, text: str, kind: str | None) -> dict[str, Any]:
        with self._lock:
            kept = self._store.note_help(source_id).get("lines")
            made = NoteLines.model_validate(kept) if kept else None
            if kept is None or made is None or not say_kind(made.lines, text, kind):
                raise NoteMissingError(source_id)
            self._store.keep_note_help(
                source_id, "lines", made.model_dump_json(), kept["text_sha256"]
            )
        return self.shown(source_id)
