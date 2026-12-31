"""Share one machine between answers and ingestion (step 33).

Ollama already writes one answer at a time, so answers are only counted here, never queued.
Ingesting a paper (PDF reading, embedding calls to the same Ollama) slowed each answer by 2 to 3 s
when the Library sent 20 files at once, so ingests run one at a time and each waits for the
answers in progress to finish first.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class IngestQueueFull(Exception):
    """More ingests are waiting than allowed: each would hold a server thread while it waits."""


class Scheduler:
    def __init__(self, max_wait_s: float = 120.0, max_waiting: int = 4) -> None:
        # A stuck answer must not stop ingestion for good: wait at most this long, once per stuck
        # answer (not once per queued file), until no answer is in progress again.
        self.max_wait_s = max_wait_s
        # The Library sends one file at a time; more waiting than this means several tabs or a
        # script, and each waiting request would hold one of the server's 40 worker threads.
        self.max_waiting = max_waiting
        self._answers = 0
        self._gave_up_waiting = False
        self._waiting = 0
        self._changed = threading.Condition()
        self._one_ingest = threading.Lock()

    @contextmanager
    def answering(self) -> Iterator[None]:
        with self._changed:
            self._answers += 1
        try:
            yield
        finally:
            with self._changed:
                self._answers -= 1
                if self._answers == 0:
                    self._gave_up_waiting = False
                self._changed.notify_all()

    def wait_for_answers(self, unless: Callable[[], bool] = lambda: False) -> None:
        """For small work in the background that can wait: until no answer is being written, or
        for max_wait_s, or until `unless`, which is looked at again after `look_again`."""
        with self._changed:
            self._changed.wait_for(lambda: self._answers == 0 or unless(), timeout=self.max_wait_s)

    def look_again(self) -> None:
        with self._changed:
            self._changed.notify_all()

    @contextmanager
    def between_ingests(self) -> Iterator[None]:
        """For a short change to the library that must not fall in the middle of an ingest. It
        waits for no answer itself, but behind a file that does: a note removed while its newer
        version waits would otherwise come back with that version."""
        with self._one_ingest:
            yield

    @contextmanager
    def ingesting(self) -> Iterator[None]:
        """One ingest at a time, started once no answer is being written (or after max_wait_s).
        An answer that starts during the ingest overlaps at most this one file. Raises
        IngestQueueFull when max_waiting ingests are already waiting for their turn."""
        if not self._one_ingest.acquire(blocking=False):
            with self._changed:
                if self._waiting >= self.max_waiting:
                    raise IngestQueueFull
                self._waiting += 1
            try:
                self._one_ingest.acquire()
            finally:
                with self._changed:
                    self._waiting -= 1
        try:
            with self._changed:
                if not self._gave_up_waiting and not self._changed.wait_for(
                    lambda: self._answers == 0, timeout=self.max_wait_s
                ):
                    self._gave_up_waiting = True
            yield
        finally:
            self._one_ingest.release()
