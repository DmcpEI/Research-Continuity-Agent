"""Looks in what was added since for an answer to the questions that are still open (step 72b).

It uses the search alone, no chat model: a new source is offered for a question when the reranker
puts a passage of it above MAY_ANSWER, or when the question names it. It says "may": nothing is
asked or answered by itself.
"""

from __future__ import annotations

import logging
import threading
from time import monotonic

from rca.api.scheduler import Scheduler
from rca.flows.retrieve_flow import RetrieveFlow, named_for_sure
from rca.retrieval.own_notes import is_own, source_of
from rca.retrieval.query_classifier import classify_query
from rca.store.notebook import NotebookStore

LOGGER = logging.getLogger(__name__)

# Over the limit under which RCA refuses (-3.47): there 1 in 9 papers that say nothing about a
# question would be offered. Above 0 it is 1 in 14 to 1 in 200, for 95 to 100% of the right ones.
MAY_ANSWER = 0.0
# The paper the question names comes first, whatever its passages score: they are chosen by meaning,
# so the one that answers may not be among them (step 75). No score of the reranker is as high.
_NAMED = 100.0
_AFTER_FAILURE_S = 60.0
_MOST_FAILURES = 3  # at once: it is not the question then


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
        self._failed: set[str] = set()  # the others come first

    @property
    def is_waiting(self) -> bool:
        """The last search failed, and it is not time to try again yet."""
        return monotonic() < self._not_before

    def look(self) -> bool:
        """Starts looking when there is something new for an open question, and says whether it is
        at it. What was looked at is kept, so a restart goes on where it was."""
        with self._lock:
            if self._is_looking:
                return True
            # Without the reranker there is no score to go by.
            has_scores = getattr(self._retrieve_flow, "_reranker", None) is not None
            if not has_scores or self.is_waiting or self._notebook.next_to_look_at() is None:
                return False
            threading.Thread(target=self._look_at_all, daemon=True).start()
            self._is_looking = True
        return True

    def _look_at_all(self) -> None:
        failures = 0
        try:
            while failures < _MOST_FAILURES:
                todo = self._notebook.next_to_look_at(self._failed)
                if todo is None and self._failed and not failures:
                    self._failed.clear()  # their turn again
                    continue
                if todo is None:
                    break
                entry, question, added = todo
                try:
                    self._scheduler.wait_for_answers()
                    scores = self._scores(question, set(added))
                    looks = {source: (at, scores.get(source)) for source, at in added.items()}
                    self._notebook.keep_looks(entry, question, looks)
                except Exception:  # Ollama is not running, the disk is full: tried again later
                    LOGGER.warning("Could not look for an answer to a question", exc_info=True)
                    self._failed.add(entry)
                    failures += 1
        except Exception:
            LOGGER.warning("Could not look for answers to open questions", exc_info=True)
            failures += 1
        finally:
            with self._lock:
                if failures:
                    self._not_before = monotonic() + _AFTER_FAILURE_S
                self._is_looking = False

    def _scores(self, question: str, sources: set[str]) -> dict[str, float]:
        """The sources that may answer, with their best score. One that says much about it can fill
        the whole result, so the others are searched again without it, until none is found."""
        best: dict[str, float] = {}
        # Among all papers: a name that an older one has too is not the new one's.
        titles = self._retrieve_flow.graph_store.list_source_titles()
        papers = {source: title for source, title in titles.items() if not is_own(source)}
        best |= {s: _NAMED for s in named_for_sure(question, papers) if s in sources}
        sources = sources - best.keys()
        while sources:
            scored, is_about_one = self._search(question, sources)
            found = {source: score for source, score in scored.items() if score > MAY_ANSWER}
            # One taken for the paper it names had the whole result: the others were not seen.
            if not found and not (is_about_one and scored):
                break
            best |= found
            sources = sources - scored.keys()
        return best

    def _search(self, question: str, sources: set[str]) -> tuple[dict[str, float], bool]:
        vectors = self._retrieve_flow.vector_store
        was_behind = getattr(vectors, "is_behind", False)
        bundle = self._retrieve_flow.retrieve(
            question, query_type=classify_query(question), within=sources, asked=question
        )
        if was_behind or getattr(vectors, "is_behind", False):
            raise RuntimeError("not everything can be found by the vector search yet")
        if bundle.rerank_error:
            raise RuntimeError(bundle.rerank_error)
        scores: dict[str, float] = {}
        for hit in bundle.hits:
            score = hit.metadata.get("rerank_score")
            if score is not None:
                source = source_of(hit.node_id)
                scores[source] = max(score, scores.get(source, score))
        return scores, bundle.about_named_paper
