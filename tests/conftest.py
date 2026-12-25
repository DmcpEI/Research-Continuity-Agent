"""Every test runs against a throwaway library, never the user's `.rca/`.

`rca.api.main` builds a default app when it is imported, and `Settings()` falls back to
`./.rca`, so without this any test that imported the API module opened the real library.
Set here, before any test module is imported; environment variables win over `.env`.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

_LIBRARY = Path(tempfile.mkdtemp(prefix="rca-test-library-"))

for _name, _path in {
    "RCA_DATA_DIR": _LIBRARY,
    "RCA_GRAPH_DB_PATH": _LIBRARY / "graph.sqlite3",
    "RCA_VECTOR_DIR": _LIBRARY / "vectors",
    "RCA_TELEMETRY_LOG_PATH": _LIBRARY / "telemetry.jsonl",
    "RCA_EXPERIMENT_DB_PATH": _LIBRARY / "experiments.sqlite3",
}.items():
    os.environ[_name] = str(_path)

# No model server either: with Ollama running, tests that add a file asked it for embeddings, so
# they ran slower and other code than in CI. Nothing listens on port 9.
for _name in ("RCA_EMBEDDING_BASE_URL", "RCA_LLM_BASE_URL"):
    os.environ[_name] = "http://127.0.0.1:9"

# Tests that check the answer prompt expect the shipped "balanced" length; one exported in the
# shell (step 34 eval runs set it) would change every prompt.
os.environ.pop("RCA_ANSWER_LENGTH", None)


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ARG001
    shutil.rmtree(_LIBRARY, ignore_errors=True)


@pytest.fixture
def indexed_text():
    """Read a passage's indexed text from whichever store holds it.

    Chroma embeds on upsert; with no embedding model running (CI has no Ollama) the vector
    store keeps the passage in its JSON fallback instead, so a test must look in both.
    """

    def read(vector_store, chunk_id: str) -> str | None:
        if vector_store._collection is not None:
            documents = vector_store._collection.get(ids=[chunk_id])["documents"]
            if documents:
                return documents[0]
        record = vector_store._documents.get(chunk_id)
        return record["document"] if record else None

    return read
