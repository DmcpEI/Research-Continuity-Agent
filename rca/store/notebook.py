"""What the user keeps, from everywhere in one list: highlights, notes and saved answers (72a),
and questions, ideas and decisions with what they rest on (72b)."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal
from uuid import uuid4

from rca.retrieval.own_notes import source_of
from rca.store.labels import ENTRY_LABEL, own_name, status_of

EntryKind = Literal["question", "idea", "decision"]
Status = Literal["open", "done", "dropped"]
# Also the open questions that something added since may answer.
StatusFilter = Literal["open", "done", "dropped", "offered"]
# "entry" is all of the last three.
Kind = Literal["highlight", "note", "answer", "entry", "question", "idea", "decision"]

# "[[1]]", "[[chk:pdf/a:0001]]" and "[src:pdf/a]" in an answer point at passages; nobody reads them.
_MARKER = re.compile(r"\s*(?:\[\[[^\[\]]*\]\]|\[(?:src|chk):[^\[\]\s]+\])")
_CUTS = ("- ", "-\n", "-\r", "\u00ad", "\u2010")
_CUT_WORD = re.compile(r"(?<=\w)[-\u00ad\u2010]\s+(?=\w)")
# Accents, and the hyphen that is only seen where a line ends.
_UNSEEN = re.compile("[\u0300-\u036f\u00ad]")
_TAG_LENGTH = 60
_SEEN_LENGTH = 1000  # of what a link points at


class UnknownItemError(LookupError):
    """There is no such thing in the notebook, or it was removed."""


class EntryChangedError(Exception):
    """Its words were changed since they were read: saving now would lose those."""


def folded(text: str) -> str:
    """Without accents and capitals: "Decisão" is found by "decisao"."""
    if not text.isascii():
        text = _UNSEEN.sub("", unicodedata.normalize("NFKD", text)).replace("\u2010", "-")
    return text.casefold()


# Most of a search is this, and the texts are the same from one letter typed to the next. A
# note file has one for each of its passages; with more than fit, each search starts over.
@lru_cache(maxsize=200_000)
def _searched(text: str) -> str:
    """A text as it is searched, also with the words whole that a PDF cuts at the end of a line."""
    if any(cut in text for cut in _CUTS):
        text = f"{text}\n{_CUT_WORD.sub('', text)}"  # "manipu- lation"
    return folded(text)


def whole(text: str) -> str:
    """Half an emoji, where a passage was cut, could be kept but the list not be sent."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def one_line(text: str) -> str:
    line = " ".join(whole(text).split())
    if not line:
        raise ValueError("Say in a few words what it is.")
    return line


def as_json(value: object) -> str:
    return whole(json.dumps(value, allow_nan=False, ensure_ascii=False))


def _words_asked_about(question: dict[str, Any] | None) -> str:
    """The words of a paper that were selected for a question such as "Why?"."""
    about = (question or {}).get("about")
    text = about.get("text") if isinstance(about, dict) else None
    return whole(text) if isinstance(text, str) else ""


def _sources_of(citations: object) -> list[dict[str, str]]:
    """The sources an answer cites. The app kept them, so anything may be in the list."""
    found = {}
    for citation in citations if isinstance(citations, list) else []:
        source_id = citation.get("source_id") if isinstance(citation, dict) else None
        # An entry it cites is no source: it is in the notebook itself.
        if isinstance(source_id, str) and re.match(r"(?:src|chk):(?!entry/).", source_id):
            source = source_of(source_id)
            found[source] = str(citation.get("title") or source)
    return [{"id": source_id, "title": title} for source_id, title in found.items()]


class NotebookStore:
    """One list over the tables where each kind is kept. Nothing is copied but saved answers."""

    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self.connect = connect

    # ponytail: everything is read for each search, 10,000 entries in about 60 ms; an FTS5 index
    # kept by triggers when a library has several times that.
    def all_of(self, connection: sqlite3.Connection) -> list[dict[str, Any]]:
        """Everything that is kept, newest first, each with the text it is searched by."""
        titles: dict[str, str] = {}
        items: list[dict[str, Any]] = []

        def add(item_id: str, kind: str, at: str | None, sources: list[str], **more: Any) -> None:
            items.append({"id": item_id, "kind": kind, "at": at, "sources": sources, **more})

        for row in connection.execute(
            "SELECT h.id, h.source_id, h.kind, h.note, h.text, h.first_page, h.created_at, n.title "
            "FROM highlights AS h JOIN nodes AS n ON n.id = h.source_id"
        ):
            titles[row["source_id"]] = row["title"]
            add(
                f"highlight:{row['id']}",
                "highlight",
                row["created_at"],
                [row["source_id"]],
                highlight_kind=row["kind"],
                text=row["text"],
                note=row["note"],
                page=row["first_page"],
            )
        for row in connection.execute(
            "SELECT w.source_id, w.notes, w.notes_at, n.title FROM paper_work AS w "
            "JOIN nodes AS n ON n.id = w.source_id "
            "WHERE trim(w.notes, char(9, 10, 11, 12, 13, 32)) <> ''"
        ):
            titles[row["source_id"]] = row["title"]
            add(
                f"note:{row['source_id']}",
                "note",
                row["notes_at"],
                [row["source_id"]],
                text=row["notes"],
            )
        passages: dict[str, list[str]] = {}
        for row in connection.execute(
            "SELECT e.source, c.text FROM nodes AS n JOIN edges AS e ON e.source = n.id "
            "JOIN nodes AS c ON c.id = e.target "
            "WHERE n.kind = 'note' AND e.kind = 'contains' ORDER BY c.id"
        ):
            passages.setdefault(row["source"], []).append(row["text"] or "")
        for row in connection.execute(
            "SELECT n.id, n.title, coalesce((SELECT max(r.created_at) FROM source_revisions AS r "
            "WHERE r.source_id = n.id), n.created_at) AS at FROM nodes AS n WHERE n.kind = 'note'"
        ):
            titles[row["id"]] = row["title"]
            add(
                f"file:{row['id']}",
                "note",
                row["at"],
                [row["id"]],
                passages=passages.get(row["id"]) or [""],
            )
        for row in connection.execute(
            "SELECT id, title, about, text, sources, created_at FROM entries WHERE kind = 'answer'"
        ):
            sources = json.loads(row["sources"])
            for source in sources:
                titles.setdefault(source["id"], source["title"])
            add(
                f"answer:{row['id']}",
                "answer",
                row["created_at"],
                [source["id"] for source in sources],
                question=row["title"],
                about=row["about"],
                text=row["text"],
            )
        for row in connection.execute(
            "SELECT e.id, e.kind, e.title, e.text, e.status, e.created_at, e.updated_at, "
            f"{ENTRY_LABEL} AS own_label, l.name FROM entries AS e LEFT JOIN labels AS l "
            f"ON l.list = e.kind AND l.id = {ENTRY_LABEL} WHERE e.kind <> 'answer'"
        ):
            add(
                f"entry:{row['id']}",
                row["kind"],
                row["created_at"],
                [],
                title=row["title"],
                text=row["text"],
                status=row["status"],
                label=row["own_label"],
                status_name=own_name(row["kind"], row["own_label"], row["name"]),
                updated_at=row["updated_at"],
            )
        links = connection.execute("SELECT entry, item FROM links ORDER BY rowid")
        rests_on: dict[str, list[str]] = {}
        for entry, item_id in links:
            rests_on.setdefault(f"entry:{entry}", []).append(item_id)
        self._add_sources(items, rests_on)
        # The title a source has now, also for what was saved when it had another.
        cited = json.dumps(list({source for item in items for source in item["sources"]}))
        titles |= dict(
            connection.execute(
                "SELECT id, title FROM nodes WHERE id IN (SELECT value FROM json_each(?))", (cited,)
            ).fetchall()
        )
        tags: dict[str, list[str]] = {}
        for item_id, tag in connection.execute("SELECT item, tag FROM tags ORDER BY key"):
            tags.setdefault(item_id, []).append(tag)
        for item in items:
            item["tags"] = tags.get(item["id"], [])
            # A paper that is linked can be gone; one that an answer cites has its title kept.
            item["sources"] = [source for source in item["sources"] if source in titles]
            item["titles"] = [titles[source] for source in item["sources"]]
        # Notes from before their date was kept come last.
        items.sort(key=lambda item: (item["at"] or "", item["id"]), reverse=True)
        return items

    @staticmethod
    def _add_sources(items: Iterable[dict[str, Any]], rests_on: dict[str, list[str]]) -> None:
        """Gives each entry the sources of all it rests on, through other entries too."""
        of = {item["id"]: item["sources"] for item in items}
        for entry in rests_on.keys() & of.keys():
            found: dict[str, None] = {}
            seen = {entry}
            to_read = [entry]
            while to_read:  # entries can rest on each other
                for item_id in rests_on.get(to_read.pop(0), []):
                    if item_id.startswith("source:"):
                        found[item_id.removeprefix("source:")] = None
                    elif item_id.startswith("entry:") and item_id not in seen:
                        seen.add(item_id)
                        to_read.append(item_id)
                    elif not item_id.startswith("entry:"):
                        found |= dict.fromkeys(of.get(item_id, []))
            of[entry].extend(found)

    @staticmethod
    def _as_linked(item: dict[str, Any]) -> dict[str, Any]:
        """What the other end of a link shows of it."""
        text = item.get("title") or item.get("question") or item.get("text", "")
        return {
            "id": item["id"],
            "kind": item["kind"],
            "text": text[:_SEEN_LENGTH],  # none for a note file: its title says what it is
            "sources": item["sources"],
            "titles": item["titles"],
            **{
                name: item[name]
                for name in ("page", "status", "label", "status_name", "highlight_kind")
                if name in item
            },
        }

    def linked(
        self, connection: sqlite3.Connection, item_id: str, by_id: dict[str, dict[str, Any]]
    ) -> dict[str, Any] | None:
        """What a link points at as it is now; None when it is gone."""
        if item_id in by_id:
            return self._as_linked(by_id[item_id])
        kind, _, source_id = item_id.partition(":")
        row = (
            kind == "source"
            and connection.execute(
                "SELECT kind, title FROM nodes WHERE id = ? AND kind IN ('paper', 'experiment')",
                (source_id,),
            ).fetchone()
        )
        if not row:
            return None
        about = {"sources": [source_id], "titles": [row["title"]]}
        return {"id": item_id, "kind": row["kind"], "text": "", **about}

    def linked_or_last(
        self, connection: sqlite3.Connection, row: sqlite3.Row, by_id: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        """What a row with `item` and `seen` points at; when it is gone, what it was."""
        now = self.linked(connection, row["item"], by_id)
        return now or json.loads(row["seen"]) | {"gone": True}

    def _add_links(
        self,
        connection: sqlite3.Connection,
        shown: Sequence[dict[str, Any]],
        items: Sequence[dict[str, Any]],
    ) -> None:
        """Both ends: what an entry rests on, and in which entries and sections a thing is used."""
        by_id = {item["id"]: item for item in items}
        for item in shown:
            item["used_in"] = []
            item["sections"] = []
            if item["id"].startswith("entry:"):
                item["rests_on"] = []
        are_shown = {item["id"] for item in shown}
        for row in connection.execute("SELECT * FROM links ORDER BY rowid").fetchall():
            entry = f"entry:{row['entry']}"
            if entry in are_shown:
                by_id[entry]["rests_on"].append(self.linked_or_last(connection, row, by_id))
            if row["item"] in are_shown and entry in by_id:
                by_id[row["item"]]["used_in"].append(self._as_linked(by_id[entry]))
        for row in connection.execute(
            "WITH RECURSIVE up(id, title, top, parent) AS (SELECT id, title, id, parent FROM "
            "sections UNION SELECT up.id, up.title, s.id, s.parent FROM up JOIN sections AS s "
            "ON s.id = up.parent) SELECT p.item, up.id, up.title, up.top, s.title AS top_title "
            "FROM placed AS p JOIN up ON up.id = p.section AND up.parent IS NULL "
            "JOIN sections AS s ON s.id = up.top ORDER BY p.rowid"
        ).fetchall():
            if row["item"] in are_shown:
                section = {"id": row["id"], "title": row["title"]}
                outline = {"outline": row["top"], "outline_title": row["top_title"]}
                by_id[row["item"]]["sections"].append(section | outline)

    def find(
        self,
        words: str = "",
        *,
        kind: Kind | None = None,
        source_id: str | None = None,
        tag: str | None = None,
        status: StatusFilter | None = None,
        label: str | None = None,
        item_id: str | None = None,
        section: str | None = None,
        start: int = 0,
        limit: int = 50,
        with_evidence: bool = False,
    ) -> dict[str, Any]:
        """The entries that hold every word, and what there is to choose from. `label`: the
        category of a highlight, or which status of an entry of this `kind`. `section`: what stands
        in this one of an outline, or in those in it. `with_evidence`:
        after them also all that they rest on, through other entries too."""
        wanted = folded(words).split()
        offered = {offer["id"] for offer in self.offers()} if status == "offered" else set()
        with self.connect() as connection:
            connection.execute("BEGIN")  # one look at all the tables
            items = self.all_of(connection)
            papers = Counter(source for item in items for source in item["sources"])
            names = {
                source: title
                for item in items
                for source, title in zip(item["sources"], item["titles"], strict=True)
            }
            tags = Counter(name for item in items for name in item["tags"])
            placed = self._placed_in(connection, section) if section else None
            found = [
                item
                for item in items
                if (item_id is None or item["id"] == item_id)
                and (placed is None or item["id"] in placed)
                and (kind is None or kind in self._kinds(item))
                and (label in (None, item.get("highlight_kind"), item.get("label")))
                and (status in (None, item.get("status")) or item["id"] in offered)
                and (source_id is None or source_id in item["sources"])
                and (tag is None or tag in item["tags"])
                and self._holds(item, wanted)
            ]
            shown = found[start : start + limit]
            if with_evidence:
                shown = [*shown, *self._evidence(connection, shown, items)]
            self._add_links(connection, shown, items)
            for item in shown:
                if item["kind"] == "answer":
                    row = connection.execute(
                        "SELECT body, origin FROM entries WHERE id = ?",
                        (item["id"].split(":", 1)[1],),
                    ).fetchone()
                    item["saved"] = json.loads(row["body"])
                    item["conversation_id"] = json.loads(row["origin"])[0]
                if "passages" in item:
                    item["text"] = self._nearest(item.pop("passages"), wanted)
        return {
            "items": shown,
            "total": len(found),
            "kept": len(items),
            "papers": sorted(
                ({"id": key, "title": names[key], "count": count} for key, count in papers.items()),
                key=lambda paper: folded(paper["title"]),
            ),
            "tags": sorted(
                ({"name": name, "count": count} for name, count in tags.items()),
                key=lambda one: folded(one["name"]),
            ),
        }

    @staticmethod
    def _placed_in(connection: sqlite3.Connection, section: str) -> set[str]:
        rows = connection.execute(
            "WITH RECURSIVE down(id) AS (SELECT ? UNION SELECT s.id FROM sections AS s JOIN down "
            "ON s.parent = down.id) SELECT item FROM placed JOIN down ON down.id = section",
            (section,),
        )
        return {row["item"] for row in rows}

    @staticmethod
    def _evidence(
        connection: sqlite3.Connection,
        shown: Sequence[dict[str, Any]],
        items: Sequence[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """What these rest on that is not among them, each once."""
        rests_on: dict[str, list[str]] = {}
        for entry, item_id in connection.execute("SELECT entry, item FROM links ORDER BY rowid"):
            rests_on.setdefault(f"entry:{entry}", []).append(item_id)
        by_id = {item["id"]: item for item in items}
        seen = {item["id"] for item in shown}
        to_read, found = [item["id"] for item in shown], []
        while to_read:
            for item_id in rests_on.get(to_read.pop(0), []):
                if item_id in by_id and item_id not in seen:
                    seen.add(item_id)
                    to_read.append(item_id)
                    by_id[item_id]["is_evidence"] = True
                    found.append(by_id[item_id])
        return found

    def entries(self) -> list[dict[str, Any]]:
        """The questions, ideas and decisions, newest first, as evidence for an answer: with what
        they rest on, and what the user or a saved answer said there."""
        with self.connect() as connection:
            connection.execute("BEGIN")
            if not self.has_entries(connection):
                return []  # nothing else is read for a library without any
            items = self.all_of(connection)
            found = [item for item in items if item["id"].startswith("entry:")]
            self._add_links(connection, found, items)
        by_id = {item["id"]: item for item in items}
        for item in found:
            for linked in item["rests_on"]:
                whole = by_id.get(linked["id"], {})
                linked["said"] = whole.get("text" if linked["kind"] == "answer" else "note")
        return found

    @staticmethod
    def has_entries(connection: sqlite3.Connection) -> bool:
        query = "SELECT 1 FROM entries WHERE kind <> 'answer' LIMIT 1"
        return connection.execute(query).fetchone() is not None

    @staticmethod
    def _kinds(item: dict[str, Any]) -> tuple[str | None, ...]:
        is_entry = item["id"].startswith("entry:")
        return item["kind"], "entry" if is_entry else None

    @staticmethod
    def _holds(item: dict[str, Any], wanted: Sequence[str]) -> bool:
        if not wanted:
            return True
        parts = [
            _searched(part)
            for part in (
                *item.get("passages", ()),
                *(item.get(name) or "" for name in ("title", "question", "about", "text", "note")),
                *item["titles"],
                *item["tags"],
            )
        ]
        return all(any(word in part for part in parts) for word in wanted)

    @staticmethod
    def _nearest(passages: list[str], wanted: Sequence[str]) -> str:
        """The part of a note to show: the first of those that hold most of the words."""
        return max(passages, key=lambda text: sum(word in _searched(text) for word in wanted))

    def save_answer(
        self, conversation_id: str, question: dict[str, Any] | None, answer: dict[str, Any]
    ) -> str:
        """Keep an answer with its question, and give its id; that of the one kept when it is
        saved again."""
        origin = json.dumps([conversation_id, answer["id"]])
        body = as_json({"question": question, "answer": answer})
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO entries (id, kind, title, about, text, sources, body, "
                "origin, created_at) VALUES (?, 'answer', ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    question["content"] if question else "",
                    _words_asked_about(question),
                    _MARKER.sub("", answer["content"]),
                    as_json(_sources_of(answer.get("citations"))),
                    body,
                    origin,
                    datetime.now(UTC).isoformat(),
                ),
            )
            row = connection.execute(
                "SELECT id FROM entries WHERE origin = ?", (origin,)
            ).fetchone()
        return f"answer:{row['id']}"

    def saved_answers(self) -> list[dict[str, Any]]:
        """Which answers of which conversations are kept."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, origin, EXISTS (SELECT 1 FROM tags WHERE item = 'answer:' || e.id) "
                "AS has_tags, EXISTS (SELECT 1 FROM links WHERE item = 'answer:' || e.id) "
                "OR EXISTS (SELECT 1 FROM placed WHERE item = 'answer:' || e.id) AS is_used "
                "FROM entries AS e WHERE kind = 'answer'"
            ).fetchall()
        return [
            {
                "id": f"answer:{row['id']}",
                "conversation_id": json.loads(row["origin"])[0],
                "message_id": json.loads(row["origin"])[1],
                "has_tags": bool(row["has_tags"]),
                "is_used": bool(row["is_used"]),
            }
            for row in rows
        ]

    def remove_answer(self, item_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM entries WHERE kind = 'answer' AND 'answer:' || id = ?", (item_id,)
            )

    def add_entry(
        self,
        kind: EntryKind,
        title: str,
        text: str = "",
        status: str = "open",
        links: Sequence[str] = (),
        origin: tuple[str, str] | None = None,
        asked_at: datetime | None = None,
        own: str | None = None,
    ) -> str:
        """Keep a question, an idea or a decision, and give its id. `origin`: the conversation and
        the message that did not answer it; kept again from there, it is the one there is.
        `asked_at`: what was added after it may answer it. `own`: an id chosen by who sends it;
        sent again, it is the same entry, with the words of the last time. `status`: a label, or
        what it means."""
        own = (own or uuid4().hex).lower()  # as in the ID an answer cites it by
        now = datetime.now(UTC)
        at = min(asked_at.astimezone(UTC), now) if asked_at else now
        where = json.dumps(["question", *origin]) if origin else None
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT id FROM entries WHERE origin = ?", (where,)).fetchone()
            if row:
                return f"entry:{row['id']}"
            kept = connection.execute(
                f"SELECT {ENTRY_LABEL}, status FROM entries WHERE id = ? AND kind <> 'answer'",
                (own,),
            ).fetchone()
            # The status it was given meanwhile stays; of another kind, the one that means the same.
            label = status_of(connection, kind, *(kept or (status, status)))
            connection.execute(
                "INSERT INTO entries (id, kind, title, text, body, created_at, status, label, "
                "updated_at, origin) VALUES (?, ?, ?, ?, '{}', ?, ?, ?, ?, ?) ON CONFLICT (id) DO "
                "UPDATE SET "
                "status = excluded.status, label = excluded.label, "
                "kind = excluded.kind, title = excluded.title, text = excluded.text, "
                "updated_at = excluded.updated_at WHERE kind <> 'answer'",
                (
                    own,
                    kind,
                    one_line(title),
                    whole(text),
                    at.isoformat(),
                    label["means"],
                    label["id"],
                    now.isoformat(),
                    where,
                ),
            )
            connection.execute("DELETE FROM looks WHERE entry = ?", (own,))
            self._link(connection, f"entry:{own}", links)
        return f"entry:{own}"

    def change_entry(self, item_id: str, seen: str | None = None, **values: str) -> None:
        """Change its kind, status (a label, or what it means), title or text. `seen`: the `updated_at` with which its words
        were read; other words than those are not written over."""
        own = item_id.removeprefix("entry:")
        writes = {"title", "text"} & values.keys()
        if "title" in values:
            values["title"] = one_line(values["title"])
        if "text" in values:
            values["text"] = whole(values["text"])
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not item_id.startswith("entry:") or not self._is_kept(connection, item_id):
                raise UnknownItemError(item_id)
            row = connection.execute(
                f"SELECT *, {ENTRY_LABEL} AS own_label FROM entries WHERE id = ?", (own,)
            ).fetchone()
            kind = values.get("kind", row["kind"])
            if "status" in values:
                label = status_of(connection, kind, values["status"], values["status"])
                values |= {"status": label["means"], "label": label["id"]}
            elif kind != row["kind"]:  # it has other statuses: the one that means the same
                label = status_of(connection, kind, row["own_label"], row["status"])
                values |= {"status": label["means"], "label": label["id"]}
            if all(row[name] == value for name, value in values.items()):
                return  # also when it is sent again after a reply that was lost
            if writes and seen is not None and row["updated_at"] != seen:
                raise EntryChangedError(item_id)
            if writes:
                values["updated_at"] = datetime.now(UTC).isoformat()
            if values.get("title", row["title"]) != row["title"]:  # another question
                connection.execute("DELETE FROM looks WHERE entry = ?", (own,))
            connection.execute(
                f"UPDATE entries SET {', '.join(f'{name} = ?' for name in values)} WHERE id = ?",
                (*values.values(), own),
            )

    def remove_entry(self, item_id: str) -> None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            in_section = "SELECT 1 FROM placed WHERE item = ?"
            if connection.execute(in_section, (item_id,)).fetchone():
                # An outline keeps it as it was last.
                by_id = {item["id"]: item for item in self.all_of(connection)}
                if last := self.linked(connection, item_id, by_id):
                    query = "UPDATE placed SET seen = ? WHERE item = ?"
                    connection.execute(query, (as_json(last), item_id))
            connection.execute(
                "DELETE FROM entries WHERE kind <> 'answer' AND 'entry:' || id = ?", (item_id,)
            )

    def change_links(
        self, item_id: str, add: Sequence[str] = (), remove: Sequence[str] = ()
    ) -> None:
        """What an entry rests on: more of it, or less."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not item_id.startswith("entry:") or not self._is_kept(connection, item_id):
                raise UnknownItemError(item_id)
            connection.executemany(
                "DELETE FROM links WHERE entry = ? AND item = ?",
                [(item_id.removeprefix("entry:"), other) for other in remove],
            )
            self._link(connection, item_id, add)

    def _link(self, connection: sqlite3.Connection, item_id: str, add: Sequence[str]) -> None:
        if not add:
            return
        by_id = {item["id"]: item for item in self.all_of(connection)}
        now = datetime.now(UTC).isoformat()
        for other in add:
            if other == item_id:
                raise ValueError("An entry cannot rest on itself.")
            seen = self.linked(connection, other, by_id)
            if seen is None:
                raise UnknownItemError(other)
            connection.execute(
                "INSERT OR IGNORE INTO links (entry, item, seen, created_at) VALUES (?, ?, ?, ?)",
                (item_id.removeprefix("entry:"), other, as_json(seen), now),
            )

    def kept_questions(self) -> list[dict[str, str]]:
        """The open questions, and all that were kept from a message that did not answer them,
        with which one that was."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, title, origin FROM entries WHERE kind <> 'answer' AND "
                "(origin IS NOT NULL OR (kind = 'question' AND status = 'open'))"
            ).fetchall()
        kept = []
        for row in rows:
            _, conversation, message = json.loads(row["origin"] or '["", "", ""]')
            kept.append(
                {
                    "id": f"entry:{row['id']}",
                    "title": row["title"],
                    "conversation_id": conversation,
                    "message_id": message,
                }
            )
        return kept

    def next_to_look_at(
        self, skipped: Collection[str] = ()
    ) -> tuple[str, str, dict[str, str]] | None:
        """An open question, and what was added since it was asked and not searched for it yet, with
        when: since when it can be found, which is when its first version was written down. Not what
        is still being added. A note or an experiment counts again when its text is another; a paper
        does not, because a new version of it says the same."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                WITH added AS (
                    SELECT n.id, coalesce(
                        (SELECT min(r.created_at) FROM source_revisions AS r
                         WHERE r.source_id = n.id AND (
                            n.kind = 'paper' OR r.content_sha256 = now.content_sha256)),
                        n.created_at) AS at
                    FROM nodes AS n LEFT JOIN source_revisions AS now
                        ON now.revision_id = json_extract(n.metadata, '$.current_revision_id')
                    WHERE n.kind IN ('paper', 'note', 'experiment') AND (now.revision_id IS NOT NULL
                        OR coalesce(json_extract(n.metadata, '$.current_revision_id'), '') = '')
                )
                SELECT e.id, e.title, a.id AS source_id, a.at FROM entries AS e
                JOIN added AS a ON a.at > e.created_at
                LEFT JOIN looks AS l ON l.entry = e.id AND l.source_id = a.id AND l.at = a.at
                WHERE e.kind = 'question' AND e.status = 'open' AND l.entry IS NULL
                ORDER BY e.created_at DESC, e.id
                """
            ).fetchall()
        rows = [row for row in rows if row["id"] not in skipped]
        first = [row for row in rows if row["id"] == rows[0]["id"]]
        if not first:
            return None
        return first[0]["id"], first[0]["title"], {row["source_id"]: row["at"] for row in first}

    def keep_looks(self, own: str, title: str, found: dict[str, tuple[str, float | None]]) -> None:
        """What came of a search, unless the question was changed or removed meanwhile."""
        with self.connect() as connection:
            connection.executemany(
                "INSERT OR REPLACE INTO looks (entry, source_id, at, score) SELECT ?1, ?2, ?3, ?4 "
                "WHERE EXISTS (SELECT 1 FROM entries WHERE id = ?1 AND title = ?5)",
                [(own, source, at, score, title) for source, (at, score) in found.items()],
            )

    def offers(self) -> list[dict[str, Any]]:
        """The open questions that something new may answer, and what, the best first."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT e.id, e.title AS question, n.id AS source_id, n.title FROM looks AS l "
                "JOIN entries AS e ON e.id = l.entry JOIN nodes AS n ON n.id = l.source_id "
                "WHERE l.score IS NOT NULL AND e.kind = 'question' AND e.status = 'open' "
                "ORDER BY e.created_at DESC, e.id, l.score DESC"
            ).fetchall()
        found: dict[str, dict[str, Any]] = {}
        for row in rows:
            one = {"id": f"entry:{row['id']}", "question": row["question"], "sources": []}
            offer = found.setdefault(row["id"], one)
            offer["sources"].append({"id": row["source_id"], "title": row["title"]})
        return list(found.values())

    def turn_down(self, item_id: str, sources: Sequence[str]) -> None:
        """Offers these no more for this question, until they change."""
        with self.connect() as connection:
            connection.executemany(
                "UPDATE looks SET score = NULL WHERE 'entry:' || entry = ? AND source_id = ?",
                [(item_id, source) for source in sources],
            )

    def change_tags(
        self, item_id: str, add: Sequence[str] = (), remove: Sequence[str] = ()
    ) -> list[str]:
        """Add and take off tags, leaving those another window added. A tag that differs from one
        in use only in capitals or accents is that one."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not self._is_kept(connection, item_id):
                raise UnknownItemError(item_id)
            connection.executemany(
                "DELETE FROM tags WHERE item = ? AND key = ?",
                [(item_id, folded(" ".join(tag.split()))) for tag in remove],
            )
            for tag in add:
                tag = " ".join(tag.split())[:_TAG_LENGTH].strip()
                if tag:
                    connection.execute(
                        "INSERT OR IGNORE INTO tags (item, key, tag) "
                        "VALUES (?1, ?2, coalesce((SELECT tag FROM tags WHERE key = ?2), ?3))",
                        (item_id, folded(tag), tag),
                    )
            rows = connection.execute(
                "SELECT tag FROM tags WHERE item = ? ORDER BY key", (item_id,)
            )
            return [row["tag"] for row in rows]

    @staticmethod
    def _is_kept(connection: sqlite3.Connection, item_id: str) -> bool:
        kind, _, of = item_id.partition(":")
        query = {
            "highlight": "SELECT 1 FROM highlights WHERE id = ?",
            "note": "SELECT 1 FROM paper_work WHERE source_id = ?",
            "file": "SELECT 1 FROM nodes WHERE id = ? AND kind = 'note'",
            "answer": "SELECT 1 FROM entries WHERE id = ? AND kind = 'answer'",
            "entry": "SELECT 1 FROM entries WHERE id = ? AND kind <> 'answer'",
        }.get(kind)
        return query is not None and connection.execute(query, (of,)).fetchone() is not None
