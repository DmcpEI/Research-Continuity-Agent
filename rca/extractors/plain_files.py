"""Reading notes and experiment files, which can hold anything."""

from __future__ import annotations

import codecs
from pathlib import Path


class UnreadableFileError(ValueError):
    """A note or an experiment file RCA cannot make sense of; `reason` completes "NAME ..."."""

    def __init__(self, file_name: str, reason: str) -> None:
        self.reason = reason
        super().__init__(self.for_file(file_name))

    def for_file(self, file_name: str) -> str:
        """The message, naming the file as the user knows it (an upload may be stored renamed)."""
        return f"{file_name} {self.reason}."


def read_text(path: Path) -> str:
    """The text of a file saved as UTF-8, or as UTF-16 the way Windows editors mark it."""
    data = path.read_bytes()
    utf16 = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    try:
        text = data.decode("utf-16" if utf16 else "utf-8-sig")
        if "\0" in text and any(
            char.isalnum() for char in text
        ):  # UTF-16 or UTF-32 without its mark, or not text at all
            raise ValueError("NUL character")
    except ValueError as exc:
        raise UnreadableFileError(
            path.name, "is not plain text: save it as UTF-8 and add it again"
        ) from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")  # as Path.read_text did
