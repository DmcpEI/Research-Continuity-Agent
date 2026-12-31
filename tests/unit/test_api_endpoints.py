from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

from fastapi.testclient import TestClient

from rca.agent.contracts import AgentResult, AgentTrace
from rca.api.main import create_app
from rca.config.settings import Settings
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.contracts.reference import Reference
from rca.contracts.revisions import IngestStatus, SourceRevision
from rca.flows.generate_flow import Citation, GeneratedAnswer
from rca.flows.ingest_flow import IngestResult
from rca.flows.retrieve_flow import RetrieveFlow
from rca.store.graph_store import GraphStore
from rca.store.vector_store import VectorStore


def _settings_for(tmp_path: Path) -> Settings:
    runtime_dir = tmp_path / ".rca"
    return Settings(
        workspace_root=tmp_path,
        filesystem_root=tmp_path,
        llm_backend="openai_compatible",
        openai_chat_model="gpt-4o-mini",
        data_dir=runtime_dir,
        graph_db_path=runtime_dir / "graph.sqlite3",
        vector_dir=runtime_dir / "vectors",
        telemetry_log_path=runtime_dir / "telemetry.jsonl",
        experiment_db_path=runtime_dir / "experiments.sqlite3",
    )


def test_sources_endpoint_lists_sources_with_counts_and_revision(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    source_id = "src:pdf/sample"
    chunk_ids = ["chk:pdf/sample:0000", "chk:pdf/sample:0001"]

    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Sample Paper",
            metadata={"latest_path": str(tmp_path / "sample.pdf"), "content_sha256": "abc123"},
        )
    )
    for chunk_id in chunk_ids:
        store.upsert_node(Node(id=chunk_id, kind=NodeKind.chunk, title=chunk_id, text="chunk"))
        store.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))

    store.insert_source_revision(
        SourceRevision(
            source_id=source_id,
            revision_number=1,
            ingest_status=IngestStatus.created,
            path=str(tmp_path / "sample.pdf"),
            ingest_name="sample",
            title="Sample Paper",
            content_sha256="abc123",
        )
    )

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get("/sources")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["id"] == source_id
    assert payload[0]["chunk_count"] == 2
    assert payload[0]["latest_path"].endswith("sample.pdf")
    assert payload[0]["content_sha256"] == "abc123"
    assert payload[0]["latest_revision_created_at"] is not None


def test_source_detail_endpoint_returns_metadata_and_revisions(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    source_id = "src:pdf/sample"
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Sample Paper",
            metadata={"latest_path": str(tmp_path / "sample.pdf"), "content_sha256": "abc123"},
        )
    )

    store.insert_source_revision(
        SourceRevision(
            source_id=source_id,
            revision_number=1,
            ingest_status=IngestStatus.created,
            path=str(tmp_path / "sample.pdf"),
            ingest_name="sample",
            title="Sample Paper",
            content_sha256="abc123",
        )
    )

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get(f"/sources/{source_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == source_id
    assert payload["metadata"]["content_sha256"] == "abc123"
    assert len(payload["revisions"]) == 1
    assert payload["revisions"][0]["revision_number"] == 1


def test_source_detail_endpoint_returns_404_when_missing(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get("/sources/src:pdf/missing")

    assert response.status_code == 404


def test_chat_endpoint_returns_generate_flow_payload(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    expected_messages = [
        {"role": "user", "content": "What is RCA?"},
        {"role": "assistant", "content": "RCA is a system."},
    ]

    class FakeGenerateFlow:
        def generate_answer(self, query: str, conversation_messages=None):
            assert query == "what is RCA?"
            assert conversation_messages == expected_messages
            return GeneratedAnswer(
                query=query,
                answer="RCA is a local-first research knowledge system.",
                citations=[
                    Citation(
                        source_id="src:pdf/sample",
                        title="Sample Paper",
                        excerpt="Sample excerpt",
                    )
                ],
                outcome="answered",
                trace=None,
            )

    client = TestClient(
        create_app(
            settings=settings,
            graph_store=store,
            generate_flow=FakeGenerateFlow(),
        )
    )
    response = client.post(
        "/chat",
        json={
            "query": "what is RCA?",
            "conversation_id": None,
            "messages": expected_messages,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"].startswith("RCA is")
    assert payload["outcome"] == "answered"
    assert payload["grounded"] is True
    assert payload["citations"][0]["source_id"] == "src:pdf/sample"
    assert payload["failure_labels"] == []
    assert payload["active_source_ids"] == ["src:pdf/sample"]
    assert payload["model"] == (
        settings.openai_chat_model
        if settings.llm_backend == "openai_compatible"
        else settings.generation_model
    )


def test_chat_endpoint_rejects_empty_query(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.post("/chat", json={"query": "   "})

    assert response.status_code == 400


def test_agent_endpoint_returns_trace_payload(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    class FakeAgentLoop:
        def run(self, query: str) -> AgentResult:
            assert query == "inspect my recent experiment runs"
            return AgentResult(
                query=query,
                answer="I inspected recent runs and found 2 failures.",
                trace=AgentTrace(
                    query=query,
                    iterations=2,
                    tool_calls=[],
                    model="stub-agent",
                    total_latency_ms=42.0,
                    stopped_reason="final_answer",
                ),
                error=None,
            )

        def close(self) -> None:
            return None

    client = TestClient(
        create_app(
            settings=settings,
            graph_store=store,
            agent_loop=FakeAgentLoop(),
        )
    )
    response = client.post("/agent", json={"query": "inspect my recent experiment runs"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"].startswith("I inspected")
    assert payload["trace"]["iterations"] == 2
    assert payload["error"] is None


def test_agent_endpoint_rejects_empty_query(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    class FakeAgentLoop:
        def run(self, query: str) -> AgentResult:
            raise AssertionError("should not be called")

        def close(self) -> None:
            return None

    client = TestClient(
        create_app(
            settings=settings,
            graph_store=store,
            agent_loop=FakeAgentLoop(),
        )
    )
    response = client.post("/agent", json={"query": "   "})

    assert response.status_code == 400


def test_ingest_endpoint_accepts_upload_and_returns_result(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    class FakeIngestFlow:
        def __init__(self) -> None:
            self.last_path: Path | None = None

        def ingest_path(self, path: str | Path):
            self.last_path = Path(path)
            assert self.last_path.exists()
            assert self.last_path.suffix == ".pdf"
            return IngestResult(
                source_id="src:pdf/uploaded",
                chunk_ids=["chk:pdf/uploaded:0000"],
                node_count=2,
                edge_count=1,
                metadata={"kind": "pdf", "title": "Uploaded"},
            )

    fake_ingest = FakeIngestFlow()
    client = TestClient(
        create_app(
            settings=settings,
            graph_store=store,
            ingest_flow=fake_ingest,
        )
    )

    response = client.post(
        "/sources/ingest",
        files={"file": ("upload.pdf", b"%PDF-1.4\n% test", "application/pdf")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["source_id"] == "src:pdf/uploaded"
    assert payload["chunk_ids"] == ["chk:pdf/uploaded:0000"]
    assert fake_ingest.last_path is not None
    assert fake_ingest.last_path.exists()
    assert fake_ingest.last_path.suffix == ".pdf"


class _TextPDF:
    """Reads an uploaded "PDF" as text; raises on one that says BROKEN."""

    def extract(self, path):
        text = Path(path).read_bytes().decode("latin-1")
        if "BROKEN" in text:
            raise ValueError("cannot read PDF")
        return {"title": "Paper", "content": "Body text. " * 50 + text, "metadata": {"kind": "pdf"}}


def _upload_client(tmp_path: Path):
    from rca.flows.ingest_flow import IngestFlow

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    flow = IngestFlow(settings, graph_store=store, vector_store=vectors, pdf_extractor=_TextPDF())
    app = create_app(settings=settings, graph_store=store, vector_store=vectors, ingest_flow=flow)
    client = TestClient(app, raise_server_exceptions=False)
    uploads = tmp_path / ".rca" / "uploads"
    return client, flow, uploads


def _upload(client: TestClient, name: str, body: bytes):
    return client.post("/sources/ingest", files={"file": (name, body, "application/pdf")})


def test_uploading_the_same_pdf_twice_keeps_one_file_and_one_source(tmp_path: Path) -> None:
    client, _flow, uploads = _upload_client(tmp_path)

    first = _upload(client, "paper.pdf", b"%PDF same bytes")
    second = _upload(client, "paper.pdf", b"%PDF same bytes")

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["source_id"] == first.json()["source_id"]
    assert second.json()["ingest_status"] == "unchanged"
    assert sorted(p.name for p in uploads.iterdir()) == ["paper.pdf"]
    [source] = client.get("/sources").json()
    assert Path(source["latest_path"]).name == "paper.pdf"


def test_same_bytes_under_another_name_reuse_the_stored_file(tmp_path: Path) -> None:
    client, _flow, uploads = _upload_client(tmp_path)

    first = _upload(client, "paper.pdf", b"%PDF same bytes")
    second = _upload(client, "copy of paper.pdf", b"%PDF same bytes")

    assert second.json()["source_id"] == first.json()["source_id"]
    assert sorted(p.name for p in uploads.iterdir()) == ["paper.pdf"]


def test_an_unreadable_upload_leaves_no_file_behind(tmp_path: Path) -> None:
    client, _flow, uploads = _upload_client(tmp_path)

    assert _upload(client, "broken.pdf", b"%PDF BROKEN").status_code == 500
    assert _upload(client, "broken.pdf", b"%PDF BROKEN").status_code == 500

    assert list(uploads.iterdir()) == []
    assert client.get("/sources").json() == []


def test_upload_that_fails_after_the_graph_write_is_flagged_and_repaired_by_reuploading(
    tmp_path: Path,
) -> None:
    client, flow, uploads = _upload_client(tmp_path)
    original_upsert = flow.vector_store.upsert_texts

    def failing_upsert(ids, documents, metadatas, embeddings=None):
        raise RuntimeError("simulated vector write failure")

    flow.vector_store.upsert_texts = failing_upsert
    try:
        assert _upload(client, "paper.pdf", b"%PDF new paper").status_code == 500
    finally:
        flow.vector_store.upsert_texts = original_upsert

    # The graph already points at the file, so it stays; the source says it is incomplete.
    assert sorted(p.name for p in uploads.iterdir()) == ["paper.pdf"]
    [source] = client.get("/sources").json()
    assert source["incomplete"] is True
    assert client.get(f"/sources/{source['id']}").json()["incomplete"] is True

    retry = _upload(client, "paper.pdf", b"%PDF new paper")

    assert retry.status_code == 200
    assert retry.json()["source_id"] == source["id"]
    assert sorted(p.name for p in uploads.iterdir()) == ["paper.pdf"]
    [source] = client.get("/sources").json()
    assert source["incomplete"] is False


def test_uploading_a_backup_of_an_old_version_leaves_no_file_behind(tmp_path: Path) -> None:
    # The backup changes and records nothing, so no source pointed at its stored file: each upload
    # left one more, which removing the source did not delete.
    client, flow, uploads = _upload_client(tmp_path)
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"%PDF version ONE")
    source_id = flow.ingest_path(paper).source_id
    paper.write_bytes(b"%PDF version TWO")
    flow.ingest_path(paper)

    for _ in range(2):
        response = _upload(client, "old.pdf", b"%PDF version ONE")
        assert response.status_code == 200, response.text
        assert response.json()["source_id"] == source_id
        assert response.json()["ingest_status"] == "unchanged"

    assert list(uploads.iterdir()) == []


def test_a_stored_file_changed_on_disk_is_not_reused_for_an_upload(tmp_path: Path) -> None:
    client, flow, uploads = _upload_client(tmp_path)
    _upload(client, "paper.pdf", b"%PDF version ONE")
    (uploads / "paper.pdf").write_bytes(b"%PDF version TWO edited on disk")

    again = _upload(client, "paper.pdf", b"%PDF version ONE")

    assert again.status_code == 200
    stored = Path(client.get("/sources").json()[0]["latest_path"])
    chunk = flow.graph_store.get_node(again.json()["chunk_ids"][0])
    assert "version ONE" in chunk.text  # the uploaded bytes, not the edited file
    assert any(p.read_bytes() == b"%PDF version ONE" for p in uploads.iterdir())
    assert stored.read_bytes() == b"%PDF version ONE"


def test_reuploading_a_missing_file_under_another_name_repairs_the_source(tmp_path: Path) -> None:
    client, flow, uploads = _upload_client(tmp_path)
    original_upsert = flow.vector_store.upsert_texts

    def failing_upsert(ids, documents, metadatas, embeddings=None):
        raise RuntimeError("simulated vector write failure")

    flow.vector_store.upsert_texts = failing_upsert
    try:
        assert _upload(client, "paper.pdf", b"%PDF lost paper").status_code == 500
    finally:
        flow.vector_store.upsert_texts = original_upsert
    (uploads / "paper.pdf").unlink()

    retry = _upload(client, "copy.pdf", b"%PDF lost paper")

    assert retry.status_code == 200
    [source] = client.get("/sources").json()
    assert retry.json()["source_id"] == source["id"] == "src:pdf/paper"
    assert source["incomplete"] is False
    assert sorted(p.name for p in uploads.iterdir() if p.is_file()) == ["paper.pdf"]


def test_a_failed_move_leaves_no_empty_file(tmp_path: Path, monkeypatch) -> None:
    import rca.api.main as api_main

    client, _flow, uploads = _upload_client(tmp_path)

    def failing_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(api_main.os, "replace", failing_replace)
    assert _upload(client, "paper.pdf", b"%PDF bytes").status_code == 500
    monkeypatch.undo()

    assert [p for p in uploads.rglob("*") if p.is_file()] == []
    assert _upload(client, "paper.pdf", b"%PDF bytes").status_code == 200
    assert sorted(p.name for p in uploads.iterdir() if p.is_file()) == ["paper.pdf"]


def _fetch_client(tmp_path: Path, fetcher, finder=lambda _identifier: Reference()):
    from rca.flows.ingest_flow import IngestFlow

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    flow = IngestFlow(settings, graph_store=store, vector_store=vectors, pdf_extractor=_TextPDF())
    app = create_app(
        settings=settings,
        graph_store=store,
        vector_store=vectors,
        ingest_flow=flow,
        paper_fetcher=fetcher,
        reference_finder=finder,
    )
    return TestClient(app, raise_server_exceptions=False), tmp_path / ".rca" / "uploads"


def _paper(pdf: bytes = b"%PDF fetched paper", **origin):
    from rca.flows.fetch_flow import FetchedPaper

    return FetchedPaper(
        pdf=pdf,
        file_name="Fetched_Paper.pdf",
        title="Fetched Paper",
        origin={
            "kind": "arxiv",
            "identifier": "2501.10868v3",
            "url": "https://arxiv.org/pdf/2501.10868v3",
            "license": "http://creativecommons.org/licenses/by/4.0/",
            "fetched_at": "2026-11-19T12:00:00+00:00",
            **origin,
        },
    )


def test_fetch_ingests_the_paper_and_records_where_it_came_from(tmp_path: Path) -> None:
    asked: list[str] = []

    def fetcher(identifier: str):
        asked.append(identifier)
        return _paper()

    client, uploads = _fetch_client(tmp_path, fetcher)

    response = client.post("/sources/fetch", json={"identifier": " 2501.10868 "})

    assert response.status_code == 200
    body = response.json()
    assert body["source_id"] == "src:pdf/fetched_paper"
    assert body["ingest_status"] == "created"
    assert body["origin"]["identifier"] == "2501.10868v3"
    assert body["title"] == "Fetched Paper"
    assert asked == [" 2501.10868 "]
    assert sorted(p.name for p in uploads.iterdir()) == ["Fetched_Paper.pdf"]
    detail = client.get("/sources/src:pdf/fetched_paper").json()
    assert detail["metadata"]["origin"]["license"].endswith("/by/4.0/")


def test_a_fetched_paper_has_its_details_unless_they_cannot_be_had(tmp_path: Path) -> None:
    from rca.flows.fetch_flow import FetchError

    asked: list[str] = []

    def finder(identifier: str) -> Reference:
        asked.append(identifier)
        if len(asked) == 1:
            raise FetchError(502, "Could not reach arXiv.")
        return Reference(title="Fetched Paper", authors=["A, User"], year="2025")

    client, _uploads = _fetch_client(tmp_path, lambda _identifier: _paper(), finder)
    kept = []
    for _ in range(3):
        fetched = client.post("/sources/fetch", json={"identifier": "2501.10868"})
        assert fetched.status_code == 200
        kept.append(client.get("/sources").json()[0]["reference"])
    assert kept[0] is None
    assert kept[1]["key"] == "a2025fetched"
    assert kept[2] == kept[1]
    assert asked == ["2501.10868v3"] * 2  # what is there is not asked for again


def test_fetching_a_paper_already_uploaded_reuses_it_and_adds_the_origin(tmp_path: Path) -> None:
    client, uploads = _fetch_client(tmp_path, lambda _identifier: _paper(b"%PDF same bytes"))
    uploaded = _upload(client, "my copy.pdf", b"%PDF same bytes").json()

    fetched = client.post("/sources/fetch", json={"identifier": "2501.10868"})

    assert fetched.status_code == 200
    assert fetched.json()["source_id"] == uploaded["source_id"]
    assert fetched.json()["ingest_status"] == "unchanged"
    assert sorted(p.name for p in uploads.iterdir()) == ["my copy.pdf"]
    detail = client.get(f"/sources/{uploaded['source_id']}").json()
    assert detail["metadata"]["origin"]["kind"] == "arxiv"


def test_fetch_errors_keep_their_status_and_message(tmp_path: Path) -> None:
    from rca.flows.fetch_flow import FetchError

    def fetcher(identifier: str):
        raise FetchError(404, "No open-access PDF found for DOI 10.1109/x.")

    client, uploads = _fetch_client(tmp_path, fetcher)

    response = client.post("/sources/fetch", json={"identifier": "10.1109/x"})

    assert response.status_code == 404
    assert response.json()["detail"] == "No open-access PDF found for DOI 10.1109/x."
    assert not uploads.exists() or list(uploads.iterdir()) == []


def test_fetch_rejects_a_missing_identifier(tmp_path: Path) -> None:
    client, _uploads = _fetch_client(tmp_path, lambda _identifier: _paper())

    assert client.post("/sources/fetch", json={}).status_code == 422


def test_uploading_a_pdf_with_no_text_says_why_and_keeps_nothing(tmp_path: Path) -> None:
    from rca.flows.ingest_flow import IngestFlow
    from tests.pdf_fixtures import make_pdf

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    flow = IngestFlow(settings, graph_store=store, vector_store=vectors)
    client = TestClient(
        create_app(settings=settings, graph_store=store, vector_store=vectors, ingest_flow=flow)
    )

    response = client.post(
        "/sources/ingest", files={"file": ("scan.pdf", make_pdf([None]), "application/pdf")}
    )

    assert response.status_code == 422
    assert "No text found in scan.pdf" in response.json()["detail"]
    # A second blank upload under the same name is stored as scan-1.pdf until it is refused;
    # the message still names the file the user sent.
    client.post(
        "/sources/ingest", files={"file": ("real.pdf", make_pdf(["Real text."]), "application/pdf")}
    )
    again = client.post(
        "/sources/ingest", files={"file": ("real.pdf", make_pdf([None, None]), "application/pdf")}
    )
    assert again.status_code == 422
    assert "No text found in real.pdf (2 pages)" in again.json()["detail"]
    assert "scanned" in response.json()["detail"]
    assert [p.name for p in (tmp_path / ".rca" / "uploads").iterdir() if p.is_file()] == [
        "real.pdf"
    ]
    assert [s["id"] for s in client.get("/sources").json()] == ["src:pdf/real"]


def test_uploading_a_file_that_cannot_be_read_as_a_pdf_says_so_and_keeps_nothing(
    tmp_path: Path,
) -> None:
    # pypdf raised its own error here and the upload got a 500; PDFium refuses the same files.
    from rca.flows.ingest_flow import IngestFlow
    from tests.pdf_fixtures import make_pdf

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    flow = IngestFlow(settings, graph_store=store, vector_store=vectors)
    client = TestClient(
        create_app(settings=settings, graph_store=store, vector_store=vectors, ingest_flow=flow)
    )

    for name, data in (("header.pdf", b"%PDF-1.4\n%minimal\n"), ("empty.pdf", make_pdf([]))):
        response = client.post("/sources/ingest", files={"file": (name, data, "application/pdf")})
        assert response.status_code == 422
        assert f"{name} could not be read as a PDF" in response.json()["detail"]
    assert [p for p in (tmp_path / ".rca" / "uploads").iterdir() if p.is_file()] == []
    assert client.get("/sources").json() == []


def test_sources_report_pages_without_text(tmp_path: Path) -> None:
    from rca.flows.ingest_flow import IngestFlow
    from tests.pdf_fixtures import make_pdf

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    flow = IngestFlow(settings, graph_store=store, vector_store=vectors)
    client = TestClient(
        create_app(settings=settings, graph_store=store, vector_store=vectors, ingest_flow=flow)
    )
    pdf = make_pdf(["A cover page that has text on it.", None, None])

    assert (
        client.post(
            "/sources/ingest", files={"file": ("mixed.pdf", pdf, "application/pdf")}
        ).status_code
        == 200
    )

    [source] = client.get("/sources").json()
    assert (source["page_count"], source["pages_without_text"]) == (3, 2)


def test_sources_never_flag_a_source_from_before_revision_tracking(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    store.upsert_node(Node(id="src:pdf/old", kind=NodeKind.paper, title="Old", metadata={}))
    client = TestClient(create_app(settings=settings, graph_store=store))

    [source] = client.get("/sources").json()

    assert source["incomplete"] is False
    assert client.get("/sources/src:pdf/old").json()["incomplete"] is False


def test_status_endpoint_returns_counts_and_backend_fields(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)

    store.upsert_node(Node(id="src:pdf/p1", kind=NodeKind.paper, title="P1"))
    store.upsert_node(Node(id="chk:pdf/p1:0000", kind=NodeKind.chunk, title="P1 #1"))

    client = TestClient(
        create_app(
            settings=settings,
            graph_store=store,
            vector_store=vectors,
        )
    )
    response = client.get("/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["papers"] == 1
    assert payload["chunks"] == 1
    assert payload["backend"] == "openai_compatible"
    assert payload["model"] == "gpt-4o-mini"
    assert payload["ollama_connected"] is False


def test_status_endpoint_reports_vector_fallback_after_chroma_failure(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    client = TestClient(create_app(settings=settings, graph_store=store, vector_store=vectors))

    healthy = client.get("/status").json()
    assert healthy["vector_backend"] == "chroma"
    assert healthy["warnings"] == []

    class BrokenCollection:
        def query(self, **kwargs):
            raise RuntimeError("chroma down")

    vectors._collection = BrokenCollection()
    vectors.query("anything", limit=3)  # real failure path: Chroma error -> JSON fallback

    degraded = client.get("/status").json()
    assert degraded["vector_backend"] == "json"
    assert len(degraded["warnings"]) == 1
    assert "JSON fallback" in degraded["warnings"][0]
    assert "chroma down" in degraded["warnings"][0]
    assert degraded["papers"] == 0  # existing fields unchanged


def test_status_endpoint_clears_the_fallback_warning_once_chroma_works_again(
    tmp_path: Path,
) -> None:
    from tests.unit.test_vector_store import FlakyCollection

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    client = TestClient(create_app(settings=settings, graph_store=store, vector_store=vectors))
    flaky = FlakyCollection()
    vectors._collection = flaky

    flaky.down = True
    vectors.query("anything", limit=3)
    assert client.get("/status").json()["vector_backend"] == "json"

    flaky.down = False
    vectors.query("anything", limit=3)  # no restart
    recovered = client.get("/status").json()
    assert recovered["vector_backend"] == "chroma"
    assert recovered["warnings"] == []


def test_status_endpoint_reports_fallback_of_injected_retrieve_flow_store(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    retrieval_vectors = VectorStore(tmp_path / "retrieval-vectors", settings.default_collection)
    retrieve = RetrieveFlow(settings=settings, graph_store=store, vector_store=retrieval_vectors)
    # No vector_store passed: /status must still describe the store retrieval actually uses.
    client = TestClient(create_app(settings=settings, graph_store=store, retrieve_flow=retrieve))

    class BrokenCollection:
        def query(self, **kwargs):
            raise RuntimeError("chroma down")

    retrieval_vectors._collection = BrokenCollection()
    retrieval_vectors.query("anything", limit=3)

    payload = client.get("/status").json()
    assert payload["vector_backend"] == "json"
    assert any("chroma down" in warning for warning in payload["warnings"])


def test_create_app_shares_retrieve_flow_with_default_agent(tmp_path: Path, monkeypatch) -> None:
    import rca.api.main as api_main

    captured: dict = {}

    class CapturingAgentLoop:
        def __init__(self, **kwargs) -> None:
            captured.update(kwargs)

        def close(self) -> None:
            return None

    monkeypatch.setattr(api_main, "AgentLoop", CapturingAgentLoop)
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    retrieve = RetrieveFlow(settings=settings, graph_store=store, vector_store=vectors)

    create_app(settings=settings, graph_store=store, vector_store=vectors, retrieve_flow=retrieve)

    # Agent knowledge-base search must hit the same store /status reports on.
    assert captured["retrieve_flow"] is retrieve


def test_model_selection_keeps_chat_and_agent_models_separate(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    settings.llm_backend = "openai_compatible"
    settings.openai_chat_model = "chat-model-a"
    settings.agent_model = "agent-model-a"

    class FakeGenerateFlow:
        def __init__(self) -> None:
            self.llm = object()

        def generate_answer(self, query: str, conversation_messages=None):
            return GeneratedAnswer(
                query=query,
                answer="ok",
                citations=[],
                outcome="answered",
                trace=None,
            )

    class FakeAgentLoop:
        def __init__(self) -> None:
            self.llm = object()

        def run(self, query: str) -> AgentResult:
            return AgentResult(
                query=query,
                answer="ok",
                trace=AgentTrace(query=query, iterations=1, tool_calls=[]),
                error=None,
            )

        def close(self) -> None:
            return None

    client = TestClient(
        create_app(
            settings=settings,
            generate_flow=FakeGenerateFlow(),
            agent_loop=FakeAgentLoop(),
        )
    )

    response = client.post("/models/select", json={"model": "chat-model-b"})
    assert response.status_code == 200
    assert response.json()["model"] == "chat-model-b"

    status_response = client.get("/agent/status")
    assert status_response.status_code == 200
    status_payload = status_response.json()
    assert status_payload["model"] == "agent-model-a"

    agent_select_response = client.post("/agent/models/select", json={"model": "agent-model-b"})
    assert agent_select_response.status_code == 200
    assert agent_select_response.json()["model"] == "agent-model-b"

    status_response = client.get("/status")
    assert status_response.status_code == 200
    assert status_response.json()["model"] == "chat-model-b"


def test_agent_model_selection_rejects_non_tool_capable_model(tmp_path: Path, monkeypatch) -> None:
    settings = _settings_for(tmp_path)
    settings.llm_backend = "ollama"
    settings.llm_base_url = "http://ollama.local"
    settings.agent_model = "tool-ok:latest"

    class _FakeResponse:
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def read(self) -> bytes:
            return json.dumps(self._payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

    def _fake_urlopen(request, timeout=0):
        if isinstance(request, str):
            if request.endswith("/api/tags"):
                return _FakeResponse(
                    {"models": [{"name": "tool-ok:latest"}, {"name": "tool-bad:latest"}]}
                )
            if request.endswith("/api/version"):
                return _FakeResponse({"version": "0.0.0"})

        url = request.full_url
        if url.endswith("/api/chat"):
            body = json.loads(request.data.decode("utf-8"))
            if body.get("model") == "tool-bad:latest":
                # Ollama's real refusal names tools; other 400s say nothing about them.
                body = (
                    b'{"error":"registry.ollama.ai/library/tool-bad:latest does not support tools"}'
                )
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(body))
            return _FakeResponse({"message": {"content": "ok"}})

        raise AssertionError(f"Unexpected request: {request}")

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", _fake_urlopen)

    class FakeAgentLoop:
        def run(self, query: str) -> AgentResult:
            return AgentResult(
                query=query,
                answer="ok",
                trace=AgentTrace(query=query, iterations=1, tool_calls=[]),
                error=None,
            )

        def close(self) -> None:
            return None

    client = TestClient(create_app(settings=settings, agent_loop=FakeAgentLoop()))
    response = client.post("/agent/models/select", json={"model": "tool-bad:latest"})

    assert response.status_code == 400
    assert "not tool-calling capable" in response.json()["detail"]


def test_agent_model_diagnostics_exposes_probe_status_and_error_body(
    tmp_path: Path, monkeypatch
) -> None:
    settings = _settings_for(tmp_path)
    settings.llm_backend = "ollama"
    settings.llm_base_url = "http://ollama.local"
    settings.agent_model = "gemma4:e4b"

    class _FakeResponse:
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def read(self) -> bytes:
            return json.dumps(self._payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

    def _fake_urlopen(request, timeout=0):
        if isinstance(request, str):
            if request.endswith("/api/tags"):
                return _FakeResponse(
                    {
                        "models": [
                            {"name": "gemma4:e4b", "digest": "sha256:gemma4"},
                            {"name": "phi4-mini:3.8b", "digest": "sha256:phi4mini"},
                        ]
                    }
                )

        url = request.full_url
        if url.endswith("/api/chat"):
            body = json.loads(request.data.decode("utf-8"))
            if body.get("model") == "gemma4:e4b":
                raise urllib.error.HTTPError(
                    url,
                    400,
                    "Bad Request",
                    {},
                    io.BytesIO(b'{"error":"tool schema mismatch"}'),
                )
            return _FakeResponse({"message": {"content": "ok"}})

        raise AssertionError(f"Unexpected request: {request}")

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", _fake_urlopen)

    class FakeAgentLoop:
        def run(self, query: str) -> AgentResult:
            return AgentResult(
                query=query,
                answer="ok",
                trace=AgentTrace(query=query, iterations=1, tool_calls=[]),
                error=None,
            )

        def close(self) -> None:
            return None

    client = TestClient(create_app(settings=settings, agent_loop=FakeAgentLoop()))
    response = client.get("/agent/models/diagnostics")

    assert response.status_code == 200
    payload = response.json()
    records = payload["records"]

    gemma_record = next(record for record in records if record["name"] == "gemma4:e4b")
    assert gemma_record["probed_tag"] == "gemma4:e4b"
    assert gemma_record["http_status"] == 400
    assert "tool schema mismatch" in gemma_record["error_body"]
    assert gemma_record["present_in_ollama_tags"] is True


def test_agent_model_reprobe_endpoint_refreshes_cache(tmp_path: Path, monkeypatch) -> None:
    settings = _settings_for(tmp_path)
    settings.llm_backend = "ollama"
    settings.llm_base_url = "http://ollama.local"
    settings.agent_model = "gemma4:e4b"

    class _FakeResponse:
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def read(self) -> bytes:
            return json.dumps(self._payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return False

    probe_counts: dict[str, int] = {}

    def _fake_urlopen(request, timeout=0):
        if isinstance(request, str):
            if request.endswith("/api/tags"):
                return _FakeResponse({"models": [{"name": "gemma4:e4b"}]})

        url = request.full_url
        if url.endswith("/api/chat"):
            body = json.loads(request.data.decode("utf-8"))
            model_name = body.get("model")
            probe_counts[model_name] = probe_counts.get(model_name, 0) + 1
            return _FakeResponse({"message": {"content": "ok"}})

        raise AssertionError(f"Unexpected request: {request}")

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", _fake_urlopen)

    class FakeAgentLoop:
        def run(self, query: str) -> AgentResult:
            return AgentResult(
                query=query,
                answer="ok",
                trace=AgentTrace(query=query, iterations=1, tool_calls=[]),
                error=None,
            )

        def close(self) -> None:
            return None

    client = TestClient(create_app(settings=settings, agent_loop=FakeAgentLoop()))

    first = client.get("/agent/models")
    assert first.status_code == 200
    assert probe_counts.get("gemma4:e4b", 0) == 1

    second = client.post("/agent/models/reprobe")
    assert second.status_code == 200
    assert probe_counts.get("gemma4:e4b", 0) >= 2


def test_tool_calling_probe_unloads_the_model_right_away(monkeypatch) -> None:
    # The probe runs over every installed model; Ollama would otherwise keep each one
    # in RAM for 5 minutes.
    import io
    import json as _json

    from rca.api import main as api_main
    from rca.config.settings import Settings

    sent: list[dict] = []

    def fake_urlopen(request, timeout=None):
        sent.append(_json.loads(request.data))
        return io.BytesIO(b"{}")

    monkeypatch.setattr(api_main.urllib.request, "urlopen", fake_urlopen)
    from rca.llm.models import probe_tool_calling_capability_detailed

    result = probe_tool_calling_capability_detailed(
        Settings(llm_base_url="http://localhost:11434"), "qwen3:4b"
    )

    assert result["capable"] is True
    assert sent and all(payload["keep_alive"] == 0 for payload in sent)


class _SwitchableReranker:
    """Reranker stub whose model can be broken and repaired, like CrossEncoderReranker."""

    def __init__(self, broken: bool) -> None:
        self.broken = broken
        self.error: str | None = None
        self.loads = 0

    def load(self) -> bool:
        self.loads += 1
        # Hugging Face errors span lines and end in a period; /status shows one clean sentence.
        self.error = (
            "OSError: no cached model, offline.\nSee the offline-mode docs."
            if self.broken
            else None
        )
        return not self.broken

    def rerank(self, query, hits, top_k=None):
        if self.broken:
            self.error = "OSError: no cached model, offline"
            raise OSError("no cached model, offline")
        self.error = None
        return hits


def _app_with_reranker(tmp_path: Path, reranker: _SwitchableReranker):
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    retrieve = RetrieveFlow(settings=settings, graph_store=store, vector_store=vectors)
    retrieve._reranker = reranker
    return create_app(
        settings=settings, graph_store=store, vector_store=vectors, retrieve_flow=retrieve
    ), retrieve


def test_status_reports_a_reranker_that_failed_to_load_at_startup(tmp_path: Path) -> None:
    reranker = _SwitchableReranker(broken=True)
    app, _ = _app_with_reranker(tmp_path, reranker)
    with TestClient(app) as client:  # runs startup, before any question
        assert reranker.loads == 1
        warnings = client.get("/status").json()["warnings"]
    assert (
        "Cross-encoder reranker unavailable: OSError: no cached model, offline. Results are not reranked and the no-match gate is off."
        in warnings
    )


def test_status_reranker_warning_clears_after_a_successful_rerank(tmp_path: Path) -> None:
    reranker = _SwitchableReranker(broken=True)
    app, retrieve = _app_with_reranker(tmp_path, reranker)
    client = TestClient(app)
    retrieve.retrieve("anything", limit=3)
    assert any("reranker unavailable" in w for w in client.get("/status").json()["warnings"])

    reranker.broken = False
    retrieve.retrieve("anything", limit=3)
    assert not any("reranker" in w for w in client.get("/status").json()["warnings"])


def test_site_startup_also_loads_the_reranker(tmp_path: Path) -> None:
    from rca.api.main import create_site

    reranker = _SwitchableReranker(broken=False)
    app, _ = _app_with_reranker(tmp_path, reranker)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    with TestClient(create_site(app, frontend_dist=dist)):
        assert reranker.loads == 1


def test_chat_model_is_per_request_and_changes_nothing_shared(tmp_path: Path, monkeypatch) -> None:
    """Two overlapping /chat requests with different models must not answer with each other's."""
    import threading

    from rca.flows.generate_flow import GenerateFlow
    from rca.flows.retrieve_flow import RetrievalBundle, RetrievalHit
    from rca.llm.client import ChatResponse, LLMClient

    class NamedLLM(LLMClient):
        def __init__(self, model: str) -> None:
            self.model = model

        def chat(self, messages):
            # Supported by the hit, so the answer is shown rather than refused.
            text = f"Answer from {self.model}: JamPacker packs items. [[src:pdf/jampacker]]"
            return ChatResponse(text=text, raw={})

        def embed(self, texts, dimensions=32):
            raise NotImplementedError

    first_entered, release_first = threading.Event(), threading.Event()

    class BlockingRetrieve:
        graph_store = None
        calls = 0

        def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
            BlockingRetrieve.calls += 1
            if BlockingRetrieve.calls == 1:  # hold the first request inside retrieval
                first_entered.set()
                release_first.wait(timeout=5)
            hit = RetrievalHit(
                node_id="src:pdf/jampacker", score=0.9, title="JamPacker", excerpt="JamPacker packs"
            )
            return RetrievalBundle(query=query, hits=[hit], trace=trace)

    monkeypatch.setattr("rca.api.main.build_llm_for_model", lambda settings, name: NamedLLM(name))
    settings = _settings_for(tmp_path)
    settings.generation_model = "default-model"
    settings.openai_chat_model = "default-model"
    generator = GenerateFlow(
        settings=settings, retrieve_flow=BlockingRetrieve(), llm_client=NamedLLM("default-model")
    )
    client = TestClient(create_app(settings=settings, generate_flow=generator))

    answers: dict[str, dict] = {}
    first = threading.Thread(
        target=lambda: answers.__setitem__(
            "a",
            client.post("/chat", json={"query": "What is JamPacker?", "model": "model-a"}).json(),
        )
    )
    first.start()
    assert first_entered.wait(timeout=5)
    answers["b"] = client.post(
        "/chat", json={"query": "What is JamPacker?", "model": "model-b"}
    ).json()
    release_first.set()
    first.join(timeout=5)

    assert answers["a"]["answer"].startswith("Answer from model-a")
    assert answers["b"]["answer"].startswith("Answer from model-b")
    assert answers["a"]["model"] == "model-a"
    # Nothing shared moved: the default model and the shared client are unchanged.
    assert settings.openai_chat_model == settings.generation_model == "default-model"
    assert generator.llm.model == "default-model"
    plain = client.post("/chat", json={"query": "What is JamPacker?"}).json()
    assert plain["answer"].startswith("Answer from default-model")


class _FakeOllama:
    """Fake Ollama HTTP API: /api/tags lists `tags`; /api/chat probes fail for `no_tools`."""

    def __init__(self, monkeypatch, tags: list[dict], no_tools: set[str] = frozenset()) -> None:
        self.tags = tags
        self.no_tools = set(no_tools)
        self.down = False
        self.probes: list[str] = []
        monkeypatch.setattr("rca.api.main.urllib.request.urlopen", self.urlopen)

    def urlopen(self, request, timeout=0):
        url = request if isinstance(request, str) else request.full_url
        if self.down:
            raise urllib.error.URLError("connection refused")
        if url.endswith("/api/tags"):
            return io.BytesIO(json.dumps({"models": self.tags}).encode())
        if url.endswith("/api/version"):
            return io.BytesIO(b'{"version": "0.0.0"}')
        if url.endswith("/api/chat"):
            model = json.loads(request.data)["model"]
            self.probes.append(model)
            if model in self.no_tools:
                raise urllib.error.HTTPError(
                    url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"does not support tools"}')
                )
            return io.BytesIO(b'{"message": {"content": "ok"}}')
        raise AssertionError(f"Unexpected request: {url}")


class _CountingAgentLoop:
    def __init__(self) -> None:
        self.llm = object()
        self.runs = 0

    def run(self, query: str) -> AgentResult:
        self.runs += 1
        return AgentResult(
            query=query, answer="ok", trace=AgentTrace(query=query, iterations=1), error=None
        )

    def close(self) -> None:
        return None


def _ollama_settings(tmp_path: Path, agent_model: str) -> Settings:
    settings = _settings_for(tmp_path)
    settings.llm_backend = "ollama"
    settings.llm_base_url = "http://ollama.local"
    settings.agent_model = agent_model
    return settings


TWO_MODELS = [
    {"name": "tool-ok:latest", "digest": "sha256:ok"},
    {"name": "tool-bad:latest", "digest": "sha256:bad"},
]


def test_agent_models_lists_installed_models_and_probes_only_the_current_one(
    tmp_path: Path, monkeypatch
) -> None:
    """Opening the picker used to load every installed model into RAM to probe it."""
    ollama = _FakeOllama(monkeypatch, TWO_MODELS, no_tools={"tool-bad:latest"})
    settings = _ollama_settings(tmp_path, "tool-ok:latest")
    client = TestClient(create_app(settings=settings, agent_loop=_CountingAgentLoop()))

    payload = client.get("/agent/models").json()
    assert payload["models"] == ["tool-ok:latest", "tool-bad:latest"]
    assert payload["current"] == "tool-ok:latest"
    assert payload["current_capable"] is True
    client.get("/agent/status")
    assert ollama.probes == ["tool-ok:latest"]


def test_agent_model_is_never_switched_silently(tmp_path: Path, monkeypatch) -> None:
    """Replaces the old auto-reconcile test: no switch, /agent says what to do."""
    _FakeOllama(monkeypatch, TWO_MODELS, no_tools={"tool-bad:latest"})
    settings = _ollama_settings(tmp_path, "tool-bad:latest")
    agent = _CountingAgentLoop()
    original_llm = agent.llm
    client = TestClient(create_app(settings=settings, agent_loop=agent))

    models = client.get("/agent/models").json()
    assert models["current"] == "tool-bad:latest" and models["current_capable"] is False
    status = client.get("/agent/status").json()
    assert status["model"] == "tool-bad:latest" and status["tool_calling_capable"] is False

    response = client.post("/agent", json={"query": "List the files."})
    assert response.status_code == 409
    assert "tool-bad:latest" in response.json()["detail"]
    assert "cannot call tools (Ollama: does not support tools)" in response.json()["detail"]
    assert agent.runs == 0
    assert settings.agent_model == "tool-bad:latest" and agent.llm is original_llm


def test_tool_probe_is_cached_by_model_digest(tmp_path: Path, monkeypatch) -> None:
    ollama = _FakeOllama(monkeypatch, [{"name": "tool-ok:latest", "digest": "sha256:v1"}])
    settings = _ollama_settings(tmp_path, "tool-ok:latest")
    client = TestClient(create_app(settings=settings, agent_loop=_CountingAgentLoop()))

    client.get("/agent/status")
    client.get("/agent/status")
    assert ollama.probes == ["tool-ok:latest"]
    ollama.tags = [{"name": "tool-ok:latest", "digest": "sha256:v2"}]  # re-pulled
    client.get("/agent/status")
    assert ollama.probes == ["tool-ok:latest", "tool-ok:latest"]


def test_an_unreachable_ollama_is_not_taken_for_a_model_without_tools(
    tmp_path: Path, monkeypatch
) -> None:
    ollama = _FakeOllama(monkeypatch, TWO_MODELS)
    settings = _ollama_settings(tmp_path, "tool-ok:latest")
    agent = _CountingAgentLoop()
    client = TestClient(create_app(settings=settings, agent_loop=agent))

    ollama.down = True
    assert client.get("/agent/status").json()["tool_calling_capable"] is None
    assert client.post("/agent", json={"query": "List the files."}).status_code == 200
    ollama.down = False
    assert client.get("/agent/status").json()["tool_calling_capable"] is True


def test_only_a_refusal_about_tools_is_cached_as_no_tools(tmp_path: Path, monkeypatch) -> None:
    """A 5xx (e.g. not enough memory to load it) says nothing about tools; retry next time."""
    from rca.llm.models import tool_capability

    ollama = _FakeOllama(monkeypatch, [{"name": "qwen3.5:4b", "digest": "sha256:d1"}])
    settings = _ollama_settings(tmp_path, "qwen3.5:4b")
    cache: dict = {}
    original = ollama.urlopen

    def out_of_memory(request, timeout=0):
        url = request if isinstance(request, str) else request.full_url
        if url.endswith("/api/chat"):
            raise urllib.error.HTTPError(
                url,
                500,
                "Internal",
                {},
                io.BytesIO(b'{"error":"model requires more system memory"}'),
            )
        return original(request, timeout)

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", out_of_memory)
    assert tool_capability(settings, cache, "qwen3.5:4b") is None
    assert cache == {}
    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", original)
    assert tool_capability(settings, cache, "qwen3.5:4b") is True


def test_the_refusal_reason_is_the_current_digests(tmp_path: Path, monkeypatch) -> None:
    from rca.llm.models import tool_capability, tool_refusal_reason

    ollama = _FakeOllama(monkeypatch, [], no_tools={"m:latest"})
    settings = _ollama_settings(tmp_path, "m:latest")
    cache: dict = {"m:latest": {"capable": False, "error_body": '{"error":"model not found"}'}}
    ollama.tags = [{"name": "m:latest", "digest": "sha256:d2"}]  # pulled since
    assert tool_capability(settings, cache, "m:latest") is False
    assert tool_refusal_reason(settings, cache, "m:latest") == "does not support tools"


def test_selecting_the_default_model_also_moves_query_rewriting(
    tmp_path: Path, monkeypatch
) -> None:
    """Otherwise rewrites stay on the startup model: two models in RAM, unlike the scorecard."""
    from types import SimpleNamespace

    from rca.flows.generate_flow import GenerateFlow

    monkeypatch.setattr(
        "rca.api.main.build_llm_for_model", lambda settings, name: SimpleNamespace(model=name)
    )
    settings = _settings_for(tmp_path)
    generator = GenerateFlow(
        settings=settings, retrieve_flow=object(), llm_client=SimpleNamespace(model="a")
    )
    client = TestClient(create_app(settings=settings, generate_flow=generator))

    assert client.post("/models/select", json={"model": "b"}).status_code == 200
    assert generator.llm.model == generator.rewrite_llm.model == "b"


def test_a_missing_model_is_probed_again_once_pulled_even_if_tags_hiccup(
    tmp_path: Path, monkeypatch
) -> None:
    from rca.llm.models import tool_capability, tool_refusal_reason

    ollama = _FakeOllama(monkeypatch, [])
    settings = _ollama_settings(tmp_path, "m:7b")
    cache: dict = {}
    original = ollama.urlopen

    def missing(request, timeout=0):
        url = request if isinstance(request, str) else request.full_url
        if url.endswith("/api/chat"):
            raise urllib.error.HTTPError(
                url, 404, "Not Found", {}, io.BytesIO(b'{"error":"model m:7b not found"}')
            )
        return original(request, timeout)

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", missing)
    assert tool_capability(settings, cache, "m:7b") is False
    assert "not found" in tool_refusal_reason(settings, cache, "m:7b")

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", original)  # pulled
    ollama.tags = [{"name": "m:7b", "digest": "sha256:d1"}]
    assert tool_capability(settings, cache, "m:7b") is True

    def tags_timeout(request, timeout=0):
        url = request if isinstance(request, str) else request.full_url
        if url.endswith("/api/tags"):
            raise TimeoutError("timed out")
        return original(request, timeout)

    monkeypatch.setattr("rca.api.main.urllib.request.urlopen", tags_timeout)
    assert tool_capability(settings, cache, "m:7b") is True


def test_agent_accepts_an_old_client_payload_and_runs_the_task_alone(tmp_path: Path) -> None:
    agent = _CountingAgentLoop()
    client = TestClient(create_app(settings=_settings_for(tmp_path), agent_loop=agent))
    response = client.post(
        "/agent",
        json={
            "query": "List the files.",
            "conversation_id": "agent-main",
            "model": "qwen3.5:4b",
            "messages": [{"role": "user", "content": "earlier task"}],
        },
    )
    assert response.status_code == 200
    assert agent.runs == 1


def _sse_events(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def test_chat_stream_sends_stages_then_the_chat_payload(tmp_path: Path) -> None:
    class StagedGenerateFlow:
        llm = object()
        rewrite_llm = llm

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            for stage in ("retrieving", "generating"):
                if on_stage:  # /chat passes none
                    on_stage(stage)
            return GeneratedAnswer(
                query=query,
                answer="JamPacker packs boxes. [[src:pdf/jampacker]]",
                outcome="answered",
                citations=[Citation(source_id="src:pdf/jampacker", title="JamPacker", excerpt="x")],
            )

    client = TestClient(
        create_app(settings=_settings_for(tmp_path), generate_flow=StagedGenerateFlow())
    )
    plain = client.post("/chat", json={"query": "What is JamPacker?"}).json()
    response = client.post("/chat/stream", json={"query": "What is JamPacker?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _sse_events(response.text)
    assert [name for name, _ in events] == ["stage", "stage", "final"]
    assert [data["stage"] for name, data in events if name == "stage"] == [
        "retrieving",
        "generating",
    ]
    assert all(isinstance(data["elapsed_ms"], int) for name, data in events if name == "stage")
    assert events[-1][1] == plain  # the same payload /chat returns


def test_chat_stream_reports_a_failure_as_an_error_event(tmp_path: Path) -> None:
    class FailingGenerateFlow:
        llm = object()

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            on_stage("retrieving")
            raise RuntimeError("Ollama is not running")

    client = TestClient(
        create_app(settings=_settings_for(tmp_path), generate_flow=FailingGenerateFlow())
    )
    events = _sse_events(client.post("/chat/stream", json={"query": "What is JamPacker?"}).text)
    assert [name for name, _ in events] == ["stage", "error"]
    assert "Ollama is not running" in events[-1][1]["detail"]
    assert client.post("/chat/stream", json={"query": "  "}).status_code == 400


def test_chat_stream_stops_before_the_model_when_the_client_goes_away(tmp_path: Path) -> None:
    import asyncio
    import threading

    from rca.api.main import ChatRequest

    in_retrieval, may_continue, finished = threading.Event(), threading.Event(), threading.Event()
    reached: list[str] = []

    class SlowRetrievalFlow:
        llm = object()

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            try:
                on_stage("retrieving")
                in_retrieval.set()
                may_continue.wait(timeout=5)
                on_stage("generating")  # raises once the client is gone
                reached.append("model called")
                return GeneratedAnswer(query=query, answer="never", outcome="unverified")
            finally:
                finished.set()

    app = create_app(settings=_settings_for(tmp_path), generate_flow=SlowRetrievalFlow())
    endpoint = next(
        route.endpoint for route in app.routes if getattr(route, "path", "") == "/chat/stream"
    )

    class GoneRequest:
        async def is_disconnected(self) -> bool:
            return in_retrieval.is_set()

    async def run() -> list[str]:
        response = await endpoint(ChatRequest(query="What is JamPacker?"), GoneRequest())
        chunks = [chunk async for chunk in response.body_iterator]
        may_continue.set()
        return chunks

    chunks = asyncio.run(run())
    assert finished.wait(timeout=5)
    assert len(chunks) == 1 and "retrieving" in chunks[0]
    assert reached == []


def test_chat_stream_sends_the_draft_as_token_events_before_the_final(tmp_path: Path) -> None:
    class StreamingFlow:
        llm = object()

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            on_stage("retrieving")
            on_stage("generating")
            for piece in ("Jam", "", "Packer packs."):  # an empty piece is not sent
                on_token(piece)
            return GeneratedAnswer(query=query, answer="JamPacker packs.", outcome="unverified")

    client = TestClient(create_app(settings=_settings_for(tmp_path), generate_flow=StreamingFlow()))
    events = _sse_events(client.post("/chat/stream", json={"query": "What is JamPacker?"}).text)

    assert [name for name, _ in events] == ["stage", "stage", "token", "token", "final"]
    assert [data["text"] for name, data in events if name == "token"] == ["Jam", "Packer packs."]
    assert events[-1][1]["answer"] == "JamPacker packs."


def test_chat_stream_stops_the_model_while_tokens_are_flowing(tmp_path: Path) -> None:
    import asyncio
    import threading
    import time

    from rca.api.main import ChatRequest

    sent: list[str] = []
    finished = threading.Event()
    outcome: list[str] = []

    class EndlessFlow:
        llm = object()

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            try:
                on_stage("generating")
                for index in range(2000):  # about 4 s of tokens, never idle for 0.5 s
                    on_token(f"w{index} ")
                    sent.append("x")
                    time.sleep(0.002)
                outcome.append("ran to the end")
                return GeneratedAnswer(query=query, answer="all", outcome="unverified")
            except Exception as exc:
                outcome.append(type(exc).__name__)
                raise
            finally:
                finished.set()

    app = create_app(settings=_settings_for(tmp_path), generate_flow=EndlessFlow())
    endpoint = next(
        route.endpoint for route in app.routes if getattr(route, "path", "") == "/chat/stream"
    )

    class GoneOnceTokensFlow:
        async def is_disconnected(self) -> bool:
            return len(sent) >= 5

    async def run() -> list[str]:
        response = await endpoint(ChatRequest(query="What is JamPacker?"), GoneOnceTokensFlow())
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(run())
    assert finished.wait(timeout=10)
    assert outcome == ["_ChatStopped"]
    assert len(sent) < 2000
    assert not any("final" in chunk for chunk in chunks)


def _client_with_ingest(tmp_path: Path):
    from rca.flows.ingest_flow import IngestFlow

    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    flow = IngestFlow(settings, graph_store=store, vector_store=vectors)
    app = create_app(settings=settings, graph_store=store, vector_store=vectors, ingest_flow=flow)
    return TestClient(app, raise_server_exceptions=False), flow


def test_removing_a_source_added_from_disk_keeps_the_file(tmp_path: Path) -> None:
    # The endpoint unlinked any latest_path under filesystem_root: removing a note or a PDF added
    # with rca-ingest deleted the user's own file.
    from tests.pdf_fixtures import make_pdf

    client, flow = _client_with_ingest(tmp_path)
    note = tmp_path / "notes" / "idea.md"
    note.parent.mkdir()
    note.write_text("# Idea\nPacking with suction cups.\n")
    pdf = tmp_path / "papers" / "paper.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(make_pdf(["Packing with suction cups."]))

    for path in (note, pdf):
        source_id = flow.ingest_path(path).source_id
        response = client.delete(f"/sources/{source_id}")
        assert response.status_code == 200
        assert response.json() == {"deleted": source_id, "file_deleted": False}
        assert path.exists()
        assert client.get(f"/sources/{source_id}").status_code == 404


def test_removing_a_repository_removes_it_from_the_library(tmp_path: Path) -> None:
    # Unlinking the repository folder failed (500) and the source stayed.
    import subprocess

    client, flow = _client_with_ingest(tmp_path)
    repo = tmp_path / "code"
    repo.mkdir()
    (repo / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git = ["git", "-C", str(repo), "-c", "user.name=User A", "-c", "user.email=a@example.invalid"]
    git += ["-c", "commit.gpgsign=false"]
    subprocess.run([*git, "add", "a.py"], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    source_id = flow.ingest_path(repo).source_id

    response = client.delete(f"/sources/{source_id}")

    assert response.status_code == 200 and response.json()["file_deleted"] is False
    assert (repo / "a.py").exists()
    assert client.get(f"/sources/{source_id}").status_code == 404


def test_removing_an_uploaded_pdf_deletes_rca_s_stored_copy(tmp_path: Path) -> None:
    from tests.pdf_fixtures import make_pdf

    client, _ = _client_with_ingest(tmp_path)
    source_id = client.post(
        "/sources/ingest",
        files={"file": ("upload.pdf", make_pdf(["Uploaded."]), "application/pdf")},
    ).json()["source_id"]
    stored = tmp_path / ".rca" / "uploads" / "upload.pdf"
    assert stored.exists()

    response = client.delete(f"/sources/{source_id}")

    assert response.json() == {"deleted": source_id, "file_deleted": True}
    assert not stored.exists()


def test_removing_a_source_deletes_every_upload_its_revisions_stored(tmp_path: Path) -> None:
    # Upload paper.pdf, then add another copy of it from disk: the source's latest file is the disk one,
    # and checking only it left RCA's uploaded copy behind for good.
    from tests.pdf_fixtures import make_pdf

    client, flow = _client_with_ingest(tmp_path)
    source_id = client.post(
        "/sources/ingest", files={"file": ("paper.pdf", make_pdf(["First."]), "application/pdf")}
    ).json()["source_id"]
    disk = tmp_path / "papers" / "paper.pdf"
    disk.parent.mkdir()
    disk.write_bytes(make_pdf(["First."]) + b"\n% downloaded again\n")
    assert flow.ingest_path(disk).source_id == source_id

    response = client.delete(f"/sources/{source_id}")

    assert response.json()["file_deleted"] is True
    assert not (tmp_path / ".rca" / "uploads" / "paper.pdf").exists()
    assert disk.exists()


def test_a_link_in_the_uploads_folder_to_a_user_file_never_deletes_that_file(
    tmp_path: Path,
) -> None:
    # Only real files RCA stored are deleted: a link is not followed, wherever it points.
    client, flow = _client_with_ingest(tmp_path)
    user_file = tmp_path / "notes" / "keep.md"
    user_file.parent.mkdir()
    user_file.write_text("# Keep\nMine.\n")
    uploads = tmp_path / ".rca" / "uploads"
    uploads.mkdir(parents=True)
    link = uploads / "keep.md"
    link.symlink_to(user_file)
    source_id = flow.ingest_path(link).source_id

    response = client.delete(f"/sources/{source_id}")

    assert response.json()["file_deleted"] is False
    assert user_file.read_text() == "# Keep\nMine.\n" and link.is_symlink()


def test_a_failed_vector_delete_leaves_the_source_whole_so_removing_it_again_works(
    tmp_path: Path,
) -> None:
    # The graph was deleted first: a failing vector delete answered 500, the source was gone
    # (a retry said 404) and its vectors stayed behind with nothing pointing at them.
    client, flow = _client_with_ingest(tmp_path)
    note = tmp_path / "notes" / "conveyor.md"
    note.parent.mkdir()
    note.write_text("# Conveyor\nThe belt moves at 0.3 metres per second.\n")
    result = flow.ingest_path(note)
    vectors = flow.vector_store
    real_delete = vectors.delete_texts

    def failing_delete(ids):
        raise RuntimeError("vector store unavailable")

    vectors.delete_texts = failing_delete
    try:
        assert client.delete(f"/sources/{result.source_id}").status_code == 500
        assert client.get(f"/sources/{result.source_id}").status_code == 200
        assert flow.graph_store.list_source_chunk_ids(result.source_id) == result.chunk_ids
    finally:
        vectors.delete_texts = real_delete

    assert client.delete(f"/sources/{result.source_id}").status_code == 200
    assert client.get(f"/sources/{result.source_id}").status_code == 404


def test_a_removal_that_fails_after_the_vectors_flags_the_source_and_re_adding_repairs_it(
    tmp_path: Path, indexed_text
) -> None:
    # Vectors went first and the graph delete failed: the source stayed listed with no vectors, was
    # not flagged, and adding the file again said "unchanged", so it stayed vector-less for good.
    client, flow = _client_with_ingest(tmp_path)
    note = tmp_path / "notes" / "conveyor.md"
    note.parent.mkdir()
    note.write_text("# Conveyor\nThe belt moves at 0.3 metres per second.\n")
    result = flow.ingest_path(note)
    store = flow.graph_store
    real_delete = store.delete_source

    def failing_delete(source_id):
        raise RuntimeError("database is locked")

    store.delete_source = failing_delete
    try:
        assert client.delete(f"/sources/{result.source_id}").status_code == 500
    finally:
        store.delete_source = real_delete

    assert client.get(f"/sources/{result.source_id}").json()["incomplete"] is True
    again = flow.ingest_path(note)
    assert again.ingest_status == "updated"
    assert store.source_is_incomplete(result.source_id) is False
    vectors = flow.vector_store
    assert all(indexed_text(vectors, chunk_id) for chunk_id in again.chunk_ids)


def _chat_on_library(tmp_path: Path, reply: str):
    """/chat over a real library (ingest, graph, vectors, retrieval) with a canned model reply."""
    from rca.flows.generate_flow import GenerateFlow
    from rca.flows.ingest_flow import IngestFlow
    from rca.llm.client import ChatResponse, LLMClient

    class CannedLLM(LLMClient):
        model = "canned"

        def chat(self, messages):
            return ChatResponse(text=reply, raw={})

        def embed(self, texts, dimensions=32):
            raise NotImplementedError

    settings = _settings_for(tmp_path)
    settings.enable_reranker = False
    settings.facts_check_enabled = False
    store = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, settings.default_collection)
    ingest = IngestFlow(settings, graph_store=store, vector_store=vectors)
    retrieve = RetrieveFlow(settings=settings, graph_store=store, vector_store=vectors)
    generate = GenerateFlow(settings=settings, retrieve_flow=retrieve, llm_client=CannedLLM())
    app = create_app(
        settings=settings,
        graph_store=store,
        vector_store=vectors,
        ingest_flow=ingest,
        retrieve_flow=retrieve,
        generate_flow=generate,
    )
    return TestClient(app, raise_server_exceptions=False), ingest


def _gripper_pdf(
    path: Path, closing: str = "Suction grippers hold boxes firmly during packing."
) -> Path:
    from tests.pdf_fixtures import make_pdf

    filler = " ".join(f"filler{n}" for n in range(140))
    path.write_bytes(make_pdf([filler, closing]))
    return path


def test_chat_returns_the_cited_passages_with_their_pages(tmp_path: Path) -> None:
    # The answer kept only the paper, so a later re-read left nothing showing what supported it.
    client, ingest = _chat_on_library(tmp_path, "Suction grippers hold boxes firmly. [[1]]")
    ingest.ingest_path(_gripper_pdf(tmp_path / "grippers.pdf"))

    payload = client.post("/chat", json={"query": "How do suction grippers hold boxes?"}).json()

    assert payload["outcome"] == "answered", payload
    [citation] = payload["citations"]
    [passage] = citation["passages"]
    node = ingest.graph_store.get_node(passage["node_id"])
    assert passage["text"] == node.text and "Suction grippers" in passage["text"]
    assert passage["page_start"] == node.metadata["page_start"]
    assert passage["page_end"] == node.metadata["page_end"] == 2
    assert passage["revision_id"] == node.metadata["revision_id"]


def _check(client, passage: dict) -> str:
    body = {"passages": [{"node_id": passage["node_id"], "text_sha256": passage["text_sha256"]}]}
    response = client.post("/passages/check", json=body)
    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["node_id"] == passage["node_id"]
    return result["status"]


def test_a_cited_passage_says_whether_it_changed_since_the_answer(tmp_path: Path) -> None:
    # Re-reading a file reuses passage ids, so the id alone could not tell an old answer that its
    # passage now holds other text.
    client, ingest = _chat_on_library(tmp_path, "Suction grippers hold boxes firmly. [[1]]")
    path = _gripper_pdf(tmp_path / "grippers.pdf")
    ingest.ingest_path(path)
    payload = client.post("/chat", json={"query": "How do suction grippers hold boxes?"}).json()
    [passage] = payload["citations"][0]["passages"]
    assert _check(client, passage) == "same"

    _gripper_pdf(path, closing="Vacuum cups lift parcels from the conveyor.")
    assert ingest.ingest_path(path).ingest_status == "updated"
    assert ingest.graph_store.get_node(passage["node_id"]) is not None  # same id, other text
    assert _check(client, passage) == "changed"

    _gripper_pdf(path)  # back to the text the answer cited
    assert ingest.ingest_path(path).ingest_status == "updated"
    assert _check(client, passage) == "same"

    source_id = payload["citations"][0]["source_id"]
    assert client.delete(f"/sources/{source_id}").status_code == 200
    assert _check(client, passage) == "removed"


def test_passage_check_refuses_malformed_or_oversized_requests(tmp_path: Path) -> None:
    client, _ingest = _chat_on_library(tmp_path, "unused")
    good = {"node_id": "chk:pdf/a:0000", "text_sha256": "0" * 64}

    for body in (
        {"passages": [{"node_id": "chk:pdf/a:0000", "text_sha256": "not-a-hash"}]},
        {"passages": [{"node_id": 7, "text_sha256": "0" * 64}]},
        {"passages": [good] * 201},
        {},
    ):
        assert client.post("/passages/check", json=body).status_code == 422, body

    response = client.post("/passages/check", json={"passages": []})
    assert response.status_code == 200 and response.json() == {"results": []}
    response = client.post("/passages/check", json={"passages": [good]})
    assert response.json()["results"] == [{"node_id": "chk:pdf/a:0000", "status": "removed"}]


def _varied_library(store: GraphStore, tmp_path: Path, papers: int) -> None:
    """Sources in every state /sources reports: chunks or none, several revisions, none (legacy),
    a revision that was never committed, a removal in progress, a note, PDF page counts."""
    for n in range(papers):
        source_id = f"src:pdf/paper-{n}"
        metadata = {"latest_path": str(tmp_path / f"p{n}.pdf"), "content_sha256": f"h{n}"}
        if n % 5 == 1:
            metadata["current_revision_id"] = "never-committed"
        elif n % 5 == 2:
            metadata["current_revision_id"] = "removal-in-progress"
        elif n % 5 == 3:
            metadata.update(page_count=12, pages_without_text=2)
        store.upsert_node(
            Node(id=source_id, kind=NodeKind.paper, title=f"Paper {n}", metadata=metadata)
        )
        for index in range(n % 4):
            chunk_id = f"chk:pdf/paper-{n}:{index:04d}"
            store.upsert_node(Node(id=chunk_id, kind=NodeKind.chunk, title=chunk_id, text="x"))
            store.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))
        for number in range(1, (n % 3) + 1):  # n % 3 == 0: no revisions at all
            revision = SourceRevision(
                source_id=source_id,
                revision_number=number,
                ingest_status=IngestStatus.created if number == 1 else IngestStatus.updated,
                path=str(tmp_path / f"p{n}.pdf"),
                ingest_name=f"p{n}",
                title=f"Paper {n}",
                content_sha256=f"h{n}-{number}",
            )
            store.insert_source_revision(revision)
            if n % 5 in (0, 3, 4):
                store.set_metadata_field(source_id, "current_revision_id", revision.revision_id)
        if n % 4 == 1:
            store.keep_paper_work(source_id, reading_status="read", notes="Good" if n > 4 else "")
    store.upsert_node(Node(id="src:note/idea", kind=NodeKind.note, title="Idea", metadata={}))


def _sources_the_slow_way(store: GraphStore) -> list[dict]:
    """The rows /sources gave before step 30, one helper call per source and field."""
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT id, title, kind FROM nodes WHERE kind != 'chunk' ORDER BY created_at DESC"
        ).fetchall()
    expected = []
    for row in rows:
        metadata = store.get_node(row["id"]).metadata
        latest = store.find_latest_revision_for_source(row["id"])
        expected.append(
            {
                "id": row["id"],
                "title": row["title"],
                "kind": row["kind"],
                "chunk_count": len(store.list_source_chunk_ids(row["id"])),
                "latest_path": metadata.get("latest_path"),
                "content_sha256": metadata.get("content_sha256"),
                "latest_revision_created_at": latest.created_at.isoformat() if latest else None,
                "added_at": store.get_node(row["id"]).created_at.isoformat(),
                "incomplete": store.source_is_incomplete(row["id"]),
                "file_missing": row["kind"] == "paper"
                and not Path(metadata.get("latest_path") or "none").is_file(),
                # None of these papers has a file, so there is nothing to read again.
                "outdated": False,
                "page_count": metadata.get("page_count"),
                "pages_without_text": metadata.get("pages_without_text"),
                "reading_status": store.paper_work(row["id"])["reading_status"],
                "has_notes": bool(store.paper_work(row["id"])["notes"]),
                "highlight_count": len(store.highlights(row["id"])),
                "reference": store.reference(row["id"]),
                # The only note here has no file; test_written_notes.py has those that do.
                "can_be_edited": False,
            }
        )
    return expected


def test_sources_lists_every_state_as_before(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    _varied_library(store, tmp_path, papers=15)

    payload = TestClient(create_app(settings=settings, graph_store=store)).get("/sources").json()

    assert payload == _sources_the_slow_way(store)
    assert {row["incomplete"] for row in payload} == {True, False}


def test_sources_costs_the_same_few_statements_for_any_library_size(tmp_path: Path) -> None:
    # One query per source per field: 12,437 statements and 1.5 s at 2,492 papers (step 30).
    counts = []
    for papers in (2, 30):
        settings = _settings_for(tmp_path / str(papers))
        store = GraphStore(settings.graph_db_path)
        _varied_library(store, tmp_path, papers)
        client = TestClient(create_app(settings=settings, graph_store=store))
        statements: list[str] = []
        real_connect = store.connect

        def tracing_connect(real_connect=real_connect, statements=statements):
            connection = real_connect()
            connection.set_trace_callback(statements.append)
            return connection

        store.connect = tracing_connect
        try:
            assert client.get("/sources").status_code == 200
        finally:
            store.connect = real_connect
        counts.append(len(statements))

    assert counts[0] == counts[1] <= 3, counts


def test_chat_says_when_the_answer_was_cut_off(tmp_path: Path) -> None:
    class CutOffGenerateFlow:
        llm = object()
        rewrite_llm = llm

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            return GeneratedAnswer(
                query=query,
                answer="JamPacker packs boxes and then [[src:pdf/jampacker]]",
                outcome="answered",
                citations=[Citation(source_id="src:pdf/jampacker", title="JamPacker", excerpt="x")],
                cut_off=True,
            )

    client = TestClient(
        create_app(settings=_settings_for(tmp_path), generate_flow=CutOffGenerateFlow())
    )

    assert client.post("/chat", json={"query": "What is JamPacker?"}).json()["cut_off"] is True
    events = _sse_events(client.post("/chat/stream", json={"query": "What is JamPacker?"}).text)
    assert events[-1][1]["cut_off"] is True


def test_chat_says_which_paper_a_description_was_read_as(tmp_path: Path) -> None:
    read_as = {"description": "the Llama paper", "title": "Chapter-Llama"}

    class ReadAsGenerateFlow:
        llm = object()
        rewrite_llm = llm

        def generate_answer(self, query, conversation_messages=None, on_stage=None, on_token=None):
            named = read_as if "Llama" in query else None
            missing = ["the GPT-4 paper"] if "Llama" in query else []
            return GeneratedAnswer(
                query=query,
                answer="x",
                outcome="not_found",
                named_paper=named,
                missing_papers=missing,
            )

    client = TestClient(
        create_app(settings=_settings_for(tmp_path), generate_flow=ReadAsGenerateFlow())
    )

    question = {"query": "What does the Llama paper say?"}
    assert client.post("/chat", json=question).json()["named_paper"] == read_as
    assert client.post("/chat", json=question).json()["missing_papers"] == ["the GPT-4 paper"]
    events = _sse_events(client.post("/chat/stream", json=question).text)
    assert events[-1][1]["named_paper"] == read_as
    assert events[-1][1]["missing_papers"] == ["the GPT-4 paper"]
    plain = client.post("/chat", json={"query": "Hello"}).json()
    assert (plain["named_paper"], plain["missing_papers"]) == (None, [])


def test_chat_passes_the_answer_length_and_refuses_an_unknown_one(tmp_path: Path) -> None:
    # Step 34: the chat input's length picker; no length means the server's default.
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    seen: list[str | None] = []

    class FakeGenerateFlow:
        def generate_answer(
            self,
            query,
            conversation_messages=None,
            on_stage=None,
            on_token=None,
            answer_length=None,
        ):
            seen.append(answer_length)
            return GeneratedAnswer(query=query, answer="Done.", citations=[], outcome="answered")

    client = TestClient(
        create_app(settings=settings, graph_store=store, generate_flow=FakeGenerateFlow())
    )

    assert client.post("/chat", json={"query": "q", "answer_length": "concise"}).status_code == 200
    assert (
        "event: final"
        in client.post("/chat/stream", json={"query": "q", "answer_length": "detailed"}).text
    )
    assert client.post("/chat", json={"query": "q"}).status_code == 200
    assert seen == ["concise", "detailed", None]

    refused = client.post("/chat", json={"query": "q", "answer_length": "verbose"})
    assert refused.status_code == 422
    assert seen == ["concise", "detailed", None]  # never reached the model


def test_chat_passes_the_chosen_sources_and_refuses_an_empty_choice(tmp_path: Path) -> None:
    # Step 64: an empty choice is a client that lost it, and must not search everything.
    settings = _settings_for(tmp_path)
    seen: list[object] = []

    class FakeGenerateFlow:
        def generate_answer(self, query, **options):
            seen.append(options.get("source_ids"))
            return GeneratedAnswer(query=query, answer="Done.", citations=[], outcome="answered")

    client = TestClient(
        create_app(
            settings=settings,
            graph_store=GraphStore(settings.graph_db_path),
            generate_flow=FakeGenerateFlow(),
        )
    )
    chosen = {"query": "q", "source_ids": ["src:pdf/a", "src:note/b"]}
    assert client.post("/chat", json=chosen).status_code == 200
    assert "event: final" in client.post("/chat/stream", json=chosen).text
    assert client.post("/chat", json={"query": "q", "source_ids": None}).status_code == 200
    assert seen == [chosen["source_ids"], chosen["source_ids"], None]

    for wrong in ([], "src:pdf/a", [1], ["x" * 301], ["src:pdf/a"] * 2001):
        for path in ("/chat", "/chat/stream"):
            refused = client.post(path, json={"query": "q", "source_ids": wrong})
            assert refused.status_code == 422, wrong
    assert len(seen) == 3


def test_chat_passes_a_selection_with_the_one_paper_it_was_made_in(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    seen: list[object] = []

    class FakeGenerateFlow:
        def generate_answer(self, query, **options):
            seen.append(options.get("selection"))
            return GeneratedAnswer(query=query, answer="Done.", citations=[], outcome="answered")

    client = TestClient(
        create_app(
            settings=settings,
            graph_store=GraphStore(settings.graph_db_path),
            generate_flow=FakeGenerateFlow(),
        )
    )
    words = {"text": " the bag ", "page": 4, "around": "opens the bag wide"}
    asked = {"query": "Why?", "source_ids": ["src:pdf/a"], "selection": words}
    assert client.post("/chat", json=asked).status_code == 200
    assert "event: final" in client.post("/chat/stream", json=asked).text
    assert [(words.text, words.page, words.around) for words in seen] == [
        ("the bag", 4, "opens the bag wide")
    ] * 2

    for change in (
        {"source_ids": None},
        {"source_ids": ["src:pdf/a", "src:pdf/b"]},
        {"selection": {**words, "text": "  "}},
        {"selection": {**words, "text": "x" * 4001}},
        {"selection": {**words, "around": "x" * 8001}},
        {"selection": {**words, "page": 0}},
        {"selection": {"text": "no page"}},
        {"selection": "the bag"},
    ):
        for path in ("/chat", "/chat/stream"):
            assert client.post(path, json={**asked, **change}).status_code == 422, change
    assert len(seen) == 2


def test_status_reports_the_default_answer_length(tmp_path: Path) -> None:
    # Step 34: the chat's picker shows the server's default until the reader picks one.
    settings = _settings_for(tmp_path).model_copy(update={"answer_length": "concise"})
    client = TestClient(
        create_app(settings=settings, graph_store=GraphStore(settings.graph_db_path))
    )
    assert client.get("/status").json()["answer_length"] == "concise"
