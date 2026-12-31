"""When a question is about the user, and what of theirs is searched (step 66b)."""

from time import perf_counter

import pytest

from rca.flows.retrieve_flow import RetrievalHit, merged, own_first
from rca.retrieval.own_notes import (
    MOST_KEPT,
    asks_about_me,
    asks_for_papers,
    is_own,
    kept_passages,
    nearest_by_words,
    paper_of,
    weeks_of,
)

PAPER = "src:pdf/boxbot"


@pytest.mark.parametrize(
    "question",
    [
        "What did I do in week 7?",
        "What is my best result?",
        'Which "grasp first" test did I run?',
        "How does my approach differ from BoxBot?",
        "What did we decide in the meeting?",
        "Do I guess the weight or look it up?",
        "What do I plan to do with the depth camera?",
        "I've tried two grippers, which held?",
        "What do my notes say about papers on foam?",
        "Which papers did I mark as important in my highlights?",
        "Que perguntas fiz sobre o cluster?",
        "Quais são os meus resultados?",
        "O que testei na semana 3?",
        "O que decidi sobre o dataset?",
        "O que escrevi na semana 3?",
        "Que artigos li sobre garras?",
        "O que decidimos na reunião?",
        "Quais foram as nossas conclusões?",
        "What did I want to know about grippers?",
        "Do I need to run the baseline again?",
        "When did I say the literature review is due?",
    ],
)
def test_questions_about_the_user(question) -> None:
    assert asks_about_me(question)
    assert not asks_for_papers(question)


@pytest.mark.parametrize(
    "question",
    [
        "How do I calibrate a camera?",
        "What should I read about packing?",
        "Can you show me how BoxBot plans?",
        "Which of my papers are about bags?",
        "What do the papers in my library say about foam?",
        "How do we measure a grasp?",
        "What is a Type I error?",
        'What does "Do As I Can, Not As I Say" report?',
        "How many nuclei are counted?",
        "What does the EU regulation say?",
        "What does Wei et al. report?",
        "Does phase II work?",
        "What are the limits of BoxBot?",
        "I don't understand diffusion policy, can you explain it?",
        "I'm trying to understand how ACT chunks actions",
        "I want to know what zebras eat",
        "Summarize the BoxBot paper for me",
        "What do we know about grasping deformable bags?",
        "Do I need a depth camera to run BoxBot?",
        "Explica-me a diferença entre ACT e diffusion policy",
        "Podes dizer-me como funciona o BoxBot?",
        "How do demos and memos differ in Li-ion cells, a li-ion thermos?",
        "",
    ],
)
def test_questions_that_are_not(question) -> None:
    assert not asks_about_me(question)


@pytest.mark.parametrize(
    ("question", "for_papers"),
    [
        ("What do the papers say about foam?", True),
        ("What does the literature say?", True),
        ("What do published studies report on foam?", True),
        ("According to the literature, which gripper is best?", True),
        ("Which of my papers are about bags?", True),
        # A note may hold the answer to these.
        ("Which papers use a gripper?", False),
        ("Which papers are on the reading list?", False),
        ("When is the literature review due?", False),
        ("What is the research question of the dissertation?", False),
        ("What does the research plan say about week 3?", False),
        ("What does the BoxBot paper say?", False),  # one paper, by its name
        ("What are paper bags made of?", False),
        ("Which papers did I like?", False),
    ],
)
def test_questions_for_papers(question, for_papers) -> None:
    assert asks_for_papers(question) is for_papers


@pytest.mark.parametrize(
    ("text", "weeks"),
    [
        ("What did I do in week 40?", {40}),
        ("Weeks 7-8", {7, 8}),
        ("semanas 17 a 19", {17, 18, 19}),
        ("Week 3, 4 boxes and week 12", {3, 12}),
        ("Weeks 3 and 5", {3, 5}),
        ("weeks 3, 4 & 7-9", {3, 4, 7, 8, 9}),
        ("Week 7/8", {7, 8}),
        ("Week 1, 20 October", {1}),
        ("Week 3 - 12 May", {3}),
        ("Week 3 – 14/03/2026", {3}),
        ("Week 3 - 10.03", {3}),
        ("Week 3 - 12-05-2026", {3}),
        ("Semana 2 - 5 de março", {2}),
        ("weekly 3 tests, a week of 7 days", set()),
        ("week 9 to 2026", {9}),
        ("week 9-2", {9}),
    ],
)
def test_the_weeks_a_text_names(text, weeks) -> None:
    assert weeks_of(text) == weeks


def test_a_very_long_question_is_read_quickly() -> None:
    started = perf_counter()
    assert not asks_about_me("“" * 60_000)
    assert perf_counter() - started < 5  # 23 s when each mark looks to the end


def test_passages_of_a_week_the_question_names_come_first() -> None:
    ranked = [_hit(f"chk:note/log:000{i}", 9 - i) for i in range(9)]
    ranked[8].title = "log #9 › Week 7-8 › Work"
    assert own_first(ranked, asked="What did I do in week 8?")[0].node_id == "chk:note/log:0008"
    assert own_first(ranked, asked="What did I do?")[0].node_id == "chk:note/log:0000"


def test_whose_a_passage_is() -> None:
    kept = f"{PAPER}#highlight-3f"
    assert [is_own(i) for i in (PAPER, "chk:pdf/boxbot:0001", kept)] == [False, False, True]
    assert is_own("chk:note/log:0000") and is_own("src:experiment/run-1")
    assert (paper_of(kept), paper_of(PAPER)) == (PAPER, PAPER)


def _highlight(number: int, note: str = "", kind: str = "method", text: str = "soft  foam\npads"):
    pages = {"first_page": 3, "last_page": 4}
    return {"id": f"h{number}", "source_id": PAPER, "title": "BoxBot", "kind": kind} | {
        "kind_name": kind.capitalize(),
        "text": text,
        "note": note,
        **pages,
    }


def test_a_highlight_is_a_passage_with_its_note_and_page() -> None:
    [passage] = kept_passages([_highlight(1, " try this ")], [], with_plain=False)
    assert passage["id"] == f"{PAPER}#highlight-h1"
    assert passage["under"] == "Highlighted as a method on page 3"
    assert (
        passage["text"]
        == "The paper's words: “soft foam pads”\nThe user's note on these words: try this"
    )
    assert (passage["words"], passage["note"]) == ("soft foam pads", "try this")
    assert (passage["page_start"], passage["page_end"]) == (3, 4)


def test_a_highlight_without_a_note_only_counts_for_a_question_about_the_user() -> None:
    plain = [_highlight(1, "  ", kind="important")]
    assert kept_passages(plain, [], with_plain=False) == []
    [passage] = kept_passages(plain, [], with_plain=True)
    assert (passage["under"], passage["text"]) == (
        "Highlighted as important on page 3",
        "The paper's words: “soft foam pads”",
    )


def test_long_notes_on_a_paper_are_cut_between_words_and_lose_none() -> None:
    notes = " ".join(f"word{i}" for i in range(900))
    row = {"source_id": PAPER, "title": "BoxBot", "notes": notes}
    parts = kept_passages([], [row, row | {"notes": "  \n"}], with_plain=False)
    assert " ".join(part["text"] for part in parts) == notes
    assert max(len(part["text"]) for part in parts) <= 1200
    assert [part["id"] for part in parts][:2] == [f"{PAPER}#notes-0", f"{PAPER}#notes-1"]
    unbroken = kept_passages([], [row | {"notes": "x" * 3000}], with_plain=False)
    assert "".join(part["text"] for part in unbroken) == "x" * 3000


def test_past_the_ceiling_the_ones_that_share_words_with_the_question_stay() -> None:
    many = [_highlight(i, f"about crate {i}") for i in range(MOST_KEPT + 20)]
    many.append(_highlight(999, "ask about the turquoise gripper"))
    passages = kept_passages(many, [], with_plain=False)
    near = nearest_by_words(passages, "What did I say of the turquoise gripper?", {"what", "the"})
    assert len(near) == MOST_KEPT
    assert near[0]["id"].endswith("h999")
    assert nearest_by_words(passages[:3], "turquoise", set()) == passages[:3]


def _hit(node_id: str, rerank: float | None = None, score: float = 0.5) -> RetrievalHit:
    metadata = {} if rerank is None else {"rerank_score": rerank}
    return RetrievalHit(node_id=node_id, score=score, title="t", excerpt="e", metadata=metadata)


def test_own_passages_come_first_and_only_papers_above_all_of_them_stay() -> None:
    ranked = [_hit(f"chk:pdf/a:000{i}", 9 - i) for i in range(4)]
    ranked += [_hit("src:note/log", 3), _hit(f"{PAPER}#notes-0", 2.5)]
    ranked += [_hit(f"chk:note/log:000{i}", 2 - i) for i in range(8)] + [_hit("chk:pdf/a:0009", -9)]
    ids = [hit.node_id for hit in own_first(ranked)]
    assert ids[:2] == [f"{PAPER}#notes-0", "chk:note/log:0000"]
    assert (len(ids), ids[-2:]) == (9, ["chk:pdf/a:0000", "chk:pdf/a:0001"])
    assert own_first(ranked[4:])[-1].node_id == "chk:note/log:0005"


def test_own_and_other_passages_are_put_in_one_order() -> None:
    own = [_hit("chk:note/log:0000", 1.0, 0.1)]
    others = [
        _hit("chk:pdf/a:0000", 2.0, 0.2),
        _hit("chk:note/log:0000", 5.0),
        _hit("src:pdf/a", 0),
    ]
    together = merged(own, others)
    assert [hit.metadata["rerank_score"] for hit in together] == [2.0, 1.0, 0]
    # Without scores of the reranker for all: by the search's.
    unranked = merged([_hit("chk:note/log:0000", None, 0.9)], others[:1])
    assert [hit.score for hit in unranked] == [0.9, 0.2]
