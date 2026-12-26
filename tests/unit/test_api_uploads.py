"""Adding notes and experiments in the Library, not only papers (step 61c)."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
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

    def texts(self) -> dict[str, str]:
        """What the library holds: the text of every source, by title."""
        return {row["title"]: self.text(row["id"]) for row in self.listed().values()}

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


@pytest.mark.parametrize(
    "names",
    [
        ("会议.md", "想法.md"),
        ("C++ notes.md", "C# notes.md"),
        ("café.md", "cafè.md"),
        ("a b.md", "a-b.md"),
        ("a.md", "a.txt"),
        ("run.json", "run.yaml"),
        ("注意力.pdf", "视觉.pdf"),
    ],
)
def test_files_with_different_names_never_replace_each_other(library, names) -> None:
    """Their names give the same id, which used to make the second a "newer version"."""
    bodies = ["The gripper holds foam cups.", "Crates are washed with steam."]
    for name, body in zip(names, bodies, strict=True):
        if name.endswith(".pdf"):
            data = make_pdf([body])
        elif name.endswith((".json", ".yaml")):
            data = f'{{"name": "{body}"}}'.encode()
        else:
            data = body.encode()
        assert library.add(name, data).json()["ingest_status"] == "created"
    held = [library.text(source_id) for source_id in library.listed()]
    assert sorted(any(body in text for text in held) for body in bodies) == [True, True]
    # Each still has newer versions of its own, and removing one leaves the other's file.
    second = next(i for i in library.listed() if bodies[1] in library.text(i))
    library.client.delete(f"/sources/{second}")
    assert len(library.listed()) == len(list(library.uploads.iterdir())) == 1
    assert bodies[0] in library.text(next(iter(library.listed())))


def test_one_name_spelled_in_two_ways_is_one_note(library) -> None:
    library.add("r\u00e9sum\u00e9.md", b"The old plan.")
    again = library.add("re\u0301sume\u0301.md", b"The new plan.")
    assert again.json()["ingest_status"] == "updated"
    assert len(library.listed()) == len(list(library.uploads.iterdir())) == 1


def test_an_upload_and_a_file_on_disk_of_one_name(library, tmp_path: Path) -> None:
    """A browser does not say which folder a file is from. A note of that name is a newer version
    of it, either way round; two papers of one name can be two papers."""
    on_disk = tmp_path / "notes"
    on_disk.mkdir()
    (on_disk / "log.md").write_text("The plan.")
    library.flow.ingest_path(on_disk / "log.md")
    assert library.add("log.md", b"The new plan.").json()["ingest_status"] == "updated"
    (on_disk / "log.md").write_text("The newest plan.")
    assert library.flow.ingest_path(on_disk / "log.md").ingest_status == "updated"
    assert library.texts() == {"log": "The newest plan."}

    (on_disk / "paper.pdf").write_bytes(make_pdf(["Bags seal boxes."]))
    library.flow.ingest_path(on_disk / "paper.pdf")
    added = library.add("paper.pdf", make_pdf(["Belts move crates."])).json()
    assert added["ingest_status"] == "created"
    assert library.text("src:pdf/paper") == "Bags seal boxes."
    assert library.listed()[added["source_id"]]["title"] == "paper"  # not "uploads/paper"


def test_an_upload_with_the_name_of_two_files_on_disk(library, tmp_path: Path) -> None:
    ids = {}
    for run, rate in (("run1", 1), ("run2", 2)):
        (tmp_path / run).mkdir()
        (tmp_path / run / "m.json").write_text(f'{{"lr": {rate}}}')
        ids[rate] = library.flow.ingest_path(tmp_path / run / "m.json").source_id
    # The one with this text; and with a new text neither, for nobody can tell which it is.
    for rate in (1, 2):
        same = library.add("m.json", f'{{"lr": {rate}}}'.encode()).json()
        assert (same["source_id"], same["ingest_status"]) == (ids[rate], "unchanged")
    third = library.add("m.json", b'{"lr": 3}').json()
    assert third["ingest_status"] == "created"
    # One of the files on disk again, and the third again: no text is written over.
    for lr, source_id in ((2, ids[2]), (3, third["source_id"]), (1, ids[1]), (3, None)):
        again = library.add("m.json", f'{{"lr": {lr}}}'.encode()).json()
        expected = (source_id or third["source_id"], "unchanged")
        assert (again["source_id"], again["ingest_status"]) == expected
    # Then it is a file like the others: its next version is its own, and no other file's.
    assert library.add("m.json", b'{"lr": 4}').json()["source_id"] == third["source_id"]
    (tmp_path / "run3").mkdir()
    (tmp_path / "run3" / "m.json").write_text('{"lr": 5}')
    assert library.flow.ingest_path(tmp_path / "run3" / "m.json").ingest_status == "created"
    texts = [library.text(source_id) for source_id in library.listed()]
    assert sorted(re.findall(r"\d+", " ".join(texts))) == ["1", "2", "4", "5"]


def test_an_upload_that_joined_a_file_leaves_it_when_a_second_one_has_its_name(
    library, tmp_path: Path
) -> None:
    library.add("log.md", b"The plan.")
    for run in ("run1", "run2"):
        (tmp_path / run).mkdir()
        (tmp_path / run / "log.md").write_text(f"The plan of {run}.")
    assert library.flow.ingest_path(tmp_path / "run1" / "log.md").ingest_status == "updated"
    assert library.flow.ingest_path(tmp_path / "run2" / "log.md").ingest_status == "created"
    assert library.add("log.md", b"The new plan.").json()["ingest_status"] == "created"
    texts = {library.text(source_id) for source_id in library.listed()}
    assert texts == {"The plan of run1.", "The plan of run2.", "The new plan."}


def test_a_paper_does_not_show_the_pages_of_another_saved_in_its_place(
    library, tmp_path: Path
) -> None:
    here, there = tmp_path / "dl" / "main.pdf", tmp_path / "kept.pdf"
    here.parent.mkdir()
    here.write_bytes(make_pdf(["Bags seal boxes."]))
    first = library.flow.ingest_path(here).source_id
    here.rename(there)
    here.write_bytes(make_pdf(["Belts move crates.", "Second page."]))
    second = library.flow.ingest_path(here).source_id
    missing = {source_id: row["file_missing"] for source_id, row in library.listed().items()}
    assert missing == {first: True, second: False}
    assert library.client.get(f"/source-pages/{first}").status_code == 404
    assert len(library.client.get(f"/source-pages/{second}").json()["pages"]) == 2
    library.flow.ingest_path(there)
    assert len(library.client.get(f"/source-pages/{first}").json()["pages"]) == 1


def test_a_name_a_file_gave_up_does_not_count_for_an_upload(library, tmp_path: Path) -> None:
    log = tmp_path / "log.md"
    log.write_text("The first plan.")
    library.flow.ingest_path(log)
    library.flow.ingest_path(log.rename(tmp_path / "final.md"))
    log.write_text("The second plan.")
    second = library.flow.ingest_path(log).source_id
    # One file has this name now, so an upload of it is that one's newer version.
    third = library.add("log.md", b"The third plan.").json()
    assert (third["source_id"], third["ingest_status"]) == (second, "updated")


def test_a_note_can_take_the_text_another_note_has_or_had(library) -> None:
    library.add("a.md", b"Version one.")
    library.add("b.md", b"Something else.")
    assert library.add("b.md", b"Version one.").json()["ingest_status"] == "updated"
    assert library.texts() == {"a": "Version one.", "b": "Version one."}
    library.add("a.md", b"Version two.")
    library.add("b.md", b"Something else.")
    assert library.add("b.md", b"Version one.").json()["ingest_status"] == "updated"
    assert library.texts() == {"a": "Version two.", "b": "Version one."}
    assert library.add("b.md", b"Version one.").json()["ingest_status"] == "unchanged"


def test_two_notes_from_one_template_become_two_notes(library) -> None:
    library.add("mon.md", b"Done:\nTodo:")
    library.add("tue.md", b"Done:\nTodo:\n")
    assert library.texts() == {"mon": "Done:\nTodo:", "tue": "Done:\nTodo:"}
    assert library.add("tue.md", b"Tuesday: washed crates.").json()["ingest_status"] == "updated"
    assert library.texts() == {"mon": "Done:\nTodo:", "tue": "Tuesday: washed crates."}
    # And the next version goes to the right one.
    assert library.add("tue.md", b"Tuesday: washed more.").json()["ingest_status"] == "updated"
    assert library.texts()["mon"] == "Done:\nTodo:"


def test_a_note_and_a_run_with_the_same_bytes_are_both_listed(library) -> None:
    data = b'{"name": "Run A"}'
    library.add("cfg.txt", data)
    assert library.add("cfg.json", data).json()["ingest_status"] == "created"
    assert set(library.listed()) == {"src:note/cfg", "src:experiment/cfg"}


def _while_an_answer_runs(library, *requests):
    """Send each request in turn while an answer is being written, then let it finish."""
    scheduler = library.client.app.state.scheduler
    with ThreadPoolExecutor(len(requests)) as pool:
        with scheduler.answering():
            waiting = []
            for request in requests:
                waiting.append(pool.submit(request))
                time.sleep(0.3)  # in this order: each is at the door before the next
        return [future.result(timeout=20) for future in waiting]


@pytest.mark.parametrize(
    ("ending", "first", "second"), [("md", "One.", "Two."), ("json", '{"lr": 1}', '{"lr": 2}')]
)
def test_a_text_is_not_lost_when_the_file_that_had_it_first_changes(
    library, ending, first, second
) -> None:
    library.add(f"mon.{ending}", first.encode())
    library.add(f"tue.{ending}", first.encode())
    template = library.texts()["mon"]
    library.add(f"mon.{ending}", second.encode())
    assert library.texts()["tue"] == template
    # Nor when it is added only later, or the first file is removed.
    assert library.add(f"wed.{ending}", first.encode()).json()["ingest_status"] == "created"
    (monday,) = [source for source in library.listed() if source.endswith("/mon")]
    library.client.delete(f"/sources/{monday}")
    assert library.texts() == {"tue": template, "wed": template}
    assert sorted(path.stem for path in library.uploads.iterdir()) == ["tue", "wed"]


def test_look_alike_names_merged_by_an_older_version_come_apart(library) -> None:
    library.add("C++ notes.md", b"The gripper code is slow.")
    (merged,) = library.listed()
    # As the older version left it: the second file wrote over the first one's source.
    other = library.uploads / "C# notes.md"
    other.write_text("The belt code is fast.", encoding="utf-8")
    library.flow.ingest_path(other, source_id=merged)
    library.add("C++ notes.md", b"The gripper code is slow.")
    assert set(library.texts().values()) == {"The gripper code is slow.", "The belt code is fast."}
    library.add("C# notes.md", b"The belt code is slow too.")
    library.add("C++ notes.md", b"The gripper code is fast now.")
    assert set(library.texts().values()) == {
        "The gripper code is fast now.",
        "The belt code is slow too.",
    }


def test_removing_a_note_while_its_newer_version_waits_leaves_nothing_odd(library) -> None:
    library.add("log.md", b"The old plan.")
    added, removed = _while_an_answer_runs(
        library,
        lambda: library.add("log.md", b"The new plan."),
        lambda: library.client.delete("/sources/src:note/log"),
    )
    assert (added.status_code, removed.status_code) == (200, 200)
    # One after the other: here the newer version went in first, and was then removed.
    assert library.listed() == {}
    assert list(library.uploads.iterdir()) == []


def test_a_broken_version_sent_at_once_does_not_undo_the_good_one(library) -> None:
    library.add("log.md", b"Old.")
    good, broken = _while_an_answer_runs(
        library,
        lambda: library.add("log.md", b"Good new version."),
        lambda: library.add("log.md", b"caf\xe9"),
    )
    assert (good.status_code, broken.status_code) == (200, 422)
    assert library.text("src:note/log") == "Good new version."
    assert [(p.name, p.read_bytes()) for p in library.uploads.iterdir()] == [
        ("log.md", b"Good new version.")
    ]


@pytest.mark.parametrize("path", ["~nobody_here/x.pdf", "a\0b.pdf", "x" * 3000 + ".pdf", "loop"])
def test_one_path_that_cannot_be_looked_at_does_not_empty_the_list(
    library, tmp_path: Path, path: str
) -> None:
    if path == "loop":
        (tmp_path / "loop").symlink_to(tmp_path / "loop")
        path = str(tmp_path / "loop" / "x.pdf")
    paper = library.add("bags.pdf", make_pdf(["A paper about bags."])).json()["source_id"]
    library.store.set_metadata_field(paper, "latest_path", path)
    assert library.listed()[paper]["file_missing"] is True
    assert library.client.get(f"/sources/{paper}/pdf").status_code in {403, 404}


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"name: runs\n2026-01-02: 0.7", '"2026-01-02": 0.7'),
        (b"name: runs\nmetrics:\n  2026-01-02: 0.7", '"2026-01-02": 0.7'),
        (b"name: runs\nbase: &b {lr: 0.1}\na: *b\nc: *b", '"lr": 0.1'),
        (b"name: runs\nwhen: 2026-01-02\ntags: [x, null, true, 1.5]", '"when": "2026-01-02"'),
    ],
)
def test_yaml_values_that_json_has_no_type_for_are_kept(library, data, expected) -> None:
    response = library.add("runs.yaml", data)
    assert response.status_code == 200, response.text
    assert expected in library.text(response.json()["source_id"])


def test_yaml_that_repeats_itself_without_end_is_refused_quickly(library) -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 10)}]" for n in range(1, 12)]
    started = time.perf_counter()
    long_name = f"a: &a\n  {'k' * 900}: 1\nruns:\n" + "- *a\n" * 3000
    deep = "a: &a\n" + "".join("  " * n + "b:\n" for n in range(1, 200)) + "  " * 200 + "- 1\n"
    deep += "runs:\n" + "- *a\n" * 300
    numbers = ("n: 0x" + "f" * 5000, "name: 0x" + "f" * 5000)
    for data in ("\n".join(lines), "a: &a\n  b: *a", *numbers, long_name, deep):
        response = library.add("bomb.yaml", data.encode())
        assert response.status_code == 422, data[:20]
        assert response.json()["detail"].startswith("bomb.yaml ")
    assert time.perf_counter() - started < 5
    assert library.listed() == {}


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-32-le"])
def test_text_without_its_encoding_mark_is_not_stored_as_gibberish(library, encoding) -> None:
    response = library.add("w.md", "Hello there".encode(encoding))
    assert response.status_code == 422
    assert "not plain text" in response.json()["detail"]


def test_a_file_name_too_long_for_the_disk_is_refused_with_the_reason(library) -> None:
    response = library.add("n" * 300 + ".md", b"Some text.")
    assert response.status_code == 422
    assert "file name is too long" in response.json()["detail"]
    assert not library.uploads.exists() or list(library.uploads.iterdir()) == []


def test_a_run_with_several_yaml_documents_says_so(library) -> None:
    response = library.add("runs.yaml", b"name: a\n---\nname: b\n")
    assert response.status_code == 422
    assert "more than one" in response.json()["detail"]


def test_yaml_parts_merged_into_each_other_are_refused_quickly(library) -> None:
    lines = ["a0: &a0 {k: 1, j: 2, m: 3}"]
    for n in range(1, 12):
        lines += [f"a{n}: &a{n}", "  <<: [" + ", ".join([f"*a{n - 1}"] * 9) + "]"]
    start = time.monotonic()
    response = library.add("merged.yaml", "\n".join(lines).encode())
    assert response.status_code == 422, response.text
    assert time.monotonic() - start < 5
    # Ordinary merging still works.
    fine = b"base: &b {lr: 1, seed: 2}\nname: Run\nrun:\n  <<: *b\n  lr: 3\n"
    assert library.add("fine.yaml", fine).status_code == 200
    assert '"seed": 2' in library.text("src:experiment/fine").split('"run"')[1]


def test_a_long_run_written_without_spaces_is_not_taken_for_an_endless_one(library) -> None:
    value: object = [1] * 60_000
    for name in ("curve", "metrics", "folds", "splits", "results", "runs", "a", "b", "c"):
        value = {name: value}
    data = json.dumps(value, separators=(",", ":")).encode()
    assert library.add("long.json", data).status_code == 200


def test_a_small_run_that_stands_for_a_huge_one_is_refused(library) -> None:
    data = "a: &a " + "word " * 800 + "\nb: [" + ", ".join(["*a"] * 495) + "]"
    assert library.add("huge.yaml", data.encode()).status_code == 422


def test_a_yaml_number_too_large_to_read_says_so(library) -> None:
    response = library.add("n.yaml", ("x: 1" + ":1" * 200 + ".5").encode())
    assert response.status_code == 422
    assert "not valid YAML" in response.json()["detail"]
