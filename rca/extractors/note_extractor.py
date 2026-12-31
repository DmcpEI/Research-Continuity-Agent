"""Deterministic extractor for markdown and text notes."""

from __future__ import annotations

import re
from pathlib import Path
from textwrap import shorten
from typing import Any

from rca.extractors.plain_files import read_text

HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.*)$")
# The file name of a note written in RCA, which says nothing about it.
WRITTEN_HERE = re.compile(r"note-[0-9a-f]{32}")
_TITLE_LENGTH = 80
TAG_PATTERN = re.compile(r"(?<!\w)#([a-zA-Z][a-zA-Z0-9_-]+)")


def title_of(path: Path, text: str) -> str:
    """The first heading of the first level, or else the name of the file. A note written in RCA
    has no name of its own: there it is the first line with words."""
    for line in text.splitlines():
        match = HEADING_PATTERN.match(line.strip())
        if match and len(match.group(1)) == 1 and match.group(2).strip():
            return match.group(2).strip()
    if not WRITTEN_HERE.fullmatch(path.stem):
        return path.stem
    for line in text.splitlines():
        words = line.strip(" \t#>*-_`").strip()
        if any(char.isalnum() for char in words):
            return shorten(words, _TITLE_LENGTH, placeholder="…")
    return "Untitled note"


class NoteExtractor:
    """Extract title, sections, and tags from local notes."""

    def extract(self, path: str | Path) -> dict[str, Any]:
        note_path = Path(path)
        text = read_text(note_path)
        title = title_of(note_path, text)
        sections = self._extract_sections(text)
        tags = sorted({match.group(1).lower() for match in TAG_PATTERN.finditer(text)})

        return {
            "title": title,
            "content": text.strip(),
            "sections": sections,
            "metadata": {
                "kind": "note",
                "path": str(note_path),
                "tags": tags,
                # Notes read before their weeks were known are read again when added again.
                "text_extractor": "sections-1",
            },
        }

    @staticmethod
    def _extract_sections(text: str) -> list[dict[str, Any]]:
        sections: list[dict[str, Any]] = []
        current_heading = "Introduction"
        current_lines: list[str] = []

        for line in text.splitlines():
            match = HEADING_PATTERN.match(line.strip())
            if match:
                if current_lines:
                    sections.append(
                        {"heading": current_heading, "text": "\n".join(current_lines).strip()}
                    )
                    current_lines = []
                current_heading = match.group(2).strip()
                continue
            current_lines.append(line)

        if current_lines:
            sections.append({"heading": current_heading, "text": "\n".join(current_lines).strip()})

        return [section for section in sections if section["text"]]
