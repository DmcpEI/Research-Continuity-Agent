"""What the model writes about a paper is checked before it is shown (step 66)."""

from __future__ import annotations

import json

import pytest

from rca.contracts.nodes import Node, NodeKind
from rca.flows.retrieve_flow import RetrievalBundle, RetrievalHit
from rca.flows.summary_flow import QUESTIONS, SummaryError, summarise, supporting
from rca.llm.client import ChatResponse

PAPER = "src:pdf/boxbot"
TEXTS = [
    "BoxBot: Packing with a Gripper. Robots drop boxes when the shelf is crowded.",
    "We present BoxBot, a planner that packs porous boxes with a parallel gripper.",
    "We ran 40 trials on 800 000 crates in two warehouses.",
    "BoxBot packed 0.85 of the boxes, against 31.5% for GraspNet.",
    "BoxBot fails on wet boxes, which we leave to future work.",
]


class Store:
    def __init__(self, texts=TEXTS, kind=NodeKind.paper, section=None) -> None:
        self.nodes = {PAPER: Node(id=PAPER, kind=kind, title="BoxBot:  Packing\nBoxes")}
        for place, text in enumerate(texts):
            chunk_id = f"chk:pdf/boxbot:{place:04d}"
            metadata = {"page_start": place + 1, "page_end": place + 1, "source_id": PAPER}
            if section and place == len(texts) - 1:
                metadata["section"] = section
            self.nodes[chunk_id] = Node(
                id=chunk_id, kind=NodeKind.chunk, title="BoxBot", text=text, metadata=metadata
            )

    def get_node(self, node_id):
        return self.nodes.get(node_id)

    def list_source_chunk_ids(self, source_id):
        return sorted(node_id for node_id in self.nodes if node_id.startswith("chk:"))


class Flow:
    def __init__(self, store, found=()) -> None:
        self.graph_store, self.found, self.asked = store, found, []

    def retrieve(self, query, limit=5, within=None):
        self.asked.append((query, within))
        return RetrievalBundle(query=query, hits=list(self.found), related_edges=[])


class Model:
    model = "stub"

    def __init__(self, reply) -> None:
        self.reply, self.prompt = reply, ""

    def chat_json(self, messages, schema):
        self.prompt = messages[-1].content
        reply = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return ChatResponse(text=reply, raw={})


def fields(**given):
    return {name: given.get(name, []) for name in QUESTIONS}


def said(text, *passages):
    return {"text": text, "passages": list(passages)}


def written(reply, **options):
    return summarise(Flow(Store(**options)), Model(reply), PAPER).fields


def pages(statement):
    return [passage.page_start for passage in statement.passages]


def test_every_statement_names_the_passages_it_stands_on() -> None:
    result = written(
        fields(
            approach=[said("BoxBot is a planner that packs porous boxes.", 2)],
            results=[said("BoxBot packed 85% of the boxes.", 4)],
        )
    )
    assert list(result) == list(QUESTIONS)
    assert [pages(s) for s in result["approach"] + result["results"]] == [[2], [4]]
    passage = result["results"][0].passages[0]
    assert (passage.node_id, passage.text) == ("chk:pdf/boxbot:0003", TEXTS[3])
    assert result["problem"] == result["limitations"] == []


def test_a_wrong_passage_number_is_put_right() -> None:
    # Seen with qwen3.5:4b: the passage before the right one is named.
    result = written(fields(limitations=[said("BoxBot fails on wet boxes.", 4)]))
    assert pages(result["limitations"][0]) == [5]


@pytest.mark.parametrize(
    "item",
    [
        said("BoxBot packed 92% of the boxes.", 4),  # a number no passage has
        said("The authors train a language model on Wikipedia articles.", 2),
        said("BoxBot fails on wet boxes."),  # names no passage
        said("The passages do not state any limits of BoxBot.", 5),
        said("Not stated.", 5),
        said("None.", 5),
        said("  ", 5),
        "BoxBot fails on wet boxes.",
        {"text": 7, "passages": [5]},
        {"text": "BoxBot fails on wet boxes.", "passages": "5"},
        None,
    ],
)
def test_what_no_passage_supports_is_left_out(item) -> None:
    kept = said("BoxBot is a planner that packs porous boxes.", 2)
    result = written(fields(approach=[kept], limitations=[item]))
    assert result["limitations"] == []


@pytest.mark.parametrize(
    ("text", "page"),
    [
        ("They ran 40 trials on 800,000 crates.", 3),
        ("BoxBot packed 85% of the boxes and GraspNet 31.5%.", 4),
        ("None of the boxes was dropped by robots when the shelf is crowded.", 1),
        ("BoxBot (GPT-4) packs porous boxes with a gripper.", 2),  # no number is stated
    ],
)
def test_a_number_is_found_however_it_is_written(text, page) -> None:
    assert pages(written(fields(results=[said(text, 1)]))["results"][0])[0] == page


def test_a_number_below_zero_is_looked_for_too() -> None:
    texts = [
        "BoxBot packed crates and reached a score. We achieve",
        "a score of \u22120.681 by BoxBot.",
    ]
    text = "BoxBot packed crates and reached a score of -0.681."
    [statement] = written(fields(results=[said(text, 1)]), texts=texts)["results"]
    assert 2 in pages(statement)
    wrong = fields(results=[said(text.replace("681", "9"), 1), said("BoxBot packed crates.", 1)])
    assert [s.text for s in written(wrong, texts=texts)["results"]] == ["BoxBot packed crates."]


def test_a_second_passage_is_named_when_it_adds_a_number() -> None:
    result = written(fields(results=[said("BoxBot packed 85% of the boxes in 40 trials.", 4)]))
    assert sorted(pages(result["results"][0])) == [3, 4]


def test_places_outside_the_list_are_no_hint() -> None:
    shown = [
        RetrievalHit(node_id=str(n), score=0, title="t", excerpt=t, text=t)
        for n, t in enumerate(TEXTS)
    ]
    text = "BoxBot fails on wet boxes."
    assert [hit.node_id for hit in supporting(text, shown, {-1, 99})] == ["4"]
    assert supporting(text, [], {0}) == []


@pytest.mark.parametrize("reply", ["{", "[]", "", {}, fields(), {"problem": "text"}])
def test_a_reply_without_a_statement_is_an_error_and_no_empty_summary(reply) -> None:
    with pytest.raises(SummaryError):
        written(reply)


def test_at_most_two_statements_a_field() -> None:
    fails = [said(f"BoxBot fails on {kind} boxes.", 5) for kind in ("wet", "all wet", "many wet")]
    assert len(written(fields(limitations=fails))["limitations"]) == 2


def test_the_model_reads_the_opening_the_end_and_what_was_found_but_no_references() -> None:
    texts = [f"Text of part {n} of the paper." for n in range(9)]
    store = Store(texts=texts, section="references")
    found = [RetrievalHit(node_id="chk:pdf/boxbot:0005", score=1, title="t", excerpt="", text="F5")]
    flow = Flow(store, [*found, RetrievalHit(node_id=PAPER, score=1, title="t", excerpt="")])
    model = Model(fields(problem=[said("Text of part 1 of the paper.", 2)]))
    summarise(flow, model, PAPER)
    shown = [line for line in model.prompt.split("\n") if line.startswith("[")]
    expected = [texts[0], texts[1], texts[2], "F5", texts[6], texts[7]]
    assert shown == [f"[{n}] {text}" for n, text in enumerate(expected, 1)]
    assert 'Paper: "BoxBot: Packing Boxes"' in model.prompt
    assert {within and tuple(within) for _, within in flow.asked} == {(PAPER,)}


def test_only_a_paper_with_text_has_a_summary() -> None:
    with pytest.raises(LookupError):
        summarise(Flow(Store(kind=NodeKind.note)), Model(fields()), PAPER)
    with pytest.raises(LookupError):
        summarise(Flow(Store()), Model(fields()), "src:pdf/none")
    with pytest.raises(SummaryError, match="no text"):
        written(fields(), texts=[])


SAID = "BoxBot packed {} boxes in warehouse trials."


def is_kept(stated: str, passage: str, said_as: str = SAID) -> bool:
    text = f"BoxBot packed boxes in the warehouse trials: {passage}"
    hit = RetrievalHit(node_id="a", score=0, title="t", excerpt=text, text=text)
    return bool(supporting(said_as.format(stated), [hit], {0}))


@pytest.mark.parametrize(
    ("stated", "passage"),
    [
        ("300", "3 cameras."),  # only a percentage is the same as a fraction
        ("0.05", "5 cameras."),
        ("300%", "3 cameras."),
        ("5", "see Figure 5 and Table 5."),
        ("47", "as others did [47]."),
        ("10-90%", "10% of them."),
        (".92", ".85 of them."),
        ("1e-9", "an error of 1e-3."),
        ("107", "10^7 of them."),
        ("2,300", "Table 2 300 runs."),
        ("5 billion", "5 thousand of them."),
        ("fifty", "two of them."),
        ("3%", "three cameras."),  # seen: the abstract was cited and not the results
    ],
)
def test_a_number_that_no_passage_has_is_not_accepted_for_another(stated, passage) -> None:
    assert not is_kept(stated, passage)


@pytest.mark.parametrize(
    ("stated", "passage"),
    [
        ("85%", "0.85 of them."),
        ("0.85", "85% of them."),
        ("85%", "| SR (%) | 85 |"),  # the sign stands in the head of the table
        ("100%", "a rate of 1.0."),
        ("10-90%", "10\u201390% of them."),
        (".92", "0.92 of them."),
        ("1e-3", "10^{-3} of them."),
        ("10^7", "107 of them."),  # PDF text has lost the superscript
        ("10^-3", "10\u22123 of them."),
        ("1.2 million", "1,200,000 of them."),
        ("4.10 million", "4,100,000 of them."),  # 4.10 * 1e6 is not a whole number in floats
        ("800K", "800 000 of them."),
        ("5", "five of them."),
        ("five", "5 of them."),
        ("3D", "a 3D camera."),
        ("40", "Table 2 reports 40 trials [3]."),
    ],
)
def test_a_number_is_known_in_its_other_forms(stated, passage) -> None:
    assert is_kept(stated, passage)


@pytest.mark.parametrize(
    "text",
    [
        "The authors do not discuss limitations of BoxBot.",
        "The paper does not explicitly state any limitations of BoxBot.",
        "The provided passages contain no limitations of BoxBot.",
        "No limitations of BoxBot are discussed by the authors.",
        "No limitations of BoxBot are stated.",
        "There is no discussion of limitations of BoxBot.",
        "There is no mention of wet boxes.",
        "Limitations of BoxBot are not discussed.",
        "Specific limitations are not explicitly mentioned.",
    ],
)
def test_that_nothing_is_stated_is_no_statement(text) -> None:
    texts = ["BoxBot has limitations that the authors discuss: wet boxes, the passages and paper."]
    kept = said("BoxBot has limitations.", 1)
    result = written(fields(problem=[kept], limitations=[said(text, 1)]), texts=texts)
    assert result["limitations"] == []


@pytest.mark.parametrize(
    "text",
    [
        "The text encoder does not handle long documents.",
        "Text prompts do not transfer to new robots.",
        "The context window did not cover long documents.",
        "The authors do not address wet boxes.",
        "No failures were observed in long documents.",
        "The robot does not state its confidence.",
    ],
)
def test_a_limit_that_only_sounds_like_nothing_is_kept(text) -> None:
    result = written(fields(limitations=[said(text, 1)]), texts=[f"Limits. {text}"])
    assert [statement.text for statement in result["limitations"]] == [text]


def test_a_statement_mostly_of_other_words_is_left_out() -> None:
    text = (
        "BoxBot packs boxes, outperforms people, prevents injuries, saves energy and lowers cost."
    )
    kept = said("BoxBot packs porous boxes.", 2)
    assert written(fields(approach=[kept], results=[said(text, 2)]))["results"] == []


def test_the_passage_the_model_names_decides_between_two_alike() -> None:
    texts = ["BoxBot packs boxes.", "BoxBot packs boxes."]
    for named in (1, 2):
        [statement] = written(fields(approach=[said("BoxBot packs boxes.", named)]), texts=texts)[
            "approach"
        ]
        assert pages(statement) == [named]


def test_the_same_statement_twice_is_shown_once() -> None:
    fails = said("BoxBot fails on wet boxes.", 5)
    leaves = said("Wet boxes are left to future work.", 5)
    shown = written(fields(limitations=[fails, fails, leaves]))["limitations"]
    assert [statement.text for statement in shown] == [fails["text"], leaves["text"]]


def test_references_are_not_read_before_the_body() -> None:
    def hit(name: str, **metadata):
        return RetrievalHit(
            node_id=name, score=1, title="t", excerpt=name, text=name, metadata=metadata
        )

    found = [hit("REF", section="references"), hit("ONE"), hit("TWO"), hit("THREE")]
    model = Model(fields(problem=[said("BoxBot packs boxes.", 1)]))
    summarise(Flow(Store(texts=["BoxBot packs boxes."]), found), model, PAPER)
    assert "THREE" in model.prompt
    assert "REF" not in model.prompt
