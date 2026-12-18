"""eval/keywords.py: expected keywords found the way answers write them (step 32)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "eval" / "keywords.py"


def _load():
    spec = importlib.util.spec_from_file_location("eval_keywords", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# Each from a step 25 answer that is right but matched no keyword with the old substring check.
@pytest.mark.parametrize(
    ("answer", "keyword"),
    [
        ("equipped with ordinary parallel-jaw grippers", "ordinary parallel jaw grippers"),
        ("gaps regarding standardized terminologies", "standardized terminology"),
        ("The FRM monitors object placement", "monitoring"),
        ("Scene‑graph based planning", "scene graph"),  # non-breaking hyphen
    ],
)
def test_word_forms_and_hyphens_match(answer: str, keyword: str) -> None:
    assert _load().keyword_matches(answer, [keyword]) == ([keyword], [])


# Every match of the old casefold substring check stays.
@pytest.mark.parametrize(
    ("answer", "keyword"),
    [
        ("to maximize free spaces in-between objects", "free space"),
        ("users update the plan interactively", "interactive"),
        ("internal corner points (ICPs)", "ICP"),
        ("success of 16/30 trials", "16/30"),
        ("improves efficiency by 1.62%-10.51%", "1.62%"),
    ],
)
def test_old_substring_matches_are_kept(answer: str, keyword: str) -> None:
    assert _load().keyword_matches(answer, [keyword]) == ([keyword], [])


def test_a_different_fact_does_not_match() -> None:
    # pic2-010: the answer names the juice-box error, not the water bottle.
    answer = 'the YOLO+VLM pipeline misclassifies juice boxes as "protein drink cartons"'
    keywords = ["water bottle", "quantity 6", "inflates", "heavy false positives"]
    assert _load().keyword_matches(answer, keywords) == ([], keywords)


def test_words_must_be_in_order_and_whole() -> None:
    keywords = ["jaw parallel", "gripper"]
    matched, missing = _load().keyword_matches("a two-finger grip on the parallel jaw", keywords)
    assert matched == [] and missing == keywords


# A keyword is part of what counts as a correct answer, so a near miss must not match (review).
@pytest.mark.parametrize(
    ("answer", "keyword"),
    [
        ("over 80 trials", "80%"),  # number without its percent sign
        ("3–5 objects per bin", "3.5"),  # range, not the decimal
        ("Tables 3, 5", "3.5"),
        ("tiers 53, 3", "53.3%"),
        ("0 or 0", "0.0%"),
        ("quantity 16", "quantity 6"),
        ("we do not know", "no"),  # short keyword inside other words
        ("an algorithm", "HM"),
        ("overall success", "Rall"),
        ("around the table", "ARO"),
        ("primarily", "rim"),
    ],
)
def test_near_misses_do_not_match(answer: str, keyword: str) -> None:
    assert _load().keyword_matches(answer, [keyword]) == ([], [keyword])


@pytest.mark.parametrize(
    ("answer", "keyword"),
    [
        ("an 80% success rate", "80%"),
        ("AUC-E of 17.9 points", "17.9"),
        ("No, it does not", "no"),
        ("the HM baseline", "HM"),
        ("the same process", "processes"),  # -ss words keep their s
    ],
)
def test_whole_numbers_and_short_words_match(answer: str, keyword: str) -> None:
    assert _load().keyword_matches(answer, [keyword]) == ([keyword], [])
