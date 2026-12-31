"""Runs of the library in Ask, in Tasks and over MCP (step 68)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rca.agent.loop import AgentLoop
from rca.agent.tools import ToolRegistry
from rca.api.main import create_app
from rca.config.settings import Settings
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.flows.generate_flow import GenerateFlow
from rca.flows.retrieve_flow import RetrievalBundle, RetrievalHit
from rca.llm.client import ChatResponse, ToolChatResponse
from rca.mcp_servers.experiments.server import NO_RUNS, RunTools, make_server
from rca.store.graph_store import GraphStore

BEST = {"kind": "best", "measure": "score", "order": "highest", "where": [], "show": []}


def add_run(store: GraphStore, name: str, **data: object) -> str:
    source, chunk = f"src:experiment/{name.lower()}", f"chk:experiment/{name.lower()}:0000"
    text = json.dumps({"name": name, "status": "complete", **data}, indent=2, sort_keys=True)
    store.upsert_node(Node(id=source, kind=NodeKind.experiment, title=name, text=text[:20]))
    store.upsert_node(Node(id=chunk, kind=NodeKind.chunk, title=name, text=text))
    store.upsert_edge(Edge(source=source, target=chunk, kind=EdgeKind.contains))
    return source


class Model:
    """Gives the filter it was made with, and counts what it is asked."""

    model = "fake"

    def __init__(self, reply: dict | Exception) -> None:
        self.reply, self.filters, self.answers = reply, 0, 0

    def chat_json(self, messages, schema):
        if "kind" not in schema["properties"]:
            return ChatResponse(text="{}", raw={})
        self.filters += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return ChatResponse(text=json.dumps(self.reply), raw={"prompt_eval_count": 7})

    def chat(self, messages):
        self.answers += 1
        return ChatResponse(text="From the text.", raw={})

    def chat_stream(self, messages, on_token):
        return self.chat(messages)


class Search:
    """Finds nothing, and remembers where it was told to look."""

    def __init__(self, store: GraphStore) -> None:
        self.graph_store, self.scopes, self.with_runs = store, [], []
        self.unrelated: list[RetrievalHit] = []  # what it finds, scored too low for an answer

    def retrieve(self, query: str, **chosen) -> RetrievalBundle:
        self.scopes.append(chosen.get("scope"))
        self.with_runs.append(chosen.get("with_runs", True))
        hits = [] if chosen.get("scope") == "notes" else self.unrelated
        return RetrievalBundle(query=query, hits=hits, rerank_max=-20 if hits else None)


@pytest.fixture
def library(tmp_path: Path):
    settings = Settings(
        workspace_root=tmp_path,
        filesystem_root=tmp_path,
        data_dir=tmp_path,
        graph_db_path=tmp_path / "graph.sqlite3",
        vector_dir=tmp_path / "vectors",
        telemetry_log_path=tmp_path / "telemetry.jsonl",
        experiment_db_path=tmp_path / "experiments.sqlite3",
    )
    store = GraphStore(settings.graph_db_path)
    add_run(store, "Falcon", metrics={"score": 0.86, "loss": 0.3})
    add_run(store, "Kite", metrics={"score": 0.94, "loss": 0.5})
    add_run(store, "Heron", metrics={"score": 0.99, "loss": 0.1}, status="failed")

    def start(reply: dict | Exception = BEST):
        model, search = Model(reply), Search(store)
        flow = GenerateFlow(settings=settings, retrieve_flow=search, llm_client=model)
        flow.rewrite_llm = model
        client = TestClient(create_app(settings=settings, graph_store=store, generate_flow=flow))
        return client, model, search

    return settings, store, start


def test_ask_answers_from_the_files_and_the_model_writes_nothing(library) -> None:
    client, model, search = library[2]()
    reply = client.post("/chat", json={"query": "Which of my runs has the best score?"}).json()
    assert reply["answer"].startswith(
        "**Kite** has the highest score, of 2 runs: **0.94** [[chk:experiment/kite:0000]]."
    )
    assert reply["outcome"] == "answered" and reply["runs_query"]["measure"] == "score"
    assert [one["source_id"] for one in reply["citations"]] == [
        "src:experiment/kite",
        "src:experiment/falcon",
    ]
    assert (model.filters, model.answers, search.scopes) == (1, 0, [])
    assert [stage["name"] for stage in reply["trace"]["stages"]] == ["runs"]
    # The passages are the ones that are stored.
    passages = [
        {name: passage[name] for name in ("node_id", "text_sha256")}
        for one in reply["citations"]
        for passage in one["passages"]
    ]
    checked = client.post("/passages/check", json={"passages": passages}).json()["results"]
    assert [one["status"] for one in checked] == ["same", "same"]


@pytest.mark.parametrize("reply", [BEST | {"kind": "something else"}, RuntimeError("no model")])
def test_what_is_not_about_the_runs_is_searched_as_before(library, reply) -> None:
    client, _, search = library[2](reply)
    answer = client.post("/chat", json={"query": "Why did my run fail?"}).json()
    assert answer["runs_query"] is None and len(search.scopes) >= 1


def test_a_question_about_a_papers_run_is_not_answered_with_the_users(library) -> None:
    client, model, search = library[2]()
    search.unrelated = [
        RetrievalHit(node_id="chk:pdf/a:0000", score=0.1, title="a", excerpt="Boxes.")
    ]
    client.post("/chat", json={"query": "What does the best run of the paper report?"})
    # The user's notes on that paper are still looked in.
    assert (model.filters, search.scopes[0]) == (0, None)
    assert "notes" in search.scopes  # again, before the question is refused
    assert not any(search.with_runs)


def test_only_papers_or_chosen_sources_leave_out_the_other_runs(library) -> None:
    client, model, _ = library[2]()
    question = "Which of my runs has the best score?"
    client.post("/chat", json={"query": question, "scope": "papers"})
    assert model.filters == 0
    chosen = {"query": question, "source_ids": ["src:experiment/falcon"]}
    reply = client.post("/chat", json=chosen).json()
    assert "Falcon" in reply["answer"] and "Kite" not in reply["answer"]


def test_a_changed_filter_is_compared_without_the_model(library) -> None:
    client, model, _ = library[2]()
    asked = {"kind": "best", "measure": "loss", "order": "lowest", "unfinished": True}
    reply = client.post("/runs/compare", json={"query": asked}).json()
    assert reply["answer"].startswith("**Heron**") and reply["runs_query"]["unfinished"]
    only = {"query": asked, "source_ids": ["src:experiment/falcon"]}
    assert client.post("/runs/compare", json=only).json()["answer"].startswith("**Falcon**")
    gone = {"query": asked, "source_ids": ["src:experiment/gone"]}
    assert client.post("/runs/compare", json=gone).status_code == 404
    assert client.post("/runs/compare", json={"query": {"kind": "odd"}}).status_code == 422
    unknown = client.post("/runs/compare", json={"query": asked | {"measure": "gone"}}).json()
    assert unknown["outcome"] == "not_found"
    assert model.filters == 0


def test_a_value_has_one_name_whichever_sources_are_chosen(library) -> None:
    """The names to choose from are those of the whole library; among chosen sources "loss" had
    another one, so a changed filter found nothing (step 68a)."""
    _, store, start = library
    add_run(store, "Wren", config={"loss": "mse"}, results={"loss": 0.4})
    client, _, _ = start(BEST | {"measure": "metrics.loss", "order": "lowest"})
    offered = {field["name"] for field in client.get("/runs").json()["fields"]}
    chosen = {"source_ids": ["src:experiment/falcon", "src:experiment/kite"]}
    question = {"query": "Which of my runs has the lowest loss?", **chosen}
    asked = client.post("/chat", json=question).json()
    assert asked["runs_query"]["measure"] == "metrics.loss" and "metrics.loss" in offered
    changed = {"query": asked["runs_query"] | {"order": "highest"}, **chosen}
    reply = client.post("/runs/compare", json=changed).json()
    assert reply["answer"].startswith("**Kite** has the highest metrics.loss, of 2 runs: **0.5**")
    assert "Wren" not in reply["answer"]


def test_a_run_that_was_not_chosen_does_not_part_a_value(library) -> None:
    """Its setting "score" made two of the measured one, so that the worse run was the best."""
    _, store, start = library
    add_run(store, "Old", results={"score": 0.99})
    add_run(store, "Wren", config={"score": "x"}, results={"score": 0.1})
    client, *_ = start()
    chosen = {"source_ids": ["src:experiment/falcon", "src:experiment/old"]}
    query = {"kind": "best", "measure": "score", "order": "highest"}  # as kept before Wren
    reply = client.post("/runs/compare", json={"query": query, **chosen}).json()
    assert reply["answer"].startswith("**Old** has the highest metrics.score, of 2 runs: **0.99**")


def test_a_count_and_half_an_emoji(library) -> None:
    client, *_ = library[2]()
    asked = {"kind": "count", "measure": "score"}
    reply = client.post("/runs/compare", json={"query": asked}).json()
    assert reply["answer"].startswith("**3 runs**") and "(failed)" in reply["answer"]
    assert reply["runs_query"]["measure"] is None
    odd = {"where": [{"field": "status", "value": "\ud83d"}]}
    body = json.dumps({"query": odd})
    sent = client.post("/runs/compare", content=body, headers={"content-type": "application/json"})
    assert sent.status_code == 200


def test_runs_are_read_once_until_one_changes(library, monkeypatch) -> None:
    _, store, start = library
    client, *_ = start()
    read = []
    passages = store.experiment_passages
    monkeypatch.setattr(store, "experiment_passages", lambda: read.append(1) or passages())
    for _ in range(3):
        client.post("/chat", json={"query": "What is a bin?"})
    assert len(read) == 1
    add_run(store, "Owl", metrics={"score": 1})
    reply = client.post("/chat", json={"query": "Which of my runs has the best score?"}).json()
    assert reply["answer"].startswith("**Owl**") and len(read) == 2


def test_a_file_that_is_read_again_is_compared_as_it_is_now(library) -> None:
    _, store, start = library
    client, *_ = start()
    query = {"query": "Which of my runs has the best score?"}
    assert client.post("/chat", json=query).json()["answer"].startswith("**Kite**")
    source = add_run(store, "Falcon", metrics={"score": 0.98})
    again = {"id": source, "kind": NodeKind.experiment, "title": "Falcon", "text": ""}
    store.upsert_node(Node(**again, metadata={"revision": 2}))  # as the ingest does
    assert client.post("/chat", json=query).json()["answer"].startswith("**Falcon**")


def test_the_values_to_choose_from(library) -> None:
    client, *_ = library[2]()
    reply = client.get("/runs").json()
    assert {one["name"] for one in reply["runs"]} == {"Falcon", "Kite", "Heron"}
    fields = {one["name"]: one for one in reply["fields"]}
    assert fields["score"]["is_measure"] and not fields["status"]["is_measure"]
    assert set(fields["status"]["values"]) == {"complete", "failed"}


def test_a_library_without_runs(tmp_path: Path) -> None:
    client = TestClient(create_app(graph_store=GraphStore(tmp_path / "empty.sqlite3")))
    assert client.get("/runs").json() == {"runs": [], "fields": []}
    asked = {"query": {"kind": "best", "measure": "score"}}
    assert client.post("/runs/compare", json=asked).status_code == 404


def test_the_tools_read_the_library_and_change_nothing(library) -> None:
    settings, store, _ = library
    before = settings.graph_db_path.read_bytes()
    tools = RunTools(settings.graph_db_path)
    listed = tools.list_runs()
    assert "Kite | complete | no date | [[chk:experiment/kite:0000]]" in listed
    assert "score" in listed and "Heron | failed" in listed
    for name in ("Heron", "heron", "src:experiment/heron", "[[chk:experiment/heron:0000]]"):
        assert "0.99" in tools.get_run(name)
    with pytest.raises(ValueError, match="no run named 'Owl'.*Falcon"):
        tools.get_run("Owl")
    assert settings.graph_db_path.read_bytes() == before
    add_run(store, "Owl", metrics={"score": 1})  # added while the server runs
    assert "Owl" in tools.get_run("Owl")


def test_tools_without_a_library_make_no_file(tmp_path: Path) -> None:
    tools = RunTools(tmp_path / "none.sqlite3")
    assert tools.list_runs() == NO_RUNS and tools.get_run("A") == NO_RUNS
    assert make_server(tmp_path / "none.sqlite3") and not list(tmp_path.iterdir())


class NoServers:
    def list_tools(self, server_name: str) -> list:
        return []

    def close(self) -> None:
        return None


class Agent(Model):
    """Calls one tool, then answers with what it was told."""

    def __init__(self, reply: dict, call: tuple[str, dict], answer: str) -> None:
        super().__init__(reply)
        self.call, self.answer, self.tools, self.read = call, answer, [], ""

    def chat_with_tools(self, messages, tools):
        self.tools = [tool["function"]["name"] for tool in tools]
        if messages[-1]["role"] == "tool":
            self.read = messages[-1]["content"]
            return ToolChatResponse(text=self.answer, tool_calls=[], raw={})
        name, arguments = self.call
        call = {"function": {"name": name, "arguments": arguments}}
        return ToolChatResponse(text="", tool_calls=[call], raw={})


def test_tasks_compares_the_same_runs_and_cites_them(library) -> None:
    settings, store, _ = library
    asked = ("compare_runs", {"question": "Which run has the best score?"})
    model = Agent(BEST, asked, "It is **Kite**, with 0.94.")
    registry = ToolRegistry(
        settings, mcp_manager=NoServers(), retrieve_flow=Search(store), llm=lambda: model
    )
    result = AgentLoop(settings, registry=registry, llm_client=model).run("Which run is best?")
    assert "compare_runs" in model.tools
    assert model.read.startswith("**Kite** has the highest score, of 2 runs: **0.94** [[chk:")
    assert result.answer == "It is **Kite** [[chk:experiment/kite:0000]], with 0.94."


def test_a_locked_library_does_not_stop_a_task(library, monkeypatch) -> None:
    settings, store, _ = library
    model = Agent(BEST, ("compare_runs", {"question": "best?"}), "Attention weighs words.")
    registry = ToolRegistry(
        settings, mcp_manager=NoServers(), retrieve_flow=Search(store), llm=lambda: model
    )

    def locked() -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "experiment_versions", locked)
    result = AgentLoop(settings, registry=registry, llm_client=model).run("What is attention?")
    assert result.answer == "Attention weighs words."
    assert registry.cite_runs("Kite is best.") == "Kite is best."


def test_tasks_has_nothing_to_compare_without_runs(library, tmp_path: Path) -> None:
    store = GraphStore(tmp_path / "empty.sqlite3")
    registry = ToolRegistry(
        library[0], mcp_manager=NoServers(), retrieve_flow=Search(store), llm=lambda: Model(BEST)
    )
    names = [tool["function"]["name"] for tool in registry.ollama_tool_definitions()]
    assert names == ["search_knowledge_base"]
