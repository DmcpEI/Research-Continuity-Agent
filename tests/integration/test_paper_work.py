"""What is kept about a paper: reading status, notes and its summary (step 66)."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rca.api.main import create_app
from rca.config.settings import Settings
from rca.contracts.reference import Reference
from rca.flows.fetch_flow import FetchError
from rca.flows.generate_flow import GenerateFlow
from rca.flows.ingest_flow import IngestFlow
from rca.flows.retrieve_flow import RetrieveFlow
from rca.llm.client import ChatResponse, LLMClient
from rca.store.graph_store import GraphStore, NotesChangedError
from rca.store.vector_store import VectorStore
from tests.pdf_fixtures import make_pdf

TEXT = "BoxBot packs porous boxes with a parallel gripper and fails on wet boxes."
# A line a page. Enough of them for a second version to be known as the same paper (step 63f).
LONGER = "\n".join([TEXT, *(f"Trial {n} moved crate {n * 7} to shelf {n * 3}." for n in range(12))])

NOTHING = {"reading_status": "", "notes": "", "summary": None, "is_being_summarised": False}


class Model(LLMClient):
    model = "stub"

    def __init__(self) -> None:
        self.reply: object = {
            "problem": [],
            "approach": [
                {"text": "BoxBot packs porous boxes with a parallel gripper.", "passages": [1]}
            ],
            "evaluation": [],
            "results": [],
            "limitations": [],
        }
        self.while_writing = lambda: None

    def chat(self, messages):
        raise NotImplementedError

    def chat_json(self, messages, schema):
        self.while_writing()
        if isinstance(self.reply, Exception):
            raise self.reply
        return ChatResponse(text=json.dumps(self.reply), raw={})

    def embed(self, texts, dimensions=32):
        raise NotImplementedError


class Library:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.settings = Settings(
            data_dir=folder / "data",
            graph_db_path=folder / "data" / "graph.sqlite3",
            vector_dir=folder / "data" / "vectors",
            filesystem_root=folder,
            enable_reranker=False,
        )
        self.model = Model()
        self.open()

    def open(self) -> None:
        store = GraphStore(self.settings.graph_db_path)
        vectors = VectorStore(self.settings.vector_dir, "test")
        parts = {"settings": self.settings, "graph_store": store, "vector_store": vectors}
        self.ingest = IngestFlow(**parts)
        self.retrieve = retrieve = RetrieveFlow(**parts)
        generate = GenerateFlow(
            settings=self.settings, retrieve_flow=retrieve, llm_client=self.model
        )
        app = create_app(
            **parts,
            retrieve_flow=retrieve,
            generate_flow=generate,
            reference_finder=lambda identifier: self.find(identifier),
        )
        self.client = TestClient(app, raise_server_exceptions=False)

    def find(self, identifier: str) -> Reference:
        """What arXiv or doi.org would say; no test asks them."""
        raise FetchError(502, "Could not reach arXiv.")

    def add(self, name: str, text: str = TEXT) -> str:
        path = self.folder / name
        if path.suffix == ".pdf":
            path.write_bytes(make_pdf(text.split("\n")))
        else:
            path.write_text(text)
        with open(path, "rb") as file:
            reply = self.client.post("/sources/ingest", files={"file": (name, file)})
        assert reply.status_code == 200, reply.text
        return reply.json()["source_id"]

    def work(self, source_id: str) -> dict:
        reply = self.client.get(f"/paper-work/{source_id}")
        assert reply.status_code == 200, reply.text
        return reply.json()

    def summarise(self, source_id: str):
        return self.client.post("/paper-summary", json={"source_id": source_id})


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


def test_status_and_notes_are_kept_apart_and_listed(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    assert library.work(paper) == NOTHING
    listed = library.client.get("/sources").json()[0]
    assert (listed["reading_status"], listed["has_notes"]) == ("", False)

    changed = library.client.patch(f"/paper-work/{paper}", json={"reading_status": "reading"})
    assert changed.json() == {**NOTHING, "reading_status": "reading"}
    library.client.patch(f"/paper-work/{paper}", json={"notes": "Ask User A.\n\n  ünïcode"})
    assert library.work(paper)["reading_status"] == "reading"
    listed = library.client.get("/sources").json()[0]
    assert (listed["reading_status"], listed["has_notes"]) == ("reading", True)

    library.client.patch(f"/paper-work/{paper}", json={"reading_status": "", "notes": " "})
    assert library.work(paper) == {**NOTHING, "notes": " "}
    assert library.client.get("/sources").json()[0]["has_notes"] is False
    assert library.client.patch(f"/paper-work/{paper}", json={}).status_code == 200


def test_what_is_kept_survives_a_restart_a_new_version_and_a_backup(library: Library) -> None:
    paper = library.add("boxbot.pdf", LONGER)
    library.client.patch(f"/paper-work/{paper}", json={"reading_status": "read", "notes": "Good"})
    assert library.summarise(paper).status_code == 200
    kept = library.work(paper)
    assert kept["summary"]["model"] == "stub"
    assert kept["summary"]["fields"]["approach"][0]["passages"][0]["page_start"] == 1

    library.open()
    assert library.work(paper) == kept
    # A new version in the place of the file that was read.
    path = library.folder / "papers" / "boxbot.pdf"
    path.parent.mkdir()
    for text in (LONGER, f"{LONGER}\nIt was tested again."):
        path.write_bytes(make_pdf(text.split("\n")))
        assert library.ingest.ingest_path(path).source_id == paper
    assert library.work(paper) == kept
    assert library.client.post("/sources/reread", json={"source_id": paper}).status_code == 200
    assert library.work(paper) == kept

    with zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content)) as backup:
        name = next(n for n in backup.namelist() if n.endswith("graph.sqlite3"))
        copy = library.folder / "copy.sqlite3"
        copy.write_bytes(backup.read(name))
    with sqlite3.connect(copy) as connection:
        rows = connection.execute("SELECT source_id, notes FROM paper_work").fetchall()
    connection.close()
    assert rows == [(paper, "Good")]


def test_removing_a_paper_removes_what_was_kept(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    library.client.patch(f"/paper-work/{paper}", json={"notes": "Good"})
    assert library.client.delete(f"/sources/{paper}").status_code == 200
    assert library.client.get(f"/paper-work/{paper}").status_code == 404
    assert library.add("boxbot.pdf") == paper
    assert library.work(paper)["notes"] == ""


@pytest.mark.parametrize("change", [{"reading_status": "done"}, {"notes": "x" * 100_001}])
def test_other_values_are_refused(library: Library, change) -> None:
    paper = library.add("boxbot.pdf")
    assert library.client.patch(f"/paper-work/{paper}", json=change).status_code == 422
    assert library.work(paper) == NOTHING


def test_only_papers_have_a_page(library: Library) -> None:
    for source_id in (library.add("lab.md"), "src:pdf/none", f"chk:{'x' * 20}"):
        assert library.client.get(f"/paper-work/{source_id}").status_code == 404
        change = library.client.patch(f"/paper-work/{source_id}", json={"notes": "x"})
        assert change.status_code == 404
        assert library.summarise(source_id).status_code == 404


def test_a_failed_summary_leaves_the_last_one(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    assert library.summarise(paper).status_code == 200
    kept = library.work(paper)
    for reply, words in (
        ("not an object", "did not finish"),
        ({}, "no statement"),
        (RuntimeError("Ollama is not running"), "Ollama is not running"),
    ):
        library.model.reply = reply
        failed = library.summarise(paper)
        assert failed.status_code == 502
        assert words in failed.json()["detail"]
    assert library.work(paper) == kept


def test_a_paper_removed_while_its_summary_is_written_leaves_nothing(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    library.model.while_writing = lambda: library.client.delete(f"/sources/{paper}")
    assert library.summarise(paper).status_code == 404
    library.model.while_writing = lambda: None
    library.add("boxbot.pdf")
    assert library.work(paper)["summary"] is None


def test_one_summary_of_a_paper_at_a_time(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    other = library.add(
        "other.pdf", "BoxBot packs porous boxes with a parallel gripper, says User A."
    )
    writing, go_on, replies = threading.Event(), threading.Event(), []

    def wait() -> None:
        writing.set()
        assert go_on.wait(10)

    library.model.while_writing = wait
    first = threading.Thread(target=lambda: replies.append(library.summarise(paper).status_code))
    first.start()
    try:
        assert writing.wait(10)
        assert library.summarise(paper).status_code == 409
        # A page opened now, or reloaded, can say so; another paper is free.
        assert library.work(paper)["is_being_summarised"] is True
        assert library.work(other)["is_being_summarised"] is False
        assert (
            library.client.app.state.scheduler._answers == 1
        )  # adding files waits for it, as for an answer
        library.model.while_writing = lambda: None
        assert library.summarise(other).status_code == 200
    finally:
        go_on.set()
        first.join(10)
    assert replies == [200]
    assert library.work(paper)["is_being_summarised"] is False
    assert library.summarise(paper).status_code == 200  # and the next one is free again


def test_notes_changed_meanwhile_are_not_replaced(library: Library) -> None:
    paper = library.add("boxbot.pdf")

    def keep(notes: str, before: str):
        change = {"notes": notes, "notes_before": before}
        return library.client.patch(f"/paper-work/{paper}", json=change)

    assert keep("first", "").status_code == 200
    refused = keep("mine", "")
    assert refused.status_code == 409
    assert "another window" in refused.json()["detail"]
    assert library.work(paper)["notes"] == "first"
    # The answer to a save can be lost: the same save again is no conflict.
    assert keep("first", "").status_code == 200
    assert keep("first, then mine", "first").status_code == 200
    assert library.work(paper)["notes"] == "first, then mine"


def test_half_a_character_does_not_block_every_save(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    half = '{"notes": "cut \\ud83d", "notes_before": ""}'
    headers = {"Content-Type": "application/json"}
    for _ in range(2):
        reply = library.client.patch(f"/paper-work/{paper}", content=half, headers=headers)
        assert (reply.status_code, reply.json()["notes"]) == (200, "cut \ufffd")
    more = '{"notes": "cut more", "notes_before": "cut \\ud83d"}'
    reply = library.client.patch(f"/paper-work/{paper}", content=more, headers=headers)
    assert reply.status_code == 200


def test_a_paper_removed_just_before_a_save_is_said_to_be_gone(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    store = GraphStore(library.settings.graph_db_path)
    store.delete_source(paper)
    assert store.keep_paper_work(paper, notes="late") is False
    assert store.paper_work(paper)["notes"] == ""


def test_of_two_windows_saving_at_once_one_is_told(library: Library) -> None:
    paper = library.add("boxbot.pdf")
    store = GraphStore(library.settings.graph_db_path)
    for turn in range(15):
        before, together = store.paper_work(paper)["notes"], threading.Barrier(6)

        def keep(writer: int, turn=turn, before=before, together=together) -> bool:
            together.wait(10)
            try:
                return store.keep_paper_work(
                    paper, notes=f"turn {turn}, window {writer}", notes_before=before
                )
            except NotesChangedError:
                return False

        with ThreadPoolExecutor(6) as pool:
            assert sum(pool.map(keep, range(6))) == 1
