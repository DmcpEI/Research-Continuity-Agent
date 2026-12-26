"""Asking only in chosen papers (step 64), over real stores: no passage from outside, ever."""

import random
from pathlib import Path

import pytest

from rca.config.settings import Settings
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.flows.generate_flow import GenerateFlow
from rca.flows.retrieve_flow import RetrievalBundle, RetrieveFlow, _source_of
from rca.llm.client import ChatResponse, LLMClient
from rca.store.graph_store import GraphStore
from rca.store.vector_store import VectorStore

NAMES = ["AutoBag", "SayPlan", "JamPacker", "GraspNet", "MoMa-LLM", "ViLaIn"]
QUESTIONS = [
    "How do robots pack boxes?",
    "What does the AutoBag paper report about packing?",
    'In the paper "SayPlan packs boxes": what success rate do they reach?',
    "How does JamPacker differ from GraspNet?",
    "Which references do they cite?",
    "V4+DMA",
    '"',
]


def _id(name: str) -> str:
    return f"src:pdf/{name.lower()}"


class _ScoreByLength:
    """Stands in for the reranker: any order will do."""

    def rerank(self, query, hits, top_k=None):
        scored = [
            h.model_copy(update={"metadata": h.metadata | {"rerank_score": 0.1}}) for h in hits
        ]
        return sorted(scored, key=lambda h: len(h.text))[:top_k]


class Model(LLMClient):
    model = "test"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def chat(self, messages, **options):
        self.prompts.append(messages[-1].content)
        return ChatResponse(text="They pack boxes. [[1]]", raw={})

    def embed(self, texts, dimensions=32):
        raise NotImplementedError


@pytest.fixture
def flow(tmp_path: Path) -> RetrieveFlow:
    settings = Settings(
        data_dir=tmp_path, graph_db_path=tmp_path / "graph.sqlite3", vector_dir=tmp_path / "vectors"
    )
    graph = GraphStore(settings.graph_db_path)
    vectors = VectorStore(settings.vector_dir, "test")  # no Ollama here: its JSON store answers
    ids, texts, metadata = [], [], []
    for n, name in enumerate(NAMES):
        source_id = _id(name)
        graph.upsert_node(
            Node(
                id=source_id,
                kind=NodeKind.paper,
                title=f"{name} packs boxes",
                text="Robots pack. " * 40,
            )
        )
        for i in range(4):
            chunk_id = f"chk:pdf/{name.lower()}:{i:04d}"
            # The later papers say it more often, so they win every search over all of them.
            text = f"{name} robots pack boxes. " + "pack boxes robots " * n + f"part {i} of {name}"
            info = {"source_id": source_id, "chunk_index": i}
            graph.upsert_node(
                Node(id=chunk_id, kind=NodeKind.chunk, title=name, text=text, metadata=info)
            )
            graph.upsert_edge(Edge(source=source_id, target=chunk_id, kind=EdgeKind.contains))
            ids.append(chunk_id)
            texts.append(text)
            metadata.append(info)
    vectors.upsert_texts(ids, texts, metadata)
    flow = RetrieveFlow(settings=settings, graph_store=graph, vector_store=vectors)
    flow._reranker = _ScoreByLength()
    return flow


@pytest.mark.parametrize("question", QUESTIONS)
def test_no_passage_comes_from_outside_the_choice(flow, question) -> None:
    pick = random.Random(question)
    for size in (1, 2, 3, 5):
        within = {_id(name) for name in pick.sample(NAMES, size)}
        bundle = flow.retrieve(question, limit=5, within=within)
        assert {_source_of(hit.node_id) for hit in bundle.hits} <= within
        assert {_source_of(edge.source) for edge in bundle.related_edges} <= within


def test_a_store_that_ignores_the_choice_still_leaks_nothing(flow, monkeypatch) -> None:
    query = flow.vector_store.query
    monkeypatch.setattr(
        flow.vector_store, "query", lambda text, limit=5, within=None: query(text, limit)
    )
    for within in ({_id("AutoBag")}, {_id("AutoBag"), _id("SayPlan")}):
        hits = flow.retrieve("How do robots pack boxes?", limit=3, within=within).hits
        assert {_source_of(hit.node_id) for hit in hits} <= within


def test_a_chosen_paper_is_found_although_others_fit_the_question_better(flow) -> None:
    question = "How do robots pack boxes?"
    everywhere = {_source_of(hit.node_id) for hit in flow.retrieve(question, limit=3).hits}
    assert _id("AutoBag") not in everywhere
    chosen = flow.retrieve(question, limit=3, within={_id("AutoBag"), _id("SayPlan")})
    assert len(chosen.hits) == 3


def test_each_of_a_few_chosen_papers_has_a_passage(flow) -> None:
    # "How do they differ?": the best passages can all be of one paper. The others come on top.
    question = "How do robots pack boxes?"
    two = {_id("AutoBag"), _id("ViLaIn")}
    hits = flow.retrieve(question, limit=3, within=two).hits
    assert {_source_of(hit.node_id) for hit in hits} == two
    assert 3 <= len(hits) <= 4
    three = two | {_id("SayPlan")}
    assert {
        _source_of(h.node_id) for h in flow.retrieve(question, limit=3, within=three).hits
    } == three
    # More of them than passages: the best ones, no more.
    many = {_id(name) for name in NAMES}
    assert len(flow.retrieve(question, limit=3, within=many).hits) == 3


def test_a_general_question_reaches_the_model_when_sources_are_chosen(flow) -> None:
    # Its passages score below what tells whether the library holds an answer at all.
    class Weak(_ScoreByLength):
        def rerank(self, query, hits, top_k=None):
            hits = [
                h.model_copy(update={"score": 0.45}) for h in super().rerank(query, hits, top_k)
            ]
            for hit in hits:
                hit.metadata["rerank_score"] = -11.0
            return hits

    flow._reranker = Weak()

    def answer_prompts(**options) -> list[str]:
        model = Model()
        generate = GenerateFlow(settings=flow.settings, retrieve_flow=flow, llm_client=model)
        generate.generate_answer("What are the main ideas on boxes?", **options)
        return [prompt for prompt in model.prompts if "Context:" in prompt]

    assert answer_prompts() == []
    for names in (["AutoBag"], ["AutoBag", "SayPlan"]):
        context, asked = answer_prompts(source_ids=[_id(name) for name in names])[0].split(
            "The question is asked of these sources only: "
        )
        assert all(f"{name} robots pack boxes" in context for name in names)
        assert context.count("robots pack boxes. ") >= 4
        # What "these two" are, in the order they were chosen.
        assert asked.startswith("; ".join(f'"{name} packs boxes"' for name in names) + "\n")
    repeated = answer_prompts(source_ids=[_id("AutoBag")] * 9)[0]
    assert 'these sources only: "AutoBag packs boxes"\n' in repeated
    many = answer_prompts(source_ids=[_id(name) for name in NAMES])[0]
    assert "sources only" not in many  # six titles are no help


def test_a_named_paper_that_is_not_chosen_is_said_to_be_missing(flow) -> None:
    question = "What does the JamPacker paper report?"
    assert flow.retrieve(question, limit=3).missing_papers == []
    chosen = flow.retrieve(question, limit=3, within={_id("AutoBag"), _id("SayPlan")})
    assert chosen.missing_papers == ["the JamPacker paper"]


def test_sources_that_are_no_longer_there_find_nothing(flow) -> None:
    question = "How do robots pack boxes?"
    assert flow.retrieve(question, limit=3, within={"src:pdf/removed"}).hits == []
    assert flow.retrieve(question, limit=3, within=set()).hits == []


def test_a_question_about_one_of_the_chosen_papers_gets_no_other(flow) -> None:
    # Steps 42 and 50: the facts of the other one end up in the answer.
    question = "What does the AutoBag paper report about packing?"
    hits = flow.retrieve(question, limit=3, within={_id("AutoBag"), _id("ViLaIn")}).hits
    assert {_source_of(hit.node_id) for hit in hits} == {_id("AutoBag")}


def test_a_chosen_paper_the_search_does_not_see_still_has_a_passage(flow, monkeypatch) -> None:
    # Its chunks wait in the JSON store after an outage, or share no word with the question.
    query = flow.vector_store.query

    def without_autobag(text, limit=5, within=None):
        return [r for r in query(text, limit, within) if "autobag" not in r.id]

    monkeypatch.setattr(flow.vector_store, "query", without_autobag)
    hits = flow.retrieve("SayPlan compared?", limit=3, within={_id("AutoBag"), _id("SayPlan")}).hits
    assert _id("AutoBag") in {_source_of(hit.node_id) for hit in hits}


def test_removed_and_repeated_ids_do_not_count(flow) -> None:
    class Recording:
        graph_store = flow.graph_store

        def retrieve(self, *args, within=None, **options):
            self.within = within
            return RetrievalBundle(query="q", hits=[], related_edges=[])

    chosen = [_id("SayPlan"), _id("AutoBag")]
    for source_ids, left in (
        ([*chosen, *chosen, "src:pdf/removed"], set(chosen)),
        (["src:pdf/removed"], set()),
    ):
        recording = Recording()
        generate = GenerateFlow(settings=flow.settings, retrieve_flow=recording, llm_client=Model())
        result = generate.generate_answer("How do they differ?", source_ids=source_ids)
        assert recording.within == left
        assert result.outcome == "not_found"
