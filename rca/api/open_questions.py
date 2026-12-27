"""Looks in what was added since for an answer to the questions that are still open (step 72b).

It uses the search alone, no chat model: a new source is offered for a question when the reranker
puts a passage of it above MAY_ANSWER. It says "may": nothing is asked or answered by itself.
"""

from __future__ import annotations

import logging
import threading
from time import monotonic

from rca.api.scheduler import Scheduler
from rca.flows.retrieve_flow import RetrieveFlow
from rca.retrieval.own_notes import source_of
from rca.retrieval.query_classifier import classify_query
from rca.store.notebook import NotebookStore

LOGGER = logging.getLogger(__name__)

# Over the limit under which RCA refuses (-3.47): there 1 in 9 papers that say nothing about a
# question would be offered. Above 0 it is 1 in 14 to 1 in 200, for 95 to 100% of the right ones.
MAY_ANSWER = 0.0
_AFTER_FAILURE_S = 60.0


class OpenQuestions:
    def __init__(
        self, notebook: NotebookStore, retrieve_flow: RetrieveFlow, scheduler: Scheduler
    ) -> None:
        self._notebook = notebook
        self._retrieve_flow = retrieve_flow
        self._scheduler = scheduler
        self._lock = threading.Lock()
        self._is_looking = False
        self._not_before = 0.0

    def look(self) -> bool:
        """Starts looking when there is something new for an open question, and says whether it is
        at it. What was looked at is kept, so a restart goes on where it was."""
        with self._lock:
            if self._is_looking:
                return True
            # Without the reranker there is no score to go by.
            has_scores = getattr(self._retrieve_flow, "_reranker", None) is not None
            if not has_scores or monotonic() < self._not_before:
                return False
            if self._notebook.next_to_look_at() is None:
                return False
            self._is_looking = True
        threading.Thread(target=self._look_at_all, daemon=True).start()
        return True

    def _look_at_all(self) -> None:
        try:
            while (todo := self._notebook.next_to_look_at()) is not None:
                self._scheduler.wait_for_answers()
                entry, question, added = todo
                scores = self._scores(question, set(added))
                self._notebook.keep_looks(
                    entry,
                    question,
                    {source: (at, scores.get(source)) for source, at in added.items()},
                )
        except Exception:  # Ollama is not running, the disk is full: tried again later
            LOGGER.warning("Could not look for answers to open questions", exc_info=True)
            self._not_before = monotonic() + _AFTER_FAILURE_S
        finally:
            with self._lock:
                self._is_looking = False

    def _scores(self, question: str, sources: set[str]) -> dict[str, float]:
        """The sources that may answer, with their best score."""
        failures = getattr(self._retrieve_flow.vector_store, "fallback_events", 0)
        bundle = self._retrieve_flow.retrieve(
            question, query_type=classify_query(question), within=sources, asked=question
        )
        if getattr(self._retrieve_flow.vector_store, "fallback_events", 0) != failures:
            raise RuntimeError("the vector search failed")
        if bundle.rerank_error:
            raise RuntimeError(bundle.rerank_error)
        best: dict[str, float] = {}
        for hit in bundle.hits:
            score = hit.metadata.get("rerank_score")
            if score is not None and score > MAY_ANSWER:
                source = source_of(hit.node_id)
                best[source] = max(score, best.get(source, score))
        return best
