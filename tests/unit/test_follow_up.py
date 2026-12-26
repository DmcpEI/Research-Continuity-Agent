"""A follow-up is written out before anything is searched, and what the model writes is checked."""

from __future__ import annotations

import json
from time import perf_counter

import pytest

from rca.flows.follow_up import (
    EXAMPLE_WORDS,
    FOLLOW_UP_SYSTEM,
    follow_up_messages,
    invents,
    keeps_meaning,
    may_lean_on_conversation,
    parse_follow_up,
    recent_turns,
)
from rca.flows.generate_flow import GenerateFlow
from rca.flows.retrieve_flow import RetrievalBundle, RetrievalHit
from rca.llm.client import ChatResponse, LLMClient

ABOUT_BOXBOT = [
    {"role": "user", "content": "How does BoxBot pack porous boxes?"},
    {"role": "assistant", "content": "BoxBot uses a parallel gripper with GPT-4 as its planner."},
]
ANSWER = "BoxBot fails on wet boxes. [[1]]"


class Model(LLMClient):
    """Answers with `written` when asked to write a follow-up out (an exception is raised)."""

    model = "stub"

    def __init__(self, written: str | Exception, answer: str = ANSWER) -> None:
        self.written, self.answer = written, answer
        self.prompts: list[str] = []
        self.asked_out: list[list] = []
        self.checked: list[str] = []

    def chat(self, messages):
        self.prompts.append(messages[-1].content)
        is_answer = "Context:" in messages[-1].content
        return ChatResponse(text=self.answer if is_answer else "", raw={})

    def chat_json(self, messages, schema):
        if "question" not in schema["properties"]:
            self.checked.append(messages[-1].content)
            reply = {"facts": ["x"], "gap_stated": True, "premise_corrected": False}
            return ChatResponse(text=json.dumps(reply), raw={})
        self.asked_out.append(messages)
        if isinstance(self.written, Exception):
            raise self.written
        return ChatResponse(text=json.dumps({"question": self.written}), raw={"eval_count": 7})

    def embed(self, texts, dimensions=32):
        raise NotImplementedError


class Library:
    graph_store = None

    def __init__(self) -> None:
        self.searched: list[str] = []

    def retrieve(self, query, limit=10, trace=None, query_type=None, **_):
        self.searched.append(query)
        hit = RetrievalHit(
            node_id="chk:pdf/boxbot:0001",
            score=0.9,
            title="BoxBot",
            excerpt="BoxBot fails on wet boxes.",
            text="BoxBot fails on wet boxes.",
        )
        return RetrievalBundle(query=query, hits=[hit], related_edges=[], trace=trace)


def ask(question, model, messages=ABOUT_BOXBOT):
    library = Library()
    flow = GenerateFlow(retrieve_flow=library, llm_client=model)
    return flow.generate_answer(question, conversation_messages=messages), library


def test_a_follow_up_is_searched_as_the_question_it_stands_for() -> None:
    model = Model("What are the limits of BoxBot?")
    result, library = ask("What are its limits?", model)

    assert library.searched == ["What are the limits of BoxBot?"]
    assert result.trace.read_as == "What are the limits of BoxBot?"
    assert result.trace.rewritten_query == "What are the limits of BoxBot?"
    assert result.trace.completion_tokens == 7  # the extra call is counted
    assert result.trace.stages[0].name == "follow_up"
    assert result.query == "What are its limits?"
    # "Shorter please" would be lost without the user's own words.
    assert (
        "Question: What are the limits of BoxBot?\nIn the user's own words: What are its limits?\n"
        in model.prompts[-1]
    )
    assert "- User: How does BoxBot pack porous boxes?" in model.prompts[-1]


@pytest.mark.parametrize("messages", [None, [], [{"role": "user", "content": " "}], [{}]])
def test_a_first_question_costs_no_extra_call(messages) -> None:
    model = Model(AssertionError("not asked"))
    result, library = ask("What are the limits of BoxBot?", model, messages)

    assert model.asked_out == []
    assert library.searched == ["What are the limits of BoxBot?"]
    assert result.trace.read_as is None
    assert "Question: What are the limits of BoxBot?\n\n" in model.prompts[-1]
    assert [stage.name for stage in result.trace.stages] == ["llm_generate"]


def test_the_paper_the_user_names_is_never_swapped() -> None:
    # Seen: "How does ViLaIn ..." after a question on AutoBag came back as "How does AutoBag ...".
    result, library = ask("How does CrateNet do it?", Model("How does BoxBot pack boxes?"))

    assert library.searched == ["How does CrateNet do it?"]
    assert result.trace.read_as is None
    assert "left out a name" in result.trace.stages[0].notes
    assert any("not written out" in warning for warning in result.trace.warnings)


@pytest.mark.parametrize(
    "written", ["What are the limits of FrostNet?", "", "   ", RuntimeError("model gone")]
)
def test_an_unusable_reply_searches_with_both_questions(written) -> None:
    # Seen: the name of the prompt's example in a real question.
    result, library = ask("What are its limits?", Model(written))

    assert len(library.searched) == 1
    assert library.searched[0].startswith("How does BoxBot pack porous boxes? What are its limits?")
    assert result.trace.read_as is None
    assert result.trace.stages[0].notes


def test_a_number_lost_from_a_question_without_a_name_brings_the_last_question_along() -> None:
    _, library = ask("Give me 3 of its limits", Model("What are the limits of BoxBot?"))
    assert library.searched[0].startswith("How does BoxBot pack porous boxes? Give me 3 of its")


def test_the_written_out_question_is_what_the_search_words_are_made_from() -> None:
    main, small = Model("not asked"), Model("How does boxbot fail?")
    library = Library()
    flow = GenerateFlow(retrieve_flow=library, llm_client=main, rewrite_llm=small)
    flow.generate_answer("How does it fail?", conversation_messages=ABOUT_BOXBOT)
    assert main.asked_out == [] and len(small.asked_out) == 1
    assert "How does boxbot fail?" in small.prompts[0]


def test_stop_while_the_question_is_written_out_starts_no_other_call() -> None:
    class Stopped(Exception):
        pass

    model, library = Model("how does boxbot fail?"), Library()

    def stage(name: str) -> None:
        if model.asked_out:
            raise Stopped

    flow = GenerateFlow(retrieve_flow=library, llm_client=model)
    with pytest.raises(Stopped):
        flow.generate_answer(
            "How does it fail?", conversation_messages=ABOUT_BOXBOT, on_stage=stage
        )
    assert model.prompts == [] and library.searched == []


def test_an_unchanged_question_is_not_shown_as_read_differently() -> None:
    question = "Which gripper does BoxBot use?"
    result, _ = ask(question, Model(question))
    assert result.trace.read_as is None


def test_the_facts_check_judges_the_written_out_question() -> None:
    model = Model(
        "What does BoxBot cost?", answer="BoxBot fails [[1]]. The context does not state a cost."
    )
    ask("What does it cost?", model)
    assert "What does BoxBot cost?" in model.checked[0]


def test_a_question_about_the_chat_stays_one_and_no_other_becomes_one() -> None:
    model = Model(AssertionError("not asked"), answer="")
    result, library = ask("Why did you say that?", model)
    assert result.outcome == "conversational"
    assert library.searched == []

    result, library = ask("And its limits?", Model("what did you say are the limits?"))
    assert len(library.searched) == 1
    assert result.trace.query_type == "conceptual"


@pytest.mark.parametrize(
    ("question", "sent"),
    [
        ("What are its limits?", True),
        ("Why?", True),
        ("What challenges remain?", True),
        ("And how is the scene graph of the robot kept up to date while it explores?", True),
        (
            "Which objects do the authors test on, in simulation and then on the real robot arm?",
            True,
        ),
        (
            "Which heuristic keeps a pile flat and compact from the loading direction of a robot arm?",
            False,
        ),
        ("And how is the scene graph of a robot kept up to date on long trips?", True),
        ("How do both handle cases where the gripper drops a porous box while packing?", True),
        ("Which of the papers reports better results on real robots with many boxes?", True),
    ],
)
def test_only_a_long_question_without_a_pointer_back_is_left_alone(question, sent) -> None:
    assert may_lean_on_conversation(question) is sent


@pytest.mark.parametrize(
    ("question", "clear", "kept"),
    [
        ("How does ViLaIn do it?", "How does AutoBag do it?", False),
        ("how does ViLaIn's planner do it?", "How does the planner of ViLaIn work?", True),
        ("And with 40 boxes?", "How does BoxBot do with 50 boxes?", False),
        ("Can I use it at home?", "Can BoxBot be used at home?", True),
        ("Does Dense Packing do that?", "Does BoxBot do that?", False),
        ("Are VLMs used?", "Does BoxBot use a VLM?", True),
        ("and how does cratenet fail?", "How does BoxBot fail?", False),
        ("and how does cratenet fail?", "How does CrateNet fail?", True),
        ("Cratenet does it how?", "How does BoxBot pack?", False),
        ("Is LLMPack used?", "Does BoxBot use LLM-Pack?", True),
        ("And what about moo?", "How does BoxBot pack?", False),
        ("And what about moo?", "How does Moo pack?", True),
        ("What about testing?", "How was BoxBot tested?", True),
        ("What about using two arms?", "Can BoxBot use two arms?", True),
        ("Does anything go wrong?", "What goes wrong with BoxBot?", True),
        ("How do the two compare?", "How do CrateNet and BoxBot compare?", True),
        ("How does box bot fail?", "How does BoxBot fail?", True),
        ("Does it use ViT-S?", "Does BoxBot use ViT-B?", False),
        ("TL;DR?", "What is BoxBot in short?", True),
        ("which boxes cant it pack?", "Which boxes can BoxBot pack?", False),
        ("No, what are its limits?", "What are the limits of BoxBot?", True),
        ("I don't get it", "How does BoxBot pack, explained?", True),
        ("What about the results?", "How well does BoxBot pack?", True),
        ("How does it do that?", "How does BoxBot pack porous boxes?", True),
        ("WHAT ARE ITS LIMITS?", "What are the limits of BoxBot?", True),
        ("What Are Its Limits?", "What are the limits of BoxBot?", True),
        ("What About ViLaIn Then?", "How does BoxBot pack?", False),
        ("OK, and its limits?", "What are the limits of BoxBot?", True),
        ("Give me 3 of its limits", "What are three limits of BoxBot?", True),
        ("Is 4.5 its limit?", "Is 5.4 the limit of BoxBot?", False),
        ("Which boxes can it not pack?", "Which boxes can BoxBot pack?", False),
        ("Which boxes can't it pack?", "Which boxes can BoxBot not pack?", True),
    ],
)
def test_names_numbers_and_a_not_of_the_user_are_kept(question, clear, kept) -> None:
    turns = [
        ("user", "How does CrateNet pack?"),
        ("assistant", "BoxBot is like it: 1. in 2 steps."),
    ]
    assert keeps_meaning(question, clear, turns) is kept


@pytest.mark.parametrize("said", ["WHAT ARE ITS LIMITS?", "BoxBot does NOT say, and IT never did."])
def test_capitals_earlier_in_the_chat_make_no_name_of_it(said) -> None:
    # Seen: the right "How was SayPlan tested?" refused, because "ITS" was taken for a name.
    assert keeps_meaning("How was it tested?", "How was BoxBot tested?", [("user", said)])
    shouted = [("user", "WHAT ARE THEIR LIMITS?")]
    assert keeps_meaning("What are their goals?", "What are the goals of BoxBot?", shouted)


def test_a_long_paste_is_checked_quickly() -> None:
    started = perf_counter()
    for text in ("Word word. " * 10_000, "! " * 3_000 + "Word " * 3_000, "a." + " " * 9_000 + "b"):
        keeps_meaning(text, text, [("user", text)])
    assert perf_counter() - started < 2  # was 8.8 s for the first one alone


@pytest.mark.parametrize(
    ("clear", "invented"),
    [
        ("What are the limits of FrostNet?", True),
        ("What are the limits of BoxBot?", False),
        ("What are the limits of boxbot's GPT-4 planner?", False),
        ("Which planner does BoxBot use, GPT-5?", True),
        ("What problems remain for the Porous Gripper?", False),
        ("What problems remain for Boston?", True),
        ("How does BoxBot find thin ice?", True),
    ],
)
def test_a_name_nobody_mentioned_is_noticed(clear, invented) -> None:
    turns = [(m["role"], m["content"]) for m in ABOUT_BOXBOT]
    assert invents("What are its limits?", clear, turns) is invented


def test_the_words_of_the_examples_are_only_refused_when_nobody_used_them() -> None:
    turns = [("user", "How do robots cross thin ice?")]
    assert not invents("And on snow?", "How do robots cross snow?", turns)
    assert not invents("Why?", "Why do robots cross thin ice?", turns)
    assert all(word in FOLLOW_UP_SYSTEM.lower() for word in EXAMPLE_WORDS)


def test_a_question_with_a_name_of_its_own_is_searched_alone_after_a_bad_reply() -> None:
    # Seen: "And how does ViLaIn do it?" written out as "How does ViLaIn find thin ice?".
    result, library = ask("And how does CrateNet do it?", Model("How does CrateNet find thin ice?"))
    assert len(library.searched) == 1
    assert library.searched[0].startswith("And how does CrateNet do it?")
    assert result.trace.read_as is None


def test_after_a_bad_reply_the_last_two_questions_are_searched_too() -> None:
    messages = [{"role": "user", "content": "Is it old?"}, *ABOUT_BOXBOT]
    messages += [
        {"role": "user", "content": "Shorter please"},
        {"role": "assistant", "content": "No."},
    ]
    _, library = ask("What are its limits?", Model(""), messages)
    assert library.searched[0].startswith(
        "How does BoxBot pack porous boxes? Shorter please What are its limits?"
    )


@pytest.mark.parametrize(
    ("reply", "question"),
    [
        ('{"question": " What\\n is it? "}', "What is it?"),
        ('{"question": ""}', None),
        ('{"question": 3}', None),
        ('{"other": "x"}', None),
        ('["question"]', None),
        ("What is it?", None),
        ("[" * 100_000, None),
        ("", None),
    ],
)
def test_the_reply_is_checked_before_use(reply, question) -> None:
    assert parse_follow_up(reply) == question


SAYPLAN = [("user", "How does SayPlan plan?"), ("assistant", "SayPlan searches a graph.")]
BOXBOT = [("user", "How does BoxBot pack?"), ("assistant", "BoxBot stacks.")]


@pytest.mark.parametrize(
    ("before", "question", "seen"),
    [
        # Seen: "it" read as the paper before the last one in 20 of 24 chats that had moved on.
        ([*SAYPLAN, *BOXBOT], "What are its limits?", BOXBOT),
        ([*SAYPLAN, *BOXBOT], "Which models does it use?", BOXBOT),
        ([*SAYPLAN, *BOXBOT], "What other problems remain?", BOXBOT),
        (
            [*SAYPLAN, ("user", "and boxbot?"), BOXBOT[1]],
            "Its limits?",
            [("user", "and boxbot?"), BOXBOT[1]],
        ),
        (
            [*SAYPLAN, ("user", "What about moo?"), ("assistant", "MOO moves things.")],
            "Its limits?",
            [("user", "What about moo?"), ("assistant", "MOO moves things.")],
        ),
        # The last question does not say what it is about.
        ([*BOXBOT, ("user", "Shorter please"), ("assistant", "No.")], "Its limits?", None),
        ([*BOXBOT, ("user", "Give me 3 reasons"), ("assistant", "No.")], "Its limits?", None),
        ([*SAYPLAN, *BOXBOT], "Which of them is faster?", None),
        ([*SAYPLAN, *BOXBOT], "How do both handle failures?", None),
        ([*SAYPLAN, *BOXBOT], "Which of the two papers uses robots?", None),
        (
            [*SAYPLAN, *BOXBOT, ("user", "Why?"), ("assistant", "So.")],
            "Its limits?",
            [*BOXBOT, ("user", "Why?"), ("assistant", "So.")],
        ),
        (BOXBOT, "How do both handle failures?", None),
        ([("assistant", "Hello."), ("assistant", "Ask me.")], "Why?", [("assistant", "Ask me.")]),
    ],
)
def test_the_model_sees_what_the_question_can_lean_on_and_no_more(before, question, seen) -> None:
    assert recent_turns(question, before) == (before if seen is None else seen)


@pytest.mark.parametrize(
    "question",
    [
        "How do the two compare?",
        "How do they differ?",
        "How do the two papers differ?",
        "What do these two methods have in common?",
        "What is the difference between them?",
        "What's the difference?",
        "Which one is better?",
        "Which is faster?",
        "Which of those needs a camera?",
        "Does either handle failures?",
    ],
)
def test_a_comparison_sees_both_papers(question) -> None:
    turns = [*SAYPLAN, *BOXBOT]
    assert recent_turns(question, turns) == turns


@pytest.mark.parametrize(
    "question",
    [
        "How does it compare with EP-FFD?",
        "Why does it need both a camera and a gripper?",
        "What is the first step?",
        "What is the other arm for?",
        "How does it differ from ViLaIn?",
    ],
)
def test_a_question_about_one_paper_sees_only_the_last(question) -> None:
    assert recent_turns(question, [*SAYPLAN, *BOXBOT]) == BOXBOT


def test_a_paper_named_in_plain_words_is_the_latest_one() -> None:
    last = [("user", "What about the stable bin packing paper?"), ("assistant", "It stacks.")]
    assert recent_turns("What are its limits?", [*SAYPLAN, *last]) == last


def test_how_the_app_read_a_question_stands_for_it_in_the_conversation() -> None:
    messages = [
        *ABOUT_BOXBOT,
        {"role": "user", "content": "Does it use GPT-4?", "read_as": "Does BoxBot use GPT-4?"},
        {"role": "assistant", "content": "Yes, for planning.", "read_as": "ignored"},
    ]
    model = Model("What are the limits of BoxBot?")
    ask("What are its limits?", model, messages)
    seen = model.asked_out[0][-1].content
    assert "User: Does BoxBot use GPT-4?" in seen and "porous" not in seen
    assert "ignored" not in seen
    # The answer prompt keeps what was typed.
    assert "- User: Does it use GPT-4?" in model.prompts[-1]


def test_a_single_capital_s_does_not_break_the_chat() -> None:
    # Was an IndexError for this question and every later one.
    messages = [*ABOUT_BOXBOT, {"role": "user", "content": "Does it use ViT-S?"}]
    messages.append({"role": "assistant", "content": "Yes."})
    result, _ = ask("What are its limits?", Model("What are the limits of BoxBot?"), messages)
    assert result.trace.read_as == "What are the limits of BoxBot?"
    ask("Does it use ViT-S?", Model("Does BoxBot use a ViT?"))


def test_a_name_typed_in_small_letters_is_searched_alone_when_the_model_loses_it() -> None:
    # Seen: "how does sgvl do it?" read as a question about SayPlan.
    _, library = ask("how does cratenet do it?", Model("How does BoxBot pack porous boxes?"))
    assert library.searched[0].startswith("how does cratenet do it?")


def test_the_model_sees_the_last_two_exchanges_shortened() -> None:
    turns = [("user", "first question"), ("assistant", "first answer")]
    turns += [("user", "second"), ("assistant", "a " * 2000), ("user", "why?"), ("assistant", "b")]
    prompt = follow_up_messages("And its limits?", turns)[-1].content
    assert "first question" not in prompt
    assert prompt.count("Assistant: ") == 2
    assert len(prompt) < 1000
    assert prompt.endswith("New question: And its limits?")
