"""Step 35: query terms and how they match passage text (rca/retrieval/terms.py)."""

from __future__ import annotations

import pytest

from rca.retrieval.terms import query_terms, term_in_text

STOP = {"what", "does", "the", "in", "of", "is", "a"}


def test_short_identifiers_and_table_references_are_kept() -> None:
    terms = query_terms("What does V4 add over F1 in Table 3 of the 3D paper?", STOP)
    assert {"v4", "f1", "3d", "table 3"} <= set(terms)
    assert "of" not in terms and "rl" not in query_terms("Is RL used?", STOP)


def test_sentence_punctuation_is_not_part_of_a_term() -> None:
    assert "v4" in query_terms("Which planner is V4.", STOP)
    assert "selfcheckouteasy2" in query_terms("in SelfCheckoutEasy2?", STOP)


@pytest.mark.parametrize(
    "text",
    ["The YOLO+VLM version", "the YOLO + VLM pipeline", "YOLO–VLM", "a yolo/vlm run"],
)
def test_a_joined_identifier_matches_its_formatting_variants(text: str) -> None:
    assert term_in_text("yolo+vlm", text)


def test_a_joined_identifier_needs_its_parts_together() -> None:
    assert not term_in_text("yolo+vlm", "YOLO is a detector; a VLM names items")


@pytest.mark.parametrize("text", ["InSelfCheckoutEasy2, the", "On SelfCheckoutEasy2it goes"])
def test_a_long_identifier_matches_inside_words_glued_by_the_pdf(text: str) -> None:
    assert term_in_text("selfcheckouteasy2", text)


def test_an_identifier_ending_in_a_digit_does_not_match_a_longer_number() -> None:
    assert not term_in_text("selfcheckouteasy2", "SelfCheckoutEasy20")
    assert not term_in_text("v4", "the V40 model")
    assert not term_in_text("v4", "LV4")
    assert term_in_text("v4", "strategy V4+DMA modifies")


def test_ordinary_words_still_match_whole_words_only() -> None:
    assert term_in_text("cause", "What can cause this?")
    assert not term_in_text("cause", "because of it")
    assert not term_in_text("cause", "the causes")
    assert term_in_text("jampacker", "Jampacker_An_Efficient")  # titles use underscores


def test_a_table_reference_matches_with_or_without_a_space() -> None:
    assert term_in_text("table 3", "as shown in Table 3, the")
    assert term_in_text("table 3", "inTable 3")
    assert not term_in_text("table 3", "Table 31")


# Review findings (step 35): what the looser matching must not match.
@pytest.mark.parametrize(
    ("term", "text"),
    [
        ("on-device", "the region devices"),
        ("in-context", "within context"),
        ("end-to-end", "we send to endpoints"),
        ("state-of-the-art", "estate of the artist"),
        ("bert-base", "the ALBERT-base model"),
        ("bert-base", "a BERT baseline"),
        ("100000", "3100000"),
        ("1.5", "Tables 1-5"),
        ("1.5", "a ratio of 1/5"),
        ("3.2", "Table 3 2 4"),
        ("yolo+vlm", "we used YOLO. VLM outputs were"),
    ],
)
def test_joined_words_and_numbers_do_not_over_match(term: str, text: str) -> None:
    assert not term_in_text(term, text)


def test_hyphenated_words_and_decimals_still_match_as_written() -> None:
    assert term_in_text("on-device", "on device inference")
    assert term_in_text("state-of-the-art", "a state-of-the-art method")
    assert term_in_text("1.5", "about 1.5 s")
    assert term_in_text("fig 2", "see Fig. 2 for")


def test_a_language_name_with_plus_signs_is_kept_and_matched_literally() -> None:
    assert "c++" in query_terms("Is C++ used?", STOP)
    assert term_in_text("c++", "written in C++ and Python")
    assert not term_in_text("c++", "a constant c and")
