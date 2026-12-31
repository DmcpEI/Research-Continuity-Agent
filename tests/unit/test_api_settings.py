"""Settings changed in the app: they work at once and survive a restart (step 62)."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rca.agent.loop import AgentLoop
from rca.agent.tools import ToolRegistry
from rca.api import main
from rca.config.saved import SavedSettings
from rca.config.settings import Settings
from rca.contracts.reference import Reference
from rca.flows.fetch_flow import FetchedPaper
from tests.pdf_fixtures import make_pdf

DEFAULTS = {
    "answer_length": "balanced",
    "facts_check_enabled": True,
    "llm_keep_alive": "1m",
    "enable_filesystem_tools": True,
    "enable_downloads": True,
}
CHANGED = {
    "answer_length": "concise",
    "facts_check_enabled": False,
    "llm_keep_alive": "30m",
    "enable_filesystem_tools": False,
    "enable_downloads": False,
}


class FakeServers:
    """Stands in for the MCP servers: one tool each."""

    def list_tools(self, server: str):
        name = {"filesystem": "read_text_file", "experiments": "list_runs"}[server]
        return [SimpleNamespace(name=name, description=name, inputSchema=None)]

    def call_tool(self, name: str, arguments: dict) -> str:
        return f"{name} ran"

    def close(self) -> None: ...


def fetched(identifier: str) -> FetchedPaper:
    return FetchedPaper(
        pdf=make_pdf(["Bags seal porous boxes in nine of ten tries."]),
        file_name="bags.pdf",
        title="Bags",
        origin={"kind": "arxiv", "identifier": identifier},
    )


class App:
    """RCA on one data directory; a second one on the same directory is a restart."""

    def __init__(self, root: Path) -> None:
        data = root / ".rca"
        self.file = data / "settings.json"
        self.settings = Settings(
            _env_file=None,
            **DEFAULTS,
            data_dir=data,
            graph_db_path=data / "graph.sqlite3",
            vector_dir=data / "vectors",
            experiment_db_path=data / "experiments.sqlite3",
            telemetry_log_path=data / "telemetry.jsonl",
            filesystem_root=root,
            workspace_root=root,
            generation_model="start:4b",
            agent_model="start:4b",
        )
        self.tools = ToolRegistry(self.settings, lambda query, limit: "", FakeServers())
        self.agent = AgentLoop(self.settings, registry=self.tools)
        self.client = TestClient(
            main.create_app(
                self.settings,
                agent_loop=self.agent,
                paper_fetcher=fetched,
                reference_finder=lambda _identifier: Reference(),
            )
        )

    def read(self) -> dict:
        found = self.client.get("/settings").json()
        return {name: found[name] for name in DEFAULTS}

    def change(self, **values):
        return self.client.patch("/settings", json=values)

    def tool_names(self) -> set[str]:
        return {tool["function"]["name"] for tool in self.tools.ollama_tool_definitions()}


@pytest.fixture
def app(tmp_path: Path) -> App:
    return App(tmp_path)


def test_a_change_is_kept_for_the_next_start_and_nothing_else_is(app: App, tmp_path: Path) -> None:
    assert app.read() == DEFAULTS
    assert app.client.get("/settings").json()["files_folder"] == str(tmp_path.resolve())
    assert not app.file.exists()

    for name, value in CHANGED.items():
        before = app.read()
        answer = app.change(**{name: value})
        assert answer.status_code == 200
        assert app.read() == before | {name: value}
        # Only what was chosen: the rest still follows the environment.
        assert name in json.loads(app.file.read_text())
    assert json.loads(app.file.read_text()) == CHANGED
    assert App(tmp_path).read() == CHANGED


def test_the_models_are_kept_too(app: App, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(main, "tool_capability", lambda *_: True)
    monkeypatch.setattr(main, "_log_ollama_processes", lambda *_: None)
    assert app.client.post("/models/select", json={"model": "a:4b"}).status_code == 200
    assert app.client.post("/agent/models/select", json={"model": "b:4b"}).status_code == 200

    again = App(tmp_path)
    assert (again.settings.generation_model, again.settings.agent_model) == ("a:4b", "b:4b")


def test_the_answer_length_and_the_facts_check_reach_the_next_answer(app: App, monkeypatch) -> None:
    seen = []

    def answer(self, query, **kwargs):
        seen.append((self.settings.answer_length, self.settings.facts_check_enabled))
        raise RuntimeError("enough")

    monkeypatch.setattr(main.GenerateFlow, "generate_answer", answer)
    client = TestClient(app.client.app, raise_server_exceptions=False)
    client.post("/chat", json={"query": "q"})
    app.change(answer_length="detailed", facts_check_enabled=False)
    client.post("/chat", json={"query": "q"})
    assert seen == [("balanced", True), ("detailed", False)]
    assert client.get("/status").json()["answer_length"] == "detailed"


def test_every_client_in_use_keeps_its_model_as_long_as_asked(tmp_path: Path, monkeypatch) -> None:
    made = []
    real = main.VectorStore.__init__

    def init(self, *args) -> None:
        real(self, *args)
        self.embedding_client = SimpleNamespace(keep_alive="1m")
        made.append(self.embedding_client)

    flows = []
    built = main.GenerateFlow.__init__

    def build(self, *args, **kwargs) -> None:
        built(self, *args, **kwargs)
        flows.append(self)

    monkeypatch.setattr(main.VectorStore, "__init__", init)
    monkeypatch.setattr(main.GenerateFlow, "__init__", build)
    app = App(tmp_path)
    assert app.change(llm_keep_alive="-1").json()["llm_keep_alive"] == -1
    clients = [flows[-1].llm, flows[-1].rewrite_llm, app.agent.llm, made[-1]]
    assert [client.keep_alive for client in clients] == [-1] * 4


def test_file_tools_leave_and_come_back_without_a_restart(app: App) -> None:
    everything = {"search_knowledge_base", "list_runs", "read_text_file"}
    assert app.tool_names() == everything
    app.change(enable_filesystem_tools=False)
    # A task that started before the change cannot use them either.
    assert app.tools.call("read_text_file", {"path": "a.md"}).output.startswith("Unknown tool")
    assert app.tool_names() == everything - {"read_text_file"}
    app.change(enable_filesystem_tools=True)
    assert app.tools.call("read_text_file", {"path": "a.md"}).output == "read_text_file ran"


def test_no_paper_is_downloaded_when_downloads_are_off(app: App) -> None:
    app.change(enable_downloads=False)
    refused = app.client.post("/sources/fetch", json={"identifier": "2501.10868"})
    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "Downloads are turned off in Settings.",
    )
    assert app.client.get("/sources").json() == []
    app.change(enable_downloads=True)
    assert app.client.post("/sources/fetch", json={"identifier": "1"}).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"answer_length": "verbose"},
        {"answer_length": None},
        {"llm_keep_alive": "soon"},
        {"llm_keep_alive": None},
        {"llm_keep_alive": 10**12},
        {"facts_check_enabled": "perhaps"},
        {"enable_downloads": None},
        {"data_dir": "/"},
        {"generation_model": "x"},
        {"answer_length": "concise", "llm_keep_alive": ""},
    ],
)
def test_a_wrong_value_changes_nothing(app: App, change: dict) -> None:
    assert app.change(**change).status_code == 422
    assert app.read() == DEFAULTS
    assert not app.file.exists()


@pytest.mark.parametrize("text", ["", "{", "[1]", "null", '"x"', "\xff"])
def test_a_broken_file_does_not_stop_rca(app: App, tmp_path: Path, text: str, caplog) -> None:
    app.file.write_bytes(text.encode("latin-1"))
    with caplog.at_level(logging.WARNING):
        again = App(tmp_path)
    assert again.read() == DEFAULTS
    assert "settings.json" in caplog.text
    assert again.change(answer_length="concise").status_code == 200
    assert json.loads(app.file.read_text()) == {"answer_length": "concise"}


def test_a_change_does_not_write_over_a_file_with_a_slip_in_it(app: App) -> None:
    text = '{"answer_length": "concise", "generation_model": "mine:4b",}'
    app.file.write_text(text)
    assert app.client.patch("/settings", json={"enable_downloads": False}).status_code == 200
    assert json.loads(app.file.read_text()) == {"enable_downloads": False}
    assert (app.file.parent / "settings.unreadable.json").read_text() == text


def test_of_two_models_picked_at_once_the_one_kept_answers(app: App, monkeypatch) -> None:
    first_is_loading = threading.Event()

    def build(_cfg, name: str) -> SimpleNamespace:
        if name == "slow:4b":
            first_is_loading.set()
            time.sleep(0.3)
        return SimpleNamespace(model=name)

    monkeypatch.setattr(main, "build_llm_for_model", build)
    monkeypatch.setattr(main, "tool_capability", lambda *_: True)
    with ThreadPoolExecutor(2) as pool:
        pool.submit(app.client.post, "/agent/models/select", json={"model": "slow:4b"})
        assert first_is_loading.wait(10)  # not a pause: on a busy machine it could come second
        pool.submit(app.client.post, "/agent/models/select", json={"model": "fast:4b"})
    kept = json.loads(app.file.read_text())["agent_model"]
    assert (kept, app.agent.llm.model) == ("fast:4b", "fast:4b")


def test_changes_sent_at_once_are_all_kept(app: App, monkeypatch) -> None:
    read = SavedSettings._read

    def slowly(saved: SavedSettings) -> dict | None:
        found = read(saved)
        time.sleep(0.05)
        return found

    monkeypatch.setattr(SavedSettings, "_read", slowly)
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda item: app.change(**dict([item])), CHANGED.items()))
    assert json.loads(app.file.read_text()) == CHANGED


def test_a_wrong_or_unknown_saved_value_is_skipped_and_the_others_used(
    app: App, tmp_path: Path
) -> None:
    app.file.write_text(
        json.dumps(
            {
                "answer_length": "epic",
                "llm_keep_alive": "5m",
                "generation_model": "",
                "filesystem_root": "/",
                "later_version": 1,
            }
        )
    )
    again = App(tmp_path)
    assert again.read() == DEFAULTS | {"llm_keep_alive": "5m"}
    assert again.settings.generation_model == "start:4b"
    assert again.settings.filesystem_root == tmp_path


def test_what_could_not_be_saved_is_not_used(app: App, monkeypatch) -> None:
    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr("rca.config.saved.os.replace", full)
    client = TestClient(app.client.app, raise_server_exceptions=False)
    answer = client.patch("/settings", json={"answer_length": "concise"})
    assert answer.status_code == 500
    assert "could not be saved" in answer.json()["detail"]
    assert app.read() == DEFAULTS
    assert not list(app.file.parent.glob("settings*"))
