"""Adding notes and experiments in the Library, not only papers (step 61c)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rca.api.main import create_app
from rca.config.settings import Settings
from rca.flows.ingest_flow import IngestFlow
from rca.store.graph_store import GraphStore
from tests.pdf_fixtures import make_pdf


class Library:
    def __init__(self, root: Path) -> None:
        data = root / ".rca"
        settings = Settings(
            data_dir=data,
            graph_db_path=data / "graph.sqlite3",
            vector_dir=data / "vectors",
            experiment_db_path=data / "experiments.sqlite3",
            telemetry_log_path=data / "telemetry.jsonl",
            filesystem_root=root,
            workspace_root=root,
        )
        self.uploads = data / "uploads"
        self.store = GraphStore(settings.graph_db_path)
        self.flow = IngestFlow(settings=settings, graph_store=self.store)
        self.client = TestClient(
            create_app(settings=settings, graph_store=self.store, ingest_flow=self.flow)
        )

    def add(self, name: str, data: bytes):
        return self.client.post("/sources/ingest", files={"file": (name, data)})

    def listed(self) -> dict[str, dict]:
        return {source["id"]: source for source in self.client.get("/sources").json()}

    def text(self, source_id: str) -> str:
        return self.client.get(f"/source-text/{source_id}").json()["text"]


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


@pytest.mark.parametrize(
    ("name", "data", "source_id", "title"),
    [
        ("meeting.md", b"# Lab meeting\n\nTry foam cups.", "src:note/meeting", "Lab meeting"),
        ("ideas.TXT", b"Try foam cups.", "src:note/ideas", "ideas"),
        ("run.json", b'{"name": "Run A", "map": 0.7}', "src:experiment/run", "Run A"),
        ("run.yaml", b"name: Run B\ndate: 2026-01-02\n1: x", "src:experiment/run", "Run B"),
        ("n.yml", b"name: 7\n", "src:experiment/n", "7"),
        (
            "bom.md",
            b"\xef\xbb\xbf# Saved by an editor\n\nText.",
            "src:note/bom",
            "Saved by an editor",
        ),
        ("utf16.txt", "Olá, mãos.".encode("utf-16"), "src:note/utf16", "utf16"),
    ],
)
def test_notes_and_experiments_can_be_added(library, name, data, source_id, title) -> None:
    response = library.add(name, data)
    assert response.status_code == 200, response.text
    assert response.json()["source_id"] == source_id
    assert library.listed()[source_id]["title"] == title


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("bad.json", b"{bad", "bad.json is not valid JSON"),
        ("bad.yaml", b"name: x\na: [1", "bad.yaml is not valid YAML (line 2)"),
        ("list.json", b"[1, 2]", "list.json is not an experiment"),
        ("null.json", b"null", "null.json is not an experiment"),
        ("words.yaml", b"just words", "words.yaml is not an experiment"),
        ("deep.json", b"[" * 100_000, "deep.json is not valid JSON"),
        ("latin.md", b"caf\xe9 au lait", "latin.md is not plain text"),
        ("picture.txt", b"\x89PNG\r\n\x1a\n\x00", "picture.txt is not plain text"),
        ("empty.md", b"  \n", "No text found in empty.md"),
    ],
)
def test_a_file_that_makes_no_sense_says_why_and_leaves_nothing(
    library, name, data, reason
) -> None:
    response = library.add(name, data)
    assert response.status_code == 422
    assert response.json()["detail"].startswith(reason)
    assert library.listed() == {}
    assert list(library.uploads.iterdir()) == []


def test_another_kind_of_file_is_refused_with_what_can_be_added(library) -> None:
    response = library.add("slides.pptx", b"x")
    assert response.status_code == 400
    assert "slides.pptx is not a paper (.pdf), a note" in response.json()["detail"]


def test_a_newer_version_of_a_note_takes_the_place_of_the_old_one(library) -> None:
    library.add("log.md", b"The old plan.")
    again = library.add("log.md", b"The new plan.")
    assert again.json()["ingest_status"] == "updated"
    assert list(library.listed()) == ["src:note/log"]
    assert library.text("src:note/log") == "The new plan."
    assert [path.name for path in library.uploads.iterdir()] == ["log.md"]

    # A broken newer version changes nothing, on disk either.
    assert library.add("log.md", b"caf\xe9").status_code == 422
    assert library.text("src:note/log") == "The new plan."
    assert (library.uploads / "log.md").read_bytes() == b"The new plan."


def test_a_note_named_after_a_paper_does_not_replace_it(library, tmp_path: Path) -> None:
    library.add("survey.pdf", make_pdf(["The survey itself."]))
    library.add("survey.md", b"What I think of the survey.")
    library.add("survey.json", b'{"name": "Survey run"}')
    assert set(library.listed()) == {"src:pdf/survey", "src:note/survey", "src:experiment/survey"}
    assert library.text("src:pdf/survey") == "The survey itself."


def test_removing_a_note_removes_only_the_stored_copy(library, tmp_path: Path) -> None:
    library.add("log.md", b"The plan.")
    assert library.client.delete("/sources/src:note/log").json()["file_deleted"] is True
    assert list(library.uploads.iterdir()) == []


def test_the_list_says_when_the_pdf_of_a_paper_is_gone(library, tmp_path: Path) -> None:
    data = make_pdf(["A paper about bags."])
    library.add("bags.pdf", data)
    library.add("log.md", b"The plan.")
    listed = library.listed()
    assert not any(source["file_missing"] for source in listed.values())
    assert all(source["added_at"].startswith("20") for source in listed.values())

    for stored in library.uploads.iterdir():
        stored.unlink()
    listed = library.listed()
    # The text of a note is all there is to show; a paper loses its pages.
    assert {i: s["file_missing"] for i, s in listed.items()} == {
        "src:pdf/bags": True,
        "src:note/log": False,
    }
    # Adding the PDF again brings it back, to the same source.
    assert library.add("bags (1).pdf", data).json()["source_id"] == "src:pdf/bags"
    assert library.listed()["src:pdf/bags"]["file_missing"] is False
