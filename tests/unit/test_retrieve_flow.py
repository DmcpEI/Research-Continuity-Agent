from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from rca.config.settings import Settings
from rca.contracts.nodes import Edge, EdgeKind, Node, NodeKind
from rca.contracts.trace import QueryTrace
from rca.flows.retrieve_flow import RetrievalHit, RetrieveFlow, missing_papers
from rca.store.vector_store import VectorQueryResult


def test_lexical_score_rewards_title_substrings_over_generic_text_overlap() -> None:
    flow = object.__new__(RetrieveFlow)
    query = "What are the two main components of JamPacker and what problem does each solve?"
    query_tokens = flow._tokenize(query)

    jampacker_score = flow._lexical_score(
        query_tokens,
        "Jampacker_An_Efficient_and_Reliable_Robotic_Bin_Packing_System_for_Cuboid_Objects",
        "This paper studies the bin packing problem and explains how each module solves reliability issues.",
    )
    generic_score = flow._lexical_score(
        query_tokens,
        "Comprehensive_Review_of_Robotized_Freight_Packing",
        "This survey covers components, main problem formulations, and how each solver addresses them in packing.",
    )

    assert jampacker_score > generic_score


def test_lexical_score_does_not_match_partial_title_words() -> None:
    flow = object.__new__(RetrieveFlow)
    query_tokens = {"mode"}

    score = flow._lexical_score(
        query_tokens,
        "Vision_Language_Models_A_Survey",
        "",
    )

    assert score == 0.0


def test_lexical_score_does_not_match_partial_text_words() -> None:
    flow = object.__new__(RetrieveFlow)
    query_tokens = {"jampack"}

    score = flow._lexical_score(
        query_tokens,
        "",
        "This review mentions Jampacker systems in passing.",
    )

    assert score == 0.0


def test_expand_to_sources_only_promotes_contains_edges() -> None:
    class StubGraphStore:
        def list_edges(self, node_id: str) -> list[Edge]:
            assert node_id == "chk:pdf/demo:0000"
            return [
                Edge(source="src:pdf/wrong-parent", target=node_id, kind=EdgeKind.references),
                Edge(source="src:pdf/right-parent", target=node_id, kind=EdgeKind.contains),
            ]

        def get_node(self, node_id: str) -> Node | None:
            return Node(
                id=node_id,
                kind=NodeKind.paper,
                title=f"title for {node_id}",
                text="source excerpt",
            )

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()

    expanded = flow._expand_to_sources(
        [
            RetrievalHit(
                node_id="chk:pdf/demo:0000",
                score=0.8,
                title="chunk title",
                excerpt="chunk excerpt",
            )
        ]
    )

    assert [hit.node_id for hit in expanded] == ["src:pdf/right-parent"]


def test_retrieve_populates_trace_stages_provenance_and_latency() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            time.sleep(0.001)
            return [
                VectorQueryResult(
                    id="chk:pdf/demo:0000",
                    score=0.91,
                    document="A chunk about JamPacker components.",
                    metadata={"source_id": "src:pdf/demo"},
                )
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            time.sleep(0.001)
            return [
                Node(
                    id="src:pdf/lexical-only",
                    kind=NodeKind.paper,
                    title="Lexical Only Source",
                    text="Lexical terms appear here.",
                )
            ]

        def get_node(self, node_id: str) -> Node | None:
            nodes = {
                "chk:pdf/demo:0000": Node(
                    id="chk:pdf/demo:0000",
                    kind=NodeKind.chunk,
                    title="JamPacker Chunk #1",
                    text="A chunk about JamPacker components.",
                    metadata={"source_id": "src:pdf/demo"},
                ),
                "src:pdf/demo": Node(
                    id="src:pdf/demo",
                    kind=NodeKind.paper,
                    title="JamPacker Source",
                    text="Source preview",
                ),
                "src:pdf/lexical-only": Node(
                    id="src:pdf/lexical-only",
                    kind=NodeKind.paper,
                    title="Lexical Only Source",
                    text="Lexical terms appear here.",
                ),
            }
            return nodes.get(node_id)

        def list_edges(self, node_id: str) -> list[Edge]:
            if node_id == "chk:pdf/demo:0000":
                return [
                    Edge(
                        source="src:pdf/demo",
                        target="chk:pdf/demo:0000",
                        kind=EdgeKind.contains,
                    )
                ]
            return []

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()
    trace = QueryTrace(query="JamPacker components")

    bundle = flow.retrieve("JamPacker components", limit=5, trace=trace)

    stage_names = [stage.name for stage in trace.stages]

    assert bundle.trace is trace
    assert stage_names == ["vector_search", "graph_search", "score_merge", "expand_sources"]
    assert all(stage.duration_ms > 0.0 for stage in trace.stages)
    assert trace.total_latency_ms > 0.0
    assert [item.stage for item in trace.provenance] == ["vector", "lexical", "expansion"]


def test_lexical_only_hits_do_not_push_strong_vector_hits_out_of_top_k() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(
                    id="chk:pdf/wrong-a:0000", score=0.66, document="wrong a", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/wrong-b:0000", score=0.64, document="wrong b", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/wrong-c:0000", score=0.63, document="wrong c", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/wrong-d:0000", score=0.62, document="wrong d", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/correct:0000", score=0.61, document="correct", metadata={}
                ),
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return [
                Node(
                    id="chk:pdf/lexical-only:0000",
                    kind=NodeKind.chunk,
                    title="Generic scene error node",
                    text="dangerous attribute error observed scene",
                )
            ]

        def get_node(self, node_id: str) -> Node | None:
            return Node(
                id=node_id,
                kind=NodeKind.chunk,
                title=f"title for {node_id}",
                text="chunk text",
                metadata={"source_id": node_id.replace("chk:", "src:").rsplit(":", 1)[0]},
            )

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()

    bundle = flow.retrieve(
        "What is the most dangerous attribute error observed in the scene?",
        limit=5,
    )

    top_ids = [hit.node_id for hit in bundle.hits[:5]]

    assert "chk:pdf/correct:0000" in top_ids
    assert "chk:pdf/lexical-only:0000" not in top_ids


def test_salient_lexical_only_hits_can_still_enter_top_k() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(
                    id="chk:pdf/wrong-a:0000", score=0.66, document="wrong a", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/wrong-b:0000", score=0.64, document="wrong b", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/wrong-c:0000", score=0.63, document="wrong c", metadata={}
                ),
                VectorQueryResult(
                    id="chk:pdf/wrong-d:0000", score=0.62, document="wrong d", metadata={}
                ),
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return [
                Node(
                    id="chk:pdf/lexical-only-generic:0000",
                    kind=NodeKind.chunk,
                    title="Generic scene error node",
                    text="components problem scene",
                ),
                Node(
                    id="chk:pdf/lexical-only-salient:0000",
                    kind=NodeKind.chunk,
                    title="JamPacker system chunk",
                    text="problem details",
                ),
            ]

        def get_node(self, node_id: str) -> Node | None:
            return Node(
                id=node_id,
                kind=NodeKind.chunk,
                title=f"title for {node_id}",
                text="chunk text",
                metadata={"source_id": node_id.replace("chk:", "src:").rsplit(":", 1)[0]},
            )

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()

    bundle = flow.retrieve(
        "What are the two main components of JamPacker and what problem does each solve?",
        limit=5,
    )

    top_ids = [hit.node_id for hit in bundle.hits[:5]]

    assert "chk:pdf/lexical-only-salient:0000" in top_ids
    assert "chk:pdf/lexical-only-generic:0000" not in top_ids


def test_retrieve_uses_reranker_and_records_stage() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(id="chk:pdf/a:0000", score=0.91, document="alpha", metadata={}),
                VectorQueryResult(id="chk:pdf/b:0000", score=0.89, document="beta", metadata={}),
                VectorQueryResult(id="chk:pdf/c:0000", score=0.87, document="gamma", metadata={}),
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return []

        def get_node(self, node_id: str) -> Node | None:
            return Node(
                id=node_id,
                kind=NodeKind.chunk,
                title=f"title for {node_id}",
                text=f"text for {node_id}",
                metadata={},
            )

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    class StubReranker:
        def rerank(
            self, query: str, hits: list[RetrievalHit], top_k: int | None = None
        ) -> list[RetrievalHit]:
            ordered = sorted(hits, key=lambda hit: hit.node_id, reverse=True)
            keep = len(ordered) if top_k is None else top_k
            return ordered[:keep]

    flow = object.__new__(RetrieveFlow)
    flow.settings = SimpleNamespace(retrieval_fetch_limit=20, reranker_top_k=5)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()
    flow._reranker = StubReranker()
    trace = QueryTrace(query="demo query")

    bundle = flow.retrieve("demo query", limit=2, trace=trace)

    assert [hit.node_id for hit in bundle.hits] == ["chk:pdf/c:0000", "chk:pdf/b:0000"]
    assert "cross_encoder_rerank" in [stage.name for stage in trace.stages]


def _hit(node_id: str, score: float = 0.5) -> RetrievalHit:
    return RetrievalHit(node_id=node_id, score=score, title=node_id, excerpt="", metadata={})


def test_reserve_new_source_keeps_head_and_reserves_last_slot_for_unseen_source() -> None:
    from rca.flows.retrieve_flow import reserve_new_source

    a = [_hit(f"chk:pdf/a:000{i}") for i in range(5)]
    b = _hit("chk:pdf/b:0000")
    src_a = _hit("src:pdf/a")

    ids = lambda hits: [h.node_id for h in hits]  # noqa: E731
    # one source fills the head: last slot goes to the best-ranked new source
    assert ids(reserve_new_source([*a, b], 5)) == ids([*a[:4], b])
    # a source node of a seen paper counts as the same source
    assert ids(reserve_new_source([*a[:4], src_a, b], 5)) == ids([*a[:4], b])
    # slot n already holds a new source, or no new source anywhere: plain truncation
    assert ids(reserve_new_source([a[0], b, *a[1:]], 5)) == ids([a[0], b, *a[1:4]])
    assert ids(reserve_new_source(a, 5)) == ids(a)
    # head already has two papers but slot n repeats one: still reserved for a third
    c = _hit("chk:pdf/c:0000")
    assert ids(reserve_new_source([a[0], b, a[1], a[2], a[3], c], 5)) == ids(
        [a[0], b, a[1], a[2], c]
    )
    # edge sizes
    assert ids(reserve_new_source([*a, b], 1)) == ids(a[:1])
    assert reserve_new_source([], 5) == []
    assert ids(reserve_new_source(a[:3], 5)) == ids(a[:3])


def test_retrieve_reserves_last_slot_for_new_source_after_rerank() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            ids = [f"chk:pdf/a:000{i}" for i in range(5)] + ["chk:pdf/b:0000"]
            return [
                VectorQueryResult(id=node_id, score=0.9 - 0.01 * rank, document="x", metadata={})
                for rank, node_id in enumerate(ids)
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return []

        def get_node(self, node_id: str) -> Node | None:
            # Every vector hit is a passage in the library (retrieval reads hits from the graph).
            return Node(id=node_id, kind=NodeKind.chunk, title=node_id, text=f"text of {node_id}")

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    class ScoreOrderReranker:
        def rerank(self, query, hits, top_k=None):
            ordered = sorted(hits, key=lambda hit: hit.score, reverse=True)
            return ordered if top_k is None else ordered[:top_k]

    def run(reserve: bool) -> list[str]:
        flow = object.__new__(RetrieveFlow)
        flow.settings = SimpleNamespace(
            retrieval_fetch_limit=20, reranker_top_k=10, retrieval_reserve_new_source=reserve
        )
        flow.graph_store = StubGraphStore()
        flow.vector_store = StubVectorStore()
        flow._reranker = ScoreOrderReranker()
        return [hit.node_id for hit in flow.retrieve("demo", limit=5).hits]

    assert run(reserve=True) == [f"chk:pdf/a:000{i}" for i in range(4)] + ["chk:pdf/b:0000"]
    assert run(reserve=False) == [f"chk:pdf/a:000{i}" for i in range(5)]


def test_reserve_new_source_skips_candidates_at_or_below_the_rerank_floor() -> None:
    from rca.flows.retrieve_flow import reserve_new_source

    def scored(node_id: str, rerank: float | None) -> RetrievalHit:
        metadata = {} if rerank is None else {"rerank_score": rerank}
        return RetrievalHit(
            node_id=node_id, score=0.5, title=node_id, excerpt="", metadata=metadata
        )

    head = [scored(f"chk:pdf/a:000{i}", 3.0) for i in range(5)]
    weak_b = scored("chk:pdf/b:0000", -7.0)
    floor_c = scored("chk:pdf/c:0000", -6.0)
    ok_d = scored("chk:pdf/d:0000", -4.3)
    unscored_e = scored("chk:pdf/e:0000", None)

    ids = lambda hits: [h.node_id for h in hits]  # noqa: E731
    # weak and exactly-at-floor candidates are skipped; the next one above the floor wins
    assert ids(reserve_new_source([*head, weak_b, floor_c, ok_d], 5, min_rerank_score=-6.0)) == ids(
        [*head[:4], ok_d]
    )
    # nothing above the floor: plain truncation keeps the same-paper chunk
    assert ids(reserve_new_source([*head, weak_b, floor_c], 5, min_rerank_score=-6.0)) == ids(head)
    # no floor configured: best-ranked new source regardless of score
    assert ids(reserve_new_source([*head, weak_b, ok_d], 5)) == ids([*head[:4], weak_b])
    # hits without a rerank score (reranker off) are not filtered by the floor
    assert ids(reserve_new_source([*head, unscored_e], 5, min_rerank_score=-6.0)) == ids(
        [*head[:4], unscored_e]
    )


def test_retrieve_applies_configured_reserve_floor() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            ids = [f"chk:pdf/a:000{i}" for i in range(5)] + ["chk:pdf/b:0000"]
            return [
                VectorQueryResult(id=node_id, score=0.9 - 0.01 * rank, document="x", metadata={})
                for rank, node_id in enumerate(ids)
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return []

        def get_node(self, node_id: str) -> Node | None:
            # Every vector hit is a passage in the library (retrieval reads hits from the graph).
            return Node(id=node_id, kind=NodeKind.chunk, title=node_id, text=f"text of {node_id}")

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    class ScoringReranker:
        """Paper a scores high, paper b scores b_score."""

        b_score = -7.0

        def rerank(self, query, hits, top_k=None):
            scored = [
                hit.model_copy(
                    update={
                        "metadata": {
                            "rerank_score": ScoringReranker.b_score if "/b:" in hit.node_id else 3.0
                        }
                    }
                )
                for hit in hits
            ]
            ordered = sorted(scored, key=lambda hit: hit.metadata["rerank_score"], reverse=True)
            return ordered if top_k is None else ordered[:top_k]

    def run(
        floor: float | None, reranker_input: str = "excerpt", b_score: float = -7.0
    ) -> list[str]:
        ScoringReranker.b_score = b_score
        flow = object.__new__(RetrieveFlow)
        flow.settings = SimpleNamespace(
            retrieval_fetch_limit=20,
            reranker_top_k=10,
            retrieval_reserve_new_source=True,
            retrieval_reserve_min_rerank_score=floor,
            reranker_input=reranker_input,
        )
        flow.graph_store = StubGraphStore()
        flow.vector_store = StubVectorStore()
        flow._reranker = ScoringReranker()
        return [hit.node_id for hit in flow.retrieve("demo", limit=5).hits]

    only_a = [f"chk:pdf/a:000{i}" for i in range(5)]
    with_b = [f"chk:pdf/a:000{i}" for i in range(4)] + ["chk:pdf/b:0000"]
    assert run(-6.0) == only_a
    assert run(-8.0) == with_b
    # Step 36: with no floor set, it follows what the reranker reads (window scores run higher).
    assert run(None, "excerpt", b_score=-3.0) == with_b
    assert run(None, "window", b_score=-3.0) == only_a
    assert run(None, "window", b_score=-1.0) == with_b


def test_hits_carry_full_node_text_while_excerpt_stays_short() -> None:
    long_chunk = "JamPacker components. " + "x" * 300 + " The answer sits past the cut."
    long_paper = "JamPacker paper preview. " + "y" * 300 + " Paper tail."
    long_lexical = "Lexical terms appear here. " + "z" * 300 + " Lexical tail."

    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(
                    id="chk:pdf/demo:0000",
                    score=0.91,
                    document=long_chunk,
                    metadata={"source_id": "src:pdf/demo"},
                )
            ]

    class StubGraphStore:
        nodes = {
            "chk:pdf/demo:0000": Node(
                id="chk:pdf/demo:0000", kind=NodeKind.chunk, title="Chunk", text=long_chunk
            ),
            "src:pdf/demo": Node(
                id="src:pdf/demo", kind=NodeKind.paper, title="Paper", text=long_paper
            ),
            "src:pdf/lexical": Node(
                id="src:pdf/lexical", kind=NodeKind.paper, title="Lexical", text=long_lexical
            ),
        }

        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return [self.nodes["src:pdf/lexical"]]

        def get_node(self, node_id: str) -> Node | None:
            return self.nodes.get(node_id)

        def list_edges(self, node_id: str) -> list[Edge]:
            if node_id == "chk:pdf/demo:0000":
                return [Edge(source="src:pdf/demo", target=node_id, kind=EdgeKind.contains)]
            return []

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()

    bundle = flow.retrieve("JamPacker components", limit=5)

    by_id = {hit.node_id: hit for hit in bundle.hits}
    expected = {  # vector hit, lexical hit, and the expanded parent paper
        "chk:pdf/demo:0000": long_chunk,
        "src:pdf/lexical": long_lexical,
        "src:pdf/demo": long_paper,
    }
    assert set(expected) <= set(by_id)
    for node_id, full_text in expected.items():
        assert by_id[node_id].text == full_text
        assert by_id[node_id].excerpt == full_text[:240]


def test_rows_without_their_header_get_its_names_from_the_passage_before() -> None:
    # Step 43: the row reached the model, the names of its columns did not.
    header = "Method PSNR SSIM LPIPS"
    rows = [f"Model{name} 2{i}.10 0.8{i} 0.1{i}" for i, name in enumerate("ABCDEF")]
    texts = [
        "An older table.\nModel Accuracy Recall F1\n" + "\n".join(rows),
        "We compare on three scenes.\n" + "\n".join([header, *rows[:3]]),
        "\n".join(rows[3:]),
    ]
    nodes = {
        f"chk:pdf/demo:000{i}": Node(
            id=f"chk:pdf/demo:000{i}", kind=NodeKind.chunk, title="Demo", text=text
        )
        for i, text in enumerate(texts)
    }

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return list(nodes.values())

        def get_node(self, node_id: str) -> Node | None:
            return nodes.get(node_id)

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return []

    flow = object.__new__(RetrieveFlow)
    flow.graph_store, flow.vector_store = StubGraphStore(), StubVectorStore()

    by_id = {hit.node_id: hit for hit in flow.retrieve("PSNR of ModelE", limit=5).hits}

    first, second = by_id["chk:pdf/demo:0001"], by_id["chk:pdf/demo:0002"]
    assert "\nModelA: PSNR = 20.10" in first.shown_text()  # its header is above it (step 44)
    assert by_id["chk:pdf/demo:0000"].text == texts[0] and first.text == texts[1]
    assert second.text == texts[2]  # what the library stores, not what is shown
    assert second.shown_text().split("\n")[1] == "ModelE: PSNR = 24.10, SSIM = 0.84, LPIPS = 0.14"


def test_the_passages_before_are_read_nearest_first_until_one_is_missing() -> None:
    texts = {f"chk:pdf/demo:{i:04d}": f"passage {i}" for i in (0, 1, 3, 4, 5)}

    class StubGraphStore:
        def get_node(self, node_id: str) -> Node | None:
            text = texts.get(node_id)
            return text and Node(id=node_id, kind=NodeKind.chunk, title="Demo", text=text)

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()

    assert list(flow._passages_before("chk:pdf/demo:0001")) == ["passage 0"]
    assert list(flow._passages_before("chk:pdf/demo:0005")) == ["passage 4", "passage 3"]
    for first_or_no_passage in ("chk:pdf/demo:0000", "src:pdf/demo", "dec:2026-01-01-pick", ""):
        assert list(flow._passages_before(first_or_no_passage)) == []


def test_a_reranker_failure_is_reported_on_the_bundle() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query_text: str, limit: int = 5) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(id="chk:pdf/a:0000", score=0.9, document="alpha", metadata={})
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return []

        def get_node(self, node_id: str) -> Node | None:
            return Node(id=node_id, kind=NodeKind.chunk, title=node_id, text="alpha", metadata={})

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    class BrokenReranker:
        def rerank(self, query, hits, top_k=None):
            raise RuntimeError("model not loaded")

    flow = object.__new__(RetrieveFlow)
    flow.settings = SimpleNamespace(retrieval_fetch_limit=20, reranker_top_k=5)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()
    flow._reranker = BrokenReranker()

    bundle = flow.retrieve("alpha", limit=3, trace=QueryTrace(query="alpha"))
    assert bundle.hits  # still answers, unranked
    assert bundle.rerank_error == "RuntimeError: model not loaded"


def _store_with_opening_twice():
    """A paper whose src: node repeats chunk 0's text, as ingest writes it."""
    opening = "Paper Title. Authors. Abstract about the method."
    nodes = {
        "src:pdf/a": Node(id="src:pdf/a", kind=NodeKind.paper, title="A", text=opening),
        "chk:pdf/a:0000": Node(
            id="chk:pdf/a:0000", kind=NodeKind.chunk, title="A #1", text=opening
        ),
        "chk:pdf/a:0004": Node(
            id="chk:pdf/a:0004", kind=NodeKind.chunk, title="A #5", text="The results section."
        ),
    }

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return []

        def get_node(self, node_id: str) -> Node | None:
            return nodes.get(node_id)

        def list_edges(self, node_id: str) -> list[Edge]:
            if node_id.startswith("chk:"):
                return [Edge(source="src:pdf/a", target=node_id, kind=EdgeKind.contains)]
            return []

    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(
                    id="chk:pdf/a:0004", score=0.9, document="The results section.", metadata={}
                )
            ]

    return StubGraphStore(), StubVectorStore()


def _flow(skip: bool | None):
    flow = object.__new__(RetrieveFlow)
    flow.settings = SimpleNamespace(retrieval_fetch_limit=20, reranker_top_k=10)
    if skip is not None:
        flow.settings.retrieval_skip_duplicate_source = skip
    flow.graph_store, flow.vector_store = _store_with_opening_twice()
    flow._reranker = None
    return flow


def test_a_source_node_repeating_its_first_chunk_is_left_out_when_asked() -> None:
    assert [h.node_id for h in _flow(skip=True).retrieve("results", limit=5).hits] == [
        "chk:pdf/a:0004"
    ]
    # Default (and settings objects without the field): unchanged behaviour.
    assert "src:pdf/a" in [h.node_id for h in _flow(skip=False).retrieve("results", limit=5).hits]
    assert "src:pdf/a" in [h.node_id for h in _flow(skip=None).retrieve("results", limit=5).hits]


def test_a_source_node_with_its_own_text_is_kept() -> None:
    flow = _flow(skip=True)
    original_get = flow.graph_store.get_node

    def get_node(node_id):
        node = original_get(node_id)
        if node_id == "src:pdf/a":
            return node.model_copy(update={"text": "A summary written separately."})
        return node

    flow.graph_store.get_node = get_node

    assert "src:pdf/a" in [h.node_id for h in flow.retrieve("results", limit=5).hits]


def test_retrieve_flow_builds_the_reranker_with_the_configured_input(tmp_path) -> None:
    from rca.config.settings import Settings

    def settings(**extra):
        return Settings(
            data_dir=tmp_path,
            graph_db_path=tmp_path / "graph.sqlite3",
            vector_dir=tmp_path / "vectors",
            **extra,
        )

    assert RetrieveFlow(settings=settings())._reranker.input_field == "window"  # step 36 default
    for mode in ("excerpt", "text"):
        assert RetrieveFlow(settings=settings(reranker_input=mode))._reranker.input_field == mode


SURVEY = "src:pdf/multimodal_fusion_and_vision_language_models_a_survey_for_robot_vision"
TITLES = {
    SURVEY: "Multimodal_Fusion_and_Vision_Language_Models_A_Survey_for_Robot_Vision",
    "src:pdf/sgvl": "Incorporating_Structured_Representations_into_Pretrained_Vision_&_Language_Models_Using_Scene_Graphs",
    "src:pdf/sayplan": "SayPlan_Grounding_Large_Language_Models_using_3D_Scene_Graphs_for_Scalable_Robot_Task_Planning",
    "src:pdf/automata": "Automata-based_constraints_for_language_model_decoding",
    "src:pdf/review": "Comprehensive_Review_of_Robotized_Freight_Packing",
}


def test_named_source_resolves_an_acronym_and_the_kind_of_document() -> None:
    from rca.flows.retrieve_flow import named_source

    query = "How does SGVL relate to the scene-understanding needs identified in the VLM survey?"
    assert named_source(query, TITLES) == SURVEY
    assert (
        named_source("What gap does the freight packing review fill?", TITLES) == "src:pdf/review"
    )
    # plural folded, and the reference starts at the last "the" before it
    assert (
        named_source(
            "Which cloud hosted the experiments in the automata-based constraints paper?", TITLES
        )
        == "src:pdf/automata"
    )


def test_named_source_ignores_ambiguous_or_missing_references() -> None:
    from rca.flows.retrieve_flow import named_source

    assert named_source("What does the scene graph paper propose?", TITLES) is None  # two titles
    assert named_source("What does the HM3D benchmark measure?", TITLES) is None  # no title
    assert named_source("What does the paper 'ShelfGraph' propose?", TITLES) is None  # no words
    assert named_source("How do VLMs help robots?", TITLES) is None  # no reference


def test_named_source_ignores_words_that_do_not_name_a_paper() -> None:
    from rca.flows.retrieve_flow import named_source

    titles = {
        **TITLES,
        "src:pdf/other": "Other_Main_New_Results_A_Study_of_Robot_Learning",
        "src:pdf/gpt2": "Learning_to_Reason_A_Case_Study_of_Finetuning_GPT-2_into_a_Robot_Language_Model",
    }
    for query in (
        "What does the other paper add?",
        "What does the main study claim?",
        "What did the new review find?",
        "Which result does the first paper report?",
        "How does the RL paper train?",  # two letters: Robot Language, Robot Learning
        "What do the three study authors argue?",
    ):
        assert named_source(query, titles) is None, query


def test_named_source_reads_plural_kinds_and_possessives() -> None:
    from rca.flows.retrieve_flow import named_source

    assert named_source("What do the VLM surveys cover?", TITLES) == SURVEY
    assert named_source("What is the VLM survey's main claim?", TITLES) == SURVEY
    assert named_source("Which tasks does the freight packing review's author list?", TITLES) == (
        "src:pdf/review"
    )


def test_keep_named_source_leaves_a_single_slot_alone() -> None:
    from rca.flows.retrieve_flow import keep_named_source

    best = RetrievalHit(node_id="chk:pdf/sgvl:0000", score=0.9, title="", excerpt="")
    named = RetrievalHit(node_id=f"chk:{SURVEY[4:]}:0003", score=0.8, title="", excerpt="")

    assert keep_named_source([best], [best, named], SURVEY) == [best]
    assert keep_named_source([best, best], [best, best, named], SURVEY)[-1] == named


def test_retrieve_gives_the_last_slot_to_the_paper_the_question_names() -> None:
    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10, within=None) -> list[VectorQueryResult]:
            if within is not None:
                return []  # nothing found inside the paper: the pooled hit takes the slot
            ids = [f"chk:pdf/sgvl:000{i}" for i in range(5)] + ["chk:pdf/other:0000"]
            ids.append(f"chk:{SURVEY[4:]}:0003")
            return [
                VectorQueryResult(id=node_id, score=0.9 - 0.01 * rank, document="x", metadata={})
                for rank, node_id in enumerate(ids)
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10, within=None) -> list[Node]:
            return []

        def get_node(self, node_id: str) -> Node | None:
            # Every vector hit is a passage in the library (retrieval reads hits from the graph).
            return Node(id=node_id, kind=NodeKind.chunk, title=node_id, text=f"text of {node_id}")

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

        def list_source_titles(self) -> dict[str, str]:
            return TITLES

    class ScoreOrderReranker:
        def rerank(self, query, hits, top_k=None):
            ordered = sorted(hits, key=lambda hit: hit.score, reverse=True)
            return ordered if top_k is None else ordered[:top_k]

    flow = object.__new__(RetrieveFlow)
    flow.settings = SimpleNamespace(
        retrieval_fetch_limit=20, reranker_top_k=10, retrieval_reserve_new_source=True
    )
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()
    flow._reranker = ScoreOrderReranker()

    named = [h.node_id for h in flow.retrieve("SGVL and the VLM survey?", limit=5).hits]
    plain = [h.node_id for h in flow.retrieve("SGVL and scene graphs?", limit=5).hits]

    assert named == [f"chk:pdf/sgvl:000{i}" for i in range(4)] + [f"chk:{SURVEY[4:]}:0003"]
    assert plain == [f"chk:pdf/sgvl:000{i}" for i in range(4)] + ["chk:pdf/other:0000"]


def test_named_reference_reads_a_quoted_title_and_returns_the_rest_of_the_question() -> None:
    from rca.flows.retrieve_flow import named_reference

    asked = 'In the paper "Multimodal Fusion and Vision Language Models: A Survey for Robot Vision": what tasks?'
    assert named_reference(asked, TITLES) == (SURVEY, "In : what tasks?")
    source_id, rest = named_reference("What does the VLM survey say about fusion?", TITLES)
    assert (source_id, rest) == (SURVEY, "What does say about fusion?")
    # a quoted phrase that is not a whole title names nothing
    assert named_reference('What does "Vision Language Models" mean here?', TITLES) is None
    assert named_reference("How do VLMs help robots?", TITLES) is None


def test_a_quoted_title_names_its_paper_without_the_arxiv_number_of_the_file_name() -> None:
    from rca.flows.retrieve_flow import named_reference

    titles = {
        "src:pdf/end": "Sorting_Parcels_by_Touch_2502.16913v1",
        "src:pdf/start": "2503.00414 Folding Shirts with Two Arms",
        "src:pdf/v1": "Picking_Fruit_at_Night_2501.10868v1",
        "src:pdf/v2": "Picking_Fruit_at_Night_2501.10868v2",
        "src:pdf/hyphen": "Stacking-Crates-on-Uneven-Floors-1406.2661",
        "src:pdf/early": "1406.2662v3-Opening Doors with One Hand",
        "src:pdf/years": "Weather_Records_of_Mountain_Villages_1900_1950",
        "src:pdf/year": "Harvest_Records_of_Mountain_Villages_2024",
        "src:pdf/number": "2504.01234v1",
    }

    def named(title: str) -> str | None:
        reference = named_reference(f'In the paper "{title}": what is the recall?', titles)
        assert reference is None or reference[1] == "In : what is the recall?"
        return reference and reference[0]

    assert named("Sorting Parcels by Touch") == "src:pdf/end"
    assert named("Sorting_Parcels_by_Touch_2502.16913v1") == "src:pdf/end"
    assert named("Folding Shirts with Two Arms") == "src:pdf/start"
    # Two versions of one paper: only the number says which.
    assert named("Picking Fruit at Night") is None
    assert named("Picking_Fruit_at_Night_2501.10868v2") == "src:pdf/v2"
    assert named("Stacking Crates on Uneven Floors") == "src:pdf/hyphen"
    assert named("Opening Doors with One Hand") == "src:pdf/early"
    # Not an arXiv number, and a wrong or missing word still names nothing.
    assert named("Weather Records of Mountain Villages") is None
    assert named("Harvest Records of Mountain Villages") is None
    assert named("Sorting Parcels") is None
    assert named("Sorting Parcels by Touch 2502.99999v1") is None


def test_a_title_stored_as_quoted_wins_over_one_with_an_arxiv_number() -> None:
    from rca.flows.retrieve_flow import named_reference

    titles = {"src:note/n": "Sorting Parcels", "src:pdf/p": "Sorting_Parcels_2502.16913v1"}
    assert named_reference('What does "Sorting Parcels" say?', titles)[0] == "src:note/n"


def test_a_quoted_term_equal_to_a_numbered_title_does_not_replace_the_paper_asked_about() -> None:
    from rca.flows.retrieve_flow import named_source

    titles = {
        "src:pdf/term": "Cluster_Automata_2503.22000v1",
        "src:pdf/long": "Sorting_Parcels_by_Touch_Alone_2502.16913v1",
        "src:pdf/plain": "Grammar-Aligned_Decoding",
        "src:pdf/kitti": "KITTI_Driving_Scenes",
        "src:note/word": "Grasping",
    }
    for query, source in (
        ('Is "cluster automata" in the paper "Grammar-Aligned Decoding"?', "src:pdf/plain"),
        ('What does the grammar decoding paper say about "cluster automata"?', "src:pdf/plain"),
        ('What is "cluster automata"?', None),
        ('What is "grasping"?', None),
        ('In the paper "Cluster Automata": what is proved?', "src:pdf/term"),
        # The quoted title is the paper asked about, not the benchmark in the rest.
        (
            'In the paper "Sorting Parcels by Touch Alone": how good is it on the KITTI benchmark?',
            "src:pdf/long",
        ),
        ('What does "Sorting Parcels by Touch Alone" propose?', "src:pdf/long"),
    ):
        assert named_source(query, titles) == source, query


def test_a_name_with_another_number_does_not_name_the_paper() -> None:
    from rca.flows.retrieve_flow import named_source

    titles = {
        "src:pdf/gpt2": "Learning_to_Reason_A_Case_Study_of_Finetuning_GPT-2_into_a_Robot_Model",
        "src:pdf/llama": "Chapter_Llama_Chaptering_Videos_2504.00072v1",
        "src:pdf/gemma": "Gemma_3_Technical_Report",
        "src:pdf/yolo": "Counting Birds with YOLO v8",
        "src:pdf/cifar": "Label Noise in CIFAR-100",
        "src:pdf/sam": "Segment Anything Model 2 for Video",
        "src:pdf/grasp": "Grasping Fruit: A Survey",
        "src:pdf/phi3": "Sorting_with_Phi_3_and_a_Camera",
        "src:pdf/phi4": "Kitchens_Run_by_Phi_4",
    }
    for name, source in (
        ("GPT-2", "src:pdf/gpt2"),
        ("gpt 2", "src:pdf/gpt2"),
        ("GPT", "src:pdf/gpt2"),
        ("GPT-3", None),
        ("GPT 4", None),
        ("GPT-2 robot", "src:pdf/gpt2"),
        ("GPT-3 robot", None),
        ("Llama", "src:pdf/llama"),
        ("Llama-2", None),
        ("Gemma-3", "src:pdf/gemma"),
        ("Gemma 2", None),
        ("YOLO 8", "src:pdf/yolo"),
        ("YOLO 11", None),
        ("CIFAR-100", "src:pdf/cifar"),
        ("CIFAR-101", None),
        ("SAM 2", "src:pdf/sam"),  # initials, with the number elsewhere
        # Two papers hold the name: the number does not pick the one that only uses it.
        ("Phi", None),
        ("Phi-4", None),
        # Not a number of the name: a year, a count, a range of numbers.
        ("grasping 2023", "src:pdf/grasp"),
        ("2023 grasping", "src:pdf/grasp"),
        ("2 grasping", "src:pdf/grasp"),
        ("last 2 grasping", "src:pdf/grasp"),
        ("2 3 grasping", "src:pdf/grasp"),
    ):
        assert named_source(f"What does the {name} paper report?", titles) == source, name


def test_a_short_name_is_found_behind_the_arxiv_number_of_the_file_name() -> None:
    from rca.flows.retrieve_flow import short_named_sources

    titles = {"src:pdf/a": "2305.00001v1_AutoBag_Learning_to_Open_Plastic_Bags"}
    assert short_named_sources("How does AutoBag work?", titles) == [
        ("src:pdf/a", "How does work?")
    ]


def _flow_for_named_paper(vector_ids, within_ids, sections=None, texts=None, word_ids=()):
    sections = sections or {}
    texts = texts or {}

    class StubVectorStore:
        backend_warning = None

        def __init__(self) -> None:
            self.within_query: tuple[str, str] | None = None
            self.vector_score = 0.9

        def query(self, query, limit=10, within=None):
            if within is not None:
                (source_id,) = within
                self.within_query = (query, source_id)
                ids = within_ids.get(source_id, []) if isinstance(within_ids, dict) else within_ids
                return [
                    VectorQueryResult(id=i, score=0.4, document="x", metadata={})
                    for i in ids[:limit]
                ]
            return [
                VectorQueryResult(
                    id=i, score=self.vector_score - 0.01 * rank, document="x", metadata={}
                )
                for rank, i in enumerate(vector_ids)
            ]

    class StubGraphStore:
        words_query: tuple[str, str] | None = None

        def search_nodes(self, query, limit=10, within=None):
            if within is None:
                return []
            (source_id,) = within
            self.words_query = (query, source_id)
            return [self.get_node(i) for i in word_ids[:limit]]

        def get_node(self, node_id):
            if node_id.startswith("src:"):
                return None
            metadata = {"section": sections[node_id]} if node_id in sections else {}
            return Node(
                id=node_id,
                kind=NodeKind.chunk,
                title=node_id,
                text=texts.get(node_id, f"text of {node_id}"),
                metadata=metadata,
            )

        def list_edges(self, node_id):
            return []

        def list_source_titles(self):
            return TITLES

    class ScoreOrderReranker:
        fail_on_pool = False
        placed_score = -9.0

        def rerank(self, query, hits, top_k=None):
            if self.fail_on_pool and len(hits) > 1:
                raise RuntimeError("pool rerank failed")
            scored = [
                h.model_copy(
                    update={
                        "metadata": {
                            **h.metadata,
                            # passage 0042 matches the full question weakly, as a passage does
                            "rerank_score": self.placed_score
                            if h.node_id.endswith(":0042")
                            else round(h.score, 2),
                        }
                    }
                )
                for h in hits
            ]
            ordered = sorted(scored, key=lambda h: h.score, reverse=True)
            return ordered if top_k is None else ordered[:top_k]

    flow = object.__new__(RetrieveFlow)
    flow.settings = SimpleNamespace(
        retrieval_fetch_limit=20, reranker_top_k=10, retrieval_reserve_new_source=True
    )
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()
    flow._reranker = ScoreOrderReranker()
    return flow


def test_retrieve_fills_the_named_papers_slots_with_its_own_best_passages() -> None:
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"{survey}:0000", "chk:pdf/sgvl:0001", f"{survey}:0001", "chk:pdf/sgvl:0002"]
    within_ids = [f"{survey}:0042", f"{survey}:0007", f"{survey}:0000"]
    flow = _flow_for_named_paper(vector_ids, within_ids)

    hits = flow.retrieve("SGVL and the VLM survey on fusion?", limit=4).hits

    # the survey keeps its two slots (1st and 3rd) but they hold its best passages for the rest
    # of the question, in that order; SGVL's slots do not move
    assert [h.node_id for h in hits] == [
        f"{survey}:0042",
        "chk:pdf/sgvl:0001",
        f"{survey}:0007",
        "chk:pdf/sgvl:0002",
    ]
    assert flow.vector_store.within_query == ("SGVL and on fusion?", SURVEY)
    # a placed passage keeps the fused score of its slot and carries a rerank score
    assert hits[0].score == 0.9 and "rerank_score" in hits[0].metadata
    assert hits[0].text == f"text of {survey}:0042"


def _hits_with_words(question, word_ids, limit=5, near=6, sections=None):
    """The survey's hits when only it is in the pool; word_ids are what a search by words finds."""
    survey = f"chk:{SURVEY[4:]}"
    flow = _flow_for_named_paper(
        [f"{survey}:{i:04d}" for i in range(20, 25)],
        [f"{survey}:000{i}" for i in range(1, near + 1)],
        sections=sections,
        word_ids=word_ids,
    )
    hits = flow.retrieve(question, limit=limit).hits
    return [int(h.node_id[-4:]) for h in hits], flow.graph_store.words_query


def test_a_named_papers_last_slot_goes_to_the_passage_with_the_questions_names() -> None:
    # Step 45: a table's rows are mostly numbers, so the vector search ranked them out of the slots.
    table, near = f"chk:{SURVEY[4:]}:0042", f"chk:{SURVEY[4:]}:0002"
    question = "What does the VLM survey report as the accuracy of UniMiSS on Kinect data?"

    assert _hits_with_words(question, [table]) == ([1, 2, 3, 4, 42], ("unimiss kinect", SURVEY))
    # a passage the vectors already placed does not take a second slot, the next one does
    assert _hits_with_words(question, [near, table])[0] == [1, 2, 3, 4, 42]
    assert _hits_with_words(question, [near])[0] == [1, 2, 3, 4, 5]
    assert _hits_with_words(question, [table], near=0)[0][0] == 42
    # already the last of the nearest: it stays
    last = f"chk:{SURVEY[4:]}:0005"
    assert _hits_with_words(question, [last, table])[0] == [1, 2, 3, 4, 5]
    assert _hits_with_words(question, [table], limit=2)[0] == [1, 42]


def _hits_with_ranks(question, best, limit=5, word_ids=(), sections=None, fails=0):
    """The survey's hits when the reranker finds these passages the best for the question."""
    survey = f"chk:{SURVEY[4:]}"
    flow = _flow_for_named_paper(
        [f"{survey}:{i:04d}" for i in range(60, 65)],
        [f"{survey}:{i:04d}" for i in range(1, 50)],
        sections={f"{survey}:{number:04d}": name for number, name in (sections or {}).items()},
        word_ids=[f"{survey}:{number:04d}" for number in word_ids],
    )
    asked = []

    class Ranks:
        def rerank(self, query, hits, top_k=None):
            asked.append(query)
            if fails == len(asked):
                raise RuntimeError("out of memory")
            places = {number: place for place, number in enumerate(best)}
            ordered = sorted(hits, key=lambda h: places.get(int(h.node_id[-4:]), 99))
            score = 1.0 if "survey" in query else 50.0
            return [
                h.model_copy(update={"metadata": h.metadata | {"rerank_score": score}})
                for h in ordered
            ][:top_k]

    flow._reranker = Ranks()
    bundle = flow.retrieve(question, limit=limit)
    return [int(h.node_id[-4:]) for h in bundle.hits], asked, bundle


def test_two_slots_of_a_named_paper_go_to_its_best_passages_by_the_reranker() -> None:
    # Step 76: by meaning alone the passage that answers was often not among the five.
    question = "How much faster does the VLM survey say that it is?"
    numbers, asked, bundle = _hits_with_ranks(question, best=[30, 2, 38])
    assert numbers == [1, 2, 30, 38, 3]  # 2 is there already
    assert "How much faster does say that it is?" in asked  # the name would bring its opening
    assert bundle.top_rerank_score() == 1.0  # refusals go by the whole question
    unscored = _hits_with_ranks(question, best=[30, 38], fails=3)  # the last time it is asked
    assert unscored[0] == [1, 2, 30, 38, 3] and unscored[2].top_rerank_score() == 1.0
    # The passage by the names in the question keeps its place.
    named = "How much faster does the VLM survey say that UniMiSS is?"
    assert _hits_with_ranks(named, best=[30, 38], word_ids=[45])[0] == [1, 2, 30, 38, 45]


def test_the_reranker_does_not_choose_references_or_when_it_fails_or_has_few_slots() -> None:
    question = "How much faster does the VLM survey say that it is?"
    references = {30: "references"}
    assert _hits_with_ranks(question, [30, 38, 39], sections=references)[0] == [1, 2, 38, 39, 3]
    asks = "Which references does the VLM survey list on speed?"
    assert 30 in _hits_with_ranks(asks, [30, 38, 39], sections=references)[0]
    assert _hits_with_ranks(question, [30, 38], fails=2)[0] == [1, 2, 3, 4, 5]
    assert _hits_with_ranks(question, [30, 38], limit=4)[0] == [1, 30, 38, 2]
    assert _hits_with_ranks(question, [30, 38], limit=3)[0] == [1, 2, 3]
    # A long reference list does not stand before text that was read too.
    long = {number: "references" for number in range(2, 21)}
    assert _hits_with_ranks(question, [30, 38], sections=long)[0] == [1, 21, 30, 38, 22]


def test_another_named_paper_is_no_name_to_search_for_in_this_one() -> None:
    # The survey's last slot went to its passage about AutoBag, not to one about its own inputs.
    survey = f"chk:{SURVEY[4:]}"
    pool = [f"{survey}:{i:04d}" for i in range(20, 24)] + ["chk:pdf/autobag:0001"]
    titles = {**TITLES, "src:pdf/autobag": "AutoBag: Learning to Open Plastic Bags"}

    def ask(question):
        flow = _flow_for_named_paper(
            pool, [f"{survey}:000{i}" for i in range(1, 7)], word_ids=[f"{survey}:0042"]
        )
        flow.graph_store.list_source_titles = lambda: titles
        flow.retrieve(question, limit=5)
        return flow.graph_store.words_query

    assert ask("What inputs do the VLM survey and AutoBag each rely on?") is None
    # with another name in the question, AutoBag may be the row of a table
    found = ask("What does the VLM survey report as the PSNR of AutoBag?")
    assert found == ("psnr autobag", SURVEY)


def test_a_table_the_names_bring_in_is_shown_with_its_column_names() -> None:
    survey = f"chk:{SURVEY[4:]}"
    header = "Table 1: results\nMethod PSNR SSIM LPIPS\nAlpha 20.1 0.80 0.10\nBeta 21.1 0.81 0.11"
    rows = "Gamma 22.1 0.82 0.12\nUniMiSS 23.1 0.83 0.13\nDelta 24.1 0.84 0.14"
    flow = _flow_for_named_paper(
        [f"{survey}:{i:04d}" for i in range(20, 25)],
        [f"{survey}:000{i}" for i in range(1, 7)],
        texts={f"{survey}:0041": header, f"{survey}:0042": rows},
        word_ids=[f"{survey}:0042"],
    )
    hit = flow.retrieve("What does the VLM survey report as the SSIM of UniMiSS?", limit=5).hits[-1]
    assert hit.node_id == f"{survey}:0042" and hit.text == rows
    assert "UniMiSS: PSNR = 23.1, SSIM = 0.83, LPIPS = 0.13" in hit.shown_text()


def test_everyday_words_do_not_change_a_named_papers_slots() -> None:
    # "much", "did", "their" found prose, which pushed out the tables the vectors had found.
    table = f"chk:{SURVEY[4:]}:0042"
    question = "By how much did their model improve in the VLM survey?"
    assert _hits_with_words(question, [table]) == ([1, 2, 3, 4, 5], None)


def test_a_named_paper_with_one_slot_keeps_its_nearest_passage() -> None:
    survey = f"chk:{SURVEY[4:]}"
    pool = ["chk:pdf/sgvl:0001", f"{survey}:0000", "chk:pdf/sgvl:0002"]
    flow = _flow_for_named_paper(pool, [f"{survey}:0001"], word_ids=[f"{survey}:0042"])
    hits = flow.retrieve("SGVL and the VLM survey on UniMiSS?", limit=3).hits
    assert [h.node_id for h in hits] == [pool[0], f"{survey}:0001", pool[2]]


def test_a_reference_list_holding_the_names_is_passed_over_unless_asked_for() -> None:
    references, table = f"chk:{SURVEY[4:]}:0041", f"chk:{SURVEY[4:]}:0042"
    contents = f"chk:{SURVEY[4:]}:0040"
    sections = {references: "references", contents: "contents"}
    question = "What does the VLM survey report as the accuracy of UniMiSS?"
    found = _hits_with_words(question, [contents, references, table], sections=sections)[0]
    assert found == [1, 2, 3, 4, 42]
    question = "Where does the VLM survey cite UniMiSS?"
    found = _hits_with_words(question, [references, table], sections=sections)[0]
    assert found == [1, 2, 3, 4, 41]


def test_retrieve_places_a_named_paper_the_candidate_pool_missed() -> None:
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"chk:pdf/sgvl:000{i}" for i in range(5)]
    flow = _flow_for_named_paper(vector_ids, [f"{survey}:0042"])

    hits = flow.retrieve("SGVL and the VLM survey?", limit=5).hits
    alone = flow.retrieve("SGVL and the VLM survey?", limit=1).hits

    assert [h.node_id for h in hits] == [f"chk:pdf/sgvl:000{i}" for i in range(4)] + [
        f"{survey}:0042"
    ]
    assert [h.node_id for h in alone] == ["chk:pdf/sgvl:0000"]


def test_the_bundle_keeps_the_pools_best_rerank_score_when_passages_replace_it() -> None:
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"{survey}:0000", "chk:pdf/sgvl:0001"]
    flow = _flow_for_named_paper(vector_ids, [f"{survey}:0042"])

    bundle = flow.retrieve("SGVL and the VLM survey?", limit=2)

    assert bundle.hits[0].node_id == f"{survey}:0042"
    assert bundle.hits[0].metadata["rerank_score"] == -9.0
    assert bundle.rerank_max == 0.9  # the replaced opening's score, not the placed passage's
    assert bundle.top_rerank_score() == 0.9


def test_the_gate_reads_a_placed_passage_that_scores_above_the_pool() -> None:
    # the pool holds only weak SGVL hits; the named survey's passage, placed from outside the
    # pool, matches well: retrieval found something, so the gate must see it
    survey = f"chk:{SURVEY[4:]}"
    flow = _flow_for_named_paper([f"chk:pdf/sgvl:000{i}" for i in range(5)], [f"{survey}:0042"])
    flow._reranker.placed_score = 4.0

    bundle = flow.retrieve("SGVL and the VLM survey?", limit=5)

    assert bundle.hits[-1].node_id == f"{survey}:0042"
    assert bundle.top_rerank_score() == 4.0


def test_placed_passages_are_kept_by_the_context_filter_whatever_their_slot_scored() -> None:
    from rca.flows.generate_flow import GenerateFlow

    survey = f"chk:{SURVEY[4:]}"
    flow = _flow_for_named_paper([f"chk:pdf/sgvl:000{i}" for i in range(5)], [f"{survey}:0042"])
    flow.vector_store.vector_score = 0.3  # every pooled hit below the 0.55 context filter

    bundle = flow.retrieve("SGVL and the VLM survey?", limit=5)

    assert [
        h.node_id
        for h in GenerateFlow(
            settings=Settings(), retrieve_flow=object(), llm_client=object()
        )._select_context_hits(bundle)
    ] == [f"{survey}:0042"]


def test_a_failed_pool_rerank_leaves_the_placed_passages_unscored() -> None:
    # with the pool unranked the gate cannot fire; a rerank of the placed passages alone must
    # not hand it a score to fire on
    survey = f"chk:{SURVEY[4:]}"
    flow = _flow_for_named_paper([f"chk:pdf/sgvl:000{i}" for i in range(5)], [f"{survey}:0042"])
    flow._reranker.fail_on_pool = True

    bundle = flow.retrieve("SGVL and the VLM survey?", limit=5)

    assert bundle.rerank_error is not None
    assert bundle.hits[-1].node_id == f"{survey}:0042"
    assert all("rerank_score" not in h.metadata for h in bundle.hits)
    assert bundle.top_rerank_score() is None


def test_a_question_that_is_only_the_reference_searches_the_paper_with_the_whole_question() -> None:
    survey = f"chk:{SURVEY[4:]}"
    flow = _flow_for_named_paper([f"{survey}:0000", "chk:pdf/sgvl:0001"], [f"{survey}:0042"])

    flow.retrieve("The VLM survey?", limit=2)

    assert flow.vector_store.within_query == ("The VLM survey?", SURVEY)


REVIEW = "chk:pdf/review"
REVIEW_PASSAGES = [f"{REVIEW}:00{n}" for n in range(40, 60)]


def _hits_for(question, pool, sections=None, limit=5):
    flow = _flow_for_named_paper(pool, {"src:pdf/review": REVIEW_PASSAGES}, sections)
    return [hit.node_id for hit in flow.retrieve(question, limit=limit).hits]


@pytest.mark.parametrize(
    "question",
    [
        "What sensors does the freight packing review cover?",
        'In the paper "Comprehensive Review of Robotized Freight Packing": which sensors?',
        "In the freight packing review, how do methods compare with the baselines?",
        "What does the freight packing review say about the authors' own study?",
        "In the freight packing review, which gap does the freight packing review name?",
        "Which gap does the freight packing review name, and does the same paper close it?",
        # the query rewrite repeats the paper's own title; a review is about studies
        "Gaps in the freight packing review? comprehensive review robotized freight packing gaps",
        "How is stability handled in packing studies according to the freight packing review?",
        "Which works better in the freight packing review, suction or fingers?",
        "Does the freight packing review include any user studies?",
        "What does the related work section of the freight packing review cover?",
        "Explain what this paper proposes, the freight packing review.",
        "Which library does the freight packing review use for the plots?",
        "In the freight packing review, what is the contribution of this paper?",
        # words other titles hold, but its own title too, or more than two of them
        "Which robotized packing language does the freight packing review use?",
    ],
)
def test_a_question_about_one_named_paper_gets_every_slot_from_it(question) -> None:
    # Step 42: other papers held slots nobody asked for, more of them as the library grew.
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", f"{REVIEW}:0001", "chk:pdf/sayplan:0002"]

    assert _hits_for(question, [*pool, "chk:pdf/automata:0003"]) == REVIEW_PASSAGES[:5]


def test_the_bundle_says_which_paper_a_description_was_read_as() -> None:
    # Step 54: a description can match a paper that was not meant, so the reader is shown which.
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]

    def read_as(question, limit=3, pool=pool, within=REVIEW_PASSAGES):
        flow = _flow_for_named_paper(pool, {"src:pdf/review": within})
        named = flow.retrieve(question, limit=limit).named_paper
        return named and (named.description, named.title)

    title = "Comprehensive_Review_of_Robotized_Freight_Packing"
    review = ("the freight packing review", title)
    assert read_as("What sensors does the freight packing review cover?") == review
    # with a second paper in the question it says which words it explains
    assert read_as("How do the freight packing review and SayPlan treat planning?") == review
    assert read_as("How do the zxq paper and the freight packing review differ?") == review
    # a title quoted in full, or a short name, is no guess
    assert read_as(f'In the paper "{title.replace("_", " ")}": which sensors?') is None
    assert read_as("How does SayPlan plan?") is None
    assert read_as("What sensors do packing robots use?") is None
    # matched, but nothing of it was found: the answer cannot have read it
    assert read_as("What does the freight packing review cover?", 1, pool[1:], []) is None


NAME_TITLES = {
    "src:pdf/robot": "Finetuning_GPT-2_into_a_Robot_Language_Model",
    "src:pdf/pack": "LLM-Pack_Intuitive_Grocery_Handling",
}


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What does the BERT paper propose?", ["the BERT paper"]),
        ("What does the GPT-4 paper report?", ["the GPT-4 paper"]),  # another version is stored
        ("What does the GPT4 paper report?", ["the GPT4 paper"]),
        ("What does the T5 paper report?", ["the T5 paper"]),
        ("What does the original SayCan paper report?", ["the original SayCan paper"]),
        ("How do the BERT paper and the  CLIP paper differ?", ["the BERT paper", "the CLIP paper"]),
        ("Does the BERT paper say so? In the BERT paper, where?", ["the BERT paper"]),
        # in a title, however it is spaced
        ("What does the GPT-2 paper report?", []),
        ("What does the GPT2 paper report?", []),
        ("What does the LLMPack paper report?", []),
        # its title does not hold the name, but the paper introduces it
        ("What does the MoMa-LLM paper report?", []),
        # authors, dates, places and topics
        ("What does the Honerkamp paper report?", []),
        ("What does the Pantoja-Benavides 2023 paper report?", []),
        ("What does the L\u00f3pez-G\u00e1lvez paper report?", []),
        ("What does the D'Antoni paper report?", []),
        ("What does the Ken Goldberg paper report?", []),
        ("What does the ICRA 2023 paper report?", []),
        ("What does the T-RO paper report?", []),
        ("What does the PDF paper report?", []),
        # paraphrases, and words that only point
        ("What does the bin picking paper report?", []),
        ("What Does The Bin Picking Paper Say?", []),
        ("WHAT DOES THE LONGEST PAPER REPORT?", []),
        ("What does the scene graph planning with BERT paper report?", []),
        ("What does the 1st paper you mentioned report?", []),
        ("What does the 12-page paper report?", []),
        ("What does the other paper report?", []),
        ("What does this paper report about BERT?", []),
        # not called a paper
        ("What does the KITTI benchmark measure?", []),
    ],
)
def test_missing_papers_are_the_coined_names_no_title_matches(question, expected) -> None:
    # Step 55: such a question was answered from other papers without a word about it.
    assert missing_papers(question, NAME_TITLES, lambda name: name == "MoMa-LLM") == expected


def test_the_bundle_says_which_named_papers_are_missing() -> None:
    def missing(question, introduced=False, titles=None):
        flow = _flow_for_named_paper([f"{REVIEW}:0000"], {"src:pdf/review": REVIEW_PASSAGES})
        flow.graph_store.is_introduced = lambda name: introduced
        if titles is not None:
            flow.graph_store.list_source_titles = lambda: titles
        return flow.retrieve(question, limit=3).missing_papers

    question = "How does the GPT-4 paper differ from the freight packing review?"
    assert missing(question) == ["the GPT-4 paper"]
    assert missing(question, introduced=True) == []
    assert missing(question, titles={}) == []  # nothing stored yet: every name would be missing


def test_the_bundle_says_when_the_question_is_about_one_named_paper_that_was_found() -> None:
    # Step 48: the rerank gate reads it.
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]

    def about(question, limit=3, pool=pool, within=REVIEW_PASSAGES):
        flow = _flow_for_named_paper(pool, {"src:pdf/review": within})
        return flow.retrieve(question, limit=limit).about_named_paper

    assert about("What sensors does the freight packing review cover?") is True
    assert about("What sensors do packing robots use?") is False
    assert about("What do other papers say about gaps in the freight packing review?") is False
    assert about("How do the freight packing review and SayPlan treat planning?") is False
    assert about("How many people took part in the freight study?") is False
    # named, but none of its passages is in the hits
    assert about("What does the freight packing review cover?", 1, pool[1:]) is False
    assert about("What does the freight packing review cover?", 3, pool[1:], []) is False
    # its weak hit from the pool, which the context may leave out, is no passage found inside it
    assert about("What does the freight packing review cover?", 3, pool, []) is False


def test_another_papers_best_passage_does_not_keep_the_first_slot() -> None:
    # Step 50: its facts were given as the named paper's.
    pool = ["chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002", "chk:pdf/automata:0003"]

    hits = _hits_for("What is the freight packing review about?", pool, limit=3)

    assert hits == REVIEW_PASSAGES[:3]
    assert _hits_for("What is the freight packing review about?", pool, limit=1) == pool[:1]


@pytest.mark.parametrize(
    "question",
    [
        # another paper by its short name, by a description, by a quoted title
        "How do the freight packing review and SayPlan treat planning?",
        "How do the freight packing review and the automata-based constraints paper differ?",
        'How does the freight packing review relate to "Automata-based constraints for language '
        'model decoding"?',
        # a description no title, or more than one, matches
        "How does the freight packing review relate to the palletizing survey?",
        "How does the freight packing review relate to the language model paper?",
        # the start of another paper's title, with no word that says it is a paper
        "How does the freight packing review relate to Incorporating Structured Representations?",
        # several papers
        "What do other papers say about gaps in the freight packing review?",
        "Which studies go beyond the freight packing review?",
        "Do any recent papers disagree with the freight packing review?",
        "How does the freight packing review compare with related work on grippers?",
        "Besides the freight packing review, who measures stability?",
        # a short name typed in lower case, and two title words in a row
        "How does the freight packing review compare with sayplan?",
        "How does the freight packing review relate to structured representations?",
        "How do scene graphs relate to the freight packing review?",
        "What in my library goes beyond the freight packing review?",
    ],
)
def test_a_question_about_more_than_the_named_paper_keeps_the_others_slots(question) -> None:
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002", "chk:pdf/automata:0003"]

    hits = _hits_for(question, pool, limit=4)

    assert hits[0].startswith(REVIEW) and hits[1:] == pool[1:]


def test_which_shared_title_words_mean_another_paper() -> None:
    from rca.flows.retrieve_flow import asks_only_about, named_reference

    titles = {
        "src:a": "Freight packing with a gripper",
        "src:b": "Dense stacking gripper",
        "src:c": "Dense planning",
        "src:d": "Dense maps",
        "src:e": "Stacking cups",
        "src:f": "Stacking chairs",
    }
    hits = [_hit("chk:b:0001", 0.5)]

    def alone(question):
        return asks_only_about(question, named_reference(question, titles), titles, hits)

    # the named paper's own title holds the word too
    assert alone("Which gripper does the freight packing paper use?")
    # three titles hold each word, only one holds both in a row
    assert alone("How dense is the stacking in the freight packing paper?")
    assert not alone("How does the freight packing paper compare with dense stacking?")


def test_a_very_long_question_is_judged_quickly() -> None:
    # Each description in the question rebuilt it: 4.8 s at 128,000 characters.
    from rca.flows.retrieve_flow import asks_only_about, named_reference

    question = "the freight packing review " + "the zz qq paper " * 8000
    started = time.perf_counter()

    assert not asks_only_about(question, named_reference(question, TITLES), TITLES, [])
    assert time.perf_counter() - started < 1.5


def test_a_name_only_another_papers_passage_holds_keeps_that_papers_slot() -> None:
    # RoboFlamingo, MoMa-LLM: names their papers' titles do not hold.
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]
    texts = {"chk:pdf/sgvl:0001": "We call it SG-VL."}
    question = "How does the freight packing review relate to SG-VL?"

    def hits():
        flow = _flow_for_named_paper(pool, {"src:pdf/review": REVIEW_PASSAGES}, texts=texts)
        return [hit.node_id for hit in flow.retrieve(question, limit=3).hits]

    assert hits() == [REVIEW_PASSAGES[0], *pool[1:]]
    # the review writes about it too: its own passages can answer
    texts[REVIEW_PASSAGES[1]] = "SG-VL is one of the reviewed methods."
    assert hits() == REVIEW_PASSAGES[:3]


@pytest.mark.parametrize(
    ("question", "alone"),
    [
        ("In the freight packing review, what is the SG-VL score?", True),
        (
            'In the paper "Comprehensive Review of Robotized Freight Packing": what SG-VL score?',
            True,
        ),
        ("According to the freight packing review, how good is SG-VL?", True),
        ("Based on the freight packing review, how good is SG-VL?", True),
        ("In the freight packing review's experiments, how good is SG-VL?", True),
        ("In the freight packing review\u2019s main real-world grasping experiments: SG-VL?", True),
        ("In the freight packing review's words and I quote them, how good is SG-VL?", False),
        ("What does SG-VL score in the freight packing review?", False),
        ("Can SG-VL do the tasks in the freight packing review?", False),
        ("How is suction used in SG-VL, and in the freight packing review?", False),
        ("Boxes slip in the freight packing review, how does SG-VL hold them?", False),
        ("From the freight packing review, what could SG-VL reuse?", False),
        ("Do the freight packing review and SG-VL both use suction?", False),
        ("In the freight packing review and in SayPlan, how good is SG-VL?", False),
        ("In what way does the freight packing review differ from SG-VL?", False),
        ("Suction, in the freight packing review: does SG-VL use it?", False),
        # a comparison may need the other paper
        ("In the freight packing review, how do the methods compare with SG-VL?", False),
        ("In the freight packing review, how does the approach differ from SG-VL?", False),
        ("In the freight packing review, is suction faster than SG-VL?", False),
        ("In the freight packing review, is suction the same as in SG-VL?", False),
        ("In the freight packing review, unlike in SG-VL, is suction used?", False),
        ("In the freight packing review, how good is it against SG-VL?", False),
        ("In the freight packing review, which is better, theirs or SG-VL?", False),
    ],
)
def test_names_in_a_question_that_opens_with_the_paper_are_things_in_that_paper(
    question, alone
) -> None:
    # Step 50: GSM8K or SVM, found only in another paper's passages, kept up to four of them.
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]
    texts = {"chk:pdf/sgvl:0001": "We call it SG-VL."}
    flow = _flow_for_named_paper(pool, {"src:pdf/review": REVIEW_PASSAGES}, texts=texts)

    hits = [hit.node_id for hit in flow.retrieve(question, limit=3).hits]

    assert hits == (REVIEW_PASSAGES[:3] if alone else [REVIEW_PASSAGES[0], *pool[1:]])


@pytest.mark.parametrize("kind", ["study", "benchmark", "review"])
def test_one_common_word_does_not_name_a_paper_well_enough_to_take_the_slots(kind) -> None:
    # "the user study", "the KITTI benchmark": the only title with that word is an accident.
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]

    assert _hits_for(f"How many people took part in the freight {kind}?", pool, limit=3) == [
        REVIEW_PASSAGES[0],
        *pool[1:],
    ]
    assert _hits_for("What is new in the freight paper?", pool, limit=3) == REVIEW_PASSAGES[:3]


def test_a_paper_named_only_by_initials_does_not_take_the_others_slots() -> None:
    # "the OVMM benchmark" matched Optimizing the Vocabulary of Multilingual Models (step 42).
    survey = f"chk:{SURVEY[4:]}"
    pool = [f"{survey}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]
    within = {SURVEY: [f"{survey}:004{n}" for n in range(5)]}
    flow = _flow_for_named_paper(pool, within)

    by_initials = flow.retrieve("What datasets does the VLM survey cover?", limit=3).hits
    by_words = flow.retrieve("What datasets does the multimodal fusion survey cover?", limit=3).hits

    assert [h.node_id for h in by_initials] == [f"{survey}:0040", *pool[1:]]
    assert [h.node_id for h in by_words] == within[SURVEY][:3]


def test_a_short_name_alone_still_takes_one_slot() -> None:
    # A search inside the paper did worse than its ranked passages there (step 38a).
    pool = [f"chk:pdf/sgvl:000{n}" for n in range(4)]
    within = {"src:pdf/sayplan": [f"chk:pdf/sayplan:004{n}" for n in range(5)]}
    flow = _flow_for_named_paper(pool, within)

    hits = flow.retrieve("What planner does SayPlan use?", limit=4).hits

    assert [h.node_id for h in hits] == [*pool[:3], "chk:pdf/sayplan:0040"]


def test_a_named_paper_with_few_passages_is_read_alone() -> None:
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002", "chk:pdf/automata:0003"]
    flow = _flow_for_named_paper(pool, {"src:pdf/review": [f"{REVIEW}:0001", f"{REVIEW}:0000"]})

    hits = flow.retrieve("What is the freight packing review about?", limit=4).hits

    assert [h.node_id for h in hits] == [f"{REVIEW}:0001", f"{REVIEW}:0000"]


def test_the_named_papers_own_hits_fill_the_slots_its_search_could_not() -> None:
    # Other papers' hits used up those slots before they were left out.
    pool = ["chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002", f"{REVIEW}:0000", f"{REVIEW}:0001"]
    flow = _flow_for_named_paper(pool, {"src:pdf/review": [f"{REVIEW}:0007"]})

    hits = flow.retrieve("What is the freight packing review about?", limit=4).hits

    assert [h.node_id for h in hits] == [f"{REVIEW}:0007", f"{REVIEW}:0000", f"{REVIEW}:0001"]


def test_a_long_reference_list_does_not_take_the_named_papers_slots() -> None:
    # Only twice as many passages as slots were read, so a bibliography that filled them stayed.
    references = {passage: "references" for passage in REVIEW_PASSAGES[:12]}
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001"]

    hits = _hits_for("What is the freight packing review about?", pool, references, limit=2)

    assert hits == REVIEW_PASSAGES[12:14]


def test_reference_passages_take_as_many_slots_as_the_paper_held_and_one_when_it_held_none() -> (
    None
):
    others = ["chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002", "chk:pdf/automata:0003"]
    question = "What is the freight packing review about?"
    references = {passage: "references" for passage in REVIEW_PASSAGES}

    none_held = _hits_for(question, others, references, limit=3)
    two_held = _hits_for(question, [f"{REVIEW}:0000", f"{REVIEW}:0001", *others], references)

    assert none_held == REVIEW_PASSAGES[:1]
    # the paper's own ranked passages stay behind them
    assert two_held == [*REVIEW_PASSAGES[:2], f"{REVIEW}:0000", f"{REVIEW}:0001"]


def test_a_reference_list_does_not_push_out_the_papers_own_passages() -> None:
    pool = [f"{REVIEW}:0000", "chk:pdf/sgvl:0001", "chk:pdf/sayplan:0002"]
    question = "What is the freight packing review about?"
    references = {passage: "references" for passage in REVIEW_PASSAGES}

    # one reference passage, in the slot the paper held; its own ranked passage moves down one
    assert _hits_for(question, pool, references, limit=3) == [REVIEW_PASSAGES[0], pool[0]]
    del references[REVIEW_PASSAGES[7]], references[REVIEW_PASSAGES[9]]
    body = [REVIEW_PASSAGES[7], REVIEW_PASSAGES[9]]
    assert _hits_for(question, pool, references, limit=3) == [*body, pool[0]]
    cited = "Which works are cited in the freight packing review?"
    assert _hits_for(cited, pool, references, limit=3) == REVIEW_PASSAGES[:3]


def _flow_with_vector_results(results, nodes):
    class StubVectorStore:
        backend_warning = None

        def query(self, query, limit=10, within=None):
            return results

    class StubGraphStore:
        def search_nodes(self, query, limit=10):
            return []

        def get_node(self, node_id):
            return nodes.get(node_id)

        def list_edges(self, node_id):
            return []

        def list_source_titles(self):
            return {}

    return RetrieveFlow(
        settings=SimpleNamespace(enable_reranker=False, rerank_skip_enabled=False),
        graph_store=StubGraphStore(),
        vector_store=StubVectorStore(),
    )


def test_a_vector_hit_whose_passage_left_the_library_is_not_returned() -> None:
    # Removing a source while the vector delete failed left its vectors, and retrieval built a hit
    # from the vector's own copy of the text: the removed note could still be cited.
    kept = Node(id="chk:note/kept:0000", kind=NodeKind.chunk, title="Kept", text="kept text")
    flow = _flow_with_vector_results(
        [
            VectorQueryResult(
                id="chk:note/removed:0000", score=0.9, document="removed", metadata={}
            ),
            VectorQueryResult(id=kept.id, score=0.8, document="kept text", metadata={}),
        ],
        {kept.id: kept},
    )
    trace = QueryTrace(query="q")

    hits = flow.retrieve("conveyor belt speed", limit=5, trace=trace).hits

    assert [hit.node_id for hit in hits] == [kept.id]
    assert any("no longer in the library" in warning for warning in trace.warnings)


def test_a_vector_hit_reads_its_text_from_the_library_not_the_vector_copy() -> None:
    # After an update whose vector delete failed, the vector store still held the old text under
    # the passage id; the hit handed that old text to the answer model.
    node = Node(
        id="chk:note/bag:0000", kind=NodeKind.chunk, title="Bag #1", text="plastic bags, two clamps"
    )
    flow = _flow_with_vector_results(
        [VectorQueryResult(id=node.id, score=0.9, document="paper bags, vacuum pad", metadata={})],
        {node.id: node},
    )

    [hit] = flow.retrieve("paper vacuum", limit=5).hits

    assert hit.text == "plastic bags, two clamps" and "vacuum" not in hit.excerpt


def test_a_passage_naming_the_questions_identifiers_enters_the_pool() -> None:
    # Step 35 (pic2-010): "yolo+vlm" never matched the passage's words "yolo" and "vlm", and the PDF
    # glued "InSelfCheckoutEasy2", so the answering passage scored 0 and vector hits took its place.
    from rca.retrieval.query_classifier import QueryType

    answer = "chk:pdf/pic2:0086"

    class StubVectorStore:
        backend_warning = None

        def query(self, query: str, limit: int = 10) -> list[VectorQueryResult]:
            return [
                VectorQueryResult(id=f"chk:pdf/other{i}:0000", score=0.6, document="x", metadata={})
                for i in range(5)
            ]

    class StubGraphStore:
        def search_nodes(self, query: str, limit: int = 10) -> list[Node]:
            return [
                Node(
                    id=answer,
                    kind=NodeKind.chunk,
                    title="Robotic_Grocery_Bagging #87",
                    text="InSelfCheckoutEasy2, the VLM-only prediction is right. The YOLO+VLM "
                    "version turns that into six heavy water bottles.",
                )
            ]

        def get_node(self, node_id: str) -> Node | None:
            return Node(id=node_id, kind=NodeKind.chunk, title=node_id, text="chunk text")

        def list_edges(self, node_id: str) -> list[Edge]:
            return []

    flow = object.__new__(RetrieveFlow)
    flow.graph_store = StubGraphStore()
    flow.vector_store = StubVectorStore()

    bundle = flow.retrieve(
        "What specific error does YOLO+VLM cause in the easy scene SelfCheckoutEasy2?",
        limit=5,
        query_type=QueryType.proper_noun,
    )

    assert answer in [hit.node_id for hit in bundle.hits]


def test_the_reranker_reads_windows_without_the_questions_stopwords(tmp_path) -> None:
    # Step 36: a window built from "what", "does" ... would chase function words.
    from rca.config.settings import Settings
    from rca.flows.retrieve_flow import STOPWORDS

    settings = Settings(
        data_dir=tmp_path, graph_db_path=tmp_path / "g.sqlite3", vector_dir=tmp_path / "v"
    )
    assert RetrieveFlow(settings=settings)._reranker.stopwords == frozenset(STOPWORDS)


def test_reference_lists_and_contents_pages_go_below_every_other_passage() -> None:
    # Step 37: a bibliography matches a question's words without answering it.
    ids = [f"chk:pdf/sgvl:000{i}" for i in range(7)]
    sections = {ids[0]: "references", ids[2]: "contents", ids[3]: "appendix"}
    flow = _flow_for_named_paper(ids, [], sections)

    hits = [h.node_id for h in flow.retrieve("How does SGVL fuse scene graphs?", limit=5).hits]
    few = [h.node_id for h in flow.retrieve("How does SGVL fuse scene graphs?", limit=7).hits]

    assert hits == [ids[1], ids[3], ids[4], ids[5], ids[6]]  # appendices are not down-weighted
    assert few[-2:] == [ids[0], ids[2]]  # kept, last, when there is room
    assert flow.retrieve("How does SGVL fuse scene graphs?", limit=5).rerank_max == 0.9


def test_a_question_about_references_keeps_them_where_they_rank() -> None:
    ids = [f"chk:pdf/sgvl:000{i}" for i in range(7)]
    flow = _flow_for_named_paper(ids, [], {ids[0]: "references"})

    for question in (
        "Which references does SGVL cite for scene graphs?",
        "What bibliography entry is [12]?",
    ):
        assert flow.retrieve(question, limit=5).hits[0].node_id == ids[0], question


def test_a_named_papers_reference_list_does_not_take_its_slot() -> None:
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"{survey}:0000", "chk:pdf/sgvl:0001", f"{survey}:0001", "chk:pdf/sgvl:0002"]
    within_ids = [f"{survey}:0230", f"{survey}:0042", f"{survey}:0007", f"{survey}:0000"]
    flow = _flow_for_named_paper(vector_ids, within_ids, {f"{survey}:0230": "references"})

    hits = [h.node_id for h in flow.retrieve("SGVL and the VLM survey on fusion?", limit=4).hits]

    assert f"{survey}:0230" not in hits
    assert hits[0] == f"{survey}:0042" and hits[2] == f"{survey}:0007"


def test_the_reserved_slot_does_not_go_to_another_papers_reference_list() -> None:
    # Step 37: another paper's bibliography names the paper asked about, and adds nothing.
    ids = [f"chk:pdf/sgvl:000{i}" for i in range(6)] + ["chk:pdf/other:0050"]
    flow = _flow_for_named_paper(ids, [], {"chk:pdf/other:0050": "references"})

    hits = [h.node_id for h in flow.retrieve("How does SGVL fuse scene graphs?", limit=5).hits]
    asked = [h.node_id for h in flow.retrieve("Which papers cite SGVL?", limit=5).hits]

    assert hits == ids[:5]
    assert asked[-1] == "chk:pdf/other:0050"  # a question about citations may still get it


def test_robotics_uses_of_reference_keep_the_reference_list_last() -> None:
    # Review of step 37: "reference frame" is not a question about the bibliography.
    from rca.flows.retrieve_flow import asks_for_references

    for question in (
        "Which reference frame does SGVL use?",
        "How is the reference trajectory tracked?",
        "Is there a reference implementation?",
    ):
        assert not asks_for_references(question), question
    for question in (
        "Which references does it list?",
        "Which works are referenced for grasping?",
        "Who is cited for bin packing?",
        "What does the reference list include?",
        "Show the bibliography entry for SayPlan.",
    ):
        assert asks_for_references(question), question


def test_a_camel_case_name_that_starts_one_title_names_that_paper() -> None:
    # Step 38a: "AutoBag" in cross-008 named nothing, so the paper could lose its only slot.
    from rca.flows.retrieve_flow import short_named_sources

    titles = TITLES | {
        "src:pdf/autobag": "AutoBag: Learning to Open Plastic Bags and Insert Objects",
        "src:pdf/open": "Open-World_Object_Manipulation_using_Pre-Trained_Models",
        "src:pdf/jam": "Jampacker_An_Efficient_and_Reliable_Robotic_Bin_Packing_System",
    }
    assert short_named_sources("Compare AutoBag and SayPlan.", titles) == [
        ("src:pdf/autobag", "Compare and SayPlan."),
        ("src:pdf/sayplan", "Compare AutoBag and ."),
    ]
    assert short_named_sources("How does JamPacker pack?", titles) == [
        ("src:pdf/jam", "How does pack?")
    ]
    # lower case, plain or hyphenated words, and words later in a title name nothing
    assert short_named_sources("autobag and Open-World manipulation, Grounding?", titles) == []
    # two titles start with it: ambiguous
    twins = titles | {"src:pdf/sayplan2": "SayPlan_2_Faster_Planning"}
    assert short_named_sources("What is SayPlan?", twins) == []
    assert short_named_sources("SayPlan vs SayPlan?", titles) == [("src:pdf/sayplan", "vs ?")]


def test_retrieve_places_a_second_named_paper_without_taking_the_firsts_slot() -> None:
    # cross-008: "the grocery bagging paper and AutoBag" kept only the first paper.
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"chk:pdf/sgvl:000{i}" for i in range(5)]
    within = {SURVEY: [f"{survey}:0042"], "src:pdf/sayplan": ["chk:pdf/sayplan:0003"]}
    flow = _flow_for_named_paper(vector_ids, within)

    hits = flow.retrieve("How do the VLM survey and SayPlan use graphs?", limit=5).hits

    assert [h.node_id for h in hits] == [
        "chk:pdf/sgvl:0000",
        "chk:pdf/sgvl:0001",
        "chk:pdf/sgvl:0002",
        "chk:pdf/sayplan:0003",
        f"{survey}:0042",
    ]
    assert flow.vector_store.within_query == (
        "How do the VLM survey and use graphs?",
        "src:pdf/sayplan",
    )
    assert hits[3].metadata["named_paper"] is True


def test_retrieve_brings_in_a_paper_named_by_its_short_name_only_when_missing() -> None:
    vector_ids = ["chk:pdf/sayplan:0000"] + [f"chk:pdf/sgvl:000{i}" for i in range(4)]
    flow = _flow_for_named_paper(vector_ids, {"src:pdf/sayplan": ["chk:pdf/sayplan:0042"]})

    hits = flow.retrieve("What does SayPlan search over?", limit=3).hits
    missed = (
        _flow_for_named_paper(
            [f"chk:pdf/sgvl:000{i}" for i in range(5)],
            {"src:pdf/sayplan": ["chk:pdf/sayplan:0042"]},
        )
        .retrieve("What does SayPlan search over?", limit=3)
        .hits
    )

    # already in the top: its ranked passage stays (a search inside it read worse, step 38a)
    assert [h.node_id for h in hits] == [
        "chk:pdf/sayplan:0000",
        "chk:pdf/sgvl:0000",
        "chk:pdf/sgvl:0001",
    ]
    assert [h.node_id for h in missed] == [
        "chk:pdf/sgvl:0000",
        "chk:pdf/sgvl:0001",
        "chk:pdf/sayplan:0042",
    ]
    # one slot is the best hit and the gate's score: never traded for the named paper
    alone = (
        _flow_for_named_paper(
            [f"chk:pdf/sgvl:000{i}" for i in range(5)],
            {"src:pdf/sayplan": ["chk:pdf/sayplan:0042"]},
        )
        .retrieve("What does SayPlan search over?", limit=1)
        .hits
    )
    assert [h.node_id for h in alone] == ["chk:pdf/sgvl:0000"]


def test_short_names_many_papers_use_are_terms_and_name_nothing() -> None:
    from rca.flows.retrieve_flow import short_named_sources

    titles = TITLES | {"src:pdf/lidar": "LiDAR_Gaussian_Splatting_for_Driving"}
    mentions = {"lidar": 180, "sayplan": 10}
    common = lambda name: mentions.get(name.lower(), 0) > 20  # noqa: E731
    assert short_named_sources("How does SayPlan use LiDAR?", titles, common) == [
        ("src:pdf/sayplan", "How does use LiDAR?")
    ]


def test_a_named_paper_in_the_top_keeps_its_slot_whatever_the_order_of_names() -> None:
    # Review of step 38a: the reference (always placed first) took SayPlan's only slot.
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"chk:pdf/sgvl:000{i}" for i in range(4)] + ["chk:pdf/sayplan:0007"]
    within = {SURVEY: [f"{survey}:0042"], "src:pdf/sayplan": ["chk:pdf/sayplan:0042"]}
    flow = _flow_for_named_paper(vector_ids, within)

    hits = flow.retrieve("How do SayPlan and the VLM survey use graphs?", limit=5).hits

    assert [h.node_id for h in hits] == [
        "chk:pdf/sgvl:0000",
        "chk:pdf/sgvl:0001",
        "chk:pdf/sgvl:0002",
        f"{survey}:0042",
        "chk:pdf/sayplan:0007",
    ]


def test_a_second_named_paper_takes_a_slot_from_one_that_holds_several() -> None:
    # Review of step 38a: the reference held every slot after the first, so SayPlan was dropped.
    survey = f"chk:{SURVEY[4:]}"
    vector_ids = [f"{survey}:000{i}" for i in range(5)]
    within = {
        SURVEY: [f"{survey}:004{i}" for i in range(5)],
        "src:pdf/sayplan": ["chk:pdf/sayplan:0042"],
    }
    flow = _flow_for_named_paper(vector_ids, within)

    hits = flow.retrieve("How do the VLM survey and SayPlan use graphs?", limit=5).hits

    assert [h.node_id for h in hits][-1] == "chk:pdf/sayplan:0042"
    assert sum(h.node_id.startswith(survey) for h in hits) == 4


def test_a_passage_a_short_name_brings_in_never_moves_the_gate() -> None:
    # A short name can still be a term the count missed: its passage must not open the gate.
    flow = _flow_for_named_paper(
        [f"chk:pdf/sgvl:000{i}" for i in range(5)], {"src:pdf/sayplan": ["chk:pdf/sayplan:0042"]}
    )
    flow._reranker.placed_score = 4.0

    bundle = flow.retrieve("What does SayPlan search over?", limit=5)

    assert bundle.hits[-1].node_id == "chk:pdf/sayplan:0042"
    assert "rerank_score" not in bundle.hits[-1].metadata
    assert bundle.top_rerank_score() < 4.0
