"""Reading old papers again, and a backup that can be put back (step 62)."""

from __future__ import annotations

import io
import os
import re
import shutil
import sqlite3
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from chromadb.api.shared_system_client import SharedSystemClient
from fastapi.testclient import TestClient

from rca.api.main import create_app
from rca.config.settings import Settings
from rca.flows.ingest_flow import IngestFlow
from rca.store.graph_store import GraphStore
from rca.store.vector_store import VectorStore
from tests.pdf_fixtures import make_pdf

BAGS = make_pdf(["Bags seal porous boxes in nine of ten tries.", "Foam cups did better."])


class Library:
    def __init__(self, root: Path, **places: Path) -> None:
        self.data = root / ".rca"
        self.settings = Settings(
            _env_file=None,
            data_dir=self.data,
            graph_db_path=self.data / "graph.sqlite3",
            vector_dir=self.data / "vectors",
            experiment_db_path=self.data / "experiments.sqlite3",
            telemetry_log_path=self.data / "telemetry.jsonl",
            filesystem_root=root,
            workspace_root=root,
        ).model_copy(update=places)
        self.store = GraphStore(self.settings.graph_db_path)
        self.vectors = VectorStore(self.settings.vector_dir, "research-continuity")
        self.flow = IngestFlow(self.settings, self.store, self.vectors)
        self.app = create_app(
            self.settings, graph_store=self.store, vector_store=self.vectors, ingest_flow=self.flow
        )
        self.client = TestClient(self.app)

    def add(self, name: str, data: bytes) -> str:
        answer = self.client.post("/sources/ingest", files={"file": (name, data)})
        assert answer.status_code == 200, answer.text
        return answer.json()["source_id"]

    def source(self, source_id: str) -> dict:
        return next(row for row in self.client.get("/sources").json() if row["id"] == source_id)

    def reread(self, source_id: str):
        return self.client.post("/sources/reread", json={"source_id": source_id})

    def forget_reader(self, source_id: str) -> None:
        """As a library built before revisions named their reader, without page numbers."""
        with sqlite3.connect(self.settings.graph_db_path) as db:
            db.execute("DELETE FROM source_revisions WHERE source_id = ?", (source_id,))
            db.execute(
                "UPDATE nodes SET metadata = json_remove(metadata, '$.page_start', '$.page_end',"
                " '$.current_revision_id', '$.file_sha256', '$.content_sha256')"
            )

    def pages(self, source_id: str) -> list[int | None]:
        ids = self.store.list_source_chunk_ids(source_id)
        return [self.store.get_node(id_).metadata.get("page_start") for id_ in ids]


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


def test_a_paper_read_by_an_older_version_is_named_and_read_again(library: Library) -> None:
    paper = library.add("bags.pdf", BAGS)
    note = library.add("log.md", b"# Log\n\nFoam cups.")
    assert not library.source(paper)["outdated"]
    library.forget_reader(paper)
    library.forget_reader(note)
    assert library.source(paper)["outdated"]
    assert not library.source(note)["outdated"]  # a note is plain text: nothing to gain
    assert library.pages(paper) == [None]

    answer = library.reread(paper)
    assert (answer.status_code, answer.json()["source_id"]) == (200, paper)
    assert not library.source(paper)["outdated"]
    assert library.pages(paper) == [1]
    # Again changes nothing, and adds no second source.
    assert library.reread(paper).json()["ingest_status"] == "unchanged"
    assert len(library.client.get("/sources").json()) == 2


def test_a_paper_removed_while_its_reading_waits_stays_removed(
    library: Library, tmp_path: Path
) -> None:
    on_disk = tmp_path / "bags.pdf"
    on_disk.write_bytes(BAGS)
    paper = library.flow.ingest_path(on_disk).source_id
    with ThreadPoolExecutor(2) as pool:
        with library.app.state.scheduler.between_ingests():
            removed = pool.submit(library.client.delete, f"/sources/{paper}")
            time.sleep(0.3)
            read = pool.submit(library.reread, paper)
            time.sleep(0.3)
        assert removed.result(timeout=20).status_code == 200
        assert read.result(timeout=20).status_code == 404
    assert library.client.get("/sources").json() == []


def test_a_file_that_now_holds_another_paper_is_not_read_into_this_one(library: Library) -> None:
    paper = library.add("bags.pdf", BAGS)
    before = [library.store.get_node(i).text for i in library.store.list_source_chunk_ids(paper)]
    (library.data / "uploads" / "bags.pdf").write_bytes(make_pdf(["Another paper altogether."]))
    answer = library.reread(paper)
    assert answer.status_code == 409 and "bags.pdf is not the file" in answer.json()["detail"]
    after = [library.store.get_node(i).text for i in library.store.list_source_chunk_ids(paper)]
    assert after == before


@pytest.mark.parametrize("source_id", ["src:pdf/none", "chk:pdf/bags:0000"])
def test_only_a_paper_can_be_read_again(library: Library, source_id: str) -> None:
    library.add("bags.pdf", BAGS)
    assert library.reread(source_id).status_code == 404


def test_a_copy_that_was_added_later_does_not_hide_the_old_reader(
    library: Library, tmp_path: Path
) -> None:
    paper = library.add("bags.pdf", BAGS)
    copy = tmp_path / "copy.pdf"
    copy.write_bytes(BAGS)
    assert library.flow.ingest_path(copy).ingest_status == "unchanged"
    with sqlite3.connect(library.settings.graph_db_path) as db:
        db.execute(
            "UPDATE source_revisions SET metadata = json_set(metadata, '$.text_extractor', 'old')"
            " WHERE ingest_status != 'unchanged'"
        )
    assert library.source(paper)["outdated"]


def test_what_cannot_be_read_again_says_why(library: Library) -> None:
    paper = library.add("bags.pdf", BAGS)
    library.forget_reader(paper)
    text = library.client.get(f"/source-text/{paper}").json()["text"]
    pdf = next(library.data.glob("uploads/*.pdf"))

    pdf.write_bytes(b"%PDF-1.4 broken")
    broken = library.reread(paper)
    assert (broken.status_code, "bags.pdf" in broken.json()["detail"]) == (422, True)
    pdf.unlink()
    assert library.reread(paper).status_code == 404
    assert not library.source(paper)["outdated"]  # nothing to read: only the missing file is said
    assert library.source(paper)["file_missing"]
    assert library.reread("src:pdf/none").status_code == 404
    # What the library held is untouched.
    assert library.client.get(f"/source-text/{paper}").json()["text"] == text


def restore(library: Library, zipped: bytes, root: Path, **places: Path) -> Library:
    """Does what HOW-TO-RESTORE.txt says: each part goes to the place it names."""
    with zipfile.ZipFile(io.BytesIO(zipped)) as archive:
        archive.extractall(root)
    (folder,) = root.glob("rca-backup-*")
    how = (folder / "HOW-TO-RESTORE.txt").read_text(encoding="utf-8")
    lines = re.findall(r"^   (\S+): (/.+)$", how, re.MULTILINE)
    assert len(lines) == 5
    for number, (part, place) in enumerate(lines):
        if Path(place).exists():
            shutil.move(place, root / f"aside-{number}")
        if (folder / part).exists():
            Path(place).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(folder / part, place)
    # A restart: Chroma keeps one open store per path for the life of the process.
    SharedSystemClient.clear_system_cache()
    return Library(root, **places)


def test_a_backup_put_back_is_the_same_library(library: Library, tmp_path: Path) -> None:
    paper = library.add("bags.pdf", BAGS)
    library.add("log.md", b"# Log\n\nThe gripper dropped two crates.")
    library.client.patch("/settings", json={"answer_length": "concise"})
    before = library.client.get("/sources").json()

    answer = library.client.get("/library/backup")
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/zip"
    assert "rca-backup-" in answer.headers["content-disposition"]

    # Changed after the backup, then put back.
    library.client.delete(f"/sources/{paper}")
    again = restore(library, answer.content, tmp_path)
    assert again.client.get("/sources").json() == before
    assert again.settings.answer_length == "concise"
    assert again.client.get(f"/sources/{paper}/pdf").content == BAGS
    # In the index, or waiting beside it when no embedding server runs (CI).
    held = {*again.vectors._collection.get(include=[])["ids"], *again.vectors._documents}
    assert len(held) == sum(row["chunk_count"] for row in before)
    assert again.store.search_nodes("gripper")


def test_a_backup_holds_no_link_no_half_upload_and_leaves_no_file_behind(
    library: Library, tmp_path: Path, monkeypatch
) -> None:
    library.add("bags.pdf", BAGS)
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    uploads = library.data / "uploads"
    (uploads / "link.txt").symlink_to(secret)
    (uploads / ".incoming-1.pdf").write_bytes(b"half")
    library.add(".plan.md", b"Foam cups next.")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(temp))

    names = zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content)).namelist()
    inside = {name.split("/", 1)[1] for name in names}
    assert {"graph.sqlite3", "vectors/chroma.sqlite3", "uploads/bags.pdf"} <= inside
    assert "uploads/.plan.md" in inside
    assert "HOW-TO-RESTORE.txt" in inside
    assert not [name for name in inside if "link.txt" in name or "incoming" in name]
    assert os.listdir(temp) == []
    # Asking for a part that does not exist left the whole file behind.
    library.client.get("/library/backup", headers={"Range": "bytes=999999999-"})
    assert os.listdir(temp) == []

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr("rca.api.main.write_backup", full)
    client = TestClient(library.app, raise_server_exceptions=False)
    failed = client.get("/library/backup")
    assert (failed.status_code, "disk full" in failed.json()["detail"]) == (507, True)
    assert os.listdir(temp) == []


def test_a_library_kept_in_several_places_can_be_put_back(tmp_path: Path) -> None:
    places = {
        "data_dir": tmp_path / "data",
        "vector_dir": tmp_path / "index" / "vectors",
        "graph_db_path": tmp_path / "graph" / "papers.sqlite3",
    }
    # The database itself can be a link to where it is kept.
    kept = tmp_path / "disk" / "real.sqlite3"
    for folder in (places["graph_db_path"].parent, kept.parent, places["data_dir"]):
        folder.mkdir()
    places["graph_db_path"].symlink_to(kept)
    library = Library(tmp_path, **places)
    paper = library.add("bags.pdf", BAGS)
    library.client.patch("/settings", json={"answer_length": "concise"})
    zipped = library.client.get("/library/backup").content
    library.client.delete(f"/sources/{paper}")

    again = restore(library, zipped, tmp_path, **places)
    assert [row["id"] for row in again.client.get("/sources").json()] == [paper]
    assert again.client.get(f"/sources/{paper}/pdf").content == BAGS
    assert again.settings.answer_length == "concise"
    assert len({*again.vectors._collection.get(include=[])["ids"], *again.vectors._documents}) == 1


def test_a_backup_waits_for_the_file_being_added(library: Library) -> None:
    with ThreadPoolExecutor(1) as pool:
        with library.app.state.scheduler.between_ingests():
            made = pool.submit(library.client.get, "/library/backup")
            time.sleep(0.3)
            assert not made.done()
        assert made.result(timeout=20).status_code == 200


def test_no_passage_moves_between_the_parts_while_a_backup_is_made(
    library: Library, monkeypatch
) -> None:
    library.vectors._documents = {"chk:note/a:0000": {"document": "Foam cups.", "metadata": {}}}
    monkeypatch.setattr(library.vectors, "_resync", lambda batch: (list(batch), {}))
    waiting = []

    def a_question_comes(*_):
        with ThreadPoolExecutor(1) as pool:  # what a question does after its search
            pool.submit(library.vectors._chroma_succeeded).result(timeout=5)
        waiting.append(len(library.vectors._documents))

    monkeypatch.setattr("rca.api.main.write_backup", a_question_comes)
    assert library.client.get("/library/backup").status_code == 200
    library.vectors._chroma_succeeded()
    assert (waiting, library.vectors._documents) == ([1], {})


def test_a_database_in_use_is_copied_whole(library: Library, tmp_path: Path) -> None:
    # What another process wrote last can still be in a side file; the file alone lacks it.
    with closing(sqlite3.connect(library.settings.experiment_db_path)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE kept (name TEXT)")
        writer.execute("INSERT INTO kept VALUES ('run A')")
        writer.commit()
        zipped = library.client.get("/library/backup").content
    with zipfile.ZipFile(io.BytesIO(zipped)) as archive:
        (name,) = [name for name in archive.namelist() if name.endswith("/experiments.sqlite3")]
        archive.extract(name, tmp_path)
    with closing(sqlite3.connect(tmp_path / name)) as copied:
        assert copied.execute("SELECT name FROM kept").fetchall() == [("run A",)]


def test_an_empty_library_can_be_backed_up(library: Library, tmp_path: Path) -> None:
    again = restore(library, library.client.get("/library/backup").content, tmp_path)
    assert again.client.get("/sources").json() == []


@pytest.mark.parametrize("has_history", [True, False])
def test_reading_again_never_adds_a_second_paper(library: Library, has_history: bool) -> None:
    """Papers added long ago have no history, or a file name that is not the one of their id. Read
    again they were taken for new papers, so the library held them twice."""
    paper = library.add("bags.pdf", BAGS)
    moved = library.data / "uploads" / "another name.pdf"
    next(library.data.glob("uploads/*.pdf")).rename(moved)
    library.store.set_metadata_field(paper, "latest_path", str(moved))
    with sqlite3.connect(library.settings.graph_db_path) as db:
        if has_history:  # with the text as an older reader gave it
            db.execute("UPDATE source_revisions SET file_sha256 = 'x', content_sha256 = 'y'")
        else:
            db.execute("DELETE FROM source_revisions")
    library.forget_reader(paper)

    answer = library.reread(paper)

    assert (answer.json()["source_id"], answer.json()["ingest_status"]) == (paper, "updated")
    assert [row["id"] for row in library.client.get("/sources").json()] == [paper]
    assert not library.source(paper)["outdated"]
    assert library.reread(paper).json()["ingest_status"] == "unchanged"


@pytest.mark.parametrize("old_is_there", [False, True])
def test_a_backup_put_back_on_another_computer_finds_its_files(
    tmp_path: Path, old_is_there: bool
) -> None:
    old = Library(tmp_path / "old")
    paper = old.add("bags.pdf", BAGS)
    note = old.add("log.md", b"The gripper dropped two crates.")
    zipped = old.client.get("/library/backup").content
    if not old_is_there:
        shutil.rmtree(tmp_path / "old")
    with zipfile.ZipFile(io.BytesIO(zipped)) as archive:
        archive.extractall(tmp_path)
    new = tmp_path / "new"
    new.mkdir()
    shutil.move(next(tmp_path.glob("rca-backup-*")), new / ".rca")
    SharedSystemClient.clear_system_cache()

    again = Library(new)
    assert not again.source(paper)["file_missing"]
    assert again.client.get(f"/sources/{paper}/pdf").content == BAGS
    # Its next version goes to it, and removing takes the file here, not the old one.
    assert again.add("log.md", b"It dropped three.") == note
    assert again.client.delete(f"/sources/{paper}").status_code == 200
    assert [file.name for file in (new / ".rca/uploads").iterdir()] == ["log.md"]
    assert (tmp_path / "old/.rca/uploads/bags.pdf").exists() == old_is_there


@pytest.mark.parametrize("old_is_there", [False, True])
def test_a_library_without_its_files_does_not_take_another_file_of_that_name(
    tmp_path: Path, old_is_there: bool
) -> None:
    old = Library(tmp_path / "old")
    paper = old.add("bags.pdf", BAGS)
    uploads = tmp_path / "new/.rca/uploads"
    uploads.mkdir(parents=True)
    other = make_pdf(["Another paper."])
    (uploads / "bags.pdf").write_bytes(other)
    places = old.settings.model_dump(include={"graph_db_path", "vector_dir"})
    if not old_is_there:
        (old.data / "uploads/bags.pdf").unlink()
    again = Library(tmp_path / "new", **places)
    assert again.source(paper)["file_missing"] != old_is_there
    again.client.delete(f"/sources/{paper}")
    assert (uploads / "bags.pdf").read_bytes() == other


def test_a_paper_added_from_disk_too_still_finds_its_upload_after_a_move(tmp_path: Path) -> None:
    old = Library(tmp_path / "old")
    paper = old.add("bags.pdf", BAGS)
    disk = tmp_path / "bags on disk.pdf"
    disk.write_bytes(BAGS)
    old.flow.ingest_path(disk)
    shutil.move(tmp_path / "old", tmp_path / "new")
    SharedSystemClient.clear_system_cache()
    again = Library(tmp_path / "new")
    again.client.delete(f"/sources/{paper}")
    assert list((tmp_path / "new/.rca/uploads").iterdir()) == []
    assert disk.exists()


def test_the_app_starts_when_a_moved_library_cannot_be_written(tmp_path: Path, monkeypatch) -> None:
    Library(tmp_path / "old").add("bags.pdf", BAGS)
    shutil.move(tmp_path / "old", tmp_path / "new")
    SharedSystemClient.clear_system_cache()

    def locked(*_):
        raise sqlite3.OperationalError("attempt to write a readonly database")

    monkeypatch.setattr(GraphStore, "move_file", locked)
    assert len(Library(tmp_path / "new").client.get("/sources").json()) == 1
