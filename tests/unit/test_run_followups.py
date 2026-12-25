"""The follow-up measurement: its questions fit the golden set, and its marks mean what they say."""

from __future__ import annotations

import json

import pytest

from eval.keywords import keyword_matches
from eval.run_followups import ROOT, conversation, is_right, load_cases
from rca.flows.generate_flow import AnswerOutcome, GeneratedAnswer


def test_the_follow_ups_fit_the_golden_set_and_its_splits() -> None:
    cases = json.loads((ROOT / "followups.json").read_text("utf-8"))
    assert len({case["id"] for case in cases}) == len(cases)
    for split in ("dev", "test"):
        ids = set(json.loads((ROOT / "splits" / f"{split}.json").read_text("utf-8"))["ids"])
        for case in load_cases(split):
            assert {case["first"], case["stands_for"] or case["first"]} <= ids, case["id"]
            # Only a question the papers do not answer has no paper to cite.
            assert (case["expected_source"] is None) == (case["kind"] == "negative"), case["id"]


def test_a_case_expects_the_paper_and_the_facts_of_the_question_it_stands_for() -> None:
    golden = {q["id"]: q for q in json.loads((ROOT / "golden.json").read_text("utf-8"))}
    cases = load_cases("dev")
    assert any(case["expected_keywords"] for case in cases)
    for case in cases:
        meant = golden[case["stands_for"] or case["first"]]
        if case["kind"] in ("other", "moved"):  # about another paper than the first question
            assert case["expected_source"] != meant["expected_source"], case["id"]
        assert set(case["expected_keywords"]) <= set(meant["expected_keywords"])
        # Repeating the question must not count as answering it.
        assert keyword_matches(case["question"], case["expected_keywords"])[0] == []


CASE = {"kind": "pronoun", "expected_source": "src:pdf/a", "expected_keywords": ["80%"]}


@pytest.mark.parametrize(
    ("changes", "outcome", "cited", "keywords", "right"),
    [
        ({}, "answered", ["src:pdf/a"], ["80%"], True),
        ({}, "partial", ["src:pdf/b", "src:pdf/a"], ["80%"], True),
        ({}, "answered", ["src:pdf/b"], ["80%"], False),
        ({}, "answered", ["src:pdf/a"], [], False),
        ({}, "unverified", ["src:pdf/a"], ["80%"], False),
        ({}, "not_found", [], [], False),
        ({"kind": "open", "expected_keywords": []}, "answered", ["src:pdf/a"], [], True),
        ({"kind": "negative", "expected_source": None}, "not_found", [], [], True),
        ({"kind": "negative", "expected_source": None}, "partial", ["src:pdf/a"], ["80%"], False),
    ],
)
def test_what_counts_as_right(changes, outcome, cited, keywords, right) -> None:
    assert is_right({**CASE, **changes}, outcome, cited, keywords) is right


def test_the_turns_before_are_asked_once_and_kept_without_markers() -> None:
    asked = []

    def ask(question, conversation_messages):
        asked.append((question, len(conversation_messages)))
        return GeneratedAnswer(
            query=question, answer="Yes [[src:pdf/a]].", outcome=AnswerOutcome.answered
        )

    case = {"first_question": "First?", "between": ["Second?"]}
    turns: dict[str, dict[str, str]] = {}
    history = conversation(case, turns, ask)
    assert [turn["content"] for turn in history] == ["First?", "Yes.", "Second?", "Yes."]
    assert conversation(case, turns, ask) == history
    assert asked == [("First?", 0), ("Second?", 2)]
