"""An upload or fetch waits while an answer is being written (step 33)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rca.agent.contracts import AgentResult, AgentTrace
from rca.api.main import create_app
from rca.config.settings import Settings
from rca.contracts.reference import Reference
from rca.flows.fetch_flow import FetchedPaper
from rca.flows.generate_flow import GeneratedAnswer
from rca.flows.ingest_flow import IngestResult
from rca.store.graph_store import GraphStore


def _settings(tmp_path: Path) -> Settings:
    runtime = tmp_path / ".rca"
    return Settings(
        workspace_root=tmp_path,
        filesystem_root=tmp_path,
        llm_backend="openai_compatible",
        openai_chat_model="gpt-4o-mini",
        data_dir=runtime,
        graph_db_path=runtime / "graph.sqlite3",
        vector_dir=runtime / "vectors",
        telemetry_log_path=runtime / "telemetry.jsonl",
        experiment_db_path=runtime / "experiments.sqlite3",
    )


class _Timeline:
    """Answers block until released; ingests record when they ran."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.answering = threading.Event()
        self.events: list[str] = []

    def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
        self.answering.set()
        self.release.wait(5)
        self.events.append("answer done")
        return GeneratedAnswer(query=query, answer="Done.", citations=[], outcome="answered")

    def run(self, query: str) -> AgentResult:
        self.generate_answer(query)
        trace = AgentTrace(
            query=query,
            iterations=1,
            tool_calls=[],
            model="m",
            total_latency_ms=1.0,
            stopped_reason="final_answer",
        )
        return AgentResult(query=query, answer="Done.", trace=trace, error=None)

    def close(self) -> None:  # the app closes its flows on shutdown
        pass

    def ingest_path(self, path):
        self.events.append("ingest")
        return IngestResult(
            source_id="src:pdf/new",
            chunk_ids=[],
            node_count=1,
            edge_count=0,
            metadata={"kind": "pdf", "title": "New"},
        )


def _client(tmp_path: Path, timeline: _Timeline) -> TestClient:
    fetched = FetchedPaper(
        pdf=b"%PDF-1.4\n% fetched",
        file_name="fetched.pdf",
        title="Fetched",
        origin={"kind": "arxiv", "identifier": "2501.00001"},
    )
    return TestClient(
        create_app(
            settings=_settings(tmp_path),
            graph_store=GraphStore(_settings(tmp_path).graph_db_path),
            generate_flow=timeline,
            agent_loop=timeline,
            ingest_flow=timeline,
            paper_fetcher=lambda _identifier: fetched,
            reference_finder=lambda _identifier: Reference(),
        )
    )


ANSWERS = {
    "chat": lambda c: c.post("/chat", json={"query": "q", "messages": []}),
    "stream": lambda c: c.post("/chat/stream", json={"query": "q", "messages": []}).text,
    "agent": lambda c: c.post("/agent", json={"query": "q"}),
}
ADDS = {
    "upload": lambda c: c.post(
        "/sources/ingest", files={"file": ("a.pdf", b"%PDF-1.4\n%", "application/pdf")}
    ),
    "fetch": lambda c: c.post("/sources/fetch", json={"identifier": "2501.00001"}),
}


@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("add", ADDS)
def test_adding_a_paper_waits_for_the_answer_being_written(tmp_path: Path, answer, add) -> None:
    timeline = _Timeline()
    client = _client(tmp_path, timeline)
    asking = threading.Thread(target=ANSWERS[answer], args=(client,), daemon=True)
    asking.start()
    assert timeline.answering.wait(5)

    adding = threading.Thread(target=ADDS[add], args=(client,), daemon=True)
    adding.start()
    time.sleep(0.3)
    assert "ingest" not in timeline.events  # waiting for the answer

    timeline.release.set()
    asking.join(5)
    adding.join(5)
    assert timeline.events == ["answer done", "ingest"]


def test_an_upload_beyond_the_queue_gets_429_with_a_reason(tmp_path: Path) -> None:
    timeline = _Timeline()
    client = _client(tmp_path, timeline)
    client.app.state.scheduler.max_waiting = 0  # nothing may wait
    asking = threading.Thread(target=ANSWERS["chat"], args=(client,), daemon=True)
    asking.start()
    assert timeline.answering.wait(5)
    first = threading.Thread(target=ADDS["upload"], args=(client,), daemon=True)
    first.start()  # takes the ingest turn and waits for the answer
    time.sleep(0.3)

    response = ADDS["upload"](client)

    assert response.status_code == 429
    assert "busy" in response.json()["detail"].lower()
    timeline.release.set()
    asking.join(5)
    first.join(5)
