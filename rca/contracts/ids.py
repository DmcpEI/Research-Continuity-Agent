"""Stable identifier rules shared across the system."""

from __future__ import annotations

import hashlib
import re
from typing import Annotated

from pydantic import StringConstraints

SOURCE_ID_PATTERN = r"^src:[a-z0-9][a-z0-9._/-]{2,127}$"
CHUNK_ID_PATTERN = r"^chk:[a-z0-9][a-z0-9._/-]{2,127}:[0-9]{4}$"
NODE_ID_PATTERN = r"^(?:src|chk):[a-z0-9][a-z0-9._/-]{2,127}(?::[0-9]{4})?$"

SourceID = Annotated[str, StringConstraints(pattern=SOURCE_ID_PATTERN)]
ChunkID = Annotated[str, StringConstraints(pattern=CHUNK_ID_PATTERN)]
NodeID = Annotated[str, StringConstraints(pattern=NODE_ID_PATTERN)]

_INVALID_IDENTIFIER_CHARS = re.compile(r"[^a-z0-9._/-]+")
_DUPLICATE_SEPARATORS = re.compile(r"[./_-]{2,}")


def normalize_identifier(value: str) -> str:
    """Convert human input into a lower-case identifier fragment."""

    normalized = value.strip().lower()
    normalized = normalized.replace(" ", "-")
    normalized = _INVALID_IDENTIFIER_CHARS.sub("-", normalized)
    normalized = _DUPLICATE_SEPARATORS.sub("-", normalized)
    return normalized.strip("./_-")


_MAX_ID_BODY = 128  # characters after "src:" that SOURCE_ID_PATTERN allows


def make_source_id(namespace: str, name: str) -> str:
    """Build a stable source ID from a namespace and local name.

    A name too long for the ID (a file named after a long paper title) keeps its start and
    gets a short hash of the whole name, so it stays unique and the same on every ingest. Names
    that fit are unchanged, so existing IDs do not move.
    """

    namespace_part = normalize_identifier(namespace)
    name_part = normalize_identifier(name)
    prefix = f"{namespace_part}/" if namespace_part else ""
    room = _MAX_ID_BODY - len(prefix)
    if len(name_part) > room:
        digest = hashlib.sha256(name_part.encode("utf-8")).hexdigest()[:8]
        name_part = f"{name_part[: room - 9].rstrip('./_-')}-{digest}"
    return f"src:{prefix}{name_part}"


def make_chunk_id(source_id: str, index: int) -> str:
    """Derive a chunk ID from a source ID and zero-based chunk index."""

    if not is_source_id(source_id):
        raise ValueError(f"Invalid source ID: {source_id}")
    if index < 0:
        raise ValueError("Chunk index must be non-negative.")
    return f"chk:{source_id[4:]}:{index:04d}"


def is_source_id(value: str) -> bool:
    """Return whether the value matches the source ID contract."""

    return re.fullmatch(SOURCE_ID_PATTERN, value) is not None


def is_chunk_id(value: str) -> bool:
    """Return whether the value matches the chunk ID contract."""

    return re.fullmatch(CHUNK_ID_PATTERN, value) is not None


# No whitespace or brackets inside: IDs hold neither, so an unclosed "[[src:" swallows no
# prose and each scan stops at the next marker (linear time).
_CITATION_MARKER = re.compile(r"\[\[((?:src|chk):[^[\]\s]+)\]\]", re.IGNORECASE)


def canonical_citation_markers(text: str) -> str:
    """Lower-case the ID in every [[src:...]] or [[chk:...]] marker of a model's reply.

    IDs are lower case by construction (NODE_ID_PATTERN), but models copy capitals from a
    paper's title into its ID ("3D_Priors"), and an ID that differs only in case matches nothing.
    """
    return _CITATION_MARKER.sub(lambda match: f"[[{match.group(1).lower()}]]", text)
