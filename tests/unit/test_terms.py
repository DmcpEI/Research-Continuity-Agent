"""Step 35: query terms and how they match passage text (rca/retrieval/terms.py)."""

from __future__ import annotations

import time

import pytest

from rca.retrieval.terms import name_terms, query_terms, term_in_text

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


# Step 36: the part of a passage the reranker reads.
_FILLER = "This section describes the setup of the benchmark in general terms. " * 8


def test_the_window_is_where_the_questions_terms_are() -> None:
    from rca.retrieval.terms import query_window

    text = (
        _FILLER
        + "In SelfCheckoutEasy2 the YOLO+VLM version turns one water bottle into six. "
        + _FILLER
    )
    window = query_window({"selfcheckouteasy2", "yolo+vlm"}, text, size=240)

    assert "SelfCheckoutEasy2" in window and "YOLO+VLM" in window
    assert len(window) <= 240


def test_the_window_prefers_more_distinct_terms_over_one_repeated() -> None:
    from rca.retrieval.terms import query_window

    text = (
        "water water water water. "
        + _FILLER
        + "The water bottle error in SelfCheckoutEasy2. "
        + _FILLER
    )
    assert "SelfCheckoutEasy2" in query_window({"water", "selfcheckouteasy2"}, text, size=120)


def test_without_a_matching_term_the_window_is_the_opening() -> None:
    from rca.retrieval.terms import query_window

    assert query_window({"jampacker"}, _FILLER, size=240) == _FILLER[:240]
    assert query_window(set(), _FILLER, size=240) == _FILLER[:240]


def test_a_match_near_the_end_still_gets_a_full_window() -> None:
    from rca.retrieval.terms import query_window

    text = _FILLER + "Finally the water bottle count is wrong."
    window = query_window({"bottle"}, text, size=240)
    assert "water bottle" in window and len(window) == 240


def test_the_window_starts_at_the_sentence_before_the_match_or_a_short_lead() -> None:
    from rca.retrieval.terms import query_window

    text = "x" * 300 + ". Short one. The JamPacker system packs boxes. " + "y" * 600
    assert query_window({"jampacker"}, text, size=100).startswith("The JamPacker")
    unbroken = "z" * 300 + " JamPacker " + "w" * 600  # no sentence end: 60 characters of lead
    assert query_window({"jampacker"}, unbroken, size=100).index("JamPacker") == 60


def test_characters_that_lengthen_when_lowercased_do_not_shift_the_window() -> None:
    from rca.retrieval.terms import query_window

    text = "\u0130" * 300 + " The JamPacker system. " + "w" * 600
    assert "JamPacker" in query_window({"jampacker"}, text, size=100)


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("In : what is the DVA of Fused encoder?", ["dva", "fused"]),
        ("What does UniMiSS reach on Kinect data?", ["unimiss", "kinect"]),
        (
            "How does the VLM-only pipeline do in Table 3 at 2000 steps?",
            ["table 3", "vlm-only", "table", "2000"],
        ),
        # a capital where a sentence starts says nothing
        ("In : By how much did their model improve?", []),
        ("In , Does it help? Results matter. Many do: Several", []),
        ("which state-of-the-art baselines did they compare against", []),
        ("Which does better? BERT.", ["bert"]),
        ("In : UniMiSS or hrLDA; Kinect! Realsense", ["unimiss", "hrlda"]),
        ("Kinect or LiDAR: is Kinect better?", ["kinect", "lidar"]),  # any place counts
        ("does fusion help the Fusion model", ["fusion"]),
        ("better vs. Kinect, e.g. Realsense, i.e. Orbbec", ["kinect", "realsense", "orbbec"]),
        ("is kinect like PreKinect", ["prekinect"]),
        ("results on" + " - " * 20 + "Kinect", ["kinect"]),
        ("", []),
    ],
)
def test_name_terms_are_the_words_written_as_names(question, names) -> None:
    assert name_terms(question, {"what", "how"}) == names


def test_name_terms_of_a_long_question_of_punctuation_are_found_quickly() -> None:
    started = time.perf_counter()
    assert name_terms("Say " + ":- " * 20_000 + "on Kinect", ()) == ["kinect"]
    assert name_terms("Say Ab " * 3_000, ()) == ["say"]
    assert time.perf_counter() - started < 1
