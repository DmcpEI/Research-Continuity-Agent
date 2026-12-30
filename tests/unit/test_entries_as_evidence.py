"""The user's decisions, ideas and questions as passages and as a list (step 72b-3)."""

from time import perf_counter

import pytest

from rca.flows.retrieve_flow import RetrievalHit, own_first, related_entries
from rca.retrieval.entries import (
    MOST_LISTED,
    asked_list,
    asks_how_it_stands,
    entry_of,
    entry_passages,
    how_they_stand,
    is_asked_again,
    kinds_asked,
    told_of,
    what_was_not_read,
    write_list,
)


def entry(kind="decision", status="done", title="Use 512 px", text="", number=1, **more) -> dict:
    return {
        "id": f"entry:{number:032x}",
        "kind": kind,
        "status": status,
        "title": title,
        "text": text,
        "at": "2026-10-03T12:00:00+00:00",
        "rests_on": [],
        "used_in": [],
    } | more


def linked(kind: str, text: str = "", title: str = "BoxBot", **more) -> dict:
    return {"id": "x", "kind": kind, "text": text, "sources": ["s"], "titles": [title], **more}


@pytest.mark.parametrize(
    ("question", "kinds", "status"),
    [
        ("What are my open questions?", ["question"], "open"),
        ("How many open questions do I have?", ["question"], "open"),
        ("Which of my questions have no answer?", ["question"], "open"),
        ("What questions have I answered?", ["question"], "done"),
        ("What did I decide?", ["decision"], "done"),
        ("What have we decided so far?", ["decision"], "done"),
        ("What do I still need to decide?", ["decision"], "open"),
        ("What decisions haven’t I made yet?", ["decision"], "open"),
        ("Which decisions did I take back?", ["decision"], "dropped"),
        ("List my decisions", ["decision"], None),
        ("Which ideas haven't I tried yet?", ["idea"], "open"),
        ("What do I still have to try?", ["idea"], "open"),
        ("Which ideas worked?", ["idea"], "done"),
        ("Which idea did I give up on?", ["idea"], "dropped"),
        ("What are my questions and ideas?", ["idea", "question"], None),
        ("Have I made any decisions yet?", ["decision"], "done"),
        ("What have I decided yet?", ["decision"], "done"),
        ("What are my questions, ideas and decisions?", ["decision", "idea", "question"], None),
        ("Which decisions were taken back?", ["decision"], "dropped"),
        ("Que decisões tomei até agora?", ["decision"], "done"),
        ("Em que decisões voltei atrás?", ["decision"], "dropped"),
        ("Que decisões voltei atrás?", ["decision"], "dropped"),
        ("Quais das minhas perguntas ainda estão em aberto?", ["question"], "open"),
        ("Quais das minhas ideias funcionaram?", ["idea"], "done"),
        ("Quantas das minhas perguntas já respondi?", ["question"], "done"),
        ("Que ideias ainda não experimentei?", ["idea"], "open"),
        ("A que perguntas já respondi?", ["question"], "done"),
        ("Have any of my ideas worked yet?", ["idea"], "done"),
        ("O que decidi?", ["decision"], "done"),
        ("O que ainda não decidi?", ["decision"], "open"),
        ("Que decisões abandonei?", ["decision"], "dropped"),
        ("Tenho perguntas em aberto?", ["question"], "open"),
        ("Quais são as minhas ideias?", ["idea"], None),
    ],
)
def test_a_question_for_a_list(question, kinds, status) -> None:
    assert asked_list(question) == (kinds, status)


@pytest.mark.parametrize(
    "question",
    [
        "",
        "What did I decide about the dataset?",
        "What did I decide last week?",
        "What did I decide to drop?",
        "What did I decide not to do?",
        "O que decidi deixar?",
        "What is my latest decision?",
        "Which of my decisions are no longer valid?",
        "What decisions did I not take back?",
        "Which ideas didn't work?",
        "Que ideias não funcionaram?",
        "Which ideas have I tried?",
        "What are my open questions about grippers?",
        "What are my open questions and decisions?",
        "What are the open questions?",
        "What are the open questions in robot grasping?",
        "What did my supervisor decide?",
        "What questions did the reviewers ask?",
        "Why did I decide?",
        "What should I try?",
        "How does BoxBot decide?",
        "Which of my ideas still work?",
        "Que ideias ainda funcionam?",
        "Which decisions do I still have?",
        "What did I decide, and what is still open?",
        "Which ideas worked and which do I still have to try?",
        "Que decisões tomei e quais estão em aberto?",
        "What do I still have to decide or try?",
        "Which ideas worked? Which are open?",
        "I have a question",
        "Tell me the open questions",
        "What did I decide on that?",
        "Which open questions have I answered?",
        "Que perguntas em aberto já respondi?",
        "Which pending decisions did I make?",
        "Which untested ideas worked?",
        "Have I answered all my questions?",
        "Did all my ideas work?",
        "Which decisions do I need to take back?",
        "What ideas do I have to drop?",
        "How did I decide?",
        "How do I take back a decision?",
        "How did my ideas work?",
        "What ideas do I have on my questions?",
        "Did I drop that idea?",
        "What did I decide there?",
        "What is being decided?",
        "Which of my decisions remain?",
        "Tenho perguntas",
        "My question",
    ],
)
def test_a_question_for_more_than_a_list(question) -> None:
    assert asked_list(question) is None


def test_the_kinds_a_question_names() -> None:
    assert kinds_asked("What did I decide about boxes?") == {"decision"}
    assert kinds_asked("Que decisões tomei, e que ideias tive?") == {"decision", "idea"}
    assert kinds_asked("How is the robot placed beside the box?") == set()
    assert kinds_asked("What did I note about decision trees and question answering?") == set()


def test_a_passage_says_what_it_is_how_it_stands_and_what_it_rests_on() -> None:
    rests_on = [
        linked("highlight", "fails on wet boxes", said="We saw it too."),
        linked("answer", "Does it slip?", said="It does, on wet boxes."),
        linked("experiment", title="Kite"),
        linked("note", title="week.md"),
        linked("decision", "Use 256 px", title="", status="dropped"),
        linked("paper", title="Lost", gone=True),
    ]
    used_in = [linked("idea", "Dry them first", status="open")]
    one = entry(status="dropped", text="It was slow.", rests_on=rests_on, used_in=used_in)
    [passage] = entry_passages([one], with_open=False)
    assert passage["id"] == f"chk:entry/{1:032x}:0000"
    assert entry_of(passage["id"]) == one["id"]
    assert passage["under"] == "decision, taken back, written down on 3 October 2026"
    text = passage["text"]
    assert text.startswith("Use 512 px\nIt was slow.\nIt rests on:\n")
    for words in (
        "paper “BoxBot”: “fails on wet boxes” The user's note on them: We saw it too.",
        "saved answer to “Does it slip?”: It does, on wet boxes.",
        "experiment “Kite”",
        "note “week.md”",
        "decision, taken back: Use 256 px",
        "paper “Lost” (no longer in the library)",
        "It is used in:\n- idea, still to try: Dry them first",
    ):
        assert words in text
    # What other things say is not what the user changes in it.
    assert "BoxBot" not in passage["own"]


def test_an_open_question_is_no_evidence_for_itself() -> None:
    bare = entry("question", "open", "Does it slip?")
    assert entry_passages([bare], with_open=False) == []
    assert len(entry_passages([bare], with_open=True)) == 1
    assert len(entry_passages([bare | {"status": "done"}], with_open=False)) == 1
    assert len(entry_passages([bare | {"text": "Maybe on wet ones."}], with_open=False)) == 1


def test_an_entry_of_an_unknown_day_or_of_great_length() -> None:
    long = [linked("highlight", "word " * 500)] * 50
    [passage] = entry_passages([entry(at=None, text="long " * 5000, rests_on=long)], True)
    assert passage["under"] == "decision, decided"
    assert len(passage["text"]) < 8000


def test_long_details_keep_their_end_and_say_what_is_left_out() -> None:
    [one] = entry_passages([entry(text="word " * 1000 + "UPDATE: only for dry boxes")], False)
    assert one["text"].endswith("UPDATE: only for dry boxes")
    assert "part of these details is left out" in one["text"] and len(one["text"]) < 2200
    [other] = entry_passages([entry(text="word " * 500 + "x " + "word " * 500)], False)
    [same] = entry_passages([entry(text="word " * 500 + "y " + "word " * 500)], False)
    assert other["own"] != same["own"]  # changed where it is not shown


def test_the_day_is_no_change() -> None:
    [here] = entry_passages([entry(at="2026-10-03T23:30:00+00:00")], False)
    [there] = entry_passages([entry(at="2026-10-04T23:30:00+00:00")], False)
    assert here["under"] != there["under"] and here["own"] == there["own"]


def test_one_an_answer_tells_of_without_citing_it() -> None:
    foam = entry(status="dropped", title="Use the foam gripper", number=1)
    says = "You decided to use the foam gripper for porous boxes [[x]]."
    assert told_of([foam], [], says) == [foam]
    assert told_of([foam], [], "You use a suction gripper [[x]].") == []
    assert told_of([foam | {"kind": "question"}], [], says) == []
    assert told_of([foam | {"title": "?"}], [], says) == []
    pixels = entry(status="dropped", title="Use 512 px")
    assert told_of([pixels], [], "There are 512 images in each batch [[x]].") == []
    # It is of the one that holds that it tells.
    again = entry(title="Use the foam gripper", number=2)
    narrower = entry(title="Foam gripper for porous boxes only", number=3)
    for holds in (again, narrower):
        assert told_of([foam, holds], [holds["id"]], says) == [holds]
    assert told_of([foam, again], [foam["id"], again["id"]], says) == [again]
    assert told_of([foam, narrower], [foam["id"], narrower["id"]], says) == [foam, narrower]


def test_details_that_were_not_read_whole_are_said() -> None:
    long, short = entry_passages([entry(text="word " * 1000), entry(text="word")], False)
    assert what_was_not_read([short]) == ""
    assert what_was_not_read([long, short]) == (
        "Only the beginning and the end of “Use 512 px” were read."
    )


def test_whether_how_it_stands_is_what_is_asked() -> None:
    [foam] = entry_passages([entry(status="open", title="Which gripper goes to the demo")], False)
    assert asks_how_it_stands("Which gripper did I choose for the demo?", foam)
    assert not asks_how_it_stands("How much did the gripper for the demo cost?", foam)
    for more in ("Why", "When", "Where", "How", "Porque é que"):
        assert not asks_how_it_stands(f"{more} did I choose the gripper for the demo?", foam)
    for same in (
        "What is my decision on the gripper?",
        "Has the choice of gripper been made?",
        "Which gripper do I want to buy?",
    ):
        assert asks_how_it_stands(same, foam)
    [cost] = entry_passages([entry(status="open", title="Which gripper", text="Its cost?")], False)
    assert not asks_how_it_stands("What did the gripper cost?", cost)
    assert not asks_how_it_stands("Which gripper did I choose?", foam | {"kind": "question"})


def test_a_question_that_is_asked_again() -> None:
    title = "Which research question does my thesis answer?"
    [bare] = entry_passages([entry("question", "open", title)], with_open=True)
    for again in ("which", "What", "So which"):
        assert is_asked_again(bare, f"{again} research question does my thesis answer now?")
    assert not is_asked_again(bare, "What are my open questions on the thesis?")
    [more] = entry_passages([entry("question", "open", title, "Maybe the second.")], True)
    assert not is_asked_again(more, title)


def test_what_does_not_hold_is_said_by_code() -> None:
    assert how_they_stand([]) == ""
    assert how_they_stand([entry(), entry("question", "open")]) == ""
    said = how_they_stand([entry(status="dropped", title="Use [[1]] *px*"), entry("idea", "open")])
    assert "Use \\[\\[1\\]\\] \\*px\\*” was taken back; “Use 512 px” is still to try." in said


def test_the_list_as_an_answer() -> None:
    entries = [
        entry(status="open", title="Which gripper", text="Soft\nor hard.", number=1),
        entry(status="dropped", title="Go in [[May]](x)", number=2),
        entry("idea", "open", "Blow air", number=3),
    ]
    text, shown = write_list(entries, ["decision"], "open")
    assert text.startswith(
        "Your Notebook has 1 decision still to make:\n\n- **Which gripper**: Soft"
    )
    assert f"[[chk:entry/{1:032x}:0000]]" in text
    assert shown == entries[:1]
    text, shown = write_list(entries, ["decision", "idea"], None)
    assert "3 decisions and ideas:" in text
    assert "(decision, taken back)" in text
    assert "Go in \\[\\[May\\]\\](x)" in text
    text, _ = write_list([entry(title="Not [src:entry/x] now")], ["decision"], None)
    assert "src:entry" not in text  # the app would take it for a citation
    text, shown = write_list(entries, ["decision"], "done")
    assert (text.split(".")[0], shown) == ("Your Notebook has no decisions made", [])
    many = [entry(number=n) for n in range(MOST_LISTED + 5)]
    text, shown = write_list(many, ["decision"], "done")
    assert "35 decisions made:" in text and "And 5 older" in text and len(shown) == MOST_LISTED


def hit(one: dict, score: float | None) -> RetrievalHit:
    [passage] = entry_passages([one], with_open=True)
    metadata = {k: v for k, v in passage.items() if k not in ("id", "title", "text")}
    metadata |= {} if score is None else {"rerank_score": score}
    return RetrievalHit(
        node_id=passage["id"], score=0, title="", excerpt="", text="", metadata=metadata
    )


def test_entries_about_something_else_are_left_out() -> None:
    right = hit(entry(title="Report only the unseen mugs", number=1), 5.0)
    far = hit(entry(title="Keep a gap between the mugs", number=2), -2.0)
    unrelated = hit(entry(title="Go to the workshop in May", number=3), -9.0)
    portuguese = hit(entry(title="Treinar com 40 épocas para não parar", number=4), -11.0)
    note = RetrievalHit(
        node_id="chk:note/a:0000", score=0, title="", excerpt="", metadata={"rerank_score": -9}
    )
    own = [right, far, unrelated, portuguese, note]
    asked = "What is in the final table?"
    assert related_entries(asked, own) == [right, note]
    assert related_entries(asked, [unrelated]) == []
    # The reranker reads English only: then by the words, or by the kind that is asked for.
    assert related_entries("Did the 40 épocas help the model?", own) == [right, portuguese, note]
    assert related_entries("What did I decide for the model?", own)[-2:] == [portuguese, note]
    assert related_entries("Quando chega a carta que enviei?", own) == [note]
    assert related_entries("Quando vou ao workshop?", own) == [unrelated, note]
    assert related_entries("O que decidi sobre a tabela?", own) == own
    # Plain English without "the" or "for", in the question or in the entry, is read as well.
    short = hit(entry(title="Use 512 px", number=5), 8.0)
    dropped = hit(entry(title="Use foam gripper", status="dropped", number=6), -11.0)
    for asked in (
        "Which resolution do I train with?",
        "What did I decide about grippers?",
        "Did we choose foam or suction?",
    ):
        assert related_entries(asked, [dropped, short]) == [short]
    # Portuguese that says nothing of it but a verb.
    soft = hit(entry(title="Usar garra mole", number=7), -5.0)
    stand = hit(entry(title="Buy a stand for the gripper", number=8), 3.0)
    assert related_entries("What did I decide about the gripper?", [stand, soft]) == [stand, soft]
    soft = hit(entry(title="Garra mole primeiro", number=9), -6.0)
    assert related_entries("Decidi comprar garra mole?", [stand, soft]) == [stand, soft]
    # When nothing is found by the score, a few words may be in a language it cannot read.
    assert related_entries("What did I decide about grippers?", [dropped]) == [dropped]
    # Without the reranker there is no score to go by.
    unscored = [hit(entry(title="Go to the workshop in May"), None)]
    assert related_entries("When is the workshop?", unscored) == unscored


def test_the_decisions_come_before_the_notes_when_they_are_asked_for() -> None:
    notes = [
        RetrievalHit(node_id=f"chk:note/a:{n:04}", score=0, title="", excerpt="", metadata={})
        for n in range(9)
    ]
    decision, idea = hit(entry(number=1), None), hit(entry("idea", number=2), None)
    ranked = [*notes, idea, decision]
    assert own_first(ranked, asked="What did I decide?")[0] == decision
    assert own_first(ranked, asked="What did I do?") == notes[:7]
    many = [hit(entry(number=n), None) for n in range(20)]
    found = own_first([*notes, *many], asked="What did I decide?")
    assert found == [*many[:7], *notes[:4]]


def test_long_questions_are_read_in_no_time() -> None:
    started = perf_counter()
    for text in ("what " * 20_000, "to be " * 20_000, "take " * 20_000, "não " * 20_000):
        asked_list(f"{text} decide my ideas")
    assert perf_counter() - started < 2
