"""The settings changed in the app, kept in the data directory (step 62).

They win over the environment, being the later choice. Only the API reads them: evals and the
command line run on the environment alone, so a run is still described by its provenance.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from rca.config.settings import Settings, parse_keep_alive

logger = logging.getLogger(__name__)


class SettingsChange(BaseModel):
    """What the Settings page can change; a field left out stays as it is.

    The defaults are not validated, so null is refused like any other wrong value.
    """

    model_config = ConfigDict(extra="forbid")

    answer_length: Literal["concise", "balanced", "detailed"] = None  # type: ignore[assignment]
    facts_check_enabled: bool = None  # type: ignore[assignment]
    llm_keep_alive: int | str = None  # type: ignore[assignment]
    enable_filesystem_tools: bool = None  # type: ignore[assignment]
    enable_downloads: bool = None  # type: ignore[assignment]

    @field_validator("llm_keep_alive", mode="before")
    @classmethod
    def _check_keep_alive(cls, value: object) -> int | str:
        return parse_keep_alive(value)


class _Saved(SettingsChange):
    """The file also holds the models, which have endpoints of their own."""

    generation_model: str = Field(default=None, min_length=1)  # type: ignore[assignment]
    openai_chat_model: str = Field(default=None, min_length=1)  # type: ignore[assignment]
    agent_model: str = Field(default=None, min_length=1)  # type: ignore[assignment]


class SettingsNotSaved(Exception):
    """The data directory could not be written, so nothing was changed."""


class SavedSettings:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.path = Path(settings.data_dir) / "settings.json"
        self._lock = threading.Lock()

    def load(self) -> None:
        """Put what was saved over the environment's values. A file or a value that cannot be
        used is skipped with a warning: a bad setting must not keep RCA from starting."""
        used = []
        for name, value in (self._read() or {}).items():
            try:
                checked = _Saved(**{name: value})
            except (ValidationError, TypeError) as exc:
                logger.warning("%s: %r is not used (%s)", self.path, name, exc)
                continue
            setattr(self.settings, name, getattr(checked, name))
            used.append(name)
        if used:
            logger.info("Settings from %s, over the environment: %s", self.path, ", ".join(used))

    def change(self, **values: Any) -> None:
        """Keep these for the next start, then use them. Not saved, not used: an error leaves both
        as they were."""
        checked = _Saved(**values).model_dump(exclude_unset=True)
        with self._lock:
            # Replaced in one step, so a crash leaves the old file or the new one.
            draft = self.path.with_suffix(".tmp")
            earlier = self._read()
            text = json.dumps((earlier or {}) | checked, indent=2) + "\n"
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if earlier is None:  # a slip in a hand edit: do not write over the rest of it
                    os.replace(self.path, self.path.with_name("settings.unreadable.json"))
                draft.write_text(text, encoding="utf-8")
                os.replace(draft, self.path)
            except OSError as exc:
                with contextlib.suppress(OSError):
                    draft.unlink(missing_ok=True)
                raise SettingsNotSaved(f"The setting could not be saved: {exc}") from exc
            for name, value in checked.items():
                setattr(self.settings, name, value)

    def _read(self) -> dict[str, Any] | None:
        """What the file holds; None when it is there and cannot be read."""
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError) as exc:
            logger.warning("%s cannot be read, so it is not used (%s)", self.path, exc)
            return None
        if not isinstance(saved, dict):
            logger.warning("%s is not a JSON object, so it is not used", self.path)
            return None
        return saved
