"""Outlines: what the user keeps, in the order of the text it is for (step 72c). An outline is a
tree of sections, itself the first one; in each stand things of the notebook, papers and
experiments. Nothing is copied: a thing in two sections is one thing."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from rca.store.notebook import (
    EntryChangedError,
    NotebookStore,
    UnknownItemError,
    as_json,
    one_line,
    whole,
)

LEVELS = 4  # under the outline: neither LaTeX nor Markdown has more that anyone numbers


class UnknownSectionError(LookupError):
    """There is no such section, or it was removed."""


class OutlineStore:
    def __init__(self, notebook: NotebookStore) -> None:
        self._notebook = notebook
        self._connect = notebook.connect

    @staticmethod
    def _sections(connection: sqlite3.Connection, of: str | None = None) -> list[dict[str, Any]]:
        """All sections in the order of the text, each after the one it is in; `of`: only this one
        and those in it."""
        below: dict[str | None, list[sqlite3.Row]] = {}
        for row in connection.execute("SELECT * FROM sections ORDER BY place, rowid"):
            below.setdefault(row["parent"], []).append(row)
        if of is None:
            first = below.get(None, [])[::-1]  # the newest outline first
        else:
            first = [row for rows in below.values() for row in rows if row["id"] == of]
            if not first:
                raise UnknownSectionError(of)
        found: list[dict[str, Any]] = []

        def add(row: sqlite3.Row, depth: int) -> None:
            names = ("id", "parent", "title", "text")
            found.append({name: row[name] for name in names} | {"depth": depth})
            for under in below.get(row["id"], []):
                add(under, depth + 1)

        for row in first:
            add(row, 0)
        return found

    def outlines(self) -> list[dict[str, Any]]:
        """Every outline with its sections, how much stands in each, and when something was put
        there last."""
        with self._connect() as connection:
            connection.execute("BEGIN")
            counts = {
                row["section"]: row
                for row in connection.execute(
                    "SELECT section, count(*) AS count, max(created_at) AS used_at FROM placed "
                    "GROUP BY section"
                )
            }
            found: list[dict[str, Any]] = []
            for section in self._sections(connection):
                if section["depth"] == 0:
                    found.append({"id": section["id"], "title": section["title"], "sections": []})
                row = counts.get(section["id"])
                found[-1]["sections"].append(
                    {name: section[name] for name in ("id", "title", "depth")}
                    | {
                        "count": row["count"] if row else 0,
                        "used_at": row["used_at"] if row else None,
                    }
                )
        return found

    def outline(self, own: str) -> dict[str, Any]:
        """One outline, or one section with those in it: what each is to say, and what stands in it
        as it is now."""
        with self._connect() as connection:
            connection.execute("BEGIN")
            sections = self._sections(connection, own)
            for section in sections:
                section["items"] = []
            by_id = {section["id"]: section["items"] for section in sections}
            rows = [
                row
                for row in connection.execute("SELECT * FROM placed ORDER BY place, rowid")
                if row["section"] in by_id
            ]
            if rows:  # else nothing of the notebook is read
                items = {item["id"]: item for item in self._notebook.all_of(connection)}
                for row in rows:
                    by_id[row["section"]].append(
                        self._notebook.linked_or_last(connection, row, items)
                    )
        return {"id": own, "title": sections[0]["title"], "sections": sections}

    def add(
        self,
        title: str,
        parent: str | None = None,
        *,
        own: str | None = None,
        before: str | None = None,
        sections: Sequence[tuple[str, int]] = (),
    ) -> str:
        """A new outline, or a new section in `parent`, and its ID. `sections`: those to make in it,
        each with how deep, from 1. `own`: an ID chosen by who sends it; sent again, it is the same
        one."""
        own = (own or uuid4().hex).lower()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM sections WHERE id = ?", (own,)).fetchone():
                return own
            depth = 0 if parent is None else self._depth(connection, parent) + 1
            self._refuse_too_deep(depth)
            self._insert(connection, own, parent, title)
            if parent is not None and before is not None:
                self._order(connection, parent, own, before)
            within = [own]  # the section last made at each depth
            for name, wanted in sections:
                at = max(1, min(wanted, len(within), LEVELS - depth))  # none is skipped
                self._refuse_too_deep(depth + at)
                made = uuid4().hex
                self._insert(connection, made, within[at - 1], name)
                within[at:] = [made]
        return own

    @staticmethod
    def _refuse_too_deep(depth: int) -> None:
        if depth > LEVELS:
            raise ValueError(f"An outline goes {LEVELS} levels deep at most.")

    @staticmethod
    def _insert(connection: sqlite3.Connection, own: str, parent: str | None, title: str) -> None:
        connection.execute(
            "INSERT INTO sections (id, parent, title, place, created_at) VALUES (?1, ?2, ?3, "
            "(SELECT coalesce(max(place), -1) + 1 FROM sections WHERE parent IS ?2), ?4)",
            (own, parent, one_line(title), datetime.now(UTC).isoformat()),
        )

    @staticmethod
    def _depth(connection: sqlite3.Connection, own: str) -> int:
        """How many it is in: none for an outline."""
        row = connection.execute(
            "WITH RECURSIVE up(id, parent) AS (SELECT id, parent FROM sections WHERE id = ? "
            "UNION SELECT s.id, s.parent FROM sections AS s JOIN up ON s.id = up.parent) "
            "SELECT count(*) FROM up",
            (own,),
        ).fetchone()
        if row[0] == 0:
            raise UnknownSectionError(own)
        return row[0] - 1

    @staticmethod
    def _order(connection: sqlite3.Connection, parent: str, own: str, before: str | None) -> None:
        rows = connection.execute(
            "SELECT id FROM sections WHERE parent = ? ORDER BY place, rowid", (parent,)
        )
        order = moved([row["id"] for row in rows], [own], before)
        connection.executemany("UPDATE sections SET place = ? WHERE id = ?", list(enumerate(order)))

    def change(
        self,
        own: str,
        *,
        title: str | None = None,
        text: str | None = None,
        text_before: str | None = None,
    ) -> None:
        """Another title, or another text of what it is to say. `text_before`: the text that was
        read; another one than that is not written over."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT text FROM sections WHERE id = ?", (own,)).fetchone()
            if row is None:
                raise UnknownSectionError(own)
            if title is not None:
                connection.execute(
                    "UPDATE sections SET title = ? WHERE id = ?", (one_line(title), own)
                )
            if text is None or whole(text) == row["text"]:
                return  # also when it is sent again after a reply that was lost
            if text_before is not None and whole(text_before) != row["text"]:
                raise EntryChangedError(own)
            connection.execute("UPDATE sections SET text = ? WHERE id = ?", (whole(text), own))

    def move(self, own: str, parent: str, before: str | None = None) -> None:
        """Into `parent`, before that one of its sections; else as its last."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._depth(connection, own) == 0:
                raise ValueError("An outline cannot be put in another one.")
            depth = self._depth(connection, parent) + 1
            within = self._sections(connection, own)
            if parent in {section["id"] for section in within}:
                raise ValueError("A section cannot be put in itself.")
            self._refuse_too_deep(depth + max(section["depth"] for section in within))
            connection.execute("UPDATE sections SET parent = ? WHERE id = ?", (parent, own))
            self._order(connection, parent, own, before)

    def remove(self, own: str) -> None:
        """With the sections in it. What stands in them stays where it is kept."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                within = self._sections(connection, own)
            except UnknownSectionError:
                return  # two windows can remove the same one
            connection.executemany(
                "DELETE FROM sections WHERE id = ?",
                # The deepest first: what was done in each goes to the one that it is in.
                [(section["id"],) for section in reversed(within)],
            )

    def place(
        self,
        items: Sequence[str],
        *,
        into: str | None = None,
        out_of: str | None = None,
        before: str | None = None,
    ) -> None:
        """Puts these in a section, takes them out of one, or both: a move, also within one.
        `before`: the item they come before; else they come last. Only what stands in `out_of` is
        moved: another window can have taken it out, or this be sent twice."""
        items = list(dict.fromkeys(items))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for section in (into, out_of):
                if section is not None:
                    self._depth(connection, section)  # refuses one that is gone
            query = "SELECT item, seen FROM placed WHERE section = ? ORDER BY place, rowid"
            stood = dict(connection.execute(query, (out_of,)).fetchall())
            if out_of is not None:
                items = [item for item in items if item in stood]
                connection.executemany(
                    "DELETE FROM placed WHERE section = ? AND item = ?",
                    [(out_of, item) for item in items] if out_of != into else [],
                )
            if into is None or not items:
                return
            there = [row["item"] for row in connection.execute(query, (into,))]
            new = [item for item in items if item not in there]
            if out_of is None:
                if not new:
                    return  # it is there, and stays where it was put
                items = new
                stood = self._seen(connection, new)
            now = datetime.now(UTC).isoformat()
            connection.executemany(
                "INSERT INTO placed (section, item, seen, place, created_at) "
                "VALUES (?, ?, ?, 0, ?)",
                [(into, item, stood[item], now) for item in new],
            )
            connection.executemany(
                "UPDATE placed SET place = ? WHERE section = ? AND item = ?",
                [(at, into, item) for at, item in enumerate(moved(there, items, before))],
            )

    def _seen(self, connection: sqlite3.Connection, items: Sequence[str]) -> dict[str, str]:
        by_id = {item["id"]: item for item in self._notebook.all_of(connection)}
        seen = {}
        for item in items:
            linked = self._notebook.linked(connection, item, by_id)
            if linked is None:
                raise UnknownItemError(item)
            seen[item] = as_json(linked)
        return seen


def moved(there: Sequence[str], items: Sequence[str], before: str | None) -> list[str]:
    """`there` with these before that one, or last when that one is not there."""
    at = there.index(before) if before in there else len(there)
    first = [one for one in there[:at] if one not in items]
    return [*first, *items, *(one for one in there[at:] if one not in items)]
