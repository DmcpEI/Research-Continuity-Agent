from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from rca.contracts.trace import HitProvenance, QueryTrace
from rca.flows.generate_flow import Citation, GeneratedAnswer
from rca.flows.retrieve_flow import RetrievalHit

ROOT = Path(__file__).resolve().parents[2]


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_harness_load_golden_pairs_supports_negative_and_cross_paper(tmp_path: Path) -> None:
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness")
    golden_path = tmp_path / "golden.json"
    golden_path.write_text(
        json.dumps(
            [
                {
                    "id": "neg-001",
                    "question": "Unsupported question?",
                    "expected_keywords": ["cannot answer"],
                    "expected_source": None,
                    "difficulty": "hard",
                    "category": "negative",
                    "answerable": False,
                },
                {
                    "id": "cross-002",
                    "question": "Synthesize two sources",
                    "expected_keywords": ["scene graphs"],
                    "expected_sources": ["src:pdf/a", "src:pdf/b"],
                    "difficulty": "hard",
                    "category": "cross_paper",
                },
            ]
        ),
        encoding="utf-8",
    )

    pairs = harness.load_golden_pairs(golden_path)

    assert len(pairs) == 2
    assert pairs[0].expected_source_ids() == []
    assert pairs[0].answerable is False
    assert pairs[1].expected_source_ids() == ["src:pdf/a", "src:pdf/b"]


def test_ablation_helpers_handle_negative_and_multi_source_cases() -> None:
    run_ablations = load_module(ROOT / "eval" / "run_ablations.py", "eval_run_ablations")

    negative = {
        "id": "neg-001",
        "expected_source": None,
        "answerable": False,
    }
    cross = {
        "id": "cross-002",
        "expected_sources": ["src:pdf/a", "src:pdf/b"],
        "answerable": True,
    }

    assert run_ablations.expected_source_ids(negative) == []
    assert run_ablations.is_retrieval_case(negative) is False
    assert run_ablations.expected_source_ids(cross) == ["src:pdf/a", "src:pdf/b"]
    assert run_ablations.is_retrieval_case(cross) is True

    hits = [
        RetrievalHit(node_id="src:pdf/a", score=0.9, title="A", excerpt="", metadata={}),
        RetrievalHit(node_id="chk:pdf/b:0001", score=0.8, title="B", excerpt="", metadata={}),
    ]
    assert run_ablations.hit_at_k(hits, ["src:pdf/a"], k=5) is True
    assert run_ablations.hit_at_k(hits, ["src:pdf/a", "src:pdf/b"], k=5) is True
    assert run_ablations.hit_at_k(hits, ["src:pdf/a", "src:pdf/c"], k=5) is False


def test_harness_aggregate_results_tracks_abstention_metrics() -> None:
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness_abstention")
    results = [
        harness.EvaluationCaseResult(
            id="ans-001",
            question="Supported?",
            difficulty="medium",
            category="results",
            answerable=True,
            expected_source="src:pdf/a",
            answer="Answer [[src:pdf/a]]",
            grounded=True,
            abstained=False,
            citations=["src:pdf/a"],
            source_correct=True,
            keyword_hits=1.0,
            latency_ms=10.0,
        ),
        harness.EvaluationCaseResult(
            id="ans-002",
            question="Missed?",
            difficulty="hard",
            category="method",
            answerable=True,
            expected_source="src:pdf/b",
            answer="No relevant context found in your knowledge base.",
            grounded=False,
            abstained=True,
            citations=[],
            source_correct=False,
            keyword_hits=0.0,
            latency_ms=20.0,
        ),
        harness.EvaluationCaseResult(
            id="neg-001",
            question="Unsupported?",
            difficulty="hard",
            category="negative",
            answerable=False,
            answer="The provided context does not contain information.",
            grounded=False,
            abstained=True,
            citations=[],
            source_correct=True,
            keyword_hits=1.0,
            latency_ms=5.0,
        ),
    ]

    summary = harness.aggregate_results(results)

    assert summary["citation_precision"] == 1.0
    assert summary["citation_precision_cases"] == 1
    assert summary["abstention_recall"] == 1.0
    assert summary["abstention_cases"] == 1
    assert summary["answerable_abstentions"] == 1


def test_harness_evaluate_pair_records_trace_retrieval_features() -> None:
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness_trace_features")

    class StubFlow:
        def generate_answer(self, question: str) -> GeneratedAnswer:
            trace = QueryTrace(
                query=question,
                provenance=[
                    HitProvenance(node_id="src:pdf/a", score=0.91, stage="lexical", rank=1),
                    HitProvenance(node_id="chk:pdf/a:0001", score=0.88, stage="vector", rank=2),
                    HitProvenance(node_id="src:pdf/b", score=0.79, stage="lexical", rank=3),
                ],
            )
            return GeneratedAnswer(
                query=question,
                answer="Answer [[src:pdf/a]]",
                citations=[Citation(source_id="src:pdf/a", title="A", excerpt="")],
                outcome="answered",
                failure_labels=["unsupported_claim"],
                trace=trace,
            )

    pair = harness.GoldenPair(
        id="ans-001",
        question="Supported?",
        expected_source="src:pdf/a",
        difficulty="medium",
        category="results",
        answerable=True,
    )

    result, trace_payload = harness.evaluate_pair(StubFlow(), pair)

    assert result.max_retrieval_score == 0.91
    assert result.unique_sources_top5 == 2
    assert result.outcome == "answered"
    assert result.failure_labels == ["unsupported_claim"]
    assert trace_payload is not None


def test_harness_build_settings_uses_explicit_eval_model() -> None:
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness_model_config")

    settings = harness.build_settings("explicit-eval-model")

    assert settings.generation_model == "explicit-eval-model"


def test_harness_aggregate_results_counts_failure_labels() -> None:
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness_failure_labels")

    result = harness.EvaluationCaseResult(
        id="ans-001",
        question="Supported?",
        difficulty="medium",
        category="results",
        answerable=True,
        answer="Answer",
        grounded=False,
        abstained=False,
        citations=[],
        source_correct=False,
        keyword_hits=0.0,
        failure_labels=["missing_citation", "low_retrieval_confidence"],
        latency_ms=10.0,
    )

    summary = harness.aggregate_results([result])

    assert summary["failure_label_counts"] == {
        "low_retrieval_confidence": 1,
        "missing_citation": 1,
    }


def test_harness_counts_outcomes_including_errors_and_old_artifacts() -> None:
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness_outcomes")

    class BrokenFlow:
        def generate_answer(self, question: str) -> GeneratedAnswer:
            raise RuntimeError("model unavailable")

    pair = harness.GoldenPair(id="q1", question="Q?", difficulty="easy")
    errored, _ = harness.evaluate_pair(BrokenFlow(), pair)
    base = {"question": "Q?", "difficulty": "easy", "answer": "a", "latency_ms": 1.0}
    refused = harness.EvaluationCaseResult(
        id="q2",
        outcome="not_found",
        grounded=False,
        abstained=True,
        source_correct=False,
        keyword_hits=0.0,
        **base,
    )
    # A result saved before outcomes existed has no outcome field.
    legacy = harness.EvaluationCaseResult.model_validate(
        {"id": "q3", "grounded": True, "source_correct": True, "keyword_hits": 1.0, **base}
    )

    summary = harness.aggregate_results([errored, refused, refused, legacy])

    assert errored.outcome == "error"
    assert summary["outcome_counts"] == {"error": 1, "not_found": 2, "unknown": 1}
    assert harness.aggregate_results([])["outcome_counts"] == {}


def test_ablation_summary_includes_wilson_intervals() -> None:
    run_ablations = load_module(ROOT / "eval" / "run_ablations.py", "eval_run_ablations_wilson")
    config_keys = [
        "0_fts5_only",
        "1_vector_only",
    ]
    cases = [
        {
            "hit_at_5": {"0_fts5_only": True, "1_vector_only": False},
            "hit_at_10": {"0_fts5_only": True, "1_vector_only": True},
        },
        {
            "hit_at_5": {"0_fts5_only": False, "1_vector_only": False},
            "hit_at_10": {"0_fts5_only": True, "1_vector_only": False},
        },
    ]

    summary = run_ablations.summarize_subset(cases, config_keys)

    assert summary["cases"] == 2
    assert summary["summary_hit_at_5"]["0_fts5_only"] == 0.5
    assert "summary_hit_at_5_ci" in summary
    assert "summary_hit_at_10_ci" in summary
    assert summary["summary_hit_at_5_ci"]["0_fts5_only"]["lower"] >= 0.0
    assert summary["summary_hit_at_5_ci"]["0_fts5_only"]["upper"] <= 1.0
    assert summary["summary_hit_at_5_ci"]["0_fts5_only"]["margin"] > 0.0


def test_coefficient_sweep_helpers_scale_split_size_and_accept_base_override() -> None:
    sweep = load_module(ROOT / "eval" / "run_coefficient_sweep.py", "eval_run_coefficient_sweep")
    flow = sweep.WeightedRetrieveFlow.__new__(sweep.WeightedRetrieveFlow)
    flow.title_weight = 0.12
    flow.text_weight = 0.05
    flow.base_score = 0.45

    score = flow._lexical_score(
        {"scene", "graph"}, "scene graph planner", "graph planner", base=0.65
    )

    assert sweep.scaled_test_size(65) == 20
    assert sweep.scaled_test_size(90) == 28
    assert sweep.scaled_test_size(100) == 31
    assert score > 0.65


def test_coefficient_sweep_splits_exist_and_cover_golden_set() -> None:
    golden = json.loads((ROOT / "eval" / "golden.json").read_text(encoding="utf-8"))
    golden_ids = {pair["id"] for pair in golden}

    dev = json.loads((ROOT / "eval" / "splits" / "dev.json").read_text(encoding="utf-8"))
    test = json.loads((ROOT / "eval" / "splits" / "test.json").read_text(encoding="utf-8"))

    dev_ids = set(dev["ids"])
    test_ids = set(test["ids"])

    assert dev["count"] == len(dev["ids"])
    assert test["count"] == len(test["ids"])
    assert not (dev_ids & test_ids)
    assert dev_ids | test_ids == golden_ids
    assert dev["count"] + test["count"] == len(golden)


def test_feature_collection_refuses_a_bundle_the_reranker_did_not_rank() -> None:
    """The rerank gate is calibrated on these rows; unranked ones would look like no-match."""
    import pytest

    from rca.flows.retrieve_flow import RetrievalBundle

    features = load_module(ROOT / "eval" / "collect_retrieval_features.py", "eval_collect_features")

    class StubRetrieve:
        def retrieve(self, query, limit=5, trace=None, query_type=None, **_):
            hit = RetrievalHit(node_id="chk:pdf/a:0000", score=0.9, title="A", excerpt="a")
            return RetrievalBundle(query=query, hits=[hit], rerank_error="OSError: offline")

    class StubFlow:
        retrieve_flow = StubRetrieve()

        def _rewrite_query(self, query, trace):
            return query

        def _select_context_hits(self, bundle):
            return bundle.hits

    pair = {"id": "q1", "question": "What is JamPacker?", "difficulty": "easy"}
    with pytest.raises(SystemExit, match="reranker"):
        features.collect_row(StubFlow(), pair)


def test_the_summary_separates_the_first_answer_from_the_warm_ones() -> None:
    # Step 38: the first question loads the models (cold); the rest show steady-state time.
    harness = load_module(ROOT / "eval" / "harness.py", "eval_harness_cold_warm")

    def result(qid: str, latency: float):
        return harness.EvaluationCaseResult(
            id=qid,
            question="q?",
            difficulty="easy",
            category="method",
            answerable=True,
            expected_source="src:pdf/a",
            answer="a",
            grounded=True,
            abstained=False,
            citations=["src:pdf/a"],
            source_correct=True,
            keyword_hits=1.0,
            latency_ms=latency,
        )

    summary = harness.aggregate_results(
        [result("a", 900.0), result("b", 10.0), result("c", 30.0), result("d", 20.0)]
    )
    assert summary["first_latency_ms"] == 900.0
    assert summary["warm_latency_ms_median"] == 20.0
    single = harness.aggregate_results([result("a", 900.0)])
    assert single["first_latency_ms"] == 900.0 and single["warm_latency_ms_median"] is None


def test_feature_rows_say_whether_every_expected_paper_was_retrieved() -> None:
    # Step 38: hit@5 counted a two-paper question as found when one paper was (cross-004).
    from rca.flows.retrieve_flow import RetrievalBundle

    features = load_module(ROOT / "eval" / "collect_retrieval_features.py", "eval_collect_strict")

    class StubRetrieve:
        def retrieve(self, query, limit=5, trace=None, query_type=None, **_):
            hits = [
                RetrievalHit(
                    node_id=node_id,
                    score=0.9,
                    title="t",
                    excerpt="e",
                    metadata={"rerank_score": 1.0},
                )
                for node_id in ("chk:pdf/a:0000", "chk:pdf/a:0001", "chk:pdf/c:0002")
            ]
            return RetrievalBundle(query=query, hits=hits, about_named_paper=True)

    class StubFlow:
        retrieve_flow = StubRetrieve()

        def _rewrite_query(self, query, trace):
            return query

        def _select_context_hits(self, bundle):
            return bundle.hits

    both = {
        "id": "q",
        "question": "Compare A and B?",
        "difficulty": "hard",
        "expected_sources": ["src:pdf/a", "src:pdf/b"],
    }
    row = features.collect_row(StubFlow(), both)
    assert row["expected_source_hit"] is True and row["all_expected_sources_hit"] is False
    assert row["n_expected_sources"] == 2
    assert row["about_named_paper"] is True  # run_scale: the rerank gate does not apply
    assert row["top_hit_sources"] == ["src:pdf/a", "src:pdf/a", "src:pdf/c"]
    found = features.collect_row(
        StubFlow(), both | {"expected_sources": ["src:pdf/a", "src:pdf/c"]}
    )
    assert found["all_expected_sources_hit"] is True
    none = features.collect_row(StubFlow(), {"id": "n", "question": "x?", "difficulty": "easy"})
    assert none["all_expected_sources_hit"] is None and none["n_expected_sources"] == 0
