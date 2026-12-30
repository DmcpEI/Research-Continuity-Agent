"""The user's own notes in answers (step 66b), over real stores and the API."""

from __future__ import annotations

import json
import re

import pytest

from rca.llm.client import ChatResponse
from tests.integration.test_paper_work import LONGER, Library, library  # noqa: F401
from tests.pdf_fixtures import make_pdf

NOTE = """Thesis
Week 1
Work

* Chose the foam gripper for porous boxes

Week 2
Work

* Gave up on the foam gripper: it tore on box 9
"""
LAB = f"""# Lab
## Week 5
- {"Labelled more failures of the gripper on the plain tray. " * 10}
- Próxima reunião: levar o vídeo das falhas. A técnica vai reservar a sala.

## Week 6
- {"Measured the planner on the workstation, with six runs for each scene. " * 10}
- A sala de testes tem luz a mais.
"""
PLACE = {"first_page": 6, "first_word": 2, "last_page": 6, "last_word": 4}


class _Model:
    """Keeps the prompt, and cites the block that holds `cites`."""

    def __init__(self, cites: str = "") -> None:
        self.cites, self.prompts = cites, []

    def chat(self, messages, **_):
        text = messages[-1].content
        if "Keywords:" in text:
            return ChatResponse(text="boxbot porous boxes gripper", raw={})
        self.prompts.append(text)
        blocks = text.split("Context:\n", 1)[1].split("\n\n[")
        number = next((i for i, b in enumerate(blocks, 1) if self.cites in b), 1)
        words = " ".join(blocks[number - 1].split("\n", 1)[1].split()[:12])
        return ChatResponse(text=f"{words} [[{number}]].", raw={})


@pytest.fixture
def asked(library: Library):  # noqa: F811
    """Ask a question; its answer and the prompt."""

    def ask(question: str, cites: str = "", **options):
        model = _Model(cites)
        library.model.chat = model.chat
        reply = library.client.post("/chat", json={"query": question, **options})
        assert reply.status_code == 200, reply.text
        return reply.json(), (model.prompts or [""])[-1]

    return ask


def test_a_question_about_the_user_is_answered_from_their_notes(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    library.add("thesis.md", NOTE)
    answer, prompt = asked("Why did I give up on the foam gripper?", cites="Gave up")
    assert "[1] The user's own note: thesis #" in prompt
    assert "› Thesis › Week 2\n" in prompt
    assert 'write "you noted"' in prompt
    assert answer["trace"]["rewritten_query"] is None  # no keywords of papers
    [citation] = answer["citations"]
    assert (citation["source_id"], citation["passages"][0]["under"]) == (
        "src:note/thesis",
        "Thesis › Week 2",
    )


def test_what_is_kept_about_a_paper_is_cited_with_the_paper_and_page(library, asked) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    new = {"source_id": paper, "kind": "limitation", "place": PLACE, "text": "moved crate 28"}
    mark = library.client.post("/highlights", json=new).json()["id"]
    library.client.patch(f"/highlight/{mark}", json={"note": "Too heavy for our arm"})
    library.client.patch(f"/paper-work/{paper}", json={"notes": "Compare with my foam idea"})

    answer, prompt = asked("What did I note about crate 28?", cites="Too heavy")
    # A highlight is the paper's words: its results are not the user's.
    assert "Paper: boxbot. Highlighted as a limitation on page 6 by the user\n" in prompt
    assert "The paper's words: “moved crate 28”" in prompt
    assert 'The user\'s own note on the paper "boxbot"\n' in prompt
    assert "Compare with my foam idea" in prompt
    [citation] = answer["citations"]
    [passage] = citation["passages"]
    assert (citation["source_id"], answer["active_source_ids"][0]) == (paper, paper)
    assert (passage["text"], passage["note"]) == ("moved crate 28", "Too heavy for our arm")
    assert (passage["page_start"], passage["node_id"]) == (6, f"{paper}#highlight-{mark}")

    def status() -> str:
        ref = {key: passage[key] for key in ("node_id", "text_sha256")}
        reply = library.client.post("/passages/check", json={"passages": [ref]})
        return reply.json()["results"][0]["status"]

    assert status() == "same"
    library.client.patch(f"/highlight/{mark}", json={"note": "Fine after all"})
    assert status() == "changed"
    library.client.delete(f"/highlight/{mark}")
    assert status() == "removed"


def test_the_tag_of_a_note_stands_after_it(library, asked) -> None:  # noqa: F811
    """What a note says last was cited as the next block, whose tag was nearer (step 66c)."""
    library.add("thesis.md", NOTE)
    _, prompt = asked("What did I do in week 2?")
    context = prompt.split("Context:\n", 1)[1]
    first, second = context.index("tore on box 9"), context.index("Chose the foam gripper")
    assert first < context.index("cite it as [[1]]") < context.index("\n[2] ") < second
    assert second < context.index("cite it as [[2]]")
    assert "(cite as [[" not in prompt


@pytest.mark.parametrize("weeks", [1, 2])
def test_a_right_answer_is_not_refused_for_the_number_of_the_next_passage(
    library,  # noqa: F811
    weeks,
) -> None:
    """Also when the right one is the last, so that no passage has the next number."""
    library.add("lab.md", "\n\n".join(LAB.split("\n\n")[:weeks]))
    library.model.chat = lambda *_, **__: ChatResponse(
        text="Deve levar o vídeo das falhas; a técnica vai reservar a sala [[2]].", raw={}
    )
    query = {"query": "Quem vai reservar a sala da minha reunião?"}
    answer = library.client.post("/chat", json=query).json()
    assert len(answer["trace"]["context_node_ids"]) == weeks
    assert answer["outcome"] == "answered"
    [citation] = answer["citations"]
    [passage] = citation["passages"]
    assert "reservar a sala" in passage["text"]
    assert f"[[{passage['node_id']}]]" in answer["answer"] and answer["answer"].count("[[") == 1
    assert any(warning.startswith("citation moved: ") for warning in answer["trace"]["warnings"])


def test_an_english_answer_from_a_portuguese_note_is_shown(library, asked) -> None:  # noqa: F811
    library.add("lab.md", "# Lab\n\nO artigo curto: entregar a 14 de março, com quatro folhas.")
    library.model.chat = lambda *_, **__: ChatResponse(
        text="Your short paper is due on March 14 and is four pages long [[1]].", raw={}
    )
    answer = library.client.post("/chat", json={"query": "When is my artigo curto due?"}).json()
    assert (answer["outcome"], len(answer["citations"])) == ("answered", 1)


BOXES = "Suction cups lose vacuum on porous boxes. We compare them with a foam gripper on boxes."


@pytest.mark.parametrize(
    ("files", "reply", "cited"),
    [
        # A right citation is never moved to another source, which would then be credited.
        (
            {"boxes.pdf": BOXES, "lab.md": "# Lab\n\nEscolhi a garra de espuma porque as ventosas "
             "perdem o vácuo nas caixas porosas."},
            "You chose the foam gripper because suction cups lose vacuum on porous boxes",
            "Escolhi a garra",
        ),
        (
            {"falcon.json": '{"name": "Falcon", "metrics": {"grasp_success": 0.86}}',
             "goal.md": "# Goal\n\nWe want a grasp success of 86% on the unseen mugs."},
            "Falcon reached a grasp success of 86% on the unseen mugs",
            "0.86",
        ),
    ],
)  # fmt: skip
def test_a_citation_stays_in_its_source(library, files, reply, cited) -> None:  # noqa: F811
    for name, text in files.items():
        library.add(name, text)

    def chat(messages, **_):
        blocks = re.findall(r"^\[(\d+)\](.*?)^\(end of block", messages[-1].content, re.M | re.S)
        number = next((number for number, text in blocks if cited in text), 0)  # 0: keywords asked
        return ChatResponse(text=f"{reply} [[{number}]].", raw={})

    library.model.chat = chat
    question = (
        "Why did I choose the foam gripper, a garra, and what grasp success has Falcon on boxes?"
    )
    answer = library.client.post("/chat", json={"query": question}).json()
    assert answer["outcome"] == "answered", answer["failure_labels"]
    [citation] = answer["citations"]
    assert cited in citation["passages"][0]["text"]


OWN = "Escolhi a garra de espuma porque as ventosas perdem o vacuo nas caixas porosas."


@pytest.mark.parametrize(("paper", "note"), [(BOXES, OWN), (OWN, BOXES)])
@pytest.mark.parametrize("kind", ["notes", "highlight", "paper"])
def test_a_citation_stays_with_who_wrote_it(library, paper, note, kind) -> None:  # noqa: F811
    """What the user kept about a paper has the paper as its source, and was taken for it."""
    source = library.add("boxes.pdf", paper)
    if kind == "highlight":
        place = {"first_page": 1, "first_word": 0, "last_page": 1, "last_word": 0}
        new = {"source_id": source, "kind": "result", "place": place, "text": paper.split()[0]}
        reply = library.client.post("/highlights", json=new)
        assert reply.status_code == 200, reply.text
        library.client.patch(f"/highlight/{reply.json()['id']}", json={"note": note})
    else:
        library.client.patch(f"/paper-work/{source}", json={"notes": note})
    cited, read = paper if kind == "paper" else note, []

    def chat(messages, **_):
        blocks = re.findall(r"^\[(\d+)\](.*?)^\(end of block", messages[-1].content, re.M | re.S)
        read[:] = blocks
        number = next((number for number, text in blocks if cited[:30] in text), 0)
        reply = "You chose the foam gripper because suction cups lose vacuum on porous boxes"
        return ChatResponse(text=f"{reply} [[{number}]].", raw={})

    library.model.chat = chat
    query = "Why is a foam gripper, garra de espuma, better on porous boxes, caixas porosas?"
    answer = library.client.post("/chat", json={"query": query}).json()
    assert len(read) == 2, "both must have been read"
    [citation] = answer["citations"]
    [passage] = citation["passages"]
    assert ("#" in passage["node_id"]) is (kind != "paper")
    assert cited[:30] in passage["text"] + (passage.get("note") or "")


@pytest.mark.parametrize(
    ("file", "reply"),
    [
        # Nothing of it is in the note, which is in the same language.
        ("lab.md", "Paris hosted the Olympics during 1924 [[1]]."),
        # No passage has that number, and the best one does not hold "99".
        ("boxes.pdf", "Porous boxes lose vacuum with suction cups in 99% of the trials [[2]]."),
    ],
)
def test_what_no_passage_says_is_still_refused(library, file, reply) -> None:  # noqa: F811
    library.add(file, BOXES if file.endswith(".pdf") else "# Lab\n\nThe camera is above the tray.")
    library.model.chat = lambda *_, **__: ChatResponse(text=reply, raw={})
    query = "Where is the camera, and what do suction cups lose on porous boxes?"
    answer = library.client.post("/chat", json={"query": query}).json()
    assert (answer["outcome"], answer["citations"]) == ("not_found", [])


class _EnglishOnly:
    """Scores every passage as unrelated, and puts the right note last."""

    def rerank(self, query, hits, top_k=None):
        scored = [
            hit.model_copy(
                update={"metadata": hit.metadata | {"rerank_score": -9.0 - ("sala" in hit.text)}}
            )
            for hit in hits
        ]
        return sorted(scored, key=lambda hit: -hit.metadata["rerank_score"])[:top_k]


def test_the_users_notes_are_read_before_a_refusal(library, asked) -> None:  # noqa: F811
    """The reranker reads English only: a Portuguese note scored under the limit, and the question
    was refused without asking the model."""
    library.add("boxbot.pdf", LONGER)
    library.retrieve._reranker = _EnglishOnly()
    question = "Which sala is booked for the meeting next week?"
    answer, prompt = asked(question)
    assert (answer["outcome"], prompt) == ("not_found", "")  # no notes: as before, no model call

    library.add(
        "reuniao.md", "# Reuni\u00e3o\n\nA t\u00e9cnica vai reservar a sala 2.14: is booked."
    )
    for n in range(12):
        library.add(f"day{n}.md", f"# Day {n}\n\nPlain grasp trials, meeting notes to follow.")
    answer, prompt = asked(question, cites="reservar a sala")
    assert answer["outcome"] == "answered"
    assert answer["citations"][0]["source_id"] == "src:note/reuniao"
    assert any("reading the user's notes" in warning for warning in answer["trace"]["warnings"])

    # Not when nothing was scored: the refusal says so.
    library.retrieve._reranker.rerank = lambda *_, **__: 1 / 0
    broken = library.client.post("/chat", json={"query": "Which zebra is on the moon?"}).json()
    assert not any("reading the user's" in warning for warning in broken["trace"]["warnings"])
    library.retrieve._reranker = _EnglishOnly()

    # Not when the question is of papers, or names one.
    assert asked("What does the GPT-4 paper say about a sala?")[1] == ""
    assert asked(question, scope="papers")[1] == ""
    assert asked("What do the papers say about a sala?")[1] == ""


def test_only_papers_or_only_notes(library, asked) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    library.add("thesis.md", NOTE)
    library.client.patch(f"/paper-work/{paper}", json={"notes": "Foam gripper, porous boxes"})
    question = "foam gripper for porous boxes"
    _, both = asked(question)
    assert "own note" in both and "Paper: " in both
    _, papers = asked(question, scope="papers")
    assert "BoxBot packs" in papers and "own note" not in papers and "Week" not in papers
    _, notes = asked(question, scope="notes")
    assert "Week 1" in notes and "own note on the paper" in notes and "BoxBot packs" not in notes
    _, asked_papers = asked("What do the papers say about a gripper for porous boxes?")
    assert "BoxBot packs" in asked_papers and "own note" not in asked_papers


def test_a_week_without_a_note_is_said_to_have_none(library, asked) -> None:  # noqa: F811
    library.add("thesis.md", NOTE)
    _, prompt = asked("What did I do in week 40?")
    assert "No block is of week 40: " in prompt
    _, prompt = asked("What did I do in week 2?")
    assert "No block is of week" not in prompt
    assert prompt.index("Week 2") < prompt.index("Week 1")


def test_a_paper_named_in_the_question_keeps_to_the_scope(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    question = "How does my work differ from the BoxBot paper?"
    answer, prompt = asked(question, scope="notes")  # no note yet
    assert (answer["outcome"], prompt, answer["missing_papers"]) == ("not_found", "", [])
    library.add("thesis.md", NOTE)
    answer, prompt = asked(question, scope="notes")
    assert "Week 1" in prompt and "BoxBot packs" not in prompt
    assert answer["missing_papers"] == []
    _, both = asked(question)
    assert "own note" in both and "BoxBot packs" in both


def test_a_choice_of_sources_and_a_scope_do_not_go_together(library) -> None:  # noqa: F811
    for extra in ({"scope": "papers", "source_ids": ["src:pdf/a"]}, {"scope": "all"}):
        assert library.client.post("/chat", json={"query": "q", **extra}).status_code == 422


def test_of_a_chosen_paper_only_what_was_kept_about_it(library, asked) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", LONGER)
    other = library.add("other.pdf", LONGER.replace("BoxBot", "CrateBot").replace("crate", "tray"))
    library.add("thesis.md", NOTE)
    for source, text in ((paper, "gripper tears"), (other, "gripper slips")):
        library.client.patch(f"/paper-work/{source}", json={"notes": text})
    _, prompt = asked("What did I note about the gripper?", source_ids=[paper])
    assert "gripper tears" in prompt and "BoxBot packs" in prompt
    assert "slips" not in prompt and "Week" not in prompt


def test_without_own_notes_the_prompt_is_what_it_was(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    for question in (
        "How does BoxBot pack porous boxes?",
        "Why did I choose BoxBot for porous boxes?",
    ):
        _, prompt = asked(question)
        assert "] boxbot #1 (cite as [[1]])" in prompt
        assert "own note" not in prompt and "Paper: " not in prompt


def test_an_empty_library_or_scope_finds_nothing(library, asked) -> None:  # noqa: F811
    for scope in (None, "papers", "notes"):
        answer, _ = asked("What did I note?", **({"scope": scope} if scope else {}))
        assert answer["outcome"] == "not_found"
    library.add("boxbot.pdf", LONGER)
    answer, _ = asked("What about porous boxes?", scope="notes")
    assert (answer["outcome"], answer["citations"]) == ("not_found", [])


def test_no_paper_in_an_answer_from_notes_whatever_the_search_gives(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    library.add("thesis.md", NOTE)
    vectors = library.retrieve.vector_store
    query = vectors.query
    vectors.query = lambda text, limit=5, within=None: query(text, limit)
    question = "foam gripper for porous boxes"
    assert "BoxBot packs" not in asked(question, scope="notes")[1]
    assert "own note" not in asked(question, scope="papers")[1]


def test_a_note_is_not_the_paper_a_question_names(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    library.add("thesis.md", NOTE)
    question = 'In the paper "thesis": what does it say about a parallel gripper for boxes?'
    bundle = library.retrieve.retrieve(question, limit=3, asked=question, scope="papers")
    assert [hit.node_id for hit in bundle.hits] == ["chk:pdf/boxbot:0000"]
    assert not bundle.about_named_paper and bundle.named_paper is None


def test_earlier_turns_stay_out_of_an_answer_with_a_scope(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    turns = [
        {"role": "user", "content": "What did I test?"},
        {"role": "assistant", "content": "You noted that turquoise foam tore."},
    ]
    question = "How does BoxBot pack porous boxes?"
    assert "turquoise" in asked(question, messages=turns)[1]
    assert "turquoise" not in asked(question, messages=turns, scope="papers")[1]


def test_a_question_that_only_mentions_papers_may_be_answered_by_a_note(library, asked) -> None:  # noqa: F811
    library.add("boxbot.pdf", LONGER)
    library.add(
        "plan.md",
        "Papers on the reading list: BoxBot.\nThe literature review is due on 14 March.\n",
    )
    for question in ("When is the literature review due?", "Which papers are on the reading list?"):
        assert "due on 14 March" in asked(question)[1], question


def test_a_highlight_is_cited_with_the_page_it_is_on_now(library, asked) -> None:  # noqa: F811
    path = library.folder / "papers" / "boxbot.pdf"
    path.parent.mkdir()

    def read(text: str) -> str:
        path.write_bytes(make_pdf(text.split("\n")))
        return library.ingest.ingest_path(path).source_id

    paper = read(LONGER)
    new = {"source_id": paper, "kind": "result", "place": PLACE, "text": "moved crate 28"}
    mark = library.client.post("/highlights", json=new).json()["id"]
    question = "What did I highlight about crate 28?"

    def cited() -> dict:
        answer, prompt = asked(question, cites="The paper's words")
        [passage] = answer["citations"][0]["passages"]
        assert passage["node_id"] == f"{paper}#highlight-{mark}"
        assert passage["under"] in prompt
        return {key: passage.get(key) for key in ("under", "page_start", "text")}

    words = {"text": "moved crate 28"}
    on_page = "Highlighted as a result on page {}"
    assert cited() == {"under": on_page.format(6), "page_start": 6} | words
    assert read(f"A new cover page.\n{LONGER}") == paper
    assert cited() == {"under": on_page.format(7), "page_start": 7} | words
    assert read(LONGER.replace("Trial 4 moved crate 28", "Trial 4 failed")) == paper
    lost = "Highlighted as a result in an earlier version of the PDF"
    assert cited() == {"under": lost, "page_start": None} | words
    path.unlink()  # nobody can say: the page it was made on
    assert cited() == {"under": on_page.format(6), "page_start": 6} | words


def test_the_best_run_of_a_paper_leaves_out_the_users_runs_but_not_their_notes(
    library,  # noqa: F811
    asked,
) -> None:
    library.add("boxbot.pdf", LONGER)
    library.add("thesis.md", NOTE)
    for name in ("Kite", "Wren"):
        run = {"name": name, "metrics": {"score": 0.9}, "notes": "foam gripper for porous boxes"}
        path = library.folder / "experiments" / f"{name}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(run))
        assert library.ingest.ingest_path(path).source_id.startswith("src:experiment/")
    question = "Does the best run of the paper use the foam gripper for porous boxes?"
    prompt = asked(question)[1]
    assert "BoxBot packs" in prompt and "Chose the foam gripper" in prompt
    assert "Kite" not in prompt and "Wren" not in prompt
