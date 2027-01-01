"""The names the user can choose from, and change: highlight categories, reading statuses, the
statuses of questions, ideas and decisions (step 66a-3), and templates for notes (step 72d)."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Literal, get_args
from uuid import uuid4

LabelList = Literal["highlight", "reading", "question", "idea", "decision", "template"]
Colour = Literal["orange", "purple", "green", "pink", "teal", "indigo", "brown", "grey"]
Meaning = Literal["open", "done", "dropped"]
LISTS: tuple[LabelList, ...] = get_args(LabelList)
NAME_LENGTH = 40
MOST = 30  # in a list
TEXT_LENGTH = 20_000  # of a template

# What a library starts with: list, id, name, colour, meaning. The ids were in use before the names
# could be changed, so they stay.
DEFAULTS = (
    ("highlight", "important", "Important", "orange", ""),
    ("highlight", "method", "Method", "purple", ""),
    ("highlight", "result", "Result", "green", ""),
    ("highlight", "limitation", "Limitation", "pink", ""),
    ("reading", "to_read", "To read", "", ""),
    ("reading", "reading", "Reading", "", ""),
    ("reading", "read", "Read", "", ""),
    ("question", "open", "Open", "", "open"),
    ("question", "done", "Answered", "", "done"),
    ("question", "dropped", "Dropped", "", "dropped"),
    ("idea", "open", "To try", "", "open"),
    ("idea", "done", "Worked", "", "done"),
    ("idea", "dropped", "Dropped", "", "dropped"),
    ("decision", "open", "To decide", "", "open"),
    ("decision", "done", "Decided", "", "done"),
    ("decision", "dropped", "Taken back", "", "dropped"),
    ("template", "meeting", "Meeting", "", ""),
    ("template", "paper", "Paper notes", "", ""),
    ("template", "experiment", "Experiment", "", ""),
    ("template", "week", "Week", "", ""),
)
# What the templates say; the app puts the day in the place of {date}. Each begins with a line to
# fill in, which is where the app puts the caret.
_TEXTS = {
    "meeting": "# Meeting {date}\n\nWith: \n\n## Discussed\n\n- \n\n## Decided\n\n- \n\n"
    "## To do\n\n- [ ] \n",
    "paper": "# Notes on \n\nPaper: \n\n## What it claims\n\n\n## How it was shown\n\n\n"
    "## What I doubt\n\n\n## What I can use\n\n",
    "experiment": "# Experiment {date}\n\nQuestion: \n\n## Setup\n\n\n## What happened\n\n\n"
    "## What it means\n\n\n## Next\n\n",
    "week": "# Week of {date}\n\nGoal: \n\n## Done\n\n- \n\n## Stuck on\n\n- \n\n"
    "## Next week\n\n- [ ] \n",
}
# Of an entry from before they had one: then it is RCA's own, whose ids are the meanings.
ENTRY_LABEL = "coalesce(nullif(label, ''), status)"
# Control characters but the white space, and those without width or that turn the direction round;
# not the joiners, which emoji and some scripts need.
_UNSEEN = re.compile(
    "[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]"
)
_DEFAULT_NAMES = {(of, own): name for of, own, name, _, _ in DEFAULTS}


class UnknownLabelError(ValueError):
    """There is no such category or status, or it was removed."""


class LabelError(ValueError):
    """What was asked for is against the rules of a list; the message says which."""


class LabelChangedError(Exception):
    """The text of a template is not what the writer had before them."""


class LabelInUseError(Exception):
    """It cannot be removed before what has it goes somewhere."""


def add_defaults(connection: sqlite3.Connection) -> None:
    """The ones RCA comes with, for a library without them. One that was removed has its row still,
    so it does not come back. Nothing is written, and no lock taken, when all are there."""
    rows = connection.execute("SELECT list, id FROM labels").fetchall()
    present = {(row[0], row[1]) for row in rows}
    missing = [(place, row) for place, row in enumerate(DEFAULTS) if row[:2] not in present]
    if not missing:
        return  # else a transaction is open from here, and a write after a read in one cannot wait
    connection.executemany(
        "INSERT OR IGNORE INTO labels (list, id, name, colour, means, place, text) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(*row, place, _TEXTS.get(row[1], "")) for place, row in missing],
    )


def repair(connection: sqlite3.Connection) -> None:
    """An earlier version of RCA knows only its own names: it can put a removed one on a paper or a
    highlight, and change what an entry's status means without its label. A removed one that is in
    use comes back; an entry gets the first status that means what it says. No lock when all is
    well."""
    in_use = (
        "is_removed AND (list = 'highlight' AND id IN (SELECT kind FROM highlights) "
        "OR list = 'reading' AND id IN (SELECT reading_status FROM paper_work))"
    )
    if connection.execute(f"SELECT 1 FROM labels WHERE {in_use} LIMIT 1").fetchone():
        connection.execute(f"UPDATE labels SET is_removed = 0 WHERE {in_use}")
    fits = "FROM labels WHERE list = entries.kind AND means = entries.status AND NOT is_removed"
    wrong = f"kind <> 'answer' AND {ENTRY_LABEL} NOT IN (SELECT id {fits})"
    if connection.execute(f"SELECT 1 FROM entries WHERE {wrong} LIMIT 1").fetchone():
        if not connection.in_transaction:
            connection.execute("BEGIN IMMEDIATE")  # nothing of another window is between
        with unwritten(connection):
            connection.execute(
                "UPDATE entries SET label = "
                f"coalesce((SELECT id {fits} ORDER BY place, rowid LIMIT 1), '') WHERE {wrong}"
            )


@contextmanager
def unwritten(connection: sqlite3.Connection) -> Iterator[None]:
    """Statuses that change in here were not changed by the user: no date is kept of it."""
    last = connection.execute("SELECT coalesce(max(id), 0) FROM happened").fetchone()[0]
    yield
    connection.execute("DELETE FROM happened WHERE id > ?", (last,))


def own_name(of: str, label_id: str, name: str | None) -> str | None:
    """The name when it is the user's: None for one that RCA came with and nobody renamed."""
    return None if name in (None, _DEFAULT_NAMES.get((of, label_id))) else name


def _folded(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name)
    # From 200 on they are accents; those below make another letter, as the one of Japanese "ga".
    return "".join(c for c in plain if unicodedata.combining(c) < 200).casefold()


def _clean(name: str) -> str:
    name = " ".join(_UNSEEN.sub("", name).split())
    if all(unicodedata.category(c)[0] in "CZ" for c in name):  # nothing that can be seen
        raise LabelError("Give it a name.")
    if len(name) > NAME_LENGTH:
        raise LabelError(f"A name has at most {NAME_LENGTH} characters.")
    return name


def rows_of(connection: sqlite3.Connection, of: str) -> list[sqlite3.Row]:
    """A list as it is now, in the user's order."""
    return connection.execute(
        "SELECT * FROM labels WHERE list = ? AND NOT is_removed ORDER BY place, rowid", (of,)
    ).fetchall()


def check(connection: sqlite3.Connection, of: str, label_id: str) -> sqlite3.Row:
    """The label, inside the transaction that puts it on something."""
    for row in rows_of(connection, of):
        if row["id"] == label_id:
            return row
    what = {"highlight": "category", "reading": "reading status", "template": "template"}.get(
        of, "status"
    )
    raise UnknownLabelError(f"This {what} was removed. Choose another one.")


def status_of(connection: sqlite3.Connection, kind: str, wanted: str, means: str) -> sqlite3.Row:
    """The status `wanted` of a kind of entry; else the first with this meaning, of which there is
    always one: RCA's own can be gone, and another kind of entry has other ones."""
    rows = rows_of(connection, kind)
    found = [row for row in rows if row["id"] == wanted] or [
        row for row in rows if row["means"] == means
    ]
    if not found:
        raise UnknownLabelError("This status was removed. Choose another one.")
    return found[0]


class LabelStore:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    @staticmethod
    def _used(connection: sqlite3.Connection, of: str) -> dict[str, int]:
        """How many things have each."""
        if of == "highlight":
            rows = connection.execute("SELECT kind, count(*) FROM highlights GROUP BY 1")
        elif of == "reading":
            rows = connection.execute("SELECT reading_status, count(*) FROM paper_work GROUP BY 1")
        else:
            rows = connection.execute(
                f"SELECT {ENTRY_LABEL}, count(*) FROM entries WHERE kind = ? GROUP BY 1", (of,)
            )
        return dict(map(tuple, rows))

    def all(self) -> dict[str, list[dict[str, Any]]]:
        with self._connect() as connection:
            connection.execute("BEGIN")
            return {of: self._shown(connection, of) for of in LISTS}

    def _shown(self, connection: sqlite3.Connection, of: str) -> list[dict[str, Any]]:
        used = self._used(connection, of)
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "used": used.get(row["id"], 0),
                **({"colour": row["colour"]} if of == "highlight" else {}),
                **({"means": row["means"]} if row["means"] else {}),
                **({"text": row["text"]} if of == "template" else {}),
            }
            for row in rows_of(connection, of)
        ]

    @staticmethod
    def _check_name(rows: list[sqlite3.Row], name: str, own: str | None = None) -> None:
        for row in rows:
            if row["id"] != own and _folded(row["name"]) == _folded(name):
                raise LabelError(f"There is one with the name “{row['name']}” already.")

    @staticmethod
    def _check_text(of: str, text: str) -> None:
        if text and of != "template":
            raise LabelError("Only a template has a text.")
        if len(text) > TEXT_LENGTH:
            raise LabelError(f"A template has at most {TEXT_LENGTH:,} characters.")

    def add(
        self, of: LabelList, name: str, colour: str = "", means: str = "", text: str = ""
    ) -> str:
        """A new one, at the end of its list, and its id."""
        name = _clean(name)
        if (of == "highlight") != bool(colour):
            raise LabelError("A highlight category has a colour, a status has none.")
        if (of in ("question", "idea", "decision")) != bool(means):
            raise LabelError("Choose whether it counts as open, done or dropped.")
        self._check_text(of, text)
        own = uuid4().hex
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = rows_of(connection, of)
            self._check_name(rows, name)
            if len(rows) >= MOST:
                raise LabelError(f"A list has at most {MOST}.")
            place = rows[-1]["place"] + 1 if rows else 0
            connection.execute(
                "INSERT INTO labels (list, id, name, colour, means, place, text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (of, own, name, colour, means, place, text),
            )
        return own

    def change(
        self,
        of: LabelList,
        label_id: str,
        *,
        name: str | None = None,
        colour: str | None = None,
        place: int | None = None,
        text: str | None = None,
        text_before: str | None = None,
    ) -> None:
        """Its name, its colour, its place in the list, from 0, or the text of a template, which
        replaces no other text than `text_before`."""
        self._check_text(of, text or "")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = check(connection, of, label_id)["text"]
            if text is not None and text_before is not None and now not in (text_before, text):
                raise LabelChangedError(label_id)
            rows = rows_of(connection, of)
            if name is not None:
                name = _clean(name)
                self._check_name(rows, name, label_id)
                connection.execute(
                    "UPDATE labels SET name = ? WHERE list = ? AND id = ?", (name, of, label_id)
                )
            if colour is not None:
                if of != "highlight":
                    raise LabelError("A status has no colour.")
                connection.execute(
                    "UPDATE labels SET colour = ? WHERE list = ? AND id = ?", (colour, of, label_id)
                )
            if text is not None:
                connection.execute(
                    "UPDATE labels SET text = ? WHERE list = ? AND id = ?", (text, of, label_id)
                )
            if place is not None:
                order = [row["id"] for row in rows if row["id"] != label_id]
                order.insert(place, label_id)
                connection.executemany(
                    "UPDATE labels SET place = ? WHERE list = ? AND id = ?",
                    [(number, of, own) for number, own in enumerate(order)],
                )

    def remove(self, of: LabelList, label_id: str, to: str | None = None) -> None:
        """Removes it; what has it gets `to` ("" for a paper without a status). Fine when it is
        gone already. LabelInUseError when something has it and there is no `to`."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = {row["id"]: row for row in rows_of(connection, of)}
            row = rows.pop(label_id, None)
            if row is None:
                return
            if of == "highlight" and not rows:
                raise LabelError("One category has to stay. You can give it another name.")
            if row["means"] and all(other["means"] != row["means"] for other in rows.values()):
                raise LabelError(
                    f"It is the only one that counts as {row['means']}. You can give it another "
                    "name, or add another one first."
                )
            used = self._used(connection, of).get(label_id, 0)
            if used and to is None:
                raise LabelInUseError(used)
            if used and not (to == "" and of == "reading"):
                if to not in rows:
                    raise UnknownLabelError("What you chose instead was removed. Choose again.")
            if used and of == "highlight":
                connection.execute("UPDATE highlights SET kind = ? WHERE kind = ?", (to, label_id))
            elif used and of == "reading":
                with unwritten(connection):
                    connection.execute(
                        "UPDATE paper_work SET reading_status = ? WHERE reading_status = ?",
                        (to, label_id),
                    )
            elif used:
                with unwritten(connection):
                    connection.execute(
                        "UPDATE entries SET label = ?, status = ? "
                        f"WHERE kind = ? AND {ENTRY_LABEL} = ?",
                        (to, rows[to]["means"], of, label_id),
                    )
            connection.execute(
                "UPDATE labels SET is_removed = 1 WHERE list = ? AND id = ?", (of, label_id)
            )
