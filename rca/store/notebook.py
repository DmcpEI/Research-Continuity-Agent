"""What the user keeps, from everywhere in one list: highlights, notes and saved answers (72a)."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal
from uuid import uuid4

from rca.retrieval.own_notes import source_of

# "highlight" is all four kinds of it.
Kind = Literal["highlight", "important", "method", "result", "limitation", "note", "answer"]

# "[[1]]", "[[chk:pdf/a:0001]]" and "[src:pdf/a]" in an answer point at passages; nobody reads them.
_MARKER = re.compile(r"\s*(?:\[\[[^\[\]]*\]\]|\[(?:src|chk):[^\[\]\s]+\])")
_CUTS = ("- ", "-\n", "-\r", "\u00ad", "\u2010")
_CUT_WORD = re.compile(r"(?<=\w)[-\u00ad\u2010]\s+(?=\w)")
# Accents, and the hyphen that is only seen where a line ends.
_UNSEEN = re.compile("[\u0300-\u036f\u00ad]")
_TAG_LENGTH = 60


class UnknownItemError(LookupError):
    """There is no such thing in the notebook, or it was removed."""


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


def _whole(text: str) -> str:
    """Half an emoji, where a passage was cut, could be kept but the list not be sent."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _as_json(value: object) -> str:
    return _whole(json.dumps(value, allow_nan=False, ensure_ascii=False))


def _words_asked_about(question: dict[str, Any] | None) -> str:
    """The words of a paper that were selected for a question such as "Why?"."""
    about = (question or {}).get("about")
    text = about.get("text") if isinstance(about, dict) else None
    return _whole(text) if isinstance(text, str) else ""


def _sources_of(citations: object) -> list[dict[str, str]]:
    """The sources an answer cites. The app kept them, so anything may be in the list."""
    found = {}
    for citation in citations if isinstance(citations, list) else []:
        source_id = citation.get("source_id") if isinstance(citation, dict) else None
        if isinstance(source_id, str) and re.match(r"(?:src|chk):.", source_id):
            source = source_of(source_id)
            found[source] = str(citation.get("title") or source)
    return [{"id": source_id, "title": title} for source_id, title in found.items()]


class NotebookStore:
    """One list over the tables where each kind is kept. Nothing is copied but saved answers."""

    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    # ponytail: everything is read for each search, 10,000 entries in about 60 ms; an FTS5 index
    # kept by triggers when a library has several times that.
    def _all(self, connection: sqlite3.Connection) -> list[dict[str, Any]]:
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
            item["titles"] = [titles[source] for source in item["sources"]]
        # Notes from before their date was kept come last.
        items.sort(key=lambda item: (item["at"] or "", item["id"]), reverse=True)
        return items

    def find(
        self,
        words: str = "",
        *,
        kind: Kind | None = None,
        source_id: str | None = None,
        tag: str | None = None,
        start: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """The entries that hold every word, and what there is to choose from."""
        wanted = folded(words).split()
        with self._connect() as connection:
            connection.execute("BEGIN")  # one look at all the tables
            items = self._all(connection)
            papers = Counter(source for item in items for source in item["sources"])
            names = {
                source: title
                for item in items
                for source, title in zip(item["sources"], item["titles"], strict=True)
            }
            tags = Counter(name for item in items for name in item["tags"])
            found = [
                item
                for item in items
                if (kind is None or kind in (item["kind"], item.get("highlight_kind")))
                and (source_id is None or source_id in item["sources"])
                and (tag is None or tag in item["tags"])
                and self._holds(item, wanted)
            ]
            shown = found[start : start + limit]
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
    def _holds(item: dict[str, Any], wanted: Sequence[str]) -> bool:
        if not wanted:
            return True
        parts = [
            _searched(part)
            for part in (
                *item.get("passages", ()),
                *(item.get(name) or "" for name in ("question", "about", "text", "note")),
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
        body = _as_json({"question": question, "answer": answer})
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO entries (id, kind, title, about, text, sources, body, "
                "origin, created_at) VALUES (?, 'answer', ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    question["content"] if question else "",
                    _words_asked_about(question),
                    _MARKER.sub("", answer["content"]),
                    _as_json(_sources_of(answer.get("citations"))),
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
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, origin, EXISTS (SELECT 1 FROM tags WHERE item = 'answer:' || e.id) "
                "AS has_tags FROM entries AS e WHERE kind = 'answer'"
            ).fetchall()
        return [
            {
                "id": f"answer:{row['id']}",
                "conversation_id": json.loads(row["origin"])[0],
                "message_id": json.loads(row["origin"])[1],
                "has_tags": bool(row["has_tags"]),
            }
            for row in rows
        ]

    def remove_answer(self, item_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM entries WHERE 'answer:' || id = ?", (item_id,))

    def change_tags(
        self, item_id: str, add: Sequence[str] = (), remove: Sequence[str] = ()
    ) -> list[str]:
        """Add and take off tags, leaving those another window added. A tag that differs from one
        in use only in capitals or accents is that one."""
        with self._connect() as connection:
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
            "answer": "SELECT 1 FROM entries WHERE id = ?",
        }.get(kind)
        return query is not None and connection.execute(query, (of,)).fetchone() is not None
