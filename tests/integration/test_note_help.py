"""Help with a note through the API, with a model that answers as it is told (step 72e)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from tests.integration.test_written_notes import NEW, read, save, saved, versions
from tests.unit.test_api_uploads import Library
from tests.unit.test_note_help_flow import NOTE, Model


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


def use(library, model) -> Model:
    # What the server asks, without a server of models.
    helpers = library.client.app.state.note_helpers
    helpers._llm = lambda: model
    return model


def ask(library, what="lines", source_id=NEW):
    return library.client.post("/note-help", json={"source_id": source_id, "what": what})


def shown(library) -> dict:
    return library.client.get(f"/note-help/{NEW}").json()


def test_a_note_is_read_when_it_is_asked_for_and_stays_as_it_is(library) -> None:
    save(library, NOTE)
    assert shown(library) == {"lines": None, "order": None, "under_way": None}
    use(library, Model(kinds={"speed": "decision"}, places={"sensor": "Arm"}))
    assert ask(library).status_code == 200
    body = ask(library, "order").json()
    assert [line["text"] for line in body["lines"]["lines"] if line["kind"]] == [
        "speed stays at 0.2"
    ]
    assert body["order"]["text"].startswith("## Arm")
    assert body == shown(library)
    assert body["under_way"] is None
    assert saved(library) == NOTE
    assert versions(library) == []


def test_it_says_when_the_note_was_changed_since(library) -> None:
    save(library, NOTE)
    use(library, Model())
    assert ask(library).json()["lines"]["is_of_now"] is True
    save(library, NOTE + "- more\n", NOTE)
    assert shown(library)["lines"]["is_of_now"] is False
    assert ask(library).json()["lines"]["is_of_now"] is True


def test_what_i_say_of_a_line_stays_when_it_is_made_again(library) -> None:
    save(library, NOTE)
    use(library, Model(kinds={"speed": "decision", "grease": "todo"}))
    ask(library)
    change = {"text": "speed stays at 0.2", "kind": "result"}
    assert library.client.patch(f"/note-help/{NEW}", json=change).status_code == 200
    change = {"text": "buy grease.", "kind": None}
    library.client.patch(f"/note-help/{NEW}", json=change)
    save(library, NOTE + "- more\n", NOTE)
    kinds = {line["text"]: line["kind"] for line in ask(library).json()["lines"]["lines"]}
    assert (kinds["speed stays at 0.2"], kinds["buy grease."]) == ("result", None)

    gone = {"text": "not in it", "kind": "todo"}
    assert library.client.patch(f"/note-help/{NEW}", json=gone).status_code == 404
    odd = {"text": "buy grease.", "kind": "poem"}
    assert library.client.patch(f"/note-help/{NEW}", json=odd).status_code == 422


class Slow(Model):
    """Waits in its first call until it is let go."""

    def __init__(self, **more) -> None:
        super().__init__(**more)
        self.is_asked, self.goes_on = threading.Event(), threading.Event()

    def chat_json(self, messages, schema):
        self.is_asked.set()
        assert self.goes_on.wait(20)
        return super().chat_json(messages, schema)


def while_it_reads(library, model, then) -> int:
    """The status of a run in which `then` happened."""
    replies = []
    run = threading.Thread(target=lambda: replies.append(ask(library)))
    run.start()
    try:
        assert model.is_asked.wait(20)
        then()
    finally:
        model.goes_on.set()
        run.join(20)
    return replies[0].status_code


def test_it_says_how_far_it_is_and_reads_a_note_once_at_a_time(library) -> None:
    save(library, NOTE)
    model = use(library, Slow())

    def then() -> None:
        progress = {"what": "lines", "done": 0, "of": 2, "is_stopped": False}
        assert shown(library)["under_way"] == progress
        assert ask(library, "order").status_code == 409

    assert while_it_reads(library, model, then) == 200
    assert shown(library)["under_way"] is None


def test_stopped_it_keeps_nothing_and_can_be_asked_for_again(library) -> None:
    save(library, NOTE)
    model = use(library, Slow(kinds={"speed": "decision"}))

    def stop() -> None:
        assert library.client.post("/note-help/stop", json={"source_id": NEW}).status_code == 200

        assert shown(library)["under_way"]["is_stopped"]  # also for another window

    assert while_it_reads(library, model, stop) == 200
    assert shown(library) == {"lines": None, "order": None, "under_way": None}
    assert len(model.asked) == 1
    assert ask(library).json()["lines"] is not None
    assert library.client.post("/note-help/stop", json={"source_id": NEW}).status_code == 200


def test_what_i_say_while_it_is_made_again_is_kept(library) -> None:
    save(library, NOTE)
    use(library, Model())
    ask(library)
    model = use(library, Slow())
    change = {"text": "buy grease.", "kind": "todo"}
    while_it_reads(library, model, lambda: library.client.patch(f"/note-help/{NEW}", json=change))
    kinds = {line["text"]: line["kind"] for line in shown(library)["lines"]["lines"]}
    assert kinds["buy grease."] == "todo"


def test_a_note_removed_meanwhile_leaves_nothing(library) -> None:
    save(library, NOTE)
    model = use(library, Slow())
    remove = lambda: library.client.delete(f"/sources/{NEW}")  # noqa: E731
    assert while_it_reads(library, model, remove) == 404
    store = library.client.app.state.note_helpers._store
    assert store.note_help(NEW) == {}


def test_help_goes_with_the_note_and_is_not_searched(library) -> None:
    save(library, NOTE)
    use(library, Model(topics=["Zeppelin"], places={"sensor": "Zeppelin"}))
    assert "Zeppelin" in ask(library, "order").json()["order"]["text"]
    read(library)
    found = library.client.get("/notebook", params={"q": "zeppelin"}).json()["items"]
    assert found == []
    library.client.delete(f"/sources/{NEW}")
    assert library.client.app.state.note_helpers._store.note_help(NEW) == {}


def test_a_failure_is_said_and_the_last_one_stays(library) -> None:
    save(library, NOTE)
    use(library, Model(kinds={"speed": "decision"}))
    before = ask(library).json()

    class Broken(Model):
        def chat_json(self, messages, schema):
            raise ConnectionError("no route")

    use(library, Broken())
    reply = ask(library)
    assert reply.status_code == 502
    assert "no route" in reply.json()["detail"]
    assert shown(library) == before
    assert ask(library, "order").status_code == 502
    assert ask(library, source_id="src:note/none").status_code == 404
    assert ask(library, "poem").status_code == 422


def test_what_changed_since_an_earlier_version(library) -> None:
    save(library, NOTE)
    later = NOTE.replace("0.2", "0.3")
    save(library, later, NOTE, keep=True)
    version = library.client.get(f"/note-versions/{NEW}").json()["versions"][0]["id"]
    rows = library.client.get(f"/note-changes/{version}/{NEW}").json()["changes"]
    assert [row for row in rows if row["what"] != "same"] == [
        {"what": "changed", "text": "- speed stays at 0.3", "was": "- speed stays at 0.2"}
    ]
    assert library.client.get(f"/note-changes/99/{NEW}").status_code == 404
