"""A follow-up is written out before anything is searched, and what the model writes is checked."""

from __future__ import annotations

import json

import pytest

from rca.flows.follow_up import (
    EXAMPLE_WORDS,
    FOLLOW_UP_SYSTEM,
    follow_up_messages,
    invents,
    keeps_names,
    may_lean_on_conversation,
    parse_follow_up,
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

    def retrieve(self, query, limit=10, trace=None, query_type=None):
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
    assert "kept as asked" in result.trace.stages[0].notes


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
    ],
)
def test_names_and_numbers_of_the_user_are_kept(question, clear, kept) -> None:
    assert keeps_names(question, clear) is kept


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
        ("", None),
    ],
)
def test_the_reply_is_checked_before_use(reply, question) -> None:
    assert parse_follow_up(reply) == question


def test_the_model_sees_the_last_two_exchanges_shortened() -> None:
    turns = [("user", "first question"), ("assistant", "first answer")]
    turns += [("user", "second"), ("assistant", "a " * 2000), ("user", "third"), ("assistant", "b")]
    prompt = follow_up_messages("And its limits?", turns)[-1].content
    assert "first question" not in prompt
    assert prompt.count("Assistant: ") == 2
    assert len(prompt) < 1000
    assert prompt.endswith("New question: And its limits?")
