from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from rca.contracts.ids import (
    ChunkID,
    SourceID,
    is_chunk_id,
    is_source_id,
    make_chunk_id,
    make_source_id,
)


class IdentifierEnvelope(BaseModel):
    source_id: SourceID
    chunk_id: ChunkID


def test_identifier_helpers_create_valid_values() -> None:
    source_id = make_source_id("note", "Demo Note")
    chunk_id = make_chunk_id(source_id, 0)

    model = IdentifierEnvelope(source_id=source_id, chunk_id=chunk_id)

    assert model.source_id == "src:note/demo-note"
    assert model.chunk_id == "chk:note/demo-note:0000"


def test_identifier_model_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        IdentifierEnvelope(source_id="bad-id", chunk_id="also-bad")


def test_make_source_id_keeps_every_name_that_fits_unchanged() -> None:
    name = "a" * 124  # "pdf/" + 124 characters is the longest ID the pattern allows

    assert make_source_id("pdf", name) == f"src:pdf/{name}"


def test_make_source_id_shortens_a_long_name_to_a_valid_stable_unique_id() -> None:
    long_title = "Learning " + "very long title words " * 10
    other = long_title + " part two"

    source_id = make_source_id("pdf", long_title)

    assert is_source_id(source_id)
    assert is_chunk_id(make_chunk_id(source_id, 9999))
    assert source_id.startswith("src:pdf/learning-very-long-title-words")
    assert make_source_id("pdf", long_title) == source_id
    assert make_source_id("pdf", other) != source_id
    assert is_source_id(make_source_id("", "x" * 300))
