"""Passages of a note know the week they are of (step 66b), over real stores."""

from __future__ import annotations

from tests.integration.test_paper_work import library  # noqa: F401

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
