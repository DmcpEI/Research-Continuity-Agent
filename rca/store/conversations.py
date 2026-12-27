"""What was asked and answered, kept with the library (step 67a)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Sequence
from typing import Any


class UnknownConversationError(LookupError):
    """There is no such conversation, or it was deleted: a part of it cannot be kept alone."""


class DeletedConversationError(LookupError):
    """It was deleted after this copy of it was made."""


def _as_text(value: dict[str, Any]) -> str:
    # Text the browser can read again: NaN is no JSON, and half a character no UTF-8.
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


class ConversationStore:
    """One row a message, so that two windows that add to a conversation lose nothing."""

    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect
        # A library put back from a backup counts on from an earlier number, with other changes.
        self._start = uuid.uuid4().hex[:8]

    def _state(self, connection: sqlite3.Connection) -> str:
        """Another one after every change, and after every start."""
        version = connection.execute("SELECT max(version) FROM conversations").fetchone()[0]
        last = connection.execute("SELECT max(place) FROM messages").fetchone()[0]
        return f"{self._start}-{version or 0}-{last or 0}"

    def state(self) -> str:
        with self._connect() as connection:
            return self._state(connection)

    def read_all(self) -> tuple[str, str]:
        """The state, and as JSON every conversation with its messages in order.

        Put together as text: thousands of answers are not read and written again."""
        with self._connect() as connection:
            connection.execute("BEGIN")  # one look: nothing is added between the queries
            state = self._state(connection)
            messages: dict[str, list[str]] = {}
            for of, body in connection.execute(
                "SELECT conversation_id, body FROM messages ORDER BY place"
            ):
                messages.setdefault(of, []).append(body)
            found = [
                f'{{"id":{json.dumps(row["id"])},"about":{row["about"]},'
                f'"messages":[{",".join(messages[row["id"]])}]}}'
                for row in connection.execute("SELECT id, about FROM conversations ORDER BY id")
                if row["id"] in messages
            ]
        return state, f'{{"conversations":[{",".join(found)}]}}'

    def keep(
        self,
        conversation_id: str,
        *,
        about: dict[str, Any] | None = None,
        messages: Sequence[dict[str, Any]] = (),
        removed: Sequence[str] = (),
        is_whole: bool = False,
        is_old: bool = False,
    ) -> tuple[str, str]:
        """Add messages and take out removed ones; the state before and after.

        A message sent again goes to the end, so an answer brings its question along and stands
        under it, whatever another window added meanwhile. `is_whole`: with all its messages, so
        it can be a new one, or one brought back. `is_old`: a copy a browser kept, which adds what
        is missing and changes nothing else."""
        kept = [(conversation_id, message["id"], _as_text(message)) for message in messages]
        told = None if about is None else _as_text(about)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")  # the second of two windows waits for the first
            row = connection.execute(
                "SELECT is_deleted FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if row and row["is_deleted"] and is_old:
                raise DeletedConversationError(conversation_id)
            is_known = row is not None and not row["is_deleted"]
            if not is_known and (not is_whole or told is None):
                raise UnknownConversationError(conversation_id)
            before = self._state(connection)
            if told is not None and not (is_old and is_known):
                connection.execute(
                    "INSERT INTO conversations (id, about, version) VALUES (?, ?, 0) "
                    "ON CONFLICT (id) DO UPDATE SET about = excluded.about, is_deleted = 0",
                    (conversation_id, told),
                )
            connection.executemany(
                "DELETE FROM messages WHERE conversation_id = ? AND id = ?",
                [(conversation_id, message_id) for message_id in removed],
            )
            connection.executemany(
                f"INSERT OR {'IGNORE' if is_old else 'REPLACE'} INTO messages "
                "(conversation_id, id, body) VALUES (?, ?, ?)",
                kept,
            )
            self._changed(connection, conversation_id)
            return before, self._state(connection)

    def delete(self, conversation_id: str) -> tuple[str, str]:
        """Its words go; its ID stays, so that an old copy in a browser does not bring it back."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            before = self._state(connection)
            connection.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            connection.execute(
                "INSERT INTO conversations (id, about, is_deleted, version) VALUES (?, '{}', 1, 0) "
                "ON CONFLICT (id) DO UPDATE SET about = '{}', is_deleted = 1",
                (conversation_id,),
            )
            self._changed(connection, conversation_id)
            return before, self._state(connection)

    @staticmethod
    def _changed(connection: sqlite3.Connection, conversation_id: str) -> None:
        connection.execute(
            "UPDATE conversations SET version = (SELECT max(version) + 1 FROM conversations) "
            "WHERE id = ?",
            (conversation_id,),
        )
