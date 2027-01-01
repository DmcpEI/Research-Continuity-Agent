"""Home (step 73): what was worked on last, what is open, and what happened when. Only from the
dates and statuses that were kept: nothing is said of what has none."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from rca.store.notebook import NotebookStore

MOST_RECENT = 6  # places to go on at; the app adds the ones it knows of


def as_utc(at: str | datetime | None) -> datetime | None:
    """A date as it was kept; None when it is none."""
    try:
        when = datetime.fromisoformat(at) if isinstance(at, str) else at
        if when is None:
            return None
        return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
    except (ValueError, OverflowError):  # also the year 1, in the time zone of another place
        return None


class HomeStore:
    def __init__(self, notebook: NotebookStore) -> None:
        self._notebook = notebook

    def look(self, since: datetime) -> dict[str, Any]:
        """`events` since then, the newest first; `recent`, whatever its date; `open`."""
        # Out of range in UTC: the first date there is, or the last.
        edge = datetime.min if since.year == 1 else datetime.max
        begin = as_utc(since) or edge.replace(tzinfo=UTC)
        events: list[dict[str, Any]] = []
        places: dict[str, tuple[datetime, dict[str, Any]]] = {}

        def add(at: str | None, what: str, item: dict[str, Any], **more: Any) -> None:
            when = as_utc(at)
            if when and when >= begin:
                events.append({"at": when.isoformat(), "what": what, "item": item, **more})

        def worked_on(at: str | None, item: dict[str, Any]) -> None:
            when = as_utc(at)
            if when and (item["id"] not in places or places[item["id"]][0] < when):
                places[item["id"]] = (when, item)

        with self._notebook.connect() as connection:
            connection.execute("BEGIN")  # one look at all the tables
            items = self._notebook.all_of(connection)
            by_id = {item["id"]: self._notebook.as_linked(item) for item in items}
            sources = self._sources(connection, add, worked_on)
            for item in items:
                linked = by_id[item["id"]]
                if item["kind"] == "highlight":
                    add(item["at"], "highlight", linked)
                    worked_on(item["at"], sources[item["sources"][0]])
                elif item["kind"] == "answer":
                    add(item["at"], "saved", linked)
            outlines = self._outlines(connection)
            for row in connection.execute(
                "SELECT h.*, l.name FROM happened AS h LEFT JOIN labels AS l "
                "ON l.list = h.list AND l.id = h.label ORDER BY h.id"
            ):
                kind, _, own = row["item"].partition(":")
                if kind == "section":
                    place = outlines.get(own)
                elif kind == "entry":
                    place = by_id.get(row["item"])
                else:
                    marked = by_id.get(row["item"]) if kind == "highlight" else None
                    place = sources.get(marked["sources"][0] if marked else own)
                if place is None:
                    continue
                item = place
                if row["what"] == "notes":  # also those that were emptied since
                    item = place | {"id": f"note:{place['sources'][0]}", "kind": "note"}
                worked_on(row["at"], place)
                names = ("list", "before", "label", "status", "name")
                of_status = {name: row[name] for name in names} if row["what"] == "status" else {}
                add(row["at"], row["what"], item, **of_status)
        recent = sorted(places.values(), key=lambda place: place[0], reverse=True)
        return {
            # In the order they were written down when they have the same date.
            "events": sorted(events[::-1], key=lambda event: event["at"], reverse=True),
            "recent": [{"at": at.isoformat(), "item": item} for at, item in recent[:MOST_RECENT]],
            "open": [
                {
                    "at": at.isoformat() if (at := as_utc(item["at"])) else None,
                    "item": by_id[item["id"]],
                }
                for item in items
                if item.get("status") == "open"
            ],
        }

    @staticmethod
    def _sources(
        connection: sqlite3.Connection, add: Any, worked_on: Any
    ) -> dict[str, dict[str, Any]]:
        """Every paper, note and experiment by its ID; `add` gets when each was added, and when
        the text of a note or an experiment became another one. A paper that is read again says
        the same."""
        sources: dict[str, dict[str, Any]] = {}
        texts: dict[str, str | None] = {}
        for row in connection.execute(
            "SELECT n.id, n.kind, n.title, n.created_at, r.created_at AS read_at, "
            "r.content_sha256 FROM nodes AS n LEFT JOIN source_revisions AS r "
            "ON r.source_id = n.id WHERE n.kind IN ('paper', 'note', 'experiment') "
            "ORDER BY n.id, r.revision_number"
        ):
            own = row["id"]
            if own not in sources:
                sources[own] = {
                    "id": f"source:{own}",
                    "kind": row["kind"],
                    "text": "",
                    "sources": [own],
                    "titles": [row["title"]],
                }
                at, what = row["read_at"] or row["created_at"], "added"
            elif row["content_sha256"] != texts[own] and row["kind"] != "paper":
                at, what = row["read_at"], "changed"
            else:
                continue
            add(at, what, sources[own])
            if row["kind"] == "note":
                worked_on(at, sources[own])
            texts[own] = row["content_sha256"]
        return sources

    @staticmethod
    def _outlines(connection: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        """The outline that each section is in."""
        rows = connection.execute(
            "WITH RECURSIVE within(id, top) AS (SELECT id, id FROM sections WHERE parent IS NULL "
            "UNION SELECT s.id, within.top FROM sections AS s JOIN within ON s.parent = within.id) "
            "SELECT within.id, top, title FROM within JOIN sections AS t ON t.id = top"
        )
        return {
            row["id"]: {
                "id": f"outline:{row['top']}",
                "kind": "outline",
                "text": row["title"],
                "sources": [],
                "titles": [],
            }
            for row in rows
        }
