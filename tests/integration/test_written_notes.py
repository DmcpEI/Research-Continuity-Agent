"""Notes written and changed in RCA (step 72d), through the API and the real reader."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest

from rca.api import written_notes
from tests.unit.test_api_uploads import Library

NEW = "src:note/note-" + "0a" * 16
OTHER = "src:note/note-" + "0b" * 16


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


def save(library, text, before="", source_id=NEW, **more):
    body = {"text": text, "before": before, **more}
    return library.client.put(f"/note-text/{source_id}", json=body)


def saved(library, source_id=NEW) -> str:
    return library.client.get(f"/note-text/{source_id}").json()["text"]


def read(library, wait_s=20.0) -> None:
    library.client.app.state.notes.read_now(wait_s)


def versions(library, source_id=NEW) -> list[str]:
    """The texts of the earlier versions, the last first."""
    rows = library.client.get(f"/note-versions/{source_id}").json()["versions"]
    return [
        library.client.get(f"/note-version/{row['id']}/{source_id}").json()["text"] for row in rows
    ]


def in_notebook(library, words) -> list[str]:
    found = library.client.get("/notebook", params={"q": words}).json()["items"]
    return [item["id"] for item in found]


def test_a_note_is_written_found_and_changed(library) -> None:
    reply = save(library, "# Foam cups\n\nThe gripper slips on foam.")
    assert reply.status_code == 200
    assert reply.json()["title"] == "Foam cups"
    # Listed at once, and found once it is read.
    assert library.listed()[NEW]["title"] == "Foam cups"
    assert library.listed()[NEW]["can_be_edited"] is True
    assert library.listed()[NEW]["incomplete"] is False
    read(library)
    assert in_notebook(library, "slips") == [f"file:{NEW}"]

    save(library, "# Foam cups\n\nIt holds with tape.", saved(library))
    read(library)
    assert "tape" in library.text(NEW)
    assert "slips" not in library.text(NEW)
    assert in_notebook(library, "slips") == []


def test_saving_does_not_wait_for_an_answer_that_is_being_written(library) -> None:
    with library.client.app.state.scheduler.answering():
        started = time.monotonic()
        assert save(library, "# A\n\nText.").status_code == 200
        assert time.monotonic() - started < 1


def test_a_question_reads_what_was_just_written_though_another_is_answered(library) -> None:
    with library.client.app.state.scheduler.answering():
        save(library, "# A\n\nThe gripper slips.")
        read(library)
        assert "slips" in library.text(NEW)


def test_a_save_that_came_twice_is_one_note(library) -> None:
    assert save(library, "# A\n\nText.").status_code == 200
    assert save(library, "# A\n\nText.").status_code == 200
    assert len(library.listed()) == 1
    assert versions(library) == []


def test_another_window_is_not_overwritten_unseen(library) -> None:
    save(library, "# A\n\nFirst.")
    save(library, "# A\n\nFirst. From window one.", "# A\n\nFirst.")
    refused = save(library, "# A\n\nFirst. From window two.", "# A\n\nFirst.")
    assert refused.status_code == 409
    assert saved(library) == "# A\n\nFirst. From window one."
    # "Save mine": what the other window wrote is kept.
    mine = save(library, "# A\n\nFirst. From window two.", saved(library), keep=True)
    assert mine.status_code == 200
    assert saved(library) == "# A\n\nFirst. From window two."
    assert versions(library) == ["# A\n\nFirst. From window one."]


def test_two_windows_that_save_at_once_do_not_both_win(library) -> None:
    save(library, "Start.")
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda n: save(library, f"Start. {n}", "Start."), range(8)))
    won = [n for n, reply in enumerate(replies) if reply.status_code == 200]
    assert len(won) == 1
    assert saved(library) == f"Start. {won[0]}"


def test_a_note_removed_elsewhere_does_not_come_back(library) -> None:
    save(library, "# A\n\nText.")
    path = library.uploads / f"{NEW.removeprefix('src:note/')}.md"
    assert path.is_file()
    assert library.client.delete(f"/sources/{NEW}").json()["file_deleted"] is True
    assert save(library, "# A\n\nText. More.", "# A\n\nText.").status_code == 404
    read(library)
    assert library.listed() == {}
    assert not path.exists()


def test_earlier_versions_are_kept_now_and_then(library, monkeypatch) -> None:
    save(library, "One.")
    save(library, "One. Two.", "One.")
    assert versions(library) == []  # within ten minutes of the start: still the same writing
    monkeypatch.setattr(written_notes, "_KEEP_AFTER", timedelta(0))
    save(library, "One. Two. Three.", "One. Two.")
    save(library, "One. Two. Three. Four.", "One. Two. Three.")
    assert versions(library) == ["One. Two. Three.", "One. Two."]


def test_a_text_that_goes_at_once_is_kept(library) -> None:
    long = "# Week 7\n\n" + "The planner failed on foam cups. " * 20
    save(library, long)
    save(library, "", long)
    assert versions(library) == [long]
    # Back to it: nothing before it is lost, and a version is there once.
    save(library, "Something else.", "")
    save(library, long, "Something else.", keep=True)
    save(library, "Something else.", long, keep=True)
    assert versions(library) == [long, "Something else."]


def test_versions_go_with_their_note_and_are_not_shown_for_another(library) -> None:
    save(library, "Mine.")
    save(library, "Mine, changed.", "Mine.", keep=True)
    save(library, "Another.", source_id=OTHER)
    (row,) = library.client.get(f"/note-versions/{NEW}").json()["versions"]
    assert library.client.get(f"/note-version/{row['id']}/{OTHER}").status_code == 404
    library.client.delete(f"/sources/{NEW}")
    assert versions(library) == []


def test_an_emptied_note_stays_and_is_not_quoted(library) -> None:
    save(library, "# A\n\nThe gripper slips.")
    read(library)
    save(library, "", "# A\n\nThe gripper slips.")
    read(library)
    assert library.text(NEW) == ""
    assert library.listed()[NEW]["title"] == "Untitled note"
    assert library.listed()[NEW]["incomplete"] is False
    # The same words again are read again.
    save(library, "# A\n\nThe gripper slips.")
    read(library)
    assert "slips" in library.text(NEW)


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("- first *words*\nmore", "first *words"),
        ("\n\n## Week 7\n\ntext", "Week 7"),
        ("# \n\nbody of it", "body of it"),
        ("---\n***\n", "Untitled note"),
        ("words " * 40, "words " * 12 + "words…"),
        ("text\n\n# The heading", "The heading"),
    ],
)
def test_a_note_without_a_title_is_called_by_its_first_words(library, text, title) -> None:
    assert save(library, text).json()["title"] == title
    read(library)
    assert library.listed()[NEW]["title"] == title


@pytest.mark.parametrize(
    "text", ["a\r\nb\rc", "\ufeffa", "a\0b", "half \ud83d emoji", "á 日本 👩‍🔬"]
)
def test_what_is_saved_is_what_the_next_save_replaces(library, text) -> None:
    as_json = {"Content-Type": "application/json"}
    escaped = '"' + "".join(f"\\u{unit:04x}" for unit in _units(text)) + '"'
    reply = library.client.put(
        f"/note-text/{NEW}", content=f'{{"text": {escaped}, "before": ""}}', headers=as_json
    )
    assert reply.status_code == 200
    # The app sends what it typed as `before`, not what the server made of it.
    more = f'{{"text": "next", "before": {escaped}}}'
    assert library.client.put(f"/note-text/{NEW}", content=more, headers=as_json).status_code == 200


def _units(text: str) -> list[int]:
    data = text.encode("utf-16-be", "surrogatepass")
    return [int.from_bytes(data[at : at + 2], "big") for at in range(0, len(data), 2)]


def test_an_added_note_can_be_changed_and_added_again(library) -> None:
    library.add("log.md", b"# Log\n\nFrom my editor.")
    source_id = "src:note/log"
    assert library.listed()[source_id]["can_be_edited"] is True
    save(library, "# Log\n\nChanged in RCA.", "# Log\n\nFrom my editor.", source_id)
    read(library)
    library.add("log.md", b"# Log\n\nFrom my editor, later.")
    assert saved(library, source_id) == "# Log\n\nFrom my editor, later."
    assert versions(library, source_id) == ["# Log\n\nChanged in RCA."]
    assert len(library.listed()) == 1


def test_the_first_file_added_again_takes_the_note_back_to_it(library) -> None:
    library.add("log.md", b"# Log\n\nFrom my editor.")
    source_id = "src:note/log"
    save(library, "# Log\n\nChanged in RCA.", "# Log\n\nFrom my editor.", source_id)
    # Added before the change was read: the change is still kept.
    library.add("log.md", b"# Log\n\nFrom my editor.")
    assert saved(library, source_id) == library.text(source_id) == "# Log\n\nFrom my editor."
    assert versions(library, source_id) == ["# Log\n\nChanged in RCA."]


def test_a_file_of_the_user_is_never_written_to(library, tmp_path: Path) -> None:
    own = tmp_path / "own.md"
    own.write_text("# Own\n\nMine.")
    source_id = library.flow.ingest_path(own).source_id
    assert library.listed()[source_id]["can_be_edited"] is False
    assert library.client.get(f"/note-text/{source_id}").status_code == 404
    assert save(library, "Theirs.", "# Own\n\nMine.", source_id).status_code == 404
    assert own.read_text() == "# Own\n\nMine."


@pytest.mark.parametrize(
    "source_id", ["src:note/log", "src:note/note-12", "src:pdf/a", "src:note/../note-" + "0a" * 16]
)
def test_only_an_id_of_the_right_form_starts_a_note(library, source_id) -> None:
    assert save(library, "Text.", source_id=source_id).status_code in (404, 405)
    assert library.listed() == {}


def test_a_note_too_long_is_refused_and_the_old_one_stays(library) -> None:
    save(library, "Short.")
    refused = save(library, "é" * 500_001, "Short.")
    assert refused.status_code == 422
    assert "million" in refused.json()["detail"]
    assert saved(library) == "Short."


def test_what_was_not_read_before_a_restart_is_read_after_it(library, tmp_path: Path) -> None:
    save(library, "# A\n\nThe gripper slips.")
    save(library, "# B\n\nNot looked at.", source_id=OTHER)
    library.client.delete(f"/sources/{OTHER}")
    assert library.text(NEW) == ""  # its passages come later
    again = Library(tmp_path)  # as a second start; the first never got to it
    read(again)
    assert "slips" in again.text(NEW)
    assert list(again.listed()) == [NEW]


def test_a_note_that_cannot_be_read_is_tried_again(library, monkeypatch) -> None:
    ingest = library.flow.ingest_path

    def fails(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(library.flow, "ingest_path", fails)
    save(library, "# A\n\nThe gripper slips.")
    started = time.monotonic()
    read(library)
    assert time.monotonic() - started < 5  # a question does not wait for what fails
    assert saved(library) == "# A\n\nThe gripper slips."
    monkeypatch.setattr(library.flow, "ingest_path", ingest)
    read(library)
    assert "slips" in library.text(NEW)


def test_a_long_note_is_saved_quickly(library) -> None:
    text = "# Long\n\n" + "The planner failed on foam cups. " * 3000
    save(library, text)
    started = time.monotonic()
    save(library, text + "More.", text)
    assert time.monotonic() - started < 0.1
