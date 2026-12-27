"""What was asked and answered, kept with the library (step 67a)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Sequence
from itertools import pairwise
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

        An answer brings its question along, and both go to the end, so it stands under it whatever
        another window added meanwhile; any other message sent again keeps its place. `is_whole`: with all its messages, so
        it can be a new one, or one brought back. `is_old`: a copy a browser kept, which adds what
        is missing and changes nothing else. A name the user gave it stays when `about` has none:
        a window that has not read it yet would put the old one back with its next question."""
        turns = [message for message in messages if message["role"] != "system"]
        moved = {
            message["id"]
            for question, answer in pairwise(turns)
            if (question["role"], answer["role"]) == ("user", "assistant")
            for message in (question, answer)
        }
        told = None if about is None else _as_text(about)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")  # the second of two windows waits for the first
            row = connection.execute(
                "SELECT is_deleted, json_extract(about, '$.name') AS name "
                "FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if row and row["is_deleted"] and is_old:
                raise DeletedConversationError(conversation_id)
            is_known = row is not None and not row["is_deleted"]
            if not is_known and (not is_whole or told is None):
                raise UnknownConversationError(conversation_id)
            before = self._state(connection)
            if is_known and row["name"] and about is not None and "name" not in about:
                told = _as_text({**about, "name": row["name"]})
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
            for message in messages:
                is_moved = message["id"] in moved and not is_old
                connection.execute(
                    f"INSERT OR {'REPLACE' if is_moved else 'IGNORE'} INTO messages "
                    "(conversation_id, id, body) VALUES (?, ?, ?)",
                    (conversation_id, message["id"], _as_text(message)),
                )
            self._changed(connection, conversation_id)
            return before, self._state(connection)

    def delete(
        self, conversation_id: str, seen: Sequence[str] | None = None, key: str | None = None
    ) -> tuple[str, str]:
        """Its words go; its ID stays, so that an old copy in a browser does not bring it back.

        `seen`: only these messages. What another window asked since then was not deleted by
        anyone, so with such a message the conversation stays. `key`: of this deletion, which is
        carried out once: a page that closes never hears that it was, and sends it again."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            before = self._state(connection)
            row = connection.execute(
                "SELECT deletion FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if key is not None and row and row["deletion"] == key:
                return before, before
            there = connection.execute(
                "SELECT id, json_extract(body, '$.role') AS role FROM messages "
                "WHERE conversation_id = ? ORDER BY place",
                (conversation_id,),
            ).fetchall()
            gone = {row["id"] for row in there}
            if seen is not None:
                gone &= set(seen)
                turns = [row for row in there if row["role"] != "system"]
                for question, answer in pairwise(turns):  # an answer not seen keeps its question
                    if answer["role"] == "assistant" and answer["id"] not in gone:
                        gone.discard(question["id"])
            connection.executemany(
                "DELETE FROM messages WHERE conversation_id = ? AND id = ?",
                [(conversation_id, message_id) for message_id in gone],
            )
            if len(gone) == len(there):
                connection.execute(
                    "INSERT INTO conversations (id, about, is_deleted, version) "
                    "VALUES (?, '{}', 1, 0) "
                    "ON CONFLICT (id) DO UPDATE SET about = '{}', is_deleted = 1",
                    (conversation_id,),
                )
            elif gone:
                self._retitle(connection, conversation_id)
            connection.execute(
                "UPDATE conversations SET deletion = ? WHERE id = ?", (key, conversation_id)
            )
            self._changed(connection, conversation_id)
            return before, self._state(connection)

    @staticmethod
    def _retitle(connection: sqlite3.Connection, conversation_id: str) -> None:
        """After the first question left: the title was one that was deleted. As the app does it
        (titleFromQuestion in useConversations.ts)."""
        question = connection.execute(
            "SELECT json_extract(body, '$.content') FROM messages "
            "WHERE conversation_id = ? AND json_extract(body, '$.role') = 'user' ORDER BY place",
            (conversation_id,),
        ).fetchone()
        title = " ".join(question[0].split()).rstrip(".!?") if question else ""
        connection.execute(
            "UPDATE conversations SET about = json_set(about, '$.title', ?) WHERE id = ?",
            (title[:56] + "..." * (len(title) > 56) or "Conversation", conversation_id),
        )

    @staticmethod
    def _changed(connection: sqlite3.Connection, conversation_id: str) -> None:
        connection.execute(
            "UPDATE conversations SET version = (SELECT max(version) + 1 FROM conversations) "
            "WHERE id = ?",
            (conversation_id,),
        )
