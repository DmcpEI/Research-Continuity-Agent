from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from rca.api.main import create_app
from rca.config.settings import Settings
from rca.contracts.nodes import Node, NodeKind
from rca.contracts.revisions import IngestStatus, SourceRevision
from rca.store.graph_store import GraphStore
from tests.pdf_fixtures import make_pdf


def _settings_for(tmp_path: Path) -> Settings:
    runtime_dir = tmp_path / ".rca"
    return Settings(
        workspace_root=tmp_path,
        filesystem_root=tmp_path,
        data_dir=runtime_dir,
        graph_db_path=runtime_dir / "graph.sqlite3",
        vector_dir=runtime_dir / "vectors",
        telemetry_log_path=runtime_dir / "telemetry.jsonl",
        experiment_db_path=runtime_dir / "experiments.sqlite3",
    )


def test_pdf_endpoint_serves_pdf_for_source(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%minimal\n")

    source_id = "src:pdf/sample-paper"
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Sample Paper",
            metadata={"latest_path": str(pdf_path)},
        )
    )

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get(f"/sources/{source_id}/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["content-disposition"].startswith("inline")


def test_pdf_endpoint_resolves_chunk_to_parent_source(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%minimal\n")

    source_id = "src:pdf/sample-paper"
    chunk_id = "chk:pdf/sample-paper:0000"
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Sample Paper",
            metadata={"latest_path": str(pdf_path)},
        )
    )
    store.upsert_node(
        Node(
            id=chunk_id,
            kind=NodeKind.chunk,
            title="Chunk",
            metadata={"source_id": source_id},
        )
    )

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get(f"/sources/{chunk_id}/pdf")

    assert response.status_code == 200


def test_pdf_endpoint_returns_404_for_missing_source(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get("/sources/src:pdf/missing/pdf")

    assert response.status_code == 404


def test_pdf_endpoint_blocks_paths_outside_root(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    outside_path = Path("/tmp/outside.pdf")

    source_id = "src:pdf/outside"
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Outside",
            metadata={"latest_path": str(outside_path)},
        )
    )

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get(f"/sources/{source_id}/pdf")

    assert response.status_code == 403


def test_pdf_endpoint_shows_a_paper_rca_read_from_another_folder(tmp_path: Path) -> None:
    """Reading a paper again records where it was read; that must not take its PDF away."""
    root = tmp_path / "root"
    root.mkdir()
    settings = _settings_for(root)
    store = GraphStore(settings.graph_db_path)
    outside = tmp_path / "papers" / "paper.pdf"
    outside.parent.mkdir()
    outside.write_bytes(make_pdf(["Text."]))
    source_id = "src:pdf/elsewhere"
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Elsewhere",
            metadata={"latest_path": str(outside)},
        )
    )
    client = TestClient(create_app(settings=settings, graph_store=store))
    assert client.get(f"/sources/{source_id}/pdf").status_code == 403  # nothing says RCA read it

    def read_from(path: Path, number: int) -> None:
        store.insert_source_revision(
            SourceRevision(
                source_id=source_id,
                revision_number=number,
                ingest_status=IngestStatus.created,
                path=str(path),
                ingest_name="paper",
                title="Elsewhere",
                content_sha256="0" * 64,
            )
        )

    read_from(tmp_path / "papers" / "another.pdf", 1)  # says nothing about this file
    assert client.get(f"/sources/{source_id}/pdf").status_code == 403
    read_from(outside, 2)
    assert client.get(f"/sources/{source_id}/pdf").status_code == 200


def test_pdf_endpoint_returns_404_for_non_pdf_path(tmp_path: Path) -> None:
    settings = _settings_for(tmp_path)
    store = GraphStore(settings.graph_db_path)
    txt_path = tmp_path / "paper.txt"
    txt_path.write_text("not a pdf", encoding="utf-8")

    source_id = "src:pdf/not-pdf"
    store.upsert_node(
        Node(
            id=source_id,
            kind=NodeKind.paper,
            title="Not PDF",
            metadata={"latest_path": str(txt_path)},
        )
    )

    client = TestClient(create_app(settings=settings, graph_store=store))
    response = client.get(f"/sources/{source_id}/pdf")

    assert response.status_code == 404
