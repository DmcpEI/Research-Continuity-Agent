from __future__ import annotations

import time

import pytest

from rca.config.settings import Settings
from rca.contracts.nodes import Node, NodeKind
from rca.contracts.trace import QueryTrace
from rca.flows.generate_flow import GenerateFlow, SelectedText
from rca.flows.retrieve_flow import NamedPaper, RetrievalBundle, RetrievalHit
from rca.llm.client import ChatResponse, LLMClient
from rca.retrieval.query_classifier import QueryType


class StubLLMClient(LLMClient):
    def __init__(self, responses: list[str] | None = None) -> None:
        self.model = "stub-model"
        self.calls = 0
        self.last_messages = None
        self.responses = responses or [
            "JamPacker components planning recovery packing efficiency",
            "JamPacker combines planning and recovery modules. [[src:pdf/jampacker]]",
        ]

    def chat(self, messages):
        self.calls += 1
        self.last_messages = messages
        index = min(self.calls - 1, len(self.responses) - 1)
        return ChatResponse(
            text=self.responses[index],
            raw={
                "prompt_eval_count": 11 if self.calls == 1 else 29,
                "eval_count": 4 if self.calls == 1 else 8,
            },
        )

    def embed(self, texts: list[str], dimensions: int = 32) -> list[list[float]]:
        raise NotImplementedError


class StubRetrieveFlow:
    def __init__(self, score: float = 0.92, rerank_score: float | None = None) -> None:
        self.score = score
        self.rerank_score = rerank_score
        self.queries: list[str] = []
        self.query_types: list[QueryType | None] = []
        self.graph_store = None

    def retrieve(
        self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
    ) -> RetrievalBundle:
        self.queries.append(query)
        self.query_types.append(query_type)
        return RetrievalBundle(
            query=query,
            hits=[
                RetrievalHit(
                    node_id="src:pdf/jampacker",
                    score=self.score,
                    title="JamPacker",
                    excerpt=(
                        "JamPacker uses planning and recovery modules for robotic bin packing "
                        "and placement heuristics."
                    ),
                    metadata={}
                    if self.rerank_score is None
                    else {"rerank_score": self.rerank_score},
                )
            ],
            related_edges=[],
            trace=trace,
        )


def test_generate_answer_conversational_skips_retrieval() -> None:
    class ExplodingRetrieveFlow(StubRetrieveFlow):
        def retrieve(
            self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
        ) -> RetrievalBundle:
            raise AssertionError("retrieval should be skipped for conversational queries")

    llm = StubLLMClient(responses=["Yes, I can see our prior messages."])
    flow = GenerateFlow(retrieve_flow=ExplodingRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer(
        "Why didn't you respond?",
        conversation_messages=[
            {"role": "user", "content": "Is there a paper about LLM-Pack?"},
            {"role": "assistant", "content": "Yes, I found it."},
        ],
    )

    assert result.abstained is False
    assert result.grounded is False
    assert result.citations == []
    assert "prior messages" in result.answer


def test_generate_answer_empty_response_falls_back_to_title() -> None:
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient(responses=[""]))

    result = flow.generate_answer("Is JamPacker in the database?")

    assert result.abstained is False
    assert result.grounded is False
    assert "missing_citation" in result.failure_labels
    assert "JamPacker" in result.answer
    assert "src:pdf/jampacker" in result.answer
    assert "couldn't generate a summary" in result.answer


def test_generate_answer_empty_response_generic_fallback_for_conceptual_query() -> None:
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient(responses=[""]))

    result = flow.generate_answer("What approaches exist for robotic bin packing?")

    assert result.abstained is False
    assert result.grounded is False
    assert "missing_citation" in result.failure_labels
    assert "relevant sources" in result.answer


def test_generate_answer_attaches_query_trace() -> None:
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient())

    result = flow.generate_answer("what approaches exist for robotic bin packing?")

    assert result.abstained is False
    assert result.trace is not None
    assert result.trace.model == "stub-model"
    assert result.trace.query_type == "conceptual"
    assert result.trace.rewritten_query is not None
    assert result.trace.context_node_ids == ["src:pdf/jampacker"]
    assert [stage.name for stage in result.trace.stages] == ["llm_rewrite", "llm_generate"]
    assert result.trace.prompt_tokens == 40
    assert result.trace.completion_tokens == 12
    assert result.trace.total_latency_ms > 0.0


def test_generate_answer_abstains_on_missing_information_signal() -> None:
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(),
        llm_client=StubLLMClient(
            responses=[
                "JamPacker components planning recovery packing efficiency",
                "The provided context does not contain information about the requested metric.",
            ]
        ),
    )

    result = flow.generate_answer("What metric was not reported?")

    assert result.abstained is True
    assert result.grounded is False
    assert result.citations == []
    # An uncited refusal is unchecked, so the plain refusal is shown (step 27).
    assert result.answer == GenerateFlow.NO_EVIDENCE_ANSWER


def test_generate_answer_does_not_abstain_when_hedged_response_includes_citation() -> None:
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(score=0.92),
        llm_client=StubLLMClient(
            responses=[
                "JamPacker components planning recovery packing efficiency",
                "The provided context does not contain information about the requested metric, but it does describe JamPacker's core modules. [[src:pdf/jampacker]]",
            ]
        ),
    )

    result = flow.generate_answer("What metric was not reported?")

    assert result.abstained is False
    assert result.grounded is True
    assert result.outcome == "partial"  # the reply says part of what was asked is missing
    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]
    assert result.answer.endswith("[[src:pdf/jampacker]]")


def test_generate_answer_abstains_on_hedged_citation_when_retrieval_confidence_is_low() -> None:
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(score=0.40),
        llm_client=StubLLMClient(
            responses=[
                "JamPacker components planning recovery packing efficiency",
                "The provided context does not contain information about the requested metric. [[src:pdf/jampacker]]",
            ]
        ),
    )

    result = flow.generate_answer("What metric was not reported?")

    assert result.abstained is True
    assert result.grounded is False
    assert result.citations == []
    # The cited hedge fails the support check (its words are not in the passage), so it may hide
    # a rejected claim: the plain refusal is shown instead of the model's words (step 27).
    assert "unsupported_claim" in result.failure_labels
    assert result.answer == GenerateFlow.NO_EVIDENCE_ANSWER


def test_generate_answer_marks_uncited_supported_answer_as_ungrounded() -> None:
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(),
        llm_client=StubLLMClient(
            responses=[
                "JamPacker components planning recovery packing efficiency",
                "JamPacker combines planning and recovery modules.",
            ]
        ),
    )

    result = flow.generate_answer("What are the two main components of JamPacker?")

    assert result.abstained is False
    assert result.grounded is False
    assert result.citations == []
    assert result.failure_labels == ["missing_citation"]
    assert not result.answer.endswith("[[src:pdf/jampacker]]")


def test_generate_answer_normalizes_single_bracket_citations_when_resolvable() -> None:
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(),
        llm_client=StubLLMClient(
            responses=[
                "JamPacker combines planning and recovery modules. [src:pdf/jampacker]",
            ]
        ),
    )

    result = flow.generate_answer("What are the two main components of JamPacker?")

    assert result.abstained is False
    assert result.grounded is True
    assert result.answer.endswith("[[src:pdf/jampacker]]")
    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]


def test_generate_answer_skips_rewrite_for_proper_noun_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retrieve_flow = StubRetrieveFlow()
    flow = GenerateFlow(
        retrieve_flow=retrieve_flow,
        llm_client=StubLLMClient(
            responses=["DBLF is the heuristic used by JamPacker. [[src:pdf/jampacker]]"]
        ),
    )

    def fail_rewrite(query: str, trace=None) -> str:
        raise AssertionError("proper_noun queries should skip rewrite")

    monkeypatch.setattr(flow, "_rewrite_query", fail_rewrite)

    result = flow.generate_answer("What is DBLF in JamPacker?")

    assert result.trace is not None
    assert result.trace.query_type == "proper_noun"
    assert [stage.name for stage in result.trace.stages] == ["llm_generate"]
    assert retrieve_flow.queries == ["What is DBLF in JamPacker?"]
    assert retrieve_flow.query_types == [QueryType.proper_noun]
    assert "rewrite skipped: proper_noun query" in result.trace.warnings


def test_generate_answer_keeps_rewrite_for_conceptual_queries() -> None:
    retrieve_flow = StubRetrieveFlow()
    flow = GenerateFlow(
        retrieve_flow=retrieve_flow,
        llm_client=StubLLMClient(
            responses=[
                "robotic bin packing methods heuristics planning placement stability",
                "Robotic bin packing combines planning and placement heuristics. [[src:pdf/jampacker]]",
            ]
        ),
    )

    result = flow.generate_answer("what approaches exist for robotic bin packing?")

    assert result.trace is not None
    assert result.trace.query_type == "conceptual"
    assert "llm_rewrite" in [stage.name for stage in result.trace.stages]
    assert retrieve_flow.queries == [result.trace.rewritten_query]
    assert retrieve_flow.queries[0] != "what approaches exist for robotic bin packing?"
    assert "robotic" in retrieve_flow.queries[0]
    assert "packing" in retrieve_flow.queries[0]
    assert retrieve_flow.query_types == [QueryType.conceptual]


def test_generate_answer_includes_conversation_history_in_prompt() -> None:
    llm = StubLLMClient(
        responses=[
            "robotic bin packing methods heuristics planning placement stability",
            "JamPacker combines planning and recovery modules. [[src:pdf/jampacker]]",
        ]
    )
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm)

    flow.generate_answer(
        "Can you be more specific?",
        conversation_messages=[
            {"role": "user", "content": "What approaches exist for robotic bin packing?"},
            {"role": "assistant", "content": "Two approaches are compared in JamPacker."},
        ],
    )

    assert llm.last_messages is not None
    prompt = llm.last_messages[-1].content
    assert "Conversation history:" in prompt
    assert "- User: What approaches exist for robotic bin packing?" in prompt
    assert "- Assistant: Two approaches are compared in JamPacker." in prompt


def test_with_chosen_sources_earlier_turns_are_not_in_the_prompt() -> None:
    # Step 64: they can hold facts and names of papers that are not chosen now.
    class RecordingRetrieveFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, within=None, **_):
            self.within = within
            return super().retrieve(query, limit, trace, query_type)

    turns = [
        {"role": "user", "content": "What approaches exist for robotic bin packing?"},
        {"role": "assistant", "content": "Two approaches are compared in JamPacker."},
    ]
    question = "How does the planner of this system decide where the next box goes in a full bin?"

    def prompt(**options) -> tuple[str, object]:
        llm = StubLLMClient(responses=[question, "planner", "It plans. [[src:pdf/jampacker]]"])
        flow = GenerateFlow(retrieve_flow=RecordingRetrieveFlow(), llm_client=llm)
        flow.generate_answer(question, conversation_messages=turns, **options)
        return llm.last_messages[-1].content, flow.retrieve_flow.within

    text, within = prompt()
    assert "Two approaches are compared" in text and within is None
    text, within = prompt(source_ids=["src:pdf/jampacker"])
    assert "Two approaches are compared" not in text and set(within) == {"src:pdf/jampacker"}
    assert "What approaches exist for robotic bin packing?" not in text


def test_a_second_search_keeps_to_the_chosen_sources() -> None:
    # When the extended question finds no text, the user's own words are searched.
    searches: list[object] = []

    class TextlessRetrieveFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, within=None, **_):
            searches.append(within)
            return super().retrieve(query, limit, trace, query_type)

    flow = GenerateFlow(retrieve_flow=TextlessRetrieveFlow(), llm_client=StubLLMClient())
    flow._build_context = lambda hits: ""
    flow.generate_answer("How does the planner decide what to do?", source_ids=["src:pdf/a"])
    assert searches == [{"src:pdf/a"}] * 2


def test_sanitize_rewritten_query_appends_additional_terms_to_original() -> None:
    original = "Why does the MoMa-LLM paper introduce AUC-E in addition to success and SPL?"

    rewritten = GenerateFlow.sanitize_rewritten_query(
        original,
        "MoMa-LLM AUC-E evaluation metrics",
    )

    assert rewritten == f"{original} MoMa-LLM AUC-E evaluation metrics"


def test_sanitize_rewritten_query_rejects_suspicious_tokens() -> None:
    original = "What two data sources does SGVL train on jointly, and why are they combined?"

    rewritten = GenerateFlow.sanitize_rewritten_query(
        original,
        "SGVL combined rationalespNetGraphVLTensoRFsNeRFmulti-modalintegrationheterogeneousdatafusionmachinelearningcross-domaingeneralization",
    )

    assert rewritten == original


def test_generate_answer_keeps_a_citation_copied_with_capital_letters() -> None:
    # Seen at 2,500 papers: the model wrote "3D_Priors" from the title into a lower-case ID,
    # and the only correct citation was dropped (step 19).
    llm = StubLLMClient(
        responses=["JamPacker uses planning and recovery modules. [[src:pdf/JamPacker]]"]
    )
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("What modules does JamPacker use?")

    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]
    assert "[[src:pdf/jampacker]]" in result.answer
    assert result.abstained is False


def test_generate_answer_keeps_a_single_bracket_citation_copied_with_capital_letters() -> None:
    llm = StubLLMClient(
        responses=["JamPacker uses planning and recovery modules. [src:pdf/JamPacker]"]
    )
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("What modules does JamPacker use?")

    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]
    assert "[[src:pdf/jampacker]]" in result.answer


def test_generate_answer_lists_a_paper_once_when_the_reply_cites_several_of_its_chunks() -> None:
    class TwoChunkRetrieveFlow(StubRetrieveFlow):
        def retrieve(
            self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
        ) -> RetrievalBundle:
            bundle = super().retrieve(query, limit, trace, query_type)
            chunks = [
                RetrievalHit(
                    node_id=f"chk:pdf/jampacker:000{n}",
                    score=0.9,
                    title=f"JamPacker chunk {n}",
                    excerpt="JamPacker uses planning and recovery modules for bin packing.",
                )
                for n in (1, 2)
            ]
            return bundle.model_copy(update={"hits": [*bundle.hits, *chunks]})

    llm = StubLLMClient(
        responses=[
            "JamPacker plans placements [[chk:pdf/jampacker:0001]] and recovers from failures "
            "[[chk:pdf/jampacker:0002]], with modules for bin packing [[src:pdf/jampacker]]."
        ]
    )
    flow = GenerateFlow(retrieve_flow=TwoChunkRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("What modules does JamPacker use?")

    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]
    assert result.abstained is False


def test_generate_answer_reads_a_reply_full_of_unclosed_markers_in_linear_time() -> None:
    # Each "[[src:" used to scan to the end of the reply: 20,000 of them took seconds per pass.
    # The real marker comes first so the unclosed run after it is scanned on every pass.
    for opener in ("[[src:", "[src:"):
        reply = "JamPacker uses planning modules [[src:pdf/jampacker]]. " + opener * 20_000
        flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient([reply]))

        started = time.perf_counter()
        result = flow.generate_answer("What modules does JamPacker use?")

        assert time.perf_counter() - started < 1.0, opener
        assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]


def test_generate_answer_keeps_the_citation_after_an_unclosed_marker() -> None:
    reply = "JamPacker uses planning [[src: and recovery modules [[src:pdf/jampacker]]."
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient([reply]))

    result = flow.generate_answer("What modules does JamPacker use?")

    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]


def test_generate_answer_resolves_chunk_citation_to_parent_source_without_source_hit() -> None:
    class StubGraphStore:
        def experiment_versions(self) -> list:
            return []

        def get_node(self, node_id: str) -> Node | None:
            if node_id == "src:pdf/jampacker":
                return Node(
                    id=node_id,
                    kind=NodeKind.paper,
                    title="JamPacker",
                    text="JamPacker source preview",
                )
            return None

    class ChunkOnlyRetrieveFlow(StubRetrieveFlow):
        def __init__(self) -> None:
            super().__init__()
            self.graph_store = StubGraphStore()

        def retrieve(
            self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
        ) -> RetrievalBundle:
            self.queries.append(query)
            self.query_types.append(query_type)
            return RetrievalBundle(
                query=query,
                hits=[
                    RetrievalHit(
                        node_id="chk:pdf/jampacker:0001",
                        score=0.91,
                        title="JamPacker chunk",
                        excerpt="DBLF is described in this chunk.",
                        metadata={"source_id": "src:pdf/jampacker"},
                    )
                ],
                related_edges=[],
                trace=trace,
            )

    flow = GenerateFlow(
        retrieve_flow=ChunkOnlyRetrieveFlow(),
        llm_client=StubLLMClient(
            responses=["DBLF is a JamPacker heuristic. [[chk:pdf/jampacker:0001]]"]
        ),
    )

    result = flow.generate_answer("What is DBLF in JamPacker?")

    assert result.abstained is False
    assert result.grounded is True
    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]


def test_generate_answer_rerank_gate_abstains_without_llm_generation() -> None:
    llm = StubLLMClient()
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(rerank_score=-8.0),
        llm_client=llm,
    )

    result = flow.generate_answer("Is JamPacker in the database?")

    assert result.abstained is True
    assert result.grounded is False
    assert result.failure_labels == ["low_rerank_score", "low_retrieval_confidence"]
    assert llm.calls == 0


def test_generate_answer_rerank_gate_passes_strong_match() -> None:
    llm = StubLLMClient(
        responses=["JamPacker combines planning and recovery. [[src:pdf/jampacker]]"]
    )
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(rerank_score=5.0),
        llm_client=llm,
    )

    result = flow.generate_answer("Is JamPacker in the database?")

    assert result.abstained is False
    assert "low_rerank_score" not in result.failure_labels
    assert llm.calls == 1


def test_generate_answer_rerank_gate_leaves_a_weak_but_related_match_to_the_model() -> None:
    # -5.0 sits between the old gate (-3.618) and the excerpt's floor (-7.0). Weak matches like
    # this one were answered correctly end to end on dev once the facts check existed (step 19).
    llm = StubLLMClient(
        responses=["JamPacker combines planning and recovery. [[src:pdf/jampacker]]"]
    )
    flow = GenerateFlow(
        settings=Settings(reranker_input="excerpt"),
        retrieve_flow=StubRetrieveFlow(rerank_score=-5.0),
        llm_client=llm,
    )

    result = flow.generate_answer("What does JamPacker combine?")

    assert result.abstained is False
    assert "low_rerank_score" not in result.failure_labels
    assert llm.calls == 1


def test_the_rerank_gate_leaves_a_question_about_one_named_paper_to_the_model() -> None:
    # Step 48: rows of numbers score as low as unrelated text, so the gate refused questions
    # about a table whose row was in the context.
    class NamedPaperRetrieveFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
            bundle = super().retrieve(query, limit, trace, query_type)
            return bundle.model_copy(update={"about_named_paper": True})

    def ask(reply):
        llm = StubLLMClient(responses=[reply])
        flow = GenerateFlow(
            settings=Settings(facts_check_enabled=False),
            retrieve_flow=NamedPaperRetrieveFlow(rerank_score=-11.0),
            llm_client=llm,
        )
        result = flow.generate_answer("What does the JamPacker paper combine?")
        assert llm.calls == 1 and "low_rerank_score" not in result.failure_labels
        return result

    assert ask("JamPacker combines planning and recovery. [[src:pdf/jampacker]]").grounded
    # the model still declines what the paper does not say
    assert ask("The provided context does not contain this.").abstained


def test_an_answer_and_a_refusal_say_which_paper_a_description_was_read_as() -> None:
    # Step 54: "the Llama paper" may name a stored paper that only uses Llama.
    class ReadAsRetrieveFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
            bundle = super().retrieve(query, limit, trace, query_type)
            if not self.in_context:
                bundle.hits[0].node_id, bundle.hits[0].score = "chk:pdf/jampacker:0001", 0.1
            update = {"named_paper": read_as, "missing_papers": ["the GPT-4 paper"]}
            return bundle.model_copy(update=update | ({"hits": []} if self.no_hits else {}))

    read_as = NamedPaper(description="the Llama paper", title="Chapter-Llama")

    def ask(reply, rerank_score=3.0, in_context=True, no_hits=False):
        ReadAsRetrieveFlow.in_context = in_context
        ReadAsRetrieveFlow.no_hits = no_hits
        flow = GenerateFlow(
            settings=Settings(facts_check_enabled=False),
            retrieve_flow=ReadAsRetrieveFlow(rerank_score=rerank_score),
            llm_client=StubLLMClient(responses=[reply]),
        )
        return flow.generate_answer("What does the Llama paper combine?")

    answered = ask("JamPacker combines planning and recovery. [[src:pdf/jampacker]]")
    declined = ask("The provided context does not contain this.")
    gated = ask("unused", rerank_score=-11.0)
    assert (answered.grounded, declined.abstained) == (True, True)
    assert "low_rerank_score" in gated.failure_labels
    empty = ask("unused", in_context=False)
    assert "empty_context" in empty.failure_labels
    assert [r.named_paper for r in (answered, declined, gated, empty)] == [read_as] * 4
    nothing = ask("unused", no_hits=True)
    assert "empty_retrieval" in nothing.failure_labels
    for result in (answered, declined, gated, empty, nothing):
        assert result.missing_papers == ["the GPT-4 paper"]  # step 55


def test_the_retry_with_the_raw_question_decides_whether_the_gate_applies() -> None:
    class RetryRetrieveFlow(StubRetrieveFlow):
        def __init__(self, about: list[bool]) -> None:
            super().__init__(rerank_score=-11.0)
            self.about = about

        def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
            bundle = super().retrieve(query, limit, trace, query_type)
            if len(self.queries) == 1:  # the rewritten question: nothing for the context
                bundle.hits[0].node_id, bundle.hits[0].score = "chk:pdf/jampacker:0001", 0.1
            return bundle.model_copy(update={"about_named_paper": self.about.pop(0)})

    for about, asked in (([False, True], 1), ([True, False], 0)):
        llm = StubLLMClient(responses=["JamPacker combines planning. [[src:pdf/jampacker]]"])
        retrieve_flow = RetryRetrieveFlow(about)
        flow = GenerateFlow(retrieve_flow=retrieve_flow, llm_client=llm)
        flow._rewrite_query = lambda query, trace=None: query + " heuristics"
        flow.generate_answer("how are boxes stacked in tight spaces")
        assert len(retrieve_flow.queries) == 2 and llm.calls == asked


def test_generate_answer_rerank_gate_reads_the_best_score_of_the_whole_pool() -> None:
    # A named paper's passages can replace the hit that held the best score (step 21); the gate
    # asks whether retrieval found anything related, so it reads the pool's best score.
    class PassagesRetrieveFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
            bundle = super().retrieve(query, limit, trace, query_type)
            return bundle.model_copy(update={"rerank_max": 3.0})

    llm = StubLLMClient(
        responses=["JamPacker combines planning and recovery. [[src:pdf/jampacker]]"]
    )
    flow = GenerateFlow(retrieve_flow=PassagesRetrieveFlow(rerank_score=-8.0), llm_client=llm)

    result = flow.generate_answer("What does JamPacker combine?")

    assert result.abstained is False
    assert llm.calls == 1


def test_generate_answer_prompt_spells_out_citation_tag_and_reminder() -> None:
    llm = StubLLMClient()
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm)

    flow.generate_answer("How does JamPacker handle recovery?")

    assert llm.last_messages is not None
    prompt = llm.last_messages[-1].content
    assert "[1] JamPacker (cite as [[1]])" in prompt
    # The reminder comes after the question, as the last thing the model reads.
    assert prompt.index("Question: How does JamPacker handle recovery?") < prompt.index(
        GenerateFlow.CITATION_REMINDER
    )
    assert prompt.endswith(GenerateFlow.CITATION_REMINDER)


def test_conversational_prompt_has_no_citation_reminder() -> None:
    llm = StubLLMClient(responses=["Yes, I can see our prior messages."])
    retrieve_flow = StubRetrieveFlow()
    flow = GenerateFlow(retrieve_flow=retrieve_flow, llm_client=llm)

    flow.generate_answer(
        "Why didn't you respond?",
        conversation_messages=[{"role": "user", "content": "Is there a paper about LLM-Pack?"}],
    )

    assert retrieve_flow.queries == []  # conversational path: no context, nothing to cite
    assert llm.last_messages is not None
    assert GenerateFlow.CITATION_REMINDER not in llm.last_messages[-1].content


class LongTextRetrieveFlow(StubRetrieveFlow):
    TAIL = "Its fallback routine re-plans whenever a grasp slips."

    def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
        bundle = super().retrieve(query, limit=limit, trace=trace, query_type=query_type)
        hit = bundle.hits[0]
        full = hit.excerpt + " " + "filler " * 40 + self.TAIL
        bundle.hits[0] = hit.model_copy(update={"text": full, "excerpt": full[:240]})
        return bundle


def test_prompt_gives_the_model_full_hit_text_not_the_short_excerpt() -> None:
    llm = StubLLMClient()
    flow = GenerateFlow(retrieve_flow=LongTextRetrieveFlow(), llm_client=llm)

    flow.generate_answer("How does JamPacker handle recovery?")

    assert llm.last_messages is not None
    assert LongTextRetrieveFlow.TAIL in llm.last_messages[-1].content


def test_grounding_check_accepts_claims_supported_past_the_excerpt_cut() -> None:
    # Cites the hit, but every content word comes from text after the 240-char excerpt.
    llm = StubLLMClient(
        responses=[
            "rewrite",
            "The fallback routine re-plans whenever a grasp slips. [[src:pdf/jampacker]]",
        ]
    )
    flow = GenerateFlow(retrieve_flow=LongTextRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("What happens when a grasp slips?")

    assert result.grounded is True
    assert "unsupported_claim" not in result.failure_labels


def test_grounding_check_still_flags_a_cited_claim_with_no_support_in_the_text() -> None:
    llm = StubLLMClient(
        # One response for every call, whether or not the query rewrite runs.
        responses=["A quadruped base maps terrain using lidar sweeps. [[src:pdf/jampacker]]"]
    )
    flow = GenerateFlow(retrieve_flow=LongTextRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.grounded is False
    assert "unsupported_claim" in result.failure_labels


_REWRITE = "JamPacker components planning recovery packing efficiency"
_CONCEPTUAL = "what approaches exist for robotic bin packing?"  # rewritten, so two LLM calls


class _NoHitsRetrieveFlow(StubRetrieveFlow):
    def retrieve(
        self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
    ) -> RetrievalBundle:
        return RetrievalBundle(query=query, hits=[], related_edges=[], trace=trace)


class _WeakChunkRetrieveFlow(StubRetrieveFlow):
    """Only a low-scoring chunk comes back, so no hit is selected as context."""

    def retrieve(
        self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
    ) -> RetrievalBundle:
        hit = RetrievalHit(node_id="chk:pdf/jampacker:0001", score=0.30, title="", excerpt="x")
        return RetrievalBundle(query=query, hits=[hit], related_edges=[], trace=trace)


@pytest.mark.parametrize(
    ("retrieve_flow", "responses", "query", "expected"),
    [
        (StubRetrieveFlow(), ["Yes, I can see it."], "Why didn't you respond?", "conversational"),
        (_NoHitsRetrieveFlow(), [_REWRITE], _CONCEPTUAL, "not_found"),
        (_WeakChunkRetrieveFlow(), [_REWRITE], _CONCEPTUAL, "not_found"),
        (
            StubRetrieveFlow(rerank_score=-8.0),
            [_REWRITE],
            _CONCEPTUAL,
            "not_found",
        ),
        (
            StubRetrieveFlow(score=0.40),
            [_REWRITE, "The provided context does not contain this. [[src:pdf/jampacker]]"],
            _CONCEPTUAL,
            "not_found",
        ),
        (
            StubRetrieveFlow(),
            [_REWRITE, "JamPacker combines planning and recovery modules. [[src:pdf/jampacker]]"],
            _CONCEPTUAL,
            "answered",
        ),
        (
            StubRetrieveFlow(),
            [_REWRITE, "JamPacker combines planning and recovery modules."],
            _CONCEPTUAL,
            "unverified",
        ),
    ],
    ids=[
        "question-about-the-chat",
        "empty-retrieval",
        "empty-context",
        "rerank-gate",
        "post-generation-refusal",
        "cited",
        "uncited",
    ],
)
def test_generate_answer_reports_one_outcome_per_path(
    retrieve_flow, responses, query, expected
) -> None:
    flow = GenerateFlow(retrieve_flow=retrieve_flow, llm_client=StubLLMClient(responses=responses))

    result = flow.generate_answer(query)

    assert result.outcome == expected
    assert result.answer.strip()
    # The legacy flags are views of the outcome and are still serialised for old readers.
    dumped = result.model_dump(mode="json")
    assert dumped["outcome"] == expected
    assert dumped["grounded"] is (expected == "answered")
    assert dumped["abstained"] is (expected == "not_found")


def test_generated_answer_cannot_be_grounded_and_abstained() -> None:
    from pydantic import ValidationError

    from rca.flows.generate_flow import GeneratedAnswer

    with pytest.raises(ValidationError):
        GeneratedAnswer(query="q", answer="a", grounded=True, abstained=True)

    refusal = GeneratedAnswer(query="q", answer="a", outcome="not_found", grounded=True)

    assert refusal.grounded is False
    assert refusal.abstained is True


@pytest.mark.parametrize(
    "reply",
    ["", "   \n", "[[src:pdf/jampacker]]"],
    ids=["empty", "whitespace", "citation-only"],
)
def test_refusal_after_generation_always_has_text(reply) -> None:
    # Low retrieval confidence plus nothing usable from the model: RCA declines, and must say so.
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(score=0.40),
        llm_client=StubLLMClient(responses=[_REWRITE, reply]),
    )

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "not_found"
    assert result.answer == GenerateFlow.NO_EVIDENCE_ANSWER


# --- Facts check (#6): a hedged reply is a refusal only when it gives nothing that was asked. ---

# Hedges, but cites a nearby block that checks out, with good retrieval: before the facts check
# this was "answered" and showed a green badge.
_HEDGED_NEARBY = (
    "The provided context does not specify which object sets were used; it describes "
    "JamPacker's planning and recovery modules. [[src:pdf/jampacker]]"
)
_NO_FACTS = '{"facts": [], "gap_stated": true, "premise_corrected": false}'
_SOME_FACTS = '{"facts": ["JamPacker uses planning and recovery modules"], "gap_stated": true, "premise_corrected": false}'
_FACTS_NO_GAP = _SOME_FACTS.replace("true", "false")
_SUPPORTED = "JamPacker uses planning and recovery modules. [[src:pdf/jampacker]]"


class FactsCheckLLM(StubLLMClient):
    """Plain chat replies come from `responses`; JSON-schema calls are recorded separately."""

    def __init__(self, responses: list[str], facts_reply: str | Exception) -> None:
        super().__init__(responses=responses)
        self.facts_reply = facts_reply
        self.json_calls: list[tuple[list, dict]] = []

    def chat_json(self, messages, schema):
        self.json_calls.append((messages, schema))
        if isinstance(self.facts_reply, Exception):
            raise self.facts_reply
        return ChatResponse(text=self.facts_reply, raw={})


def _facts_flow(
    reply: str, facts_reply: str | Exception, **settings
) -> tuple[GenerateFlow, FactsCheckLLM]:
    from rca.config.settings import Settings

    llm = FactsCheckLLM([_REWRITE, reply], facts_reply)
    flow = GenerateFlow(
        settings=Settings(**settings), retrieve_flow=StubRetrieveFlow(), llm_client=llm
    )
    return flow, llm


def test_hedged_reply_with_nothing_asked_for_is_a_refusal_even_when_its_citation_checks_out() -> (
    None
):
    from rca.flows.facts_check import FACTS_SCHEMA

    flow, llm = _facts_flow(_HEDGED_NEARBY, _NO_FACTS)

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "not_found"
    assert result.citations == []
    assert "[[" not in result.answer and "does not specify" in result.answer
    assert "facts_check_no_answer" in result.failure_labels
    [(messages, schema)] = llm.json_calls
    assert schema == FACTS_SCHEMA
    assert _CONCEPTUAL in messages[-1].content and "does not specify" in messages[-1].content
    stages = {stage.name: stage for stage in result.trace.stages}
    assert list(stages)[-1] == "facts_check"
    # The UI shows the last stage's hit count as "N hits"; the check must not reset it.
    assert stages["facts_check"].hit_count == stages["llm_generate"].hit_count > 0


def test_hedged_reply_that_gives_part_of_the_answer_is_shown_as_noting_a_gap() -> None:
    flow, _ = _facts_flow(_HEDGED_NEARBY, _SOME_FACTS)

    result = flow.generate_answer(_CONCEPTUAL)

    # kept, cited and grounded like an answer, but the reply itself says part is missing
    assert result.outcome == "partial"
    assert result.grounded is True and result.abstained is False
    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]


@pytest.mark.parametrize(
    "facts_reply",
    ["not json", '{"facts": "x"}', RuntimeError("Ollama timed out")],
    ids=["text", "bad-shape", "error"],
)
def test_failed_facts_check_falls_back_to_the_hedge_rule_and_says_so(facts_reply) -> None:
    flow, _ = _facts_flow(_HEDGED_NEARBY, facts_reply)

    result = flow.generate_answer(_CONCEPTUAL)

    # The old rule keeps a hedged reply whose citation checks out with good retrieval.
    assert result.outcome == "partial"
    assert "facts_check_failed" in result.failure_labels


def test_unhedged_reply_gets_no_facts_check() -> None:
    flow, llm = _facts_flow(
        "JamPacker combines planning and recovery modules. [[src:pdf/jampacker]]", _NO_FACTS
    )

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "answered"
    assert llm.json_calls == []


def test_facts_check_can_be_turned_off() -> None:
    flow, llm = _facts_flow(_HEDGED_NEARBY, _NO_FACTS, facts_check_enabled=False)

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "partial"
    assert llm.json_calls == []
    assert "facts_check_failed" not in result.failure_labels


def test_eval_measures_the_shipped_hedge_rule_and_prompt() -> None:
    from eval import compare_answer_classifiers
    from rca.flows import facts_check

    assert compare_answer_classifiers.is_hedged is facts_check.is_hedged
    assert compare_answer_classifiers.FACTS_SYSTEM is facts_check.FACTS_SYSTEM
    assert compare_answer_classifiers.parse_facts is facts_check.parse_facts


def test_runtime_hedge_rule_matches_everything_the_label_sampler_weighted_up() -> None:
    # The sampler keeps its regex frozen so the label files stay reproducible; the runtime
    # rule must be a superset, or the facts check would skip replies the labels cover.
    import json

    from eval.sample_answer_labels import is_hedged as sampler_hedged
    from rca.flows.facts_check import is_hedged

    answers = [
        item["answer"]
        for name in (
            "answer_labels.json",
            "answer_labels_fulltext_dev.json",
            "answer_labels_fulltext_test.json",
        )
        for item in json.load(open(f"eval/{name}", encoding="utf-8"))["items"]
    ]
    assert [a for a in answers if sampler_hedged(a) and not is_hedged(a)] == []


@pytest.mark.parametrize(
    "reply",
    [
        "The batch size is not provided in the retrieved context.",
        "It does not contain information about the batch size.",
        "The provided excerpts do not contain information about the batch size.",
        "The retrieved passages don't mention the batch size.",
        "I can't find the batch size in your papers.",
    ],
)
@pytest.mark.parametrize("check", [True, False], ids=["check-on", "check-off"])
def test_refusal_phrasings_count_as_hedged_with_the_check_on_or_off(reply, check) -> None:
    # Phrasings the earlier phrase list caught, and close variants, must stay refusals.
    flow, llm = _facts_flow(reply, _NO_FACTS, facts_check_enabled=check)

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "not_found"
    assert "llm_abstained" in result.failure_labels
    assert len(llm.json_calls) == (1 if check else 0)


@pytest.mark.parametrize(
    "phrase",
    [
        # The phrase list GenerateFlow used before the facts check; each must stay a hedge.
        "does not contain information",
        "no information",
        "cannot find",
        "not mentioned in",
        "no relevant information",
        "cannot answer",
        "not provided in",
    ],
)
def test_hedge_rule_covers_the_earlier_phrase_list(phrase) -> None:
    from rca.flows.facts_check import is_hedged

    assert is_hedged(f"Sorry, the answer {phrase} the sources.")


# Step 40d: openings of saved qwen3.5:4b replies the rule missed, so they skipped the facts check.
_ADVERB_HEDGES = [
    "The provided context does not explicitly state whether the authors evaluated on English data.",
    "The provided context does not explicitly name the dataset used for evaluation.",
    "The provided context does not explicitly list the baseline models.",
    "The provided context does not list the specific media sources used in the study.",
    "The text does not define what the baseline model is.",
    "Based on the provided context, the dataset used for training is not explicitly detailed.",
    "The number of samples and the worker tasks were not fully described in the provided text.",
    'The paper "A Long Title About Named Entity Recognition in Several Related Languages" does not '
    "mention any other language.",
]


@pytest.mark.parametrize("reply", _ADVERB_HEDGES)
def test_a_gap_stated_with_an_adverb_or_another_verb_gets_the_facts_check(reply) -> None:
    flow, llm = _facts_flow(f"{reply} [[src:pdf/jampacker]]", _NO_FACTS)

    result = flow.generate_answer(_CONCEPTUAL)

    assert len(llm.json_calls) == 1
    assert result.outcome == "not_found"
    assert result.citations == []


def test_hedge_rule_covers_each_verb_adverb_and_participle_saved_replies_use() -> None:
    from rca.flows.facts_check import is_hedged

    verbs = "name list define identify confirm explain enumerate quantify clarify offer".split()
    adverbs = "explicitly fully specifically clearly directly definitively".split()
    participles = (
        "mentioned provided stated specified named listed described detailed defined identified "
        "enumerated"
    ).split()
    replies = (
        [f"The context does not {verb} the baselines." for verb in verbs]
        + [f"The context does not {adverb} state the baselines." for adverb in adverbs]
        + [f"The baselines are not explicitly {participle}." for participle in participles]
    )
    assert [reply for reply in replies if not is_hedged(reply)] == []


@pytest.mark.parametrize(
    "reply",
    [
        "The paper does not only describe the planner but also tests it on a robot.",
        "The paper does not merely list results; it explains them.",
        "The task is not simply described as grasping but split into three phases.",
        "The robots in this paper do not listen for speech commands.",
        "The paper does not solely describe the planner.",
        "The rules are not manually defined but learned.",
        "The ESC-Inter model was not strictly defined by time.",
        "The commits cover languages not listed in the top 10.",
        "The paper does not rely on tactile sensors.",
        "The gripper is not directly attached to the arm, and the text explains why.",
        "The paper lists three baselines and names each dataset explicitly.",
    ],
)
def test_plain_statements_are_not_hedges(reply) -> None:
    from rca.flows.facts_check import is_hedged

    assert not is_hedged(reply)


@pytest.mark.parametrize(
    "opening",
    [
        "The provided context does not explicitly name the dataset used in the paper; it only "
        "mentions a chatting corpus.",
        "The context doesn't name the dataset.",
        "The retrieved text does not name the dataset.",
        "Based on the provided context, the specific number of layers is not explicitly stated. "
        "However, the text describes an LSTM.",
        "Based on the provided context, the number of layers cannot be determined.",
        "**The provided context does not state the length of the dataset.** But it has tweets.",
        "The provided context does not state the length of the dataset\nHowever, it has tweets.",
        "The provided context does not state the length of the dataset.[[src:pdf/jampacker]] "
        "However, it has tweets.",
        # words of a title, or used innocently, are not the reply's own hedging
        'The provided context does not state whether the paper "A Single Model, but Unified" was '
        "tested.",
        'The provided context does not state the size of "A Title." However, it has tweets.',
        "The provided context does not specify exactly which gripper the single-arm robot uses.",
    ],
)
def test_a_reply_that_opens_with_the_gap_is_shown_as_noting_it(opening) -> None:
    # The check's model said "no gap" for 48 of 96 such replies that were shown (step 42a).
    flow, _ = _facts_flow(f"{opening} {_SUPPORTED}", _FACTS_NO_GAP)

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "partial"
    assert result.grounded is True


@pytest.mark.parametrize(
    "opening",
    [
        # the same sentence answers
        "The provided context does not state the total, but it lists 65 tables.",
        "The provided context does not state the total; however, it lists 65 tables.",
        "The provided context does not state the total, though it lists 65 tables.",
        "The provided context does not state the total, although it lists 65 tables.",
        "The provided context does not state the total, yet it lists 65 tables.",
        "The provided context describes four datasets and does not specify one for all tasks.",
        "The provided context indicates that the authors do not report results only on English.",
        # only one form of the answer is missing
        "The provided context does not state a single vocabulary size; it reports 500 and 1K.",
        "The provided context does not provide a unified figure; it reports 500 and 1K.",
        "The provided context does not provide an exhaustive list; it names A, B and C.",
        # the question is unclear, not the papers
        "The provided context does not specify which dataset you are referring to.",
        "The provided context does not specify the source because the question is ambiguous.",
        "The provided context does not define the baseline in a general sense; it names two.",
        "The provided context does not specify which single dataset was used, as each study differs.",
        "The provided context does not specify which specific paper is meant.",
        "The provided context does not state the single source of all data; rather, each differs.",
        # "does not" about something else than what the papers say
        "The provided context does not limit the method to English. The context does not describe "
        "its gripper.",
        # a passage in the paper's method, not the user's papers
        "The pipeline filters out documents that do not contain a box label.",
        "The model abstains when the retrieved context does not contain the answer.",
        "The text encoder does not include positional embeddings.",
        "No, the paper does not include a human evaluation; it reports BLEU only.",
        "Based on the provided context, the pipeline filters out documents that do not contain a "
        "box label.",
        "Based on the provided context, the paper reports BLEU and does not report METEOR.",
        # abbreviations, decimals and a title's question mark do not end the sentence
        "The provided context does not state the size of Lample et al. (2016), but it lists 65.",
        "The provided context does not state the gain of 1.98 BLEU, but it lists 65 tables.",
        'The provided context does not state whether "Is Attention All You Need?" was tested, but '
        "it lists 65 tables.",
        # the gap comes after the answer
        "Based on the provided context, JamPacker packs boxes. The context does not describe its "
        "gripper.",
        "JamPacker combines planning and recovery. The context does not describe its gripper.",
        "JamPacker combines planning and recovery.[[src:pdf/jampacker]] The context does not "
        "describe its gripper.",
        'The module is called "Adaptive tokens." The context does not describe its size.',
    ],
)
def test_a_reply_that_does_not_open_with_the_gap_stays_an_answer(opening) -> None:
    flow, llm = _facts_flow(f"{opening} {_SUPPORTED}", _FACTS_NO_GAP)

    assert flow.generate_answer(_CONCEPTUAL).outcome == "answered"
    assert len(llm.json_calls) == 1  # hedged somewhere, so the check ran and its verdict stands


def test_opens_with_gap_reads_an_empty_reply_and_a_very_long_one() -> None:
    from rca.flows.facts_check import opens_with_gap

    assert not opens_with_gap("") and not opens_with_gap(None)
    started = time.perf_counter()
    assert not opens_with_gap("the provided context " * 10_000)
    assert not opens_with_gap('"' * 200_001)
    assert not opens_with_gap("\u201c" * 200_001)
    assert time.perf_counter() - started < 2


def test_an_answer_built_without_the_reranker_says_so() -> None:
    """Without rerank scores the no-match gate cannot fire; the answer must carry that."""

    class UnrankedRetrieveFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
            bundle = super().retrieve(query, limit=limit, trace=trace, query_type=query_type)
            return bundle.model_copy(update={"rerank_error": "OSError: offline"})

    flow = GenerateFlow(retrieve_flow=UnrankedRetrieveFlow(), llm_client=StubLLMClient())
    answer = flow.generate_answer("How does JamPacker plan?")
    assert "rerank_unavailable" in answer.failure_labels

    healthy = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient())
    assert (
        "rerank_unavailable"
        not in healthy.generate_answer("How does JamPacker plan?").failure_labels
    )


# --- Step 11: stages are reported by the flow itself, and a stop is honoured between them. ---


def test_stages_are_reported_in_order_on_each_path() -> None:
    seen: list[str] = []
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=StubLLMClient())
    flow.generate_answer("How does JamPacker plan?", on_stage=seen.append)
    assert seen == ["retrieving", "generating"]

    seen.clear()
    flow, _ = _facts_flow(_HEDGED_NEARBY, _NO_FACTS)
    flow.generate_answer(_CONCEPTUAL, on_stage=seen.append)
    assert seen == ["retrieving", "generating", "checking"]

    seen.clear()  # refused before the model call: never says "generating"
    gated = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(rerank_score=-9.0), llm_client=StubLLMClient()
    )
    gated.generate_answer("How does JamPacker plan?", on_stage=seen.append)
    assert seen == ["retrieving"]


def test_a_stop_requested_while_retrieving_never_calls_the_model() -> None:
    import pytest

    class Stopped(Exception):
        pass

    llm = StubLLMClient()

    def stop_before_generating(stage: str) -> None:
        if stage == "generating":
            raise Stopped

    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm)
    with pytest.raises(Stopped):
        flow.generate_answer("How does JamPacker plan?", on_stage=stop_before_generating)
    assert llm.calls == 0  # proper-noun query: no rewrite call either


class _StreamCountingLLM(StubLLMClient):
    def __init__(self, responses: list[str] | None = None) -> None:
        super().__init__(responses)
        self.streamed = 0

    def chat_stream(self, messages, on_token):
        self.streamed += 1
        return super().chat_stream(messages, on_token)


def test_on_token_streams_the_answer_call_and_nothing_else() -> None:
    llm = _StreamCountingLLM()
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm)
    pieces: list[str] = []
    result = flow.generate_answer(_CONCEPTUAL, on_token=pieces.append)

    assert llm.calls == 2 and llm.streamed == 1  # the rewrite is a whole call
    assert "".join(pieces) == llm.responses[1]
    assert result.answer.startswith("JamPacker combines planning")
    assert result.trace.prompt_tokens == 11 + 29  # usage still counted from the streamed reply

    conversational = _StreamCountingLLM(["Hello there."])
    flow = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=conversational)
    pieces.clear()
    flow.generate_answer("Why didn't you respond?", on_token=pieces.append)
    assert conversational.streamed == 1 and pieces == ["Hello there."]


def test_without_on_token_the_flow_never_streams() -> None:
    llm = _StreamCountingLLM()
    GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(_CONCEPTUAL)
    assert llm.streamed == 0 and llm.calls == 2


def test_generate_flow_retrieves_from_the_library_its_settings_name(tmp_path) -> None:
    """GenerateFlow(settings=...) built its RetrieveFlow from the default settings, so a caller
    pointing at another library (eval/run_qasper.py) still searched ./.rca."""
    from rca.config.settings import Settings
    from rca.llm.client import EchoLLMClient

    library = tmp_path / "other-library"
    settings = Settings(
        data_dir=library,
        graph_db_path=library / "graph.sqlite3",
        vector_dir=library / "vectors",
        telemetry_log_path=library / "telemetry.jsonl",
        experiment_db_path=library / "experiments.sqlite3",
        enable_reranker=False,
    )

    flow = GenerateFlow(settings=settings, llm_client=EchoLLMClient())

    assert flow.retrieve_flow.settings is settings
    assert flow.retrieve_flow.graph_store.db_path == library / "graph.sqlite3"


def test_a_hedged_reply_without_a_checked_citation_stays_unverified() -> None:
    # "partial" is only for replies whose citations check out; an uncited hedge is unverified
    flow, _ = _facts_flow(
        "The context does not specify the metric, but JamPacker packs boxes.", _SOME_FACTS
    )

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "unverified"
    assert result.grounded is False


def test_a_hedged_reply_the_facts_check_finds_complete_stays_answered() -> None:
    # The hedge rule also matches plain descriptions ("documents that do not contain a label");
    # when the facts check finds what was asked and no stated gap, the badge must not claim one.
    reply = (
        "JamPacker's planner filters out documents that do not contain a box label, then the "
        "recovery module re-plans. [[src:pdf/jampacker]]"
    )
    no_gap = '{"facts": ["JamPacker plans then recovers"], "gap_stated": false, "premise_corrected": false}'
    flow, llm = _facts_flow(reply, no_gap)

    result = flow.generate_answer(_CONCEPTUAL)

    assert len(llm.json_calls) == 1  # the reply was hedged, so the check ran
    assert result.outcome == "answered"


class _ThreeBlockRetrieveFlow(StubRetrieveFlow):
    """The paper's source node and two of its chunks: context blocks 1, 2 and 3."""

    def retrieve(
        self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
    ) -> RetrievalBundle:
        bundle = super().retrieve(query, limit, trace, query_type)
        chunks = [
            RetrievalHit(
                node_id=f"chk:pdf/jampacker:000{n}",
                score=0.9,
                title=f"JamPacker chunk {n}",
                excerpt="JamPacker uses planning and recovery modules for robotic bin packing.",
            )
            for n in (1, 2)
        ]
        return bundle.model_copy(update={"hits": [*bundle.hits, *chunks]})


def test_context_blocks_are_numbered_so_the_model_cites_a_short_label() -> None:
    # Copying ids like [[chk:pdf/<long title>:0003]] was 35% of the tokens the model wrote, about
    # 2.6 s of each answer (step 25). The prompt shows a number per block instead.
    llm = StubLLMClient(responses=["JamPacker plans placements. [[2]]"])
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    flow.generate_answer("How does JamPacker handle recovery?")

    prompt = llm.last_messages[-1].content
    assert "[1] JamPacker (cite as [[1]])" in prompt
    assert "[3] JamPacker chunk 2 (cite as [[3]])" in prompt
    assert "chk:pdf/jampacker" not in prompt and "src:pdf/jampacker" not in prompt


def test_a_numbered_citation_becomes_the_id_of_its_block() -> None:
    llm = StubLLMClient(
        responses=[
            "JamPacker uses planning modules [[2]] and recovery modules for robotic bin "
            "packing [[3, 1]], as its authors note in their reference [12]."
        ]
    )
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert "[[chk:pdf/jampacker:0001]]" in result.answer
    assert "[[chk:pdf/jampacker:0002]][[src:pdf/jampacker]]" in result.answer
    # A single-bracket number is the paper's own reference list, not a citation.
    assert "reference [12]." in result.answer
    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]
    assert result.grounded


def test_a_number_with_no_block_is_dropped_not_shown() -> None:
    llm = StubLLMClient(responses=["JamPacker plans placements [[2]] and recovers [[7]]."])
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert "[[7]]" not in result.answer and "[[chk:pdf/jampacker:0001]]" in result.answer


def test_a_full_id_the_model_still_writes_keeps_working() -> None:
    llm = StubLLMClient(responses=["JamPacker plans placements. [[chk:pdf/jampacker:0002]]"])
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert [citation.source_id for citation in result.citations] == ["src:pdf/jampacker"]


def test_a_reply_citing_only_numbers_with_no_block_is_refused_like_a_made_up_id() -> None:
    # Citing a block that does not exist is the same fabrication signal as citing an id that does
    # not exist ([[chk:pdf/other:0007]] declines as invalid_citation); dropping the marker made it
    # an uncited answer that was shown as "unverified".
    llm = StubLLMClient(
        responses=["JamPacker uses planning and recovery modules for robotic bin packing. [[7]]"]
    )
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.abstained and "invalid_citation" in result.failure_labels
    assert "no-such-block" not in result.answer and "[[7]]" not in result.answer


def test_a_shown_answer_keeps_no_trace_of_a_number_with_no_block() -> None:
    llm = StubLLMClient(
        responses=[
            "JamPacker uses planning and recovery modules for robotic bin packing [[2]][[7]]."
        ]
    )
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert not result.abstained
    assert result.answer.endswith("bin packing [[chk:pdf/jampacker:0001]].")


def test_a_reply_cut_off_inside_a_numbered_marker_drops_the_unfinished_marker() -> None:
    llm = StubLLMClient(
        responses=[
            "JamPacker uses planning and recovery modules for robotic bin packing [[2]]. It [[1"
        ]
    )
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.answer.endswith("[[chk:pdf/jampacker:0001]]. It")


def test_numbered_markers_after_a_long_run_of_whitespace_take_linear_time() -> None:
    text = " " * 40_000 + "x"
    started = time.perf_counter()
    GenerateFlow._expand_numbered_citations(text, [])
    assert time.perf_counter() - started < 0.2


# Step 27: a refused answer never shows the claims that were rejected.
_REJECTED_CLAIM = "JamPacker was built by a team in Oslo in 2019."


@pytest.mark.parametrize(
    ("retrieve_flow", "reply"),
    [
        (
            LongTextRetrieveFlow,
            "A quadruped base maps terrain using lidar sweeps. [[src:pdf/jampacker]]",
        ),
        (_ThreeBlockRetrieveFlow, f"{_REJECTED_CLAIM} [[chk:pdf/other:0007]]"),
        (_ThreeBlockRetrieveFlow, f"{_REJECTED_CLAIM} [[7]]"),
    ],
    ids=["unsupported_claim", "made_up_id", "no_such_number"],
)
def test_a_reply_refused_by_the_citation_check_is_not_shown(retrieve_flow, reply) -> None:
    flow = GenerateFlow(retrieve_flow=retrieve_flow(), llm_client=StubLLMClient(responses=[reply]))

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.outcome == "not_found" and result.citations == []
    assert result.answer == GenerateFlow.UNSUPPORTED_ANSWER
    assert "Oslo" not in result.answer and "lidar" not in result.answer


def test_a_hedged_reply_with_a_rejected_claim_is_not_shown_either() -> None:
    reply = f"The context does not specify how recovery works, but {_REJECTED_CLAIM} [[chk:pdf/other:0007]]"
    flow = GenerateFlow(
        retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=StubLLMClient(responses=[reply])
    )

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.outcome == "not_found" and "invalid_citation" in result.failure_labels
    assert result.answer == GenerateFlow.NO_EVIDENCE_ANSWER


def test_an_uncited_reply_on_weak_evidence_is_not_shown() -> None:
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(score=0.40),
        llm_client=StubLLMClient(responses=[_REWRITE, _REJECTED_CLAIM]),
    )

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "not_found"
    assert {"missing_citation", "low_retrieval_confidence"} <= set(result.failure_labels)
    assert result.answer == GenerateFlow.NO_EVIDENCE_ANSWER


def test_an_uncited_hedge_with_a_claim_on_weak_evidence_is_not_shown() -> None:
    # A hedge phrase anywhere made the reply a refusal shown verbatim, claim included, while the
    # same claim without the hedge was hidden.
    reply = f"The context does not specify the recovery module, but {_REJECTED_CLAIM}"
    flow = GenerateFlow(
        retrieve_flow=StubRetrieveFlow(score=0.40),
        llm_client=StubLLMClient(responses=[_REWRITE, reply]),
    )

    result = flow.generate_answer(_CONCEPTUAL)

    assert result.outcome == "not_found" and "missing_citation" in result.failure_labels
    assert result.answer == GenerateFlow.NO_EVIDENCE_ANSWER


def test_label_sampling_skips_every_fixed_refusal_text() -> None:
    from eval.sample_answer_labels import GATE_ANSWERS

    assert {GenerateFlow.NO_EVIDENCE_ANSWER, GenerateFlow.UNSUPPORTED_ANSWER} <= GATE_ANSWERS


class _PagedRetrieveFlow(StubRetrieveFlow):
    """Two chunks of one paper with pages and a revision, and one weak chunk outside the context."""

    def __init__(self) -> None:
        super().__init__()
        paper = Node(id="src:pdf/jampacker", kind=NodeKind.paper, title="JamPacker", text="Preview")
        self.graph_store = type(
            "Graph",
            (),
            {
                "get_node": staticmethod(lambda node_id: paper if node_id == paper.id else None),
                "experiment_versions": staticmethod(list),
            },
        )()

    def retrieve(
        self, query: str, limit: int = 10, trace=None, query_type: QueryType | None = None, **_
    ) -> RetrievalBundle:
        def chunk(n: int, score: float, text: str, **metadata) -> RetrievalHit:
            return RetrievalHit(
                node_id=f"chk:pdf/jampacker:000{n}",
                score=score,
                title=f"JamPacker #{n + 1}",
                excerpt=text[:240],
                text=text,
                metadata={"source_id": "src:pdf/jampacker", "revision_id": "rev-2", **metadata},
            )

        hits = [
            chunk(
                1,
                0.9,
                "JamPacker plans placements with a jamming-aware search.",
                page_start=3,
                page_end=4,
            ),
            chunk(2, 0.8, "Recovery replans when a placement fails.", page_start=5, page_end=5),
            chunk(3, 0.2, "An unrelated passage the context leaves out."),
        ]
        return RetrievalBundle(query=query, hits=hits, related_edges=[], trace=trace)


def test_a_citation_keeps_each_passage_the_reply_cited() -> None:
    # A citation named only its paper, so an old answer could not show what supported it (step 29).
    import hashlib

    llm = StubLLMClient(responses=["JamPacker searches [[2]] and replans on failure [[1]] [[2]]."])
    flow = GenerateFlow(retrieve_flow=_PagedRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    [citation] = result.citations
    assert citation.source_id == "src:pdf/jampacker"
    first, second = citation.passages
    assert first.node_id == "chk:pdf/jampacker:0002" and second.node_id == "chk:pdf/jampacker:0001"
    assert first.text == "Recovery replans when a placement fails."
    assert first.text_sha256 == hashlib.sha256(first.text.encode("utf-8")).hexdigest()
    assert (first.page_start, first.page_end, first.revision_id) == (5, 5, "rev-2")
    assert (second.page_start, second.page_end) == (3, 4)


def test_the_model_reads_the_named_numbers_and_the_citation_keeps_the_stored_text() -> None:
    class CutTable(_PagedRetrieveFlow):
        def retrieve(self, *args, **kwargs):
            bundle = super().retrieve(*args, **kwargs)
            bundle.hits[0].named_text = "JamPacker: PSNR = 21.1, SSIM = 0.81"
            return bundle

    llm = StubLLMClient(responses=["The PSNR is 21.1 and the SSIM 0.81 [[1]]."])
    result = GenerateFlow(retrieve_flow=CutTable(), llm_client=llm).generate_answer(
        "How does JamPacker handle recovery?"
    )

    prompt = "\n".join(message.content for message in llm.last_messages)
    assert "JamPacker: PSNR = 21.1" in prompt and "jamming-aware" not in prompt
    assert result.outcome == "answered"  # the names count as support, the model read them
    [passage] = result.citations[0].passages
    assert passage.text == "JamPacker plans placements with a jamming-aware search."


def test_a_passage_the_model_was_not_shown_is_not_kept() -> None:
    # The weak chunk is in the retrieval results but not in the prompt: it cannot have supported
    # the reply, so it is not kept as evidence even when the model writes its id.
    llm = StubLLMClient(responses=["JamPacker searches [[1]] and [[chk:pdf/jampacker:0003]]."])
    flow = GenerateFlow(retrieve_flow=_PagedRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    passages = [passage.node_id for citation in result.citations for passage in citation.passages]
    assert passages == ["chk:pdf/jampacker:0001"]


def test_a_cited_source_block_keeps_its_text_without_pages() -> None:
    llm = StubLLMClient(responses=["JamPacker plans placements. [[1]]"])
    flow = GenerateFlow(retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=llm)

    result = flow.generate_answer("How does JamPacker handle recovery?")

    [passage] = result.citations[0].passages
    assert passage.node_id == "src:pdf/jampacker" and passage.text.startswith("JamPacker uses")
    assert passage.page_start is None and passage.page_end is None


class _CutOffLLM(StubLLMClient):
    """The answer call (the last one) stops at the length limit; earlier calls finish."""

    def __init__(self, responses: list[str] | None = None, reason: str = "length") -> None:
        super().__init__(responses)
        self.reason = reason

    def chat(self, messages):
        response = super().chat(messages)
        if self.calls == len(self.responses):
            response.raw["done_reason"] = self.reason
        return response


def test_an_answer_stopped_by_the_length_limit_says_it_is_cut_off() -> None:
    # Step 22's synth-003 ended mid-sentence at 512 tokens and scored as a complete answer.
    llm = _CutOffLLM(
        ["rewrite", "JamPacker combines planning and recovery modules [[1]] but still suffer from"]
    )
    result = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
        _CONCEPTUAL
    )

    assert result.cut_off is True
    assert result.outcome.value == "answered"  # what it says is still cited


def test_an_answer_that_finished_is_not_cut_off() -> None:
    llm = _CutOffLLM(
        ["rewrite", "JamPacker combines planning and recovery modules [[1]]."], reason="stop"
    )
    result = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
        _CONCEPTUAL
    )

    assert result.cut_off is False


def test_only_the_answer_call_decides_cut_off() -> None:
    class _RewriteCutOff(StubLLMClient):
        def chat(self, messages):
            response = super().chat(messages)
            if self.calls == 1:
                response.raw["done_reason"] = "length"
            return response

    llm = _RewriteCutOff(["rewrite", "JamPacker combines planning and recovery modules [[1]]."])
    result = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
        _CONCEPTUAL
    )

    assert result.cut_off is False


def test_a_conversational_reply_stopped_by_the_limit_is_cut_off() -> None:
    llm = _CutOffLLM(["We talked about JamPacker and"])
    result = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
        "Why didn't you respond?"
    )

    assert result.outcome.value == "conversational"
    assert result.cut_off is True


def test_a_plain_refusal_is_never_cut_off() -> None:
    # The reply was cut and then refused; RCA's own refusal text is what is shown, not the model's.
    llm = _CutOffLLM(["rewrite", "JamPacker uses [[chk:made/up]] and then"])
    result = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
        _CONCEPTUAL
    )

    assert result.abstained is True
    assert result.cut_off is False


def test_a_streamed_answer_stopped_by_the_limit_is_cut_off() -> None:
    class _StreamCutOff(_CutOffLLM):
        def chat_stream(self, messages, on_token):
            response = self.chat(messages)
            on_token(response.text)
            return response

    llm = _StreamCutOff(["rewrite", "JamPacker combines planning [[1]] and"])
    result = GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
        _CONCEPTUAL, on_token=lambda _piece: None
    )

    assert result.cut_off is True


# Step 34: answer length preference.
def _prompt_for(length: str | None, settings_length: str = "balanced") -> str:
    settings = Settings(answer_length=settings_length)
    llm = StubLLMClient()
    flow = GenerateFlow(settings=settings, retrieve_flow=StubRetrieveFlow(), llm_client=llm)
    kwargs = {} if length is None else {"answer_length": length}
    flow.generate_answer("How does JamPacker work?", **kwargs)
    return llm.last_messages[-1].content


def test_balanced_sends_exactly_the_prompt_without_a_length_line() -> None:
    prompt = _prompt_for("balanced")
    assert prompt.endswith(GenerateFlow.CITATION_REMINDER)
    assert _prompt_for(None) == prompt  # the default is balanced


@pytest.mark.parametrize(
    ("length", "words"),
    [("concise", "three sentences"), ("detailed", "every relevant detail")],
)
def test_concise_and_detailed_add_one_line_after_the_citation_reminder(length, words) -> None:
    prompt = _prompt_for(length)
    reminder_at = prompt.index(GenerateFlow.CITATION_REMINDER)
    tail = prompt[reminder_at + len(GenerateFlow.CITATION_REMINDER) :]
    assert words in tail and tail.strip() == GenerateFlow.LENGTH_INSTRUCTIONS[length]


def test_the_settings_default_applies_when_the_question_names_no_length() -> None:
    assert _prompt_for(None, settings_length="concise").endswith(
        GenerateFlow.LENGTH_INSTRUCTIONS["concise"]
    )
    # a length given with the question wins over the setting
    assert _prompt_for("balanced", settings_length="concise").endswith(
        GenerateFlow.CITATION_REMINDER
    )


def test_an_unknown_length_is_refused() -> None:
    with pytest.raises(ValueError):
        _prompt_for("verbose")


def test_a_conversational_question_gets_the_length_line_too() -> None:
    llm = StubLLMClient(responses=["Yes, I can see our prior messages."])
    retrieve_flow = StubRetrieveFlow()
    flow = GenerateFlow(retrieve_flow=retrieve_flow, llm_client=llm)
    flow.generate_answer("Why didn't you respond?", answer_length="concise")
    assert retrieve_flow.queries == []  # the conversational path
    assert llm.last_messages[-1].content.endswith(GenerateFlow.LENGTH_INSTRUCTIONS["concise"])


def test_an_empty_length_is_refused_not_read_as_the_default() -> None:
    with pytest.raises(ValueError):
        _prompt_for("")


def test_the_rerank_gate_follows_what_the_reranker_reads() -> None:
    # Step 36: a window chosen for the question scores higher than a chunk's opening, so the floor
    # is calibrated per input. -5.0 passes on the excerpt (above -7.0) but not on the window.
    for reranker_input, gated in (("excerpt", False), ("window", True)):
        llm = StubLLMClient(responses=["JamPacker combines planning. [[src:pdf/jampacker]]"])
        flow = GenerateFlow(
            settings=Settings(reranker_input=reranker_input),
            retrieve_flow=StubRetrieveFlow(rerank_score=-5.0),
            llm_client=llm,
        )

        result = flow.generate_answer("What does JamPacker combine?")

        assert ("low_rerank_score" in result.failure_labels) is gated
        assert llm.calls == (0 if gated else 1)


# Step 59: only a passage the model was shown can support a statement.
@pytest.mark.parametrize(
    "made_up",
    ["[[7]]", "[[chk:pdf/jampacker:0099]]", "[[chk:pdf/other:0001]]", "[[src:pdf/other]]"],
)
def test_a_statement_whose_only_source_was_not_shown_makes_the_answer_unverified(made_up) -> None:
    reply = f"JamPacker uses planning and recovery modules [[2]]. It runs at 120 sites {made_up}."
    flow = GenerateFlow(
        retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=StubLLMClient(responses=[reply])
    )

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.outcome == "unverified" and not result.grounded
    assert "unresolved_citation" in result.failure_labels
    # The real source stays, the made-up one is gone from the text and the passages.
    assert result.answer.endswith("[[chk:pdf/jampacker:0001]]. It runs at 120 sites.")
    assert [p.node_id for c in result.citations for p in c.passages] == ["chk:pdf/jampacker:0001"]


@pytest.mark.parametrize(
    "markers",
    [
        "[[2]][[7]]",
        "[[7]] [[2]]",
        "[[7, 2]]",
        "[[2]], [[7]]",
        "[[7]] and [[2]]",
        "[[2]], [[7]], and [[9]]",
    ],
)
def test_a_made_up_source_beside_a_real_one_does_not_change_the_answer(markers) -> None:
    reply = f"JamPacker uses planning and recovery modules for bin packing {markers}."
    flow = GenerateFlow(
        retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=StubLLMClient(responses=[reply])
    )

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.outcome == "answered" and "unresolved_citation" not in result.failure_labels
    assert result.answer.endswith("bin packing [[chk:pdf/jampacker:0001]].")


def test_a_made_up_passage_of_a_paper_in_the_library_is_refused() -> None:
    # The paper exists, so its citation resolved and the answer was shown as cited.
    reply = "JamPacker uses planning and recovery modules. [[chk:pdf/jampacker:0099]]"
    flow = GenerateFlow(
        retrieve_flow=_ThreeBlockRetrieveFlow(), llm_client=StubLLMClient(responses=[reply])
    )

    result = flow.generate_answer("How does JamPacker handle recovery?")

    assert result.outcome == "not_found" and "invalid_citation" in result.failure_labels
    assert result.citations == [] and result.answer == GenerateFlow.UNSUPPORTED_ANSWER


def test_a_passage_too_weak_for_the_context_cannot_be_cited() -> None:
    class WeakThird(_ThreeBlockRetrieveFlow):
        def retrieve(self, *args, **kwargs) -> RetrievalBundle:
            bundle = super().retrieve(*args, **kwargs)
            bundle.hits[2].score = 0.1
            return bundle

    reply = "JamPacker uses planning and recovery modules [[2]]. It recovers [[chk:pdf/jampacker:0002]]."
    flow = GenerateFlow(retrieve_flow=WeakThird(), llm_client=StubLLMClient(responses=[reply]))

    assert flow.generate_answer("How does JamPacker handle recovery?").outcome == "unverified"


def test_a_marker_dropped_at_the_start_of_a_paragraph_does_not_join_it_to_the_last() -> None:
    text = "One [[chk:pdf/a:0001]].\n\n[[chk:pdf/a:0009]] Two."
    hit = RetrievalHit(node_id="chk:pdf/a:0001", title="A", score=1.0, excerpt="One")
    assert (
        GenerateFlow._drop_unshown_citations(text, [hit])[0] == "One [[chk:pdf/a:0001]].\n\n Two."
    )


def test_checking_many_markers_takes_linear_time() -> None:
    text = "[[chk:pdf/a:0001]] " * 20_000 + "x"
    started = time.perf_counter()
    GenerateFlow._drop_unshown_citations(text, [])
    GenerateFlow._drop_unshown_citations("[[chk:pdf/a:0001]]" + " " * 50_000 + "x", [])
    assert time.perf_counter() - started < 0.5


def test_a_shown_refusal_has_no_gap_where_its_markers_were() -> None:
    reply = "The context does not say how JamPacker plans modules for packing [[2]] [[3]]. It ends."

    assert GenerateFlow._strip_citation_markers(
        reply.replace("[[2]]", "[[chk:pdf/a:0002]]").replace("[[3]]", "[[chk:pdf/a:0003]]")
    ).endswith("modules for packing. It ends.")


class PaperStore:
    """The passages of one paper, as the graph store gives them."""

    def __init__(self, texts: list[str]) -> None:
        self.nodes = {
            f"chk:pdf/bags:{number:04d}": Node(
                id=f"chk:pdf/bags:{number:04d}", kind=NodeKind.chunk, title="Bags", text=text
            )
            for number, text in enumerate(texts)
        }

    def experiment_versions(self) -> list:
        return []

    def list_source_titles(self) -> dict[str, str]:
        return {"src:pdf/bags": "Bags"}

    def list_source_chunk_ids(self, source_id: str) -> list[str]:
        return sorted(self.nodes) if source_id == "src:pdf/bags" else []

    def get_node(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)


BAG_TEXTS = [
    "Shake: hold the bag and move it quickly from side to side, so that its layers separate.",
    "Compress: press the bag downwards. This action changes the side of the bag that is flat.",
    "Flip: turn the bag over. This action changes the opening of the bag from down to up.",
    "The robot was tested with nine bags of three materials, ten times each, by two people.",
]


def ask_about(
    selection: SelectedText | None,
    question: str = "Which one is it?",
    replies=None,
    texts=None,
    limit=5,
    **options,
):
    class SearchFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, within=None, **_):
            bundle = super().retrieve(query, limit, trace, query_type)
            return bundle.model_copy(update=options)

    llm = StubLLMClient(replies or ["The Compress action changes the flat side of the bag [[1]]."])
    flow = GenerateFlow(retrieve_flow=SearchFlow(), llm_client=llm)
    flow.retrieve_flow.graph_store = PaperStore(texts or BAG_TEXTS)
    result = flow.generate_answer(
        question,
        limit=limit,
        source_ids=["src:pdf/bags"],
        selection=selection,
        conversation_messages=[
            {"role": "user", "content": "What is a gripper?"},
            {"role": "assistant", "content": "A hand of a robot."},
        ],
    )
    return result, flow.retrieve_flow, llm


def test_a_question_about_selected_words_is_answered_from_their_passage() -> None:
    selection = SelectedText(text="This action changes the side of the bag", page=4)
    result, search, llm = ask_about(selection)

    prompt = llm.last_messages[-1].content
    assert "[1] Bags" in prompt and prompt.index("Compress:") < prompt.index("JamPacker uses")
    assert "Shake:" not in prompt and "Flip:" not in prompt
    assert 'page 4: "This action changes the side of the bag"' in prompt
    assert "Question: Which one is it?" in prompt
    # One search with the question and the words, and no other call to the model.
    assert search.queries == ["Which one is it? This action changes the side of the bag"]
    assert llm.calls == 1
    assert result.outcome == "answered"
    assert [p.node_id for c in result.citations for p in c.passages] == ["chk:pdf/bags:0001"]


def test_few_words_are_found_by_the_words_around_them() -> None:
    # "This action" stands in two passages; which one is meant is in the words around it.
    around = "bag over. This action changes the opening of the bag from down to up."
    _result, _search, llm = ask_about(SelectedText(text="This action", page=4, around=around))
    prompt = llm.last_messages[-1].content
    assert "Flip:" in prompt and "Compress:" not in prompt


def test_a_selected_table_row_comes_with_its_column_names() -> None:
    rows = "\n".join(f"Model{name} 2{i}.10 0.8{i} 0.1{i}" for i, name in enumerate("ABCDEF"))
    texts = [f"Table 1: Results.\nMethod PSNR SSIM LPIPS\n{rows}", rows.replace("Model", "Net")]
    selection = SelectedText(text="NetC 22.10 0.82 0.12", page=4)
    _result, _search, llm = ask_about(selection, texts=texts)
    assert "NetC: PSNR = 22.10, SSIM = 0.82, LPIPS = 0.12" in llm.last_messages[-1].content


def test_the_passages_of_the_words_are_given_once_and_within_the_limit() -> None:
    found = [
        RetrievalHit(node_id=f"chk:pdf/bags:{n:04d}", score=0.9, title="Bags", excerpt=t, text=t)
        for n, t in enumerate(BAG_TEXTS)
    ]
    selection = SelectedText(text="This action changes the side of the bag", page=4)
    result, _search, _llm = ask_about(selection, hits=found, limit=3)
    ids = result.trace.context_node_ids
    assert ids[0] == "chk:pdf/bags:0001" and len(ids) == len(set(ids)) == 3


def test_a_long_selection_is_searched_by_its_start_and_needs_its_one_paper() -> None:
    selection = SelectedText(text="layers of the bag " * 100, page=4)
    _result, search, llm = ask_about(selection)
    assert len(search.queries[0]) < 350
    assert llm.last_messages[-1].content.count("layers of the bag") == 100
    with pytest.raises(ValueError, match="one source"):
        GenerateFlow(retrieve_flow=StubRetrieveFlow(), llm_client=llm).generate_answer(
            "Why?", selection=selection
        )


def test_words_that_are_in_no_passage_are_still_asked_about() -> None:
    result, _search, llm = ask_about(
        SelectedText(text="Figure 3: a drawing that RCA kept no text of", page=2)
    )
    prompt = llm.last_messages[-1].content
    assert "a drawing that RCA kept no text of" in prompt and "JamPacker uses" in prompt
    assert result.trace.context_node_ids == ["src:pdf/jampacker"]


def test_the_passage_of_the_words_is_enough_when_the_search_finds_nothing() -> None:
    selection = SelectedText(text="This action changes the side of the bag", page=4)
    result, _search, _llm = ask_about(selection, hits=[])
    assert result.outcome == "answered"


def test_a_greeting_about_selected_words_is_a_question_about_them() -> None:
    selection = SelectedText(text="This action changes the side of the bag", page=4)
    result, search, _llm = ask_about(selection, question="Can you be more specific?")
    assert result.outcome == "answered" and len(search.queries) == 1


def test_a_paper_named_in_the_selected_words_is_not_called_missing() -> None:
    selection = SelectedText(text="as in the SayPlan paper and the GPT-4 paper", page=4)
    result, _search, _llm = ask_about(
        selection, question="Is it better than SayPlan?", missing_papers=["SayPlan", "GPT-4"]
    )
    assert result.missing_papers == ["SayPlan"]


def test_the_facts_check_knows_the_selected_words() -> None:
    selection = SelectedText(text="This action changes the side of the bag", page=4)
    hedge = "The context does not say how often the Compress action changes the bag [[1]]."
    _result, _search, llm = ask_about(selection, replies=[hedge, '{"facts": [], "status": "x"}'])
    assert "This action changes the side of the bag" in llm.last_messages[-1].content


def _note_flow(rerank_score: float) -> tuple[GenerateFlow, StubLLMClient]:
    """A library whose best passage is one of the user's own, with this score."""

    class NoteFlow(StubRetrieveFlow):
        def retrieve(self, query, limit=10, trace=None, query_type=None, **options):
            self.options = options
            bundle = super().retrieve(query, limit, trace, query_type)
            bundle.hits[0].node_id = "chk:note/log:0001"
            return bundle

    llm = StubLLMClient("JamPacker uses planning and recovery modules. [[1]]")
    flow = NoteFlow(rerank_score=rerank_score)
    return GenerateFlow(settings=Settings(), retrieve_flow=flow, llm_client=llm), llm


@pytest.mark.parametrize(
    ("question", "score", "is_refused"),
    [
        # Short notes score low also when they answer; unrelated ones lower still.
        ("Does JamPacker plan and recover?", -5.0, False),
        ("Does JamPacker plan and recover?", -7.5, True),
        ("Did my JamPacker plan and recover?", -7.5, False),
    ],
)
def test_the_rerank_gate_is_lower_for_the_users_own_notes(question, score, is_refused) -> None:
    flow, llm = _note_flow(score)
    assert (flow.generate_answer(question).outcome == "not_found") is is_refused
    assert (llm.calls == 0) is is_refused


_SAID = "Suction cups lose vacuum on porous boxes"
_ELSE = "The camera is mounted above the tray"
_NOTES = "src:pdf/a#notes"


@pytest.mark.parametrize(
    ("cited", "best", "moved"),
    [
        (["chk:pdf/a:0001"], "chk:pdf/a:0002", ["chk:pdf/a:0002"]),
        ([f"{_NOTES}-0"], f"{_NOTES}-1", [f"{_NOTES}-1"]),  # one text of the user, in two pieces
        ([f"{_NOTES}-0"], "chk:pdf/a:0002", None),
        (["chk:pdf/a:0001"], f"{_NOTES}-0", None),
        (["src:pdf/a#highlight-1"], "chk:pdf/a:0002", None),
        (["src:pdf/a#highlight-1"], "src:pdf/a#highlight-2", None),
        (["src:pdf/a#highlight-1"], f"{_NOTES}-0", None),
        # Of two that are cited together, only the one with that author moves.
        (["chk:pdf/a:0001", f"{_NOTES}-0"], "chk:pdf/a:0002", ["chk:pdf/a:0002", f"{_NOTES}-0"]),
        (["chk:pdf/a:0001", f"{_NOTES}-0"], f"{_NOTES}-1", [f"{_NOTES}-1", "chk:pdf/a:0001"]),
    ],
)
def test_a_citation_moves_only_to_the_same_author(
    cited: list[str], best: str, moved: list[str] | None
) -> None:
    hits = [
        RetrievalHit(node_id=node_id, score=1, title="A", excerpt=text, text=text)
        for node_id, text in [*((one, _ELSE) for one in cited), (best, _SAID)]
    ]

    def tagged(ids: list[str]) -> str:
        return f"{_SAID} " + "".join(f"[[{node_id}]]" for node_id in ids) + "."

    trace = QueryTrace(query="q")
    said = GenerateFlow._cite_right_passages(tagged(cited), hits, trace)
    assert said == tagged(moved or cited)
    assert bool(trace.warnings) is bool(moved)


def test_a_source_cited_beside_one_that_moves_stays_as_it_was_written() -> None:
    texts = {"chk:pdf/a:0001": _ELSE, "chk:pdf/a:0002": _ELSE, "chk:pdf/b:0001": _ELSE}
    texts["chk:pdf/b:0002"] = _SAID
    hits = [
        RetrievalHit(node_id=node_id, score=1, title="A", excerpt=text, text=text)
        for node_id, text in texts.items()
    ]
    reply = f"{_SAID} [[src:pdf/a]][[chk:pdf/b:0001]]."
    said = GenerateFlow._cite_right_passages(reply, hits, QueryTrace(query="q"))
    assert said == f"{_SAID} [[chk:pdf/b:0002]][[src:pdf/a]]."
