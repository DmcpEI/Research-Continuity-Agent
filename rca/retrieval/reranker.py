"""Cross-encoder reranker wrapping sentence-transformers CrossEncoder."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

try:
    from sentence_transformers import CrossEncoder
    from sentence_transformers.util import get_device_name
except ImportError:
    CrossEncoder = None

if TYPE_CHECKING:
    from rca.flows.retrieve_flow import RetrievalHit

from rca.retrieval.terms import query_terms, query_window

DEFAULT_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
# Step 36: 480 put more expected facts in the context than 240 (dev 69.7% vs 67.7%, identifier
# questions 85.9% vs 80.8%, QASPER evidence 58 vs 56 of 109) for about 40 ms more per question.
WINDOW_SIZE = 480
LOGGER = logging.getLogger(__name__)
# After a failed load, wait this long before trying again: an offline Hugging Face lookup can be
# slow, and otherwise every request would pay for it.
RETRY_SECONDS = 60.0


class RerankerRetryLater(RuntimeError):
    """Raised instead of loading again while the last failed load is recent."""


def describe(exc: BaseException) -> str:
    """One short line: the type, and the first line of the message if there is one."""
    lines = str(exc).strip().splitlines()
    text = f"{type(exc).__name__}: {lines[0]}" if lines else type(exc).__name__
    return text if len(text) <= 160 else text[:159] + "…"


class CrossEncoderReranker:
    """Cross-encoder reranker. `error` holds the last load or scoring failure until a success."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        clock: Callable[[], float] = time.monotonic,
        input_field: str = "excerpt",
        stopwords: Iterable[str] = (),
    ) -> None:
        self.model_name = model_name
        # "excerpt" (first 240 characters), "text" (the whole chunk), or "window" (step 36: the
        # WINDOW_SIZE characters where the question's terms are, see terms.query_window)
        self.input_field = input_field
        self.stopwords = frozenset(stopwords)
        self.error: str | None = None
        self._loaded = None
        self._lock = threading.Lock()  # one load at a time, also on Python 3.12+
        self._clock = clock
        self._retry_at = 0.0

    def load(self) -> bool:
        """Load the model now (at startup) and record a failure instead of raising."""
        try:
            self._model(force=True)
        except Exception as exc:
            self.error = describe(exc)
            LOGGER.warning(
                "Cross-encoder reranker %s failed to load: %s", self.model_name, self.error
            )
            return False
        self.error = None
        return True

    def _model(self, force: bool = False):
        with self._lock:
            if self._loaded is None:
                if not force and self.error is not None and self._clock() < self._retry_at:
                    raise RerankerRetryLater(f"reranker unavailable, retrying later: {self.error}")
                if CrossEncoder is None:
                    raise RuntimeError("sentence-transformers is not installed")
                try:
                    # Not on a Mac's GPU: PyTorch keeps memory there for every new input size, so
                    # after about 320 questions each call failed, out of memory, until a restart
                    # (step 47). The CPU takes about 60 ms more per question and leaves that
                    # memory to Ollama. None: the library picks.
                    device = "cpu" if get_device_name() == "mps" else None
                    self._loaded = CrossEncoder(self.model_name, device=device)
                except Exception:
                    self._retry_at = self._clock() + RETRY_SECONDS
                    raise
            return self._loaded

    def _input(self, terms: set[str], hit: RetrievalHit) -> str:
        """What is scored; a passage of a note with the week or topic it is under (step 66b)."""
        under = hit.metadata.get("under")
        return f"{under}\n{self._part(terms, hit)}" if under else self._part(terms, hit)

    def _part(self, terms: set[str], hit: RetrievalHit) -> str:
        if self.input_field == "window":
            return query_window(terms, hit.text, size=WINDOW_SIZE) if hit.text else hit.excerpt
        return getattr(hit, self.input_field) or hit.excerpt or hit.title

    def rerank(
        self, query: str, hits: list[RetrievalHit], top_k: int | None = None
    ) -> list[RetrievalHit]:
        if not hits:
            return hits

        keep = len(hits) if top_k is None else max(0, min(top_k, len(hits)))
        if keep == 0:
            return []

        terms = set(query_terms(query, self.stopwords)) if self.input_field == "window" else set()
        pairs = [(query, self._input(terms, hit) or hit.title) for hit in hits]
        try:
            scores = self._model().predict(pairs)
        except RerankerRetryLater:
            raise  # keep the error that caused the wait
        except Exception as exc:
            self.error = describe(exc)
            raise
        self.error = None

        ranked = sorted(
            zip(hits, scores, strict=True),
            key=lambda item: float(item[1]),
            reverse=True,
        )
        return [
            hit.model_copy(
                update={
                    "metadata": {**hit.metadata, "rerank_score": float(score)},
                }
            )
            for hit, score in ranked[:keep]
        ]
