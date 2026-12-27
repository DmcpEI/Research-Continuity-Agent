"""Passages of a note know the week they are of (step 66b), over real stores."""

from __future__ import annotations

from rca.flows.retrieve_flow import RetrievalHit
from tests.integration.test_paper_work import LONGER, library  # noqa: F401

NOTE = """Thesis
Week 1
Work

* Chose the foam gripper for porous boxes

Week 2
Work

* Gave up on the foam gripper: it tore on box 9
"""


def test_a_note_read_before_its_weeks_were_known_is_read_again(library) -> None:  # noqa: F811
    note = library.add("thesis.md", NOTE)
    store = library.ingest.graph_store
    with store.connect() as connection:
        connection.execute(
            "UPDATE source_revisions SET metadata = json_remove(metadata, '$.text_extractor')"
        )
        connection.execute("UPDATE nodes SET title = 'thesis #1' WHERE kind = 'chunk'")
    assert library.add("thesis.md", NOTE) == note
    titles = [store.get_node(i).title for i in store.list_source_chunk_ids(note)]
    assert titles == ["thesis #1 › Thesis › Week 1", "thesis #2 › Thesis › Week 2"]


def test_a_passage_is_found_by_the_week_it_is_under(library) -> None:  # noqa: F811
    kept = {}
    vectors = library.ingest.vector_store
    upsert = vectors.upsert_texts
    vectors.upsert_texts = lambda ids, texts, *rest: (
        kept.update(zip(ids, texts, strict=True)),
        upsert(ids, texts, *rest),
    )[1]
    note = library.add("log.md", "# log\n\n## Week 1\n\nCut foam.\n\n## Week 2\n\nGlue.\n")
    store = library.ingest.graph_store
    chunks = [store.get_node(i) for i in store.list_source_chunk_ids(note)]
    # The note's own title is said once.
    assert [node.title for node in chunks] == ["log #1 › Week 1", "log #2 › Week 2"]
    assert [kept[node.id].split("\n")[0] for node in chunks] == ["Week 1", "Week 2"]
    assert chunks[1].text == "## Week 2\n\nGlue."


def test_the_opening_of_a_note_does_not_come_back_as_the_note(library) -> None:  # noqa: F811
    note = library.add("thesis.md", NOTE)
    library.add("boxbot.pdf", LONGER)
    question = "foam gripper for porous boxes"
    for asked in ({}, {"asked": question}):
        ids = [hit.node_id for hit in library.retrieve.retrieve(question, limit=8, **asked).hits]
        assert note not in ids and "chk:note/thesis:0000" in ids
        assert len(ids) == len(set(ids))
    own = library.retrieve._own_hits("chose thesis work foam week", 10, None, about_me=False)
    assert sorted(hit.node_id for hit in own) == ["chk:note/thesis:0000", "chk:note/thesis:0001"]


def test_a_note_found_by_its_own_text_gives_its_best_passage(library) -> None:  # noqa: F811
    note = library.add("thesis.md", NOTE)
    store, flow = library.ingest.graph_store, library.retrieve
    whole = RetrievalHit(node_id=note, score=0.9, title="t", excerpt="", text=NOTE.strip())
    second = whole.model_copy(update={"node_id": "chk:note/thesis:0001", "score": 0.6})
    [hit] = flow._as_passages([whole, second])
    assert (hit.node_id, hit.score) == ("chk:note/thesis:0001", 0.9)
    [hit] = flow._as_passages([whole])
    assert (hit.node_id, hit.score, hit.title) == (
        "chk:note/thesis:0000",
        0.9,
        store.get_node("chk:note/thesis:0000").title,
    )
    assert "named_paper" not in hit.metadata  # it is held to the limits of any other


def test_days_of_two_weeks_are_told_apart(library) -> None:  # noqa: F811
    text = "Week 2\nDay 1\n* read\nDay 2\n* tests\nWeek 3\nDay 1\n* wrote\nDay 2\n* camera\n"
    store = library.ingest.graph_store
    chunks = [store.get_node(i) for i in store.list_source_chunk_ids(library.add("log.md", text))]
    assert [node.metadata["under"] for node in chunks] == [
        f"Week {week} › Day {day}" for week in (2, 3) for day in (1, 2)
    ]
    assert "\n".join(node.text for node in chunks) + "\n" == text
