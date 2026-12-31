from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

import pytest

from rca.config.settings import Settings
from rca.contracts.ids import make_source_id
from rca.contracts.nodes import Node, NodeKind
from rca.extractors.pdf_extractor import PDFExtractor
from rca.flows.ingest_flow import IngestFlow
from rca.flows.retrieve_flow import RetrieveFlow
from rca.store.vector_store import VectorStore
from tests.pdf_fixtures import make_pdf


def _settings_for(tmp_path: Path) -> Settings:
    runtime_dir = tmp_path / ".rca"
    return Settings(
        data_dir=runtime_dir,
        graph_db_path=runtime_dir / "graph.sqlite3",
        vector_dir=runtime_dir / "vectors",
        telemetry_log_path=runtime_dir / "telemetry.jsonl",
        experiment_db_path=runtime_dir / "experiments.sqlite3",
        # Real cross-encoder loads hit the Hugging Face Hub (slow, network-dependent);
        # reranking is covered with a stub in tests/unit/test_retrieve_flow.py.
        enable_reranker=False,
    )


def test_ingest_flow_indexes_markdown_note(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "demo-note.md"
    note_path.write_text(
        "# Demo Note\n\nThis repo tracks research continuity across experiments.\n",
        encoding="utf-8",
    )

    ingest_flow = IngestFlow(settings=settings)
    result = ingest_flow.ingest_path(note_path)

    retrieve_flow = RetrieveFlow(
        settings=settings,
        graph_store=ingest_flow.graph_store,
        vector_store=ingest_flow.vector_store,
    )
    bundle = retrieve_flow.retrieve("research continuity")

    assert result.source_id == "src:note/demo-note"
    assert result.ingest_status == "created"
    assert result.revision_id is not None
    assert result.chunk_ids
    assert bundle.hits
    assert bundle.hits[0].metadata.get("source_id") == result.source_id


def test_ingest_flow_truncates_source_text_but_keeps_full_chunk_text(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    repeated_line = (
        "Research continuity requires durable long-form source retention for chunking.\n"
    )
    long_body = "# Long Note\n\n" + (repeated_line * 80)
    note_path = tmp_path / "long-note.md"
    note_path.write_text(long_body, encoding="utf-8")

    ingest_flow = IngestFlow(settings=settings)
    result = ingest_flow.ingest_path(note_path)
    source_node = ingest_flow.graph_store.get_node(result.source_id)
    first_chunk = ingest_flow.graph_store.get_node(result.chunk_ids[0])

    assert source_node is not None
    assert first_chunk is not None
    assert source_node.text is not None
    assert len(source_node.text) < len(long_body.strip())
    assert len(source_node.text) <= max(1000, settings.chunk_size)
    assert first_chunk.text is not None
    assert len(first_chunk.text) > len(source_node.text) // 2


def test_ingest_flow_reingest_same_path_is_unchanged_without_extra_revision(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "same-note.md"
    note_path.write_text("# Same Note\n\nalpha beta gamma\n", encoding="utf-8")

    ingest_flow = IngestFlow(settings=settings)
    first = ingest_flow.ingest_path(note_path)
    second = ingest_flow.ingest_path(note_path)
    revisions = ingest_flow.graph_store.list_source_revisions(first.source_id)

    assert second.source_id == first.source_id
    assert second.ingest_status == "unchanged"
    assert second.revision_id == first.revision_id
    assert len(revisions) == 1


def test_ingest_flow_reingest_renamed_same_content_reuses_source_and_records_alias(
    tmp_path,
) -> None:
    settings = _settings_for(tmp_path)
    original = tmp_path / "demo-note.md"
    renamed = tmp_path / "renamed-note.md"
    content = "# Shared Title\n\nresearch continuity survives renames\n"
    original.write_text(content, encoding="utf-8")

    ingest_flow = IngestFlow(settings=settings)
    first = ingest_flow.ingest_path(original)
    original.rename(renamed)
    second = ingest_flow.ingest_path(renamed)
    revisions = ingest_flow.graph_store.list_source_revisions(first.source_id)

    assert second.source_id == first.source_id
    assert second.ingest_status == "unchanged"
    assert second.revision_id != first.revision_id
    assert len(revisions) == 2
    assert revisions[-1].path == str(renamed)
    assert revisions[-1].ingest_name == "renamed-note"


def test_ingest_flow_reingest_changed_content_replaces_active_chunks(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "versioned-note.md"
    long_line = "research continuity " * 120
    note_path.write_text(f"# Versioned\n\n{long_line}\n", encoding="utf-8")

    ingest_flow = IngestFlow(settings=settings)
    first = ingest_flow.ingest_path(note_path)
    old_chunk_ids = list(first.chunk_ids)

    note_path.write_text("# Versioned\n\nshort update\n", encoding="utf-8")
    second = ingest_flow.ingest_path(note_path)
    revisions = ingest_flow.graph_store.list_source_revisions(first.source_id)
    vector_store = VectorStore(settings.vector_dir, settings.default_collection)

    assert second.source_id == first.source_id
    assert second.ingest_status == "updated"
    assert second.revision_id != first.revision_id
    assert len(second.chunk_ids) < len(old_chunk_ids)
    assert len(revisions) == 2
    assert revisions[-1].content_sha256 != revisions[0].content_sha256
    for stale_chunk_id in old_chunk_ids[len(second.chunk_ids) :]:
        assert ingest_flow.graph_store.get_node(stale_chunk_id) is None
        assert stale_chunk_id not in vector_store._documents


def test_ingest_flow_legacy_source_node_is_detected_as_updated(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "legacy-note.md"
    note_path.write_text("# Legacy\n\noriginal content\n", encoding="utf-8")

    ingest_flow = IngestFlow(settings=settings)
    legacy_source_id = make_source_id("note", "legacy-note")
    ingest_flow.graph_store.upsert_node(
        Node(id=legacy_source_id, kind=NodeKind.note, title="Legacy", text="original content")
    )

    result = ingest_flow.ingest_path(note_path)

    assert result.source_id == legacy_source_id
    assert result.ingest_status == "updated"
    assert result.revision_id is not None
    revisions = ingest_flow.graph_store.list_source_revisions(legacy_source_id)
    assert len(revisions) == 1
    assert revisions[0].ingest_status == "updated"
    assert revisions[0].metadata["matched_by"] == "legacy_source_id"


def test_ingest_flow_partial_failure_self_heals_on_retry(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "self-heal-note.md"
    note_path.write_text("# Heal\n\noriginal\n", encoding="utf-8")

    ingest_flow = IngestFlow(settings=settings)
    first = ingest_flow.ingest_path(note_path)
    assert first.ingest_status == "created"

    note_path.write_text("# Heal\n\nupdated content\n", encoding="utf-8")
    original_upsert = ingest_flow.vector_store.upsert_texts

    call_count = 0

    def failing_upsert(ids, documents, metadatas, embeddings=None):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("simulated vector write failure")
        original_upsert(ids, documents, metadatas, embeddings)

    ingest_flow.vector_store.upsert_texts = failing_upsert

    with pytest.raises(RuntimeError, match="simulated vector write failure"):
        ingest_flow.ingest_path(note_path)

    revisions_after_failure = ingest_flow.graph_store.list_source_revisions(first.source_id)
    assert len(revisions_after_failure) == 1
    # The graph holds the new chunks but the commit record (the revision row) is missing.
    assert ingest_flow.graph_store.source_is_incomplete(first.source_id) is True

    ingest_flow.vector_store.upsert_texts = original_upsert
    recovery = ingest_flow.ingest_path(note_path)

    assert recovery.ingest_status == "updated"
    assert recovery.revision_id != first.revision_id
    revisions_after_recovery = ingest_flow.graph_store.list_source_revisions(first.source_id)
    assert len(revisions_after_recovery) == 2
    assert ingest_flow.graph_store.source_is_incomplete(first.source_id) is False


def test_ingest_flow_failed_first_ingest_is_incomplete_then_converges(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "new-note.md"
    note_path.write_text("# New\n\nfirst content\n", encoding="utf-8")
    ingest_flow = IngestFlow(settings=settings)
    original_upsert = ingest_flow.vector_store.upsert_texts

    def failing_upsert(ids, documents, metadatas, embeddings=None):
        raise RuntimeError("simulated vector write failure")

    ingest_flow.vector_store.upsert_texts = failing_upsert
    try:
        with pytest.raises(RuntimeError, match="simulated vector write failure"):
            ingest_flow.ingest_path(note_path)
    finally:
        ingest_flow.vector_store.upsert_texts = original_upsert

    source_id = make_source_id("note", "new-note")
    assert ingest_flow.graph_store.get_node(source_id) is not None
    assert ingest_flow.graph_store.list_source_revisions(source_id) == []
    assert ingest_flow.graph_store.source_is_incomplete(source_id) is True

    retry = ingest_flow.ingest_path(note_path)

    assert retry.source_id == source_id
    assert len(ingest_flow.graph_store.list_source_revisions(source_id)) == 1
    assert ingest_flow.graph_store.source_is_incomplete(source_id) is False
    assert {hit.id for hit in ingest_flow.vector_store.query("first content", 5)} >= set(
        retry.chunk_ids
    )


def test_an_incomplete_source_is_rewritten_even_when_its_file_is_unchanged(tmp_path) -> None:
    """A failed v2 update, then v1 again: v1's file has a committed revision, but the graph
    holds v2's chunks, so "unchanged" would leave them and the flag in place."""
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "note.md"
    note_path.write_text("# Note\n\nversion one text\n", encoding="utf-8")
    ingest_flow = IngestFlow(settings=settings)
    first = ingest_flow.ingest_path(note_path)

    note_path.write_text("# Note\n\nversion two text\n", encoding="utf-8")
    original_upsert = ingest_flow.vector_store.upsert_texts

    def failing_upsert(ids, documents, metadatas, embeddings=None):
        raise RuntimeError("simulated vector write failure")

    ingest_flow.vector_store.upsert_texts = failing_upsert
    try:
        with pytest.raises(RuntimeError):
            ingest_flow.ingest_path(note_path)
    finally:
        ingest_flow.vector_store.upsert_texts = original_upsert
    assert ingest_flow.graph_store.source_is_incomplete(first.source_id) is True

    note_path.write_text("# Note\n\nversion one text\n", encoding="utf-8")
    again = ingest_flow.ingest_path(note_path)

    assert again.ingest_status == "updated"
    assert ingest_flow.graph_store.source_is_incomplete(first.source_id) is False
    chunk = ingest_flow.graph_store.get_node(again.chunk_ids[0])
    assert "version one" in chunk.text


def test_source_is_incomplete_is_false_for_sources_from_before_revisions(tmp_path) -> None:
    ingest_flow = IngestFlow(settings=_settings_for(tmp_path))
    ingest_flow.graph_store.upsert_node(
        Node(id="src:pdf/legacy", kind=NodeKind.paper, title="Legacy", metadata={"kind": "pdf"})
    )

    assert ingest_flow.graph_store.source_is_incomplete("src:pdf/legacy") is False
    assert ingest_flow.graph_store.source_is_incomplete("src:pdf/missing") is False


def test_ingest_writes_no_event_log(tmp_path, monkeypatch) -> None:
    """The ingest event log was write-only and was removed; ingest must not create one."""
    monkeypatch.chdir(tmp_path)  # any default relative path lands in tmp, never in ./.rca
    note_path = tmp_path / "note.md"
    note_path.write_text("# Note\n\nResearch continuity.\n", encoding="utf-8")

    IngestFlow(settings=_settings_for(tmp_path)).ingest_path(note_path)

    assert not list(tmp_path.rglob("events.jsonl"))


def test_a_pdf_with_no_text_is_refused_and_nothing_is_written(tmp_path) -> None:
    from rca.flows.ingest_flow import EmptyDocumentError
    from tests.pdf_fixtures import make_pdf

    path = tmp_path / "scanned.pdf"
    path.write_bytes(make_pdf([None, None]))
    flow = IngestFlow(settings=_settings_for(tmp_path))

    with pytest.raises(
        EmptyDocumentError, match=r"No text found in scanned\.pdf \(2 pages\).*scanned"
    ):
        flow.ingest_path(path)

    assert flow.graph_store.get_node("src:pdf/scanned") is None


def test_an_empty_note_is_refused(tmp_path) -> None:
    from rca.flows.ingest_flow import EmptyDocumentError

    path = tmp_path / "empty.md"
    path.write_text("   \n\n", encoding="utf-8")
    flow = IngestFlow(settings=_settings_for(tmp_path))

    with pytest.raises(EmptyDocumentError, match=r"No text found in empty\.md"):
        flow.ingest_path(path)
    assert flow.graph_store.get_node(make_source_id("note", "empty")) is None


def test_a_file_that_became_empty_keeps_its_previous_version(tmp_path) -> None:
    from rca.flows.ingest_flow import EmptyDocumentError

    path = tmp_path / "note.md"
    path.write_text("# Note\n\nreal content here\n", encoding="utf-8")
    flow = IngestFlow(settings=_settings_for(tmp_path))
    first = flow.ingest_path(path)

    path.write_text("", encoding="utf-8")
    with pytest.raises(EmptyDocumentError):
        flow.ingest_path(path)

    assert flow.graph_store.list_source_chunk_ids(first.source_id) == first.chunk_ids
    assert len(flow.graph_store.list_source_revisions(first.source_id)) == 1


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("e.yaml", ""),
        ("t.yml", "~\n"),
        ("o.json", "{}"),
        ("zw.md", "​​\n"),
        ("nul.md", "\x00\x00"),
        ("hash.md", "#\n"),
    ],
)
def test_files_with_no_letters_or_digits_are_refused(tmp_path, name, body) -> None:
    from rca.flows.ingest_flow import EmptyDocumentError

    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    flow = IngestFlow(settings=_settings_for(tmp_path))

    with pytest.raises(EmptyDocumentError):
        flow.ingest_path(path)


def test_ingest_flow_accepts_a_file_name_longer_than_a_source_id(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / ("Notes on " + "a rather long research title " * 6 + ".md")
    note_path.write_text("# Long\n\nResearch continuity notes about packing robots.\n")

    ingest_flow = IngestFlow(settings=settings)
    result = ingest_flow.ingest_path(note_path)
    again = ingest_flow.ingest_path(note_path)

    assert result.ingest_status == "created"
    assert result.source_id.startswith("src:note/notes-on-a-rather-long-research-title")
    assert result.chunk_ids
    assert again.source_id == result.source_id
    assert again.ingest_status == "unchanged"


def test_a_pdf_whose_text_has_broken_math_characters_is_ingested(tmp_path) -> None:
    # pypdf returns half of a math-italic character (U+1D465, "𝑥") for some fonts: a lone
    # surrogate cannot be encoded as UTF-8, so hashing or storing the text failed.
    from types import SimpleNamespace

    from tests.pdf_fixtures import make_pdf

    path = tmp_path / "math.pdf"
    path.write_bytes(make_pdf(["placeholder"]))
    high, low = chr(0xD835), chr(0xDC65)  # built with chr(): a formatter cannot merge them
    text = f"Joint velocity{high}bounds hold, and {high}{low} is the state."
    real = PDFExtractor()
    stub = SimpleNamespace(extract=lambda p: real.extract(p) | {"content": text})
    flow = IngestFlow(settings=_settings_for(tmp_path), pdf_extractor=stub)

    result = flow.ingest_path(path)

    stored = [flow.graph_store.get_node(chunk_id).text for chunk_id in result.chunk_ids]
    assert result.ingest_status == "created"
    assert all(not any("\ud800" <= ch <= "\udfff" for ch in chunk) for chunk in stored)
    joined = " ".join(stored)
    assert "\U0001d465 is the state" in joined  # a real pair becomes the character
    assert "velocity bounds" in joined  # a lone half becomes a space, not a merged word
    assert flow.ingest_path(path).ingest_status == "unchanged"


def test_an_experiment_file_with_an_escaped_lone_surrogate_is_ingested(tmp_path) -> None:
    path = tmp_path / "run.json"
    path.write_text('{"name": "loss \\ud835 run", "metrics": {"loss": 0.5}}', encoding="utf-8")
    flow = IngestFlow(settings=_settings_for(tmp_path))

    result = flow.ingest_path(path)

    node = flow.graph_store.get_node(result.source_id)
    assert result.ingest_status == "created"
    assert not any("\ud800" <= ch <= "\udfff" for ch in node.title + (node.text or ""))


@pytest.mark.parametrize("old_extractor", [None, "pypdf"])
def test_a_pdf_read_by_another_extractor_is_read_again_when_added_again(
    tmp_path, old_extractor
) -> None:
    # Libraries ingested before step 24 hold pypdf's text (words run together); the same file
    # matched by its hash was skipped as unchanged, so adding it again could not fix it.
    from types import SimpleNamespace

    from tests.pdf_fixtures import make_pdf_with_word_gaps

    path = tmp_path / "paper.pdf"
    path.write_bytes(make_pdf_with_word_gaps("This ensured consistent performance".split()))
    real = PDFExtractor()
    old = real.extract(path)
    old_payload = old | {
        "content": "Thisensuredconsistentperformance",
        "metadata": {
            key: value for key, value in old["metadata"].items() if key != "text_extractor"
        }
        | ({"text_extractor": old_extractor} if old_extractor else {}),
    }
    settings = _settings_for(tmp_path)
    first = IngestFlow(
        settings=settings, pdf_extractor=SimpleNamespace(extract=lambda p: old_payload)
    )
    created = first.ingest_path(path)

    flow = IngestFlow(settings=settings, pdf_extractor=real)
    again = flow.ingest_path(path)

    assert created.ingest_status == "created"
    assert again.ingest_status == "updated" and again.source_id == created.source_id
    stored = " ".join(flow.graph_store.get_node(i).text for i in again.chunk_ids)
    assert "This ensured consistent performance" in stored
    # read by the same extractor, the file is unchanged again
    assert flow.ingest_path(path).ingest_status == "unchanged"


@pytest.mark.parametrize("same_path", [True, False], ids=["same_file", "moved"])
def test_adding_an_earlier_version_again_makes_it_current(
    tmp_path, same_path, indexed_text
) -> None:
    # A -> B -> A resolved as "unchanged" (A's hash matches revision 1), so the library kept B.
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "gripper.md"
    version_a = "# Gripper\n\nThe gripper uses four suction cups made of blue silicone.\n"
    version_b = "# Gripper\n\nThe gripper uses two parallel fingers with tactile pads.\n"
    ingest_flow = IngestFlow(settings=settings)

    note_path.write_text(version_a, encoding="utf-8")
    first = ingest_flow.ingest_path(note_path)
    note_path.write_text(version_b, encoding="utf-8")
    ingest_flow.ingest_path(note_path)
    again_path = note_path if same_path else tmp_path / "copy" / "gripper.md"
    if not same_path:
        again_path.parent.mkdir()
        note_path.unlink()
    again_path.write_text(version_a, encoding="utf-8")
    again = ingest_flow.ingest_path(again_path)

    store = ingest_flow.graph_store
    assert again.source_id == first.source_id and again.ingest_status == "updated"
    assert "blue silicone" in store.get_node(again.chunk_ids[0]).text
    revisions = store.list_source_revisions(first.source_id)
    assert len(revisions) == 3 and revisions[-1].content_sha256 == revisions[0].content_sha256
    assert store.get_node(first.source_id).metadata["current_revision_id"] == again.revision_id
    vector_store = VectorStore(settings.vector_dir, settings.default_collection)
    chunk_id = again.chunk_ids[0]
    assert "blue silicone" in (indexed_text(vector_store, chunk_id) or "")


def test_adding_the_current_version_again_stays_unchanged(tmp_path) -> None:
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "gripper.md"
    ingest_flow = IngestFlow(settings=settings)
    note_path.write_text("# Gripper\n\nfour suction cups\n", encoding="utf-8")
    ingest_flow.ingest_path(note_path)
    note_path.write_text("# Gripper\n\ntwo fingers\n", encoding="utf-8")
    ingest_flow.ingest_path(note_path)

    assert ingest_flow.ingest_path(note_path).ingest_status == "unchanged"


def test_an_old_copy_under_another_name_leaves_the_current_version_alone(tmp_path) -> None:
    # The old text in another file (keep/gripper-old.md) is a note of its own, not a revert: adding
    # it used to swap the library back to the old text, and adding the live file swapped it again.
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "gripper.md"
    backup = tmp_path / "keep" / "gripper-old.md"
    backup.parent.mkdir()
    ingest_flow = IngestFlow(settings=settings)
    note_path.write_text("# Gripper\n\nfour suction cups of blue silicone\n", encoding="utf-8")
    backup.write_text(note_path.read_text(encoding="utf-8"), encoding="utf-8")
    first = ingest_flow.ingest_path(note_path)
    note_path.write_text("# Gripper\n\ntwo parallel fingers\n", encoding="utf-8")
    current = ingest_flow.ingest_path(note_path)

    copy = ingest_flow.ingest_path(backup)

    store = ingest_flow.graph_store
    assert copy.source_id != first.source_id and copy.ingest_status == "created"
    assert "suction cups" in store.get_node(copy.chunk_ids[0]).text
    assert "parallel fingers" in store.get_node(current.chunk_ids[0]).text
    # No revision claims the old text is current, so the live file stays unchanged too.
    assert store.find_latest_revision_for_source(first.source_id).revision_id == current.revision_id
    assert ingest_flow.ingest_path(note_path).ingest_status == "unchanged"


def _table_paper(rules: bool, note: str = "", copy: bool = False) -> bytes:
    """A PDF with a table whose header takes two lines. Without its drawn lines the header is not
    rebuilt, so its text is what the extractor before step 41t read."""
    from tests.pdf_fixtures import make_table_pdf

    words = [(40, 700, "Method"), (160, 700, "Max"), (220, 700, "Big")]
    words += [(160, 686, "Find"), (220, 686, "Pick"), (40, 670, "Alpha"), (160, 670, "49.2")]
    words += [(220, 670, "42.8"), (40, 656, "Beta"), (160, 656, "50.1"), (220, 656, "43.9")]
    if note:
        words.insert(0, (40, 760, note))
    lines = [(40, 250, 714), (40, 250, 682)] if rules else []
    return make_table_pdf(words, lines) + (b"\n% saved again\n" if copy else b"")


def _flows_before_and_after_table_headers(tmp_path):
    """The same library, used by the extractor before step 41t and by today's."""
    from types import SimpleNamespace

    def old_extract(path):
        plain = tmp_path / "plain.pdf"
        plain.write_bytes(_table_paper(rules=False, note=path.with_suffix(".note").read_text()))
        old = PDFExtractor().extract(plain)
        metadata = old["metadata"] | {"text_extractor": "pdfium", "path": str(path)}
        return {
            "title": path.stem,
            "content": old["content"],
            "sections": old["sections"],
            "metadata": metadata,
        }

    settings = _settings_for(tmp_path)
    before = IngestFlow(settings=settings, pdf_extractor=SimpleNamespace(extract=old_extract))
    return before, IngestFlow(settings=settings)


def _write_paper(path: Path, note: str = "", copy: bool = False) -> Path:
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(_table_paper(rules=True, note=note, copy=copy))
    path.with_suffix(".note").write_text(note)
    return path


def _stored_text(flow: IngestFlow, source_id: str) -> str:
    ids = flow.graph_store.list_source_chunk_ids(source_id)
    return " ".join(flow.graph_store.get_node(chunk_id).text for chunk_id in ids)


def test_a_copy_of_a_paper_read_by_an_older_extractor_is_the_same_source(tmp_path) -> None:
    before, after = _flows_before_and_after_table_headers(tmp_path)
    created = before.ingest_path(_write_paper(tmp_path / "paper.pdf"))
    copy = _write_paper(tmp_path / "download (1).pdf", copy=True)
    assert "Columns:" not in _stored_text(after, created.source_id)

    again = after.ingest_path(copy)

    assert again.source_id == created.source_id and again.ingest_status == "updated"
    assert "Columns: Method | Max Find | Big Pick" in _stored_text(after, created.source_id)
    # Read by today's extractor now, both files are unchanged.
    assert after.ingest_path(copy).ingest_status == "unchanged"
    original = after.ingest_path(tmp_path / "paper.pdf")
    assert (original.source_id, original.ingest_status) == (created.source_id, "unchanged")


@pytest.mark.parametrize("copy", [False, True], ids=["same_bytes", "other_bytes"])
def test_a_backup_of_an_old_version_read_by_an_older_extractor_changes_nothing(
    tmp_path, copy
) -> None:
    before, after = _flows_before_and_after_table_headers(tmp_path)
    paper = tmp_path / "paper.pdf"
    created = before.ingest_path(_write_paper(paper))
    current = before.ingest_path(_write_paper(paper, note="Second edition"))

    backup = after.ingest_path(_write_paper(tmp_path / "old" / "backup.pdf", copy=copy))

    assert (backup.source_id, backup.ingest_status) == (created.source_id, "unchanged")
    assert backup.revision_id == current.revision_id
    assert "Second edition" in _stored_text(after, created.source_id)


def test_a_file_put_back_to_an_old_version_is_read_again_by_the_new_extractor(tmp_path) -> None:
    before, after = _flows_before_and_after_table_headers(tmp_path)
    paper = tmp_path / "paper.pdf"
    created = before.ingest_path(_write_paper(paper))
    before.ingest_path(_write_paper(paper, note="Second edition"))

    back = after.ingest_path(_write_paper(paper))

    assert (back.source_id, back.ingest_status) == (created.source_id, "updated")
    text = _stored_text(after, created.source_id)
    assert "Second edition" not in text and "Columns:" in text


def _by_step_41t(flow: IngestFlow) -> IngestFlow:
    """The flow of step 41t (6c051f6), which stored the hash of the text with rebuilt headers."""
    from types import SimpleNamespace

    def extract(path):
        payload = PDFExtractor().extract(path)
        del payload["identity_text"]
        return payload

    return IngestFlow(settings=flow.settings, pdf_extractor=SimpleNamespace(extract=extract))


@pytest.mark.parametrize("original_again", [False, True])
def test_a_copy_of_a_paper_added_by_step_41t_is_the_same_source(tmp_path, original_again) -> None:
    after = IngestFlow(settings=_settings_for(tmp_path))
    paper = _write_paper(tmp_path / "paper.pdf")
    created = _by_step_41t(after).ingest_path(paper)
    if original_again:
        assert after.ingest_path(paper).ingest_status == "unchanged"

    for name in ("copy one.pdf", "copy two.pdf"):
        copy = after.ingest_path(_write_paper(tmp_path / name, copy=True))
        assert (copy.source_id, copy.ingest_status) == (created.source_id, "unchanged")
    # The copies stored the hash without headers; the original is still the current text.
    assert after.ingest_path(paper).ingest_status == "unchanged"


def test_a_backup_of_an_old_version_added_by_step_41t_changes_nothing(tmp_path) -> None:
    after = IngestFlow(settings=_settings_for(tmp_path))
    paper = tmp_path / "paper.pdf"
    created = _by_step_41t(after).ingest_path(_write_paper(paper))
    after.ingest_path(_write_paper(paper, note="Second edition"))

    backup = after.ingest_path(_write_paper(tmp_path / "backup.pdf", copy=True))

    assert (backup.source_id, backup.ingest_status) == (created.source_id, "unchanged")
    assert "Second edition" in _stored_text(after, created.source_id)


@pytest.mark.parametrize("put_back", ["paper.pdf", "download.pdf"])
def test_a_file_put_back_is_a_revert_even_after_a_copy_of_the_newer_text_was_added(
    tmp_path, put_back
) -> None:
    flow = IngestFlow(settings=_settings_for(tmp_path))
    paper = tmp_path / "paper.pdf"
    created = flow.ingest_path(_write_paper(paper))
    flow.ingest_path(_write_paper(paper, note="Second edition"))
    alias = _write_paper(tmp_path / "download.pdf", note="Second edition", copy=True)
    assert flow.ingest_path(alias).ingest_status == "unchanged"

    back = flow.ingest_path(_write_paper(tmp_path / put_back))

    assert (back.source_id, back.ingest_status) == (created.source_id, "updated")
    assert "Second edition" not in _stored_text(flow, created.source_id)


def test_an_old_copy_with_the_papers_former_name_is_a_backup(tmp_path) -> None:
    flow = IngestFlow(settings=_settings_for(tmp_path))
    paper = tmp_path / "paper.pdf"
    created = flow.ingest_path(_write_paper(paper))
    flow.ingest_path(_write_paper(paper, note="Second edition"))
    flow.ingest_path(paper.rename(tmp_path / "final.pdf"))

    backup = flow.ingest_path(_write_paper(tmp_path / "archive" / "paper.pdf"))

    assert (backup.source_id, backup.ingest_status) == (created.source_id, "unchanged")
    assert "Second edition" in _stored_text(flow, created.source_id)


def test_a_failed_revert_is_repaired_by_the_same_file_under_another_name(
    tmp_path, monkeypatch
) -> None:
    flow = IngestFlow(settings=_settings_for(tmp_path))
    paper = tmp_path / "paper.pdf"
    created = flow.ingest_path(_write_paper(paper))
    flow.ingest_path(_write_paper(paper, note="Second edition"))
    with monkeypatch.context() as patch:
        patch.setattr(flow.vector_store, "upsert_texts", lambda *_a, **_k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            flow.ingest_path(_write_paper(paper))
    assert flow.graph_store.source_is_incomplete(created.source_id)

    again = flow.ingest_path(paper.rename(tmp_path / "download.pdf"))

    assert (again.source_id, again.ingest_status) == (created.source_id, "updated")
    assert not flow.graph_store.source_is_incomplete(created.source_id)


@pytest.mark.parametrize("read_since", [False, True])
def test_a_file_first_read_by_pypdf_is_current_when_its_text_is(tmp_path, read_since) -> None:
    # Its own revision holds pypdf's hash, even when the text was read since from another file.
    from types import SimpleNamespace

    before, after = _flows_before_and_after_table_headers(tmp_path)
    old = PDFExtractor().extract(_write_paper(tmp_path / "paper.pdf"))
    old = old | {"content": old["identity_text"].replace(" ", ""), "sections": []}
    del old["identity_text"], old["metadata"]["text_extractor"]
    pypdf = IngestFlow(
        settings=after.settings, pdf_extractor=SimpleNamespace(extract=lambda _path: old)
    )
    created = pypdf.ingest_path(tmp_path / "paper.pdf")
    if read_since:
        before.ingest_path(_write_paper(tmp_path / "paper.pdf", copy=True))

    again = after.ingest_path(_write_paper(tmp_path / "download.pdf"))

    assert (again.source_id, again.ingest_status) == (created.source_id, "updated")
    assert "Columns:" in _stored_text(after, created.source_id)


def test_a_copy_with_other_bytes_is_recorded_so_its_next_version_updates_the_paper(
    tmp_path,
) -> None:
    flow = IngestFlow(settings=_settings_for(tmp_path))
    created = flow.ingest_path(_write_paper(tmp_path / "paper.pdf"))
    copy = tmp_path / "download.pdf"
    flow.ingest_path(_write_paper(copy, copy=True))

    newer = flow.ingest_path(_write_paper(copy, note="Second edition"))

    assert (newer.source_id, newer.ingest_status) == (created.source_id, "updated")


def test_a_backup_added_after_a_failed_ingest_does_not_replace_the_text(
    tmp_path, monkeypatch
) -> None:
    flow = IngestFlow(settings=_settings_for(tmp_path))
    paper = tmp_path / "paper.pdf"
    created = flow.ingest_path(_write_paper(paper))
    flow.ingest_path(_write_paper(paper, note="Second edition"))
    with monkeypatch.context() as patch:
        patch.setattr(flow.vector_store, "upsert_texts", lambda *_a, **_k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            flow.ingest_path(_write_paper(paper, note="Third edition"))

    backup = flow.ingest_path(_write_paper(tmp_path / "backup.pdf"))

    assert backup.ingest_status == "unchanged"
    assert "Third edition" in _stored_text(flow, created.source_id)
    # Still flagged, and adding the live file finishes the job.
    assert flow.graph_store.source_is_incomplete(created.source_id)
    _write_paper(paper, note="Third edition")
    assert flow.ingest_path(paper).ingest_status == "updated"
    assert not flow.graph_store.source_is_incomplete(created.source_id)


@pytest.mark.parametrize("note_first", [True, False])
def test_a_note_and_a_pdf_with_the_same_text_do_not_replace_each_other(
    tmp_path, note_first
) -> None:
    flow = IngestFlow(settings=_settings_for(tmp_path))
    paper = _write_paper(tmp_path / "paper.pdf")
    note = tmp_path / "copied text.txt"
    note.write_text(PDFExtractor().extract(paper)["identity_text"], encoding="utf-8")
    first, second = (note, paper) if note_first else (paper, note)

    created = flow.ingest_path(first)
    again = flow.ingest_path(second)

    assert again.source_id != created.source_id and again.ingest_status == "created"
    pdf, text = (again, created) if note_first else (created, again)
    assert "Columns:" in _stored_text(flow, pdf.source_id)
    assert "Columns:" not in _stored_text(flow, text.source_id)


def test_a_note_with_a_papers_text_does_not_hide_which_extractor_read_the_paper(tmp_path) -> None:
    before, after = _flows_before_and_after_table_headers(tmp_path)
    paper = _write_paper(tmp_path / "paper.pdf")
    created = before.ingest_path(paper)
    note = tmp_path / "copied text.txt"
    note.write_text(PDFExtractor().extract(paper)["identity_text"], encoding="utf-8")
    assert after.ingest_path(note).ingest_status == "created"

    again = after.ingest_path(paper)

    assert (again.source_id, again.ingest_status) == (created.source_id, "updated")
    assert "Columns:" in _stored_text(after, created.source_id)


@pytest.mark.parametrize("name", ["orphan.md", "a copy.md"])
def test_a_revision_whose_source_was_removed_does_not_make_its_file_unaddable(
    tmp_path, name
) -> None:
    # A concurrent ingest can commit its revision row after the source was removed: the file then
    # matched a "current" revision, resolved as unchanged and wrote nothing.
    settings = _settings_for(tmp_path)
    note_path = tmp_path / "orphan.md"
    note_path.write_text("# Orphan\n\nconveyor speed notes\n", encoding="utf-8")
    ingest_flow = IngestFlow(settings=settings)
    first = ingest_flow.ingest_path(note_path)
    store = ingest_flow.graph_store
    [revision] = store.list_source_revisions(first.source_id)
    store.delete_source(first.source_id)
    store.insert_source_revision(revision)  # the late commit record

    again = ingest_flow.ingest_path(note_path.rename(tmp_path / name))

    assert again.ingest_status != "unchanged" and again.chunk_ids
    assert store.get_node(first.source_id) is not None


def test_a_pdf_passage_records_the_pages_it_comes_from(tmp_path) -> None:
    # Page numbers were dropped at chunking, so a citation could not say where its passage is.
    from tests.pdf_fixtures import make_pdf

    words = [f"alpha{n}" for n in range(150)], [f"beta{n}" for n in range(150)]
    path = tmp_path / "paged.pdf"
    path.write_bytes(make_pdf([" ".join(words[0]), " ".join(words[1]), "gamma closing page"]))
    flow = IngestFlow(settings=_settings_for(tmp_path))

    result = flow.ingest_path(path)

    chunks = [flow.graph_store.get_node(chunk_id) for chunk_id in result.chunk_ids]
    assert len(chunks) >= 3
    for chunk in chunks:
        first, last = chunk.metadata["page_start"], chunk.metadata["page_end"]
        expected = {
            page
            for page, marker in ((1, "alpha"), (2, "beta"), (3, "gamma"))
            if marker in chunk.text
        }
        assert (first, last) == (min(expected), max(expected))
    assert chunks[0].metadata["page_start"] == 1 and chunks[-1].metadata["page_end"] == 3
    assert any(chunk.metadata["page_start"] < chunk.metadata["page_end"] for chunk in chunks)


def test_a_passage_without_pages_records_none(tmp_path) -> None:
    # A note has no pages, and a PDF whose sections do not join to its text gets no guess.
    from types import SimpleNamespace

    from tests.pdf_fixtures import make_pdf

    note = tmp_path / "plain.md"
    note.write_text("# Plain\n\nA note about grippers.\n", encoding="utf-8")
    path = tmp_path / "odd.pdf"
    path.write_bytes(make_pdf(["first page", "second page"]))
    real = PDFExtractor()
    stub = SimpleNamespace(extract=lambda p: real.extract(p) | {"content": "rewritten text"})
    flow = IngestFlow(settings=_settings_for(tmp_path), pdf_extractor=stub)

    for result in (flow.ingest_path(note), flow.ingest_path(path)):
        chunk = flow.graph_store.get_node(result.chunk_ids[0])
        assert "page_start" not in chunk.metadata and "page_end" not in chunk.metadata


@pytest.mark.parametrize(
    "pages",
    [
        ["\ud835First page words.", "Second page words.", "Third page words\ud835"],
        ["\ud835", "Second page words.", "Third page words."],  # a page that is only a lone half
    ],
)
def test_a_lone_surrogate_at_the_edge_keeps_the_page_numbers(tmp_path, pages) -> None:
    # A lone UTF-16 half becomes a space; stripping the content dropped it there but not in the
    # page's own text, so the pages no longer joined to the content and every page number was lost.
    from types import SimpleNamespace

    from tests.pdf_fixtures import make_pdf

    path = tmp_path / "edge.pdf"
    path.write_bytes(make_pdf(["placeholder"]))
    real = PDFExtractor()
    sections = [
        {"heading": f"Page {n}", "text": text, "page": n} for n, text in enumerate(pages, 1)
    ]
    stub = SimpleNamespace(
        extract=lambda p: real.extract(p) | {"content": "\n\n".join(pages), "sections": sections}
    )
    flow = IngestFlow(settings=_settings_for(tmp_path), pdf_extractor=stub)

    result = flow.ingest_path(path)

    [chunk] = [flow.graph_store.get_node(chunk_id) for chunk_id in result.chunk_ids]
    first_with_words = 1 if pages[0].strip("\ud835") else 2
    assert (chunk.metadata["page_start"], chunk.metadata["page_end"]) == (first_with_words, 3)


def test_a_passage_records_when_it_comes_from_the_references(tmp_path) -> None:
    # Step 37: reference lists took context slots; retrieval can only down-weight what ingest marks.
    body = " ".join(f"Body sentence {n} about packing groceries." for n in range(60))
    refs = "\n".join(f"[{n}] A. Author. Paper {n}. In Proc. ICRA, 2019." for n in range(60))
    note = tmp_path / "paper.md"
    note.write_text(f"# Paper\n\n{body}\n\nReferences\n{refs}\n", encoding="utf-8")
    flow = IngestFlow(settings=_settings_for(tmp_path))

    result = flow.ingest_path(note)

    chunks = [flow.graph_store.get_node(chunk_id) for chunk_id in result.chunk_ids]
    assert "section" not in chunks[0].metadata
    assert chunks[-1].metadata["section"] == "references"
    for chunk in chunks:
        if chunk.metadata.get("section") == "references":
            assert chunk.text.count("Proc. ICRA") > chunk.text.count("Body sentence")


class _NoIndex:
    """These tests are about the library, not the search index."""

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: []


def _library(tmp_path: Path) -> IngestFlow:
    return IngestFlow(settings=_settings_for(tmp_path), vector_store=_NoIndex())


def _texts(flow: IngestFlow) -> list[str]:
    ids = [row["id"] for row in flow.graph_store.list_source_summaries()]
    return sorted(flow.graph_store.get_node(id_).text for id_ in ids)


def test_a_renamed_note_keeps_its_text_when_another_takes_its_old_name(tmp_path) -> None:
    flow = _library(tmp_path)
    draft, final = tmp_path / "draft.md", tmp_path / "final.md"
    draft.write_text("Template.")
    first = flow.ingest_path(draft).source_id
    draft.rename(final)
    assert flow.ingest_path(final).source_id == first
    draft.write_text("A new draft.")
    assert flow.ingest_path(draft).ingest_status == "created"
    assert _texts(flow) == ["A new draft.", "Template."]
    # Nor does one with the same text take it over: the renamed file is there.
    other = tmp_path / "other.md"
    other.write_text("Template.")
    assert flow.ingest_path(other).ingest_status == "created"
    other.write_text("Other.")
    flow.ingest_path(other)
    assert _texts(flow) == ["A new draft.", "Other.", "Template."]


def test_a_file_named_from_another_folder_is_not_taken_for_gone(tmp_path, monkeypatch) -> None:
    flow = _library(tmp_path)
    for folder, name in (("p", "a.md"), ("q", "b.md")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).write_text("Template.")
        monkeypatch.chdir(tmp_path / folder)
        assert flow.ingest_path(name).ingest_status == "created"
    # Nor one on a drive that is not connected.
    (tmp_path / "p").rename(tmp_path / "unplugged")
    (tmp_path / "q" / "c.md").write_text("Template.")
    flow.graph_store.delete_source("src:note/b")
    assert flow.ingest_path("c.md").source_id == "src:note/c"


def test_a_second_download_is_the_paper_also_beside_a_note_with_its_text(tmp_path) -> None:
    flow = _library(tmp_path)
    paper = _write_paper(tmp_path / "paper.pdf")
    created = flow.ingest_path(paper)
    note = tmp_path / "copied text.txt"
    note.write_text(PDFExtractor().extract(paper)["identity_text"], encoding="utf-8")
    flow.ingest_path(note)
    again = tmp_path / "paper (1).pdf"
    again.write_bytes(paper.read_bytes() + b"\n% downloaded again\n")
    result = flow.ingest_path(again)
    assert (result.source_id, result.ingest_status) == (created.source_id, "unchanged")


def test_a_rename_is_recognised_beside_another_note_with_the_same_text(tmp_path) -> None:
    flow = _library(tmp_path)
    for name in ("a.md", "c.md"):
        (tmp_path / name).write_text("Template.")
        flow.ingest_path(tmp_path / name)
    (tmp_path / "a.md").rename(tmp_path / "b.md")
    result = flow.ingest_path(tmp_path / "b.md")
    assert (result.source_id, result.ingest_status) == ("src:note/a", "unchanged")


def test_a_note_renamed_back_is_not_overwritten_by_a_new_one(tmp_path) -> None:
    flow = _library(tmp_path)
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    for text in ("One\n", "One\n\n"):  # one text, other bytes
        a.write_text(text)
        flow.ingest_path(a)
    a.rename(b)
    flow.ingest_path(b)
    b.rename(a)
    a.write_text("One\n")
    flow.ingest_path(a)
    b.write_text("New text")
    assert flow.ingest_path(b).ingest_status == "created"
    assert _texts(flow) == ["New text", "One"]


def test_a_new_paper_under_a_renamed_papers_old_name_is_another_paper(tmp_path) -> None:
    flow = _library(tmp_path)
    old, new = tmp_path / "download.pdf", tmp_path / "smith.pdf"
    old.write_bytes(make_pdf(["Bags seal porous boxes."]))
    first = flow.ingest_path(old).source_id
    old.rename(new)
    assert flow.ingest_path(new).source_id == first
    old.write_bytes(make_pdf(["Belts move crates."]))
    second = flow.ingest_path(old)
    assert (second.ingest_status, second.source_id != first) == ("created", True)
    # Each one's next version goes to it.
    new.write_bytes(make_pdf(["Bags seal porous boxes, twice."]))
    old.write_bytes(make_pdf(["Belts move crates, slowly."]))
    assert flow.ingest_path(new).source_id == first
    assert flow.ingest_path(old).source_id == second.source_id
    assert len(_texts(flow)) == 2


def test_a_repository_named_by_two_dots_is_the_same_one(tmp_path, monkeypatch) -> None:
    inside = tmp_path / "project" / "src"
    inside.mkdir(parents=True)
    note = tmp_path / "project" / "a.md"
    note.write_text("One.")
    flow = _library(tmp_path)
    first = flow.ingest_path(note)
    monkeypatch.chdir(inside)
    again = flow.ingest_path("../a.md")
    assert (again.source_id, again.ingest_status) == (first.source_id, "unchanged")
    paths = [row.path for row in flow.graph_store.list_source_revisions(first.source_id)]
    assert paths == [str(note)]


PLAN = " The gripper lifts each box from the belt and sets it on the shelf by the door."


def _add(flow: IngestFlow, path: Path, text: str) -> tuple[str, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_pdf([text]) if path.suffix == ".pdf" else text.encode())
    result = flow.ingest_path(path)
    return result.source_id, result.ingest_status.value


@pytest.mark.parametrize(
    ("ending", "one", "two", "three"),
    [
        ("md", "One.", "Two.", "Three."),
        ("json", '{"lr": 1}', '{"lr": 2}', '{"lr": 3}'),
        ("pdf", "Bags seal boxes.", "Belts move crates.", "Bags seal boxes, twice."),
    ],
)
def test_files_of_one_name_in_two_folders_are_two_sources(
    tmp_path, ending, one, two, three
) -> None:
    flow = _library(tmp_path)
    first, second = (tmp_path / run / f"metrics.{ending}" for run in ("run1", "run2"))
    a, b = _add(flow, first, one), _add(flow, second, two)
    assert (a[1], b[1], a[0] != b[0]) == ("created", "created", True)
    # The next version of each goes to it, and adding one again changes nothing.
    assert _add(flow, first, three) == (a[0], "updated")
    assert _add(flow, second, two) == (b[0], "unchanged")
    assert flow.ingest_path(first).ingest_status == "unchanged"
    titles = {row["id"]: row["title"] for row in flow.graph_store.list_source_summaries()}
    assert titles == {a[0]: "metrics", b[0]: "run2/metrics"}


def test_one_text_under_one_name_in_two_folders(tmp_path) -> None:
    flow = _library(tmp_path)
    # Two runs with the same settings: changing or removing the first leaves the second's.
    a = _add(flow, tmp_path / "run1" / "config.json", '{"lr": 1}')
    b = _add(flow, tmp_path / "run2" / "config.json", '{"lr": 1}')
    assert (b[1], a[0] != b[0]) == ("created", True)
    # A second download of a paper is that paper.
    paper = _add(flow, tmp_path / "old" / "paper.pdf", "Bags seal boxes.")
    assert _add(flow, tmp_path / "new" / "paper.pdf", "Bags seal boxes.") == (paper[0], "unchanged")


def test_an_older_copy_with_the_papers_name_does_not_undo_its_new_version(tmp_path) -> None:
    flow = _library(tmp_path)
    old, new = tmp_path / "old" / "paper.pdf", tmp_path / "new" / "paper.pdf"
    paper, _ = _add(flow, old, "Bags seal boxes." + PLAN)
    _add(flow, new, "Bags seal boxes." + PLAN)
    assert _add(flow, new, "Bags seal boxes, twice." + PLAN) == (paper, "updated")
    assert _add(flow, old, "Bags seal boxes." + PLAN) == (paper, "unchanged")
    assert _texts(flow) == ["Bags seal boxes, twice." + PLAN]


@pytest.mark.parametrize("ending", ["md", "pdf"])
def test_a_moved_file_is_the_same_source(tmp_path, ending) -> None:
    flow = _library(tmp_path)
    here, there = tmp_path / "inbox" / f"log.{ending}", tmp_path / "done" / f"log.{ending}"
    source_id, _ = _add(flow, here, "The old plan." + PLAN)
    here.unlink()
    assert _add(flow, there, "The new plan." + PLAN) == (source_id, "updated")
    # A new file where it was is another one.
    assert _add(flow, here, "Another plan.")[0] != source_id
    assert _texts(flow) == ["Another plan.", "The new plan." + PLAN]


@pytest.mark.parametrize("ending", ["md", "pdf"])
def test_one_file_reached_by_two_paths_is_one_source(tmp_path, ending) -> None:
    flow = _library(tmp_path)
    source_id, _ = _add(flow, tmp_path / "notes" / f"log.{ending}", "The plan." + PLAN)
    (tmp_path / "link").symlink_to(tmp_path / "notes")
    assert _add(flow, tmp_path / "link" / f"log.{ending}", "The new plan." + PLAN) == (
        source_id,
        "updated",
    )
    assert _add(flow, tmp_path / "notes" / f"log.{ending}", "The plan." + PLAN) == (
        source_id,
        "updated",
    )


def test_a_renamed_note_is_titled_by_its_name_alone(tmp_path) -> None:
    flow = _library(tmp_path)
    source_id, _ = _add(flow, tmp_path / "draft.md", "The plan.")
    (tmp_path / "draft.md").rename(tmp_path / "final.md")
    flow.ingest_path(tmp_path / "final.md")
    assert _add(flow, tmp_path / "final.md", "The new plan.") == (source_id, "updated")
    assert flow.graph_store.get_node(source_id).title == "final"


def test_a_file_from_a_folder_that_is_not_there(tmp_path) -> None:
    """The folder was moved, or it is on a drive that is not connected: nobody can tell."""
    flow = _library(tmp_path)
    source_id, _ = _add(flow, tmp_path / "drive" / "log.md", "The plan.")
    other, _ = _add(flow, tmp_path / "drive" / "todo.md", "Wash crates.")
    (tmp_path / "drive").rename(tmp_path / "moved")
    assert _add(flow, tmp_path / "moved" / "log.md", "The plan.") == (source_id, "unchanged")
    # Another text may be another file: the one on the drive keeps its own.
    assert _add(flow, tmp_path / "desk" / "todo.md", "Call the lab.")[0] != other
    assert _texts(flow) == ["Call the lab.", "The plan.", "Wash crates."]


@pytest.mark.parametrize("ending", ["md", "pdf"])
def test_files_of_one_name_merged_by_an_older_version_come_apart(tmp_path, ending) -> None:
    flow = _library(tmp_path)
    first, second = (tmp_path / run / f"log.{ending}" for run in ("run1", "run2"))
    merged, _ = _add(flow, first, "Bags seal boxes.")
    # As the older version left it: the second file taken for the first one's next version.
    resolve = flow._resolve_source
    flow._resolve_source = lambda **given: replace(
        resolve(**{**given, "known_id": merged}), matched_by="ingest_name"
    )
    assert _add(flow, second, "Belts move crates.") == (merged, "updated")
    flow._resolve_source = resolve
    assert _add(flow, first, "Bags seal boxes.")[1] == "created"
    assert flow.ingest_path(second).source_id == merged
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


def _merged_by_an_older_version(flow: IngestFlow, *added: tuple[Path, str]) -> str:
    """The files in this order, each taken for the next version of the first one's source, with
    what the older version wrote down: it went by name, or by the text when it knew that."""
    source_id = ""
    resolve = flow._resolve_source
    known: set[str] = set()
    for path, text in added:
        how = "file_hash" if text in known else "ingest_name"
        if source_id:
            flow._resolve_source = lambda how=how, **given: replace(
                resolve(**{**given, "known_id": source_id}), matched_by=how
            )
        source_id = _add(flow, path, text)[0]
        known.add(text)
    flow._resolve_source = resolve
    return source_id


@pytest.mark.parametrize("order", ["12", "121", "1212", "1221"])
@pytest.mark.parametrize("ending", ["md", "pdf"])
def test_files_merged_by_an_older_version_come_apart_in_any_order(tmp_path, ending, order) -> None:
    flow = _library(tmp_path)
    files = {n: (tmp_path / f"run{n}" / f"log.{ending}", f"The plan {n}.") for n in "12"}
    _merged_by_an_older_version(flow, *(files[n] for n in order))
    for path, _ in files.values():
        flow.ingest_path(path)
    assert _texts(flow) == ["The plan 1.", "The plan 2."]
    assert {flow.ingest_path(path).ingest_status.value for path, _ in files.values()} == {
        "unchanged"
    }


def test_a_paper_lost_to_an_older_version_is_added_from_where_it_is_now(tmp_path) -> None:
    flow = _library(tmp_path)
    lost = tmp_path / "run1" / "p.pdf"
    _merged_by_an_older_version(
        flow, (lost, "Bags seal boxes."), (tmp_path / "run2" / "p.pdf", "Belts move crates.")
    )
    (tmp_path / "archive").mkdir()
    assert flow.ingest_path(lost.rename(tmp_path / "archive" / "p.pdf")).ingest_status == "created"
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


def test_a_removed_copy_does_not_give_its_name_to_another_paper(tmp_path) -> None:
    flow = _library(tmp_path)
    _add(flow, tmp_path / "library" / "p.pdf", "Bags seal boxes.")
    _add(flow, tmp_path / "downloads" / "p.pdf", "Bags seal boxes.")
    (tmp_path / "downloads" / "p.pdf").unlink()
    assert _add(flow, tmp_path / "other" / "p.pdf", "Belts move crates.")[1] == "created"
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


@pytest.mark.parametrize("folder", ["r", "q"])
def test_a_removed_paper_can_be_added_again_after_another_took_its_name(tmp_path, folder) -> None:
    flow = _library(tmp_path)
    _add(flow, tmp_path / "r" / "a.pdf", "Bags seal boxes.")
    (tmp_path / "r" / "a.pdf").unlink()
    _add(flow, tmp_path / "p" / "a.pdf", "Belts move crates.")
    _add(flow, tmp_path / folder / "a.pdf", "Bags seal boxes.")
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


def test_a_paper_that_was_renamed_and_removed_can_be_added_again(tmp_path) -> None:
    flow = _library(tmp_path)
    here, there = tmp_path / "x" / "p.pdf", tmp_path / "y" / "p.pdf"
    _add(flow, here, "Bags seal boxes.")
    there.parent.mkdir()
    flow.ingest_path(here.rename(there))
    there.unlink()
    _add(flow, here, "Belts move crates.")
    _add(flow, there, "Bags seal boxes.")
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


def test_a_note_does_not_take_the_place_of_one_that_gave_its_name_up(tmp_path) -> None:
    flow = _library(tmp_path)
    _add(flow, tmp_path / "draft.md", "The plan.")
    flow.ingest_path((tmp_path / "draft.md").rename(tmp_path / "final.md"))
    (tmp_path / "final.md").unlink()
    assert _add(flow, tmp_path / "desk" / "draft.md", "Another plan.")[1] == "created"
    assert _texts(flow) == ["Another plan.", "The plan."]


def test_two_papers_that_were_one_text_at_first(tmp_path) -> None:
    flow = _library(tmp_path)
    one, two = tmp_path / "run1" / "r.pdf", tmp_path / "run2" / "r.pdf"
    for path, text in ((one, "Draft."), (two, "Draft."), (one, "Bags."), (two, "Belts.")):
        _add(flow, path, text)
    assert _texts(flow) == ["Bags.", "Belts.", "Draft."]


def test_moved_files_of_one_name_keep_their_own_sources(tmp_path) -> None:
    flow = _library(tmp_path)
    ids = {n: _add(flow, tmp_path / f"run{n}" / "m.json", f'{{"lr": {n}}}')[0] for n in "123"}
    for n in "123":
        (tmp_path / f"done{n}").mkdir()
        (tmp_path / f"run{n}" / "m.json").rename(tmp_path / f"done{n}" / "m.json")
    for n in "123":
        assert flow.ingest_path(tmp_path / f"done{n}" / "m.json").source_id == ids[n]
    # Moved and changed: nobody can tell which of the two it was, so neither is replaced.
    for n in "12":
        (tmp_path / f"done{n}" / "m.json").unlink()
    assert _add(flow, tmp_path / "new" / "m.json", '{"lr": 9}')[0] not in ids.values()


def test_a_folder_renamed_and_renamed_back_keeps_its_sources(tmp_path) -> None:
    flow = _library(tmp_path)
    source_id, _ = _add(flow, tmp_path / "project" / "log.md", "The plan.")
    (tmp_path / "project").rename(tmp_path / "old")
    assert flow.ingest_path(tmp_path / "old" / "log.md").source_id == source_id
    (tmp_path / "old").rename(tmp_path / "project")
    assert _add(flow, tmp_path / "project" / "log.md", "The new plan.") == (source_id, "updated")


def test_a_file_added_by_a_link_too_is_still_there_when_the_link_is_gone(tmp_path) -> None:
    flow = _library(tmp_path)
    source_id, _ = _add(flow, tmp_path / "notes" / "log.md", "The plan.")
    link = tmp_path / "log.md"
    link.symlink_to(tmp_path / "notes" / "log.md")
    assert flow.ingest_path(link).source_id == source_id
    link.unlink()
    assert _add(flow, tmp_path / "desk" / "log.md", "Another plan.")[0] != source_id
    # A link that now leads elsewhere is another file.
    (tmp_path / "latest").symlink_to(tmp_path / "notes")
    flow.ingest_path(tmp_path / "latest" / "log.md")
    (tmp_path / "latest").unlink()
    (tmp_path / "latest").symlink_to(tmp_path / "desk")
    _add(flow, tmp_path / "desk" / "log.md", "A third plan.")
    flow.ingest_path(tmp_path / "latest" / "log.md")
    assert set(_texts(flow)) == {"The plan.", "A third plan."}


@pytest.mark.parametrize("ending", ["md", "pdf"])
def test_a_path_noted_by_an_old_version_is_the_file_it_ends_with(tmp_path, ending) -> None:
    flow = _library(tmp_path)
    path = tmp_path / "notes" / f"log.{ending}"
    source_id, _ = _add(flow, path, "The plan." + PLAN)
    flow.graph_store.move_file(source_id, str(path), f"notes/log.{ending}")
    assert _add(flow, tmp_path / "desk" / f"log.{ending}", "Another plan.")[1] == "created"
    assert _add(flow, path, "The new plan." + PLAN) == (source_id, "updated")


def test_files_of_one_name_are_told_apart_by_as_many_folders_as_needed(tmp_path) -> None:
    flow = _library(tmp_path)
    for n in "123":
        _add(flow, tmp_path / f"exp{n}" / "results" / "metrics.json", f'{{"lr": {n}}}')
    titles = {row["title"] for row in flow.graph_store.list_source_summaries()}
    assert titles == {"metrics", "results/metrics", "exp3/results/metrics"}
    assert flow.ingest_path(tmp_path / "exp3/results/metrics.json").ingest_status == "unchanged"
    _add(flow, tmp_path / "exp3" / "results" / "metrics.json", '{"lr": 4}')
    assert {row["title"] for row in flow.graph_store.list_source_summaries()} == titles


def test_two_notes_an_older_version_kept_as_one_stay_so_until_one_changes(tmp_path) -> None:
    flow = _library(tmp_path)
    one, two = tmp_path / "run1" / "log.md", tmp_path / "run2" / "log.md"
    source_id = _merged_by_an_older_version(flow, (one, "The plan."), (two, "The plan."))
    assert flow.ingest_path(one).source_id == flow.ingest_path(two).source_id == source_id
    assert _add(flow, one, "The new plan.")[1] == "created"
    assert flow.ingest_path(two).source_id == source_id
    assert _texts(flow) == ["The new plan.", "The plan."]


def test_an_older_text_under_another_name_is_not_a_rename(tmp_path) -> None:
    flow = _library(tmp_path)
    _add(flow, tmp_path / "a.md", "One.")
    source_id, _ = _add(flow, tmp_path / "a.md", "Two.")
    (tmp_path / "a.md").unlink()
    assert _add(flow, tmp_path / "b.md", "One.")[1] == "created"
    assert flow.graph_store.get_node(source_id).text == "Two."


def test_a_paper_moved_and_put_back_to_an_earlier_version(tmp_path) -> None:
    flow = _library(tmp_path)
    here = tmp_path / "inbox" / "p.pdf"
    source_id, _ = _add(flow, here, "Bags." + PLAN)
    _add(flow, here, "Bags, twice." + PLAN)
    here.unlink()
    assert _add(flow, tmp_path / "done" / "p.pdf", "Bags." + PLAN) == (source_id, "updated")
    assert _texts(flow) == ["Bags." + PLAN]


@pytest.mark.parametrize("is_there", [True, False])
def test_a_source_from_before_revisions_and_a_file_of_its_name(tmp_path, is_there) -> None:
    flow = _library(tmp_path)
    noted = tmp_path / "run1" / "log.md"
    noted.parent.mkdir()
    if is_there:
        noted.write_text("The plan.")
    node = Node(id="src:note/log", kind=NodeKind.note, title="log", text="The plan.")
    flow.graph_store.upsert_node(node.model_copy(update={"metadata": {"path": str(noted)}}))
    added = _add(flow, tmp_path / "run2" / "log.md", "Another plan.")
    assert (added[0] != "src:note/log", added[1] == "created") == (is_there, is_there)


def test_a_new_paper_where_a_moved_one_was(tmp_path) -> None:
    """Both are on disk: neither may take the other's place, whichever is added first."""
    flow = _library(tmp_path)
    download, kept = tmp_path / "downloads" / "main.pdf", tmp_path / "papers" / "smith.pdf"
    source_id, _ = _add(flow, download, "Bags seal boxes.")
    kept.parent.mkdir()
    download.rename(kept)
    assert _add(flow, download, "Belts move crates.")[1] == "created"
    assert flow.ingest_path(kept).source_id == source_id
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


def test_a_copy_read_by_an_older_extractor_gets_its_next_version(tmp_path) -> None:
    before, after = _flows_before_and_after_table_headers(tmp_path)
    one, two = _write_paper(tmp_path / "one.pdf"), _write_paper(tmp_path / "two.pdf", copy=True)
    source_id = before.ingest_path(one).source_id
    before.ingest_path(two)
    assert after.ingest_path(two).source_id == source_id
    newer = after.ingest_path(_write_paper(one, note="Second edition"))
    assert (newer.source_id, newer.ingest_status) == (source_id, "updated")


def test_a_copy_finishes_a_first_ingest_that_failed(tmp_path, monkeypatch) -> None:
    flow = _library(tmp_path)
    monkeypatch.setattr(flow, "vector_store", object())  # fails after the library was written
    first, copy = tmp_path / "x" / "p.pdf", tmp_path / "y" / "p.pdf"
    with pytest.raises(AttributeError):
        _add(flow, first, "Bags seal boxes.")
    monkeypatch.undo()
    assert flow.graph_store.source_is_incomplete("src:pdf/p")
    assert _add(flow, copy, "Bags seal boxes.") == ("src:pdf/p", "updated")
    assert flow.ingest_path(first).source_id == "src:pdf/p"
    assert not flow.graph_store.source_is_incomplete("src:pdf/p")


@pytest.mark.parametrize("ending", ["md", "pdf"])
def test_a_source_from_before_revisions_whose_folder_was_moved(tmp_path, ending) -> None:
    flow = _library(tmp_path)
    source_id, _ = _add(flow, tmp_path / "old" / f"log.{ending}", "The plan." + PLAN)
    with flow.graph_store.connect() as db:
        db.execute("DELETE FROM source_revisions")
        db.execute("UPDATE nodes SET metadata = json_remove(metadata, '$.content_sha256')")
    (tmp_path / "old").rename(tmp_path / "new")
    assert flow.ingest_path(tmp_path / "new" / f"log.{ending}").source_id == source_id
    assert len(_texts(flow)) == 1


def _without_revisions(flow: IngestFlow) -> None:
    with flow.graph_store.connect() as db:
        db.execute("DELETE FROM source_revisions")


def test_a_run_whose_drive_is_away_is_not_replaced_by_one_much_like_it(tmp_path) -> None:
    flow = _library(tmp_path)
    run = '{"model": "yolo11n", "dataset": "bags", "epochs": 100, "optimizer": "adam", "map": %s}'
    _add(flow, tmp_path / "usb" / "run1" / "metrics.json", run % 0.71)
    _without_revisions(flow)
    (tmp_path / "usb").rename(tmp_path / "away")
    assert _add(flow, tmp_path / "disk" / "metrics.json", run % 0.42)[1] == "created"
    assert len(_texts(flow)) == 2


@pytest.mark.parametrize("folder", ["dl", "x"])
def test_a_paper_from_before_revisions_is_not_replaced_by_another(tmp_path, folder) -> None:
    flow = _library(tmp_path)
    _add(flow, tmp_path / "dl" / "main.pdf", "Bags seal boxes.")
    _without_revisions(flow)
    (tmp_path / "dl" / "main.pdf").unlink()
    assert _add(flow, tmp_path / folder / "main.pdf", "Belts move crates.")[1] == "created"
    assert _texts(flow) == ["Bags seal boxes.", "Belts move crates."]


def test_many_files_of_one_name_are_added_in_no_more_looks_each(tmp_path, monkeypatch) -> None:
    flow = _library(tmp_path)
    looks: list[int] = []
    connect = flow.graph_store.connect
    monkeypatch.setattr(flow.graph_store, "connect", lambda: looks.append(1) or connect())
    costs = []
    for n in range(30):
        looks.clear()
        _add(flow, tmp_path / f"run{n}" / "m.json", '{"lr": 1}')
        costs.append(len(looks))
    assert costs[-1] <= costs[4] + 5, costs
    # Nor does one source with many versions cost a look for each.
    for n in range(30):
        _add(flow, tmp_path / "log.md", f"Day {n}.")
    looks.clear()
    _add(flow, tmp_path / "desk" / "log.md", "Another plan.")
    assert len(looks) < 40
    # Also when that one gave its name up.
    (tmp_path / "log.md").rename(tmp_path / "final.md")
    flow.ingest_path(tmp_path / "final.md")
    looks.clear()
    _add(flow, tmp_path / "log.md", "A third plan.")
    assert len(looks) < 40


_PAPERS = [
    " ".join("".join(random.Random(f"{n} {w}").choices("abcdefghij", k=7)) for w in range(20))
    for n in range(8)
]


@pytest.mark.parametrize("seed", range(40))
def test_adding_all_papers_again_finds_every_paper(tmp_path, seed) -> None:
    """In any order of writing, copying, moving and removing papers of one name, adding what is
    there once more leaves each paper in the library, and a second time changes nothing."""
    pick = random.Random(seed)
    flow = _library(tmp_path)
    files = [tmp_path / folder / "p.pdf" for folder in "xyz"]
    papers: dict[Path, int] = {}
    done: list[str] = []
    for step in range(12):
        file = pick.choice(files)
        file.parent.mkdir(exist_ok=True)
        here = [other for other in files if other.exists() and other != file]
        what = pick.choice(["write", "edit", "copy", "move", "remove"] if here else ["write"])
        done.append(f"{what} {file.parent.name}")
        if what in ("write", "edit"):
            papers[file] = papers.get(file, 0) if what == "edit" else pick.randrange(len(_PAPERS))
            file.write_bytes(make_pdf([f"{papers[file]} edition {step} {_PAPERS[papers[file]]}"]))
            done[-1] += f" paper {papers[file]}"
        else:
            old = pick.choice(here)
            done[-1] += f" with {old.parent.name}"
            if what != "remove":
                file.write_bytes(old.read_bytes())
                papers[file] = papers[old]
            if what != "copy":
                old.unlink()
                del papers[old]
        if file.exists() and pick.random() < 0.8:
            flow.ingest_path(file)
    for file in papers:
        flow.ingest_path(file)
    held = _texts(flow)
    assert set(papers.values()) <= {int(text.split()[0]) for text in held}, (done, held)
    for file in papers:
        assert flow.ingest_path(file).ingest_status == "unchanged", (done, file)
    assert _texts(flow) == held, done


def _shuffle_notes(folder: Path, seed: int, two_folders: bool, steps: int = 9) -> list[str]:
    """Write, rename and remove notes at random, adding each file that changed."""
    pick = random.Random(seed)
    flow = _library(folder)
    names = ["p/a.md", "p/b.md", "q/a.md", "q/b.md"] if two_folders else list("abcd")
    for name in ("p", "q"):
        (folder / name).mkdir()
    done: list[str] = []
    for _ in range(steps):
        here = sorted(folder.rglob("*.md"))
        what = pick.choice(["write", "write", "rename", "remove"]) if here else "write"
        file = (folder / pick.choice(names)).with_suffix(".md")
        if what == "write":
            file.write_text(pick.choice(["One.", "One.\n\n", "Two."]))
            done.append(f"{file.relative_to(folder)} = {file.read_text()!r}")
        else:
            old = pick.choice(here)
            done.append(f"{what} {old.relative_to(folder)} {file.relative_to(folder)}")
            if what == "remove":
                old.unlink()
                continue
            old.replace(file)
        flow.ingest_path(file)
        for note in folder.rglob("*.md"):
            texts = [
                flow.graph_store.get_node(row["id"]).text
                for row in flow.graph_store.list_source_summaries()
                if row["metadata"]["latest_path"] == str(note)
                or flow.graph_store.list_source_revisions(row["id"])[-1].path == str(note)
            ]
            if note.read_text().strip() not in texts:
                done.append(f"LOST {note.relative_to(folder)}: {texts}")
                return done
        sources = len(flow.graph_store.list_source_summaries())
        if sources < len(list(folder.rglob("*.md"))):
            done.append("LOST: two files in one source")
            return done
    return done


@pytest.mark.parametrize("two_folders", [False, True])
@pytest.mark.parametrize("seed", range(40))
def test_no_order_of_writing_renaming_and_removing_loses_a_note(
    tmp_path, seed, two_folders
) -> None:
    done = _shuffle_notes(tmp_path, seed, two_folders)
    assert not [step for step in done if step.startswith("LOST")], done


def test_a_file_that_changes_while_it_is_read_ends_with_its_last_text(tmp_path, monkeypatch):
    flow = IngestFlow(settings=_settings_for(tmp_path))
    path = tmp_path / "log.md"
    path.write_text("# Log\n\nFirst text.")
    extract = flow._extract

    def saved_meanwhile(source_path: Path):
        payload = extract(source_path)
        monkeypatch.setattr(flow, "_extract", extract)
        path.write_text("# Log\n\nSecond text.")
        return payload

    monkeypatch.setattr(flow, "_extract", saved_meanwhile)
    source_id = flow.ingest_path(path).source_id
    flow.ingest_path(path)  # what is noted as read must not hide a text that was not

    assert "Second text." in flow._text_of(source_id)
    assert "First text." not in flow._text_of(source_id)


def test_a_file_that_never_stops_changing_is_read_and_read_again_later(tmp_path, monkeypatch):
    flow = IngestFlow(settings=_settings_for(tmp_path))
    path = tmp_path / "log.md"
    path.write_text("# Log\n\nText 0.")
    extract = flow._extract
    reads = []

    def always_saved(source_path: Path):
        payload = extract(source_path)
        reads.append(1)
        path.write_text(f"# Log\n\nText {len(reads)}.")
        return payload

    monkeypatch.setattr(flow, "_extract", always_saved)
    source_id = flow.ingest_path(path).source_id
    monkeypatch.setattr(flow, "_extract", extract)
    flow.ingest_path(path)

    assert f"Text {len(reads)}." in flow._text_of(source_id)
