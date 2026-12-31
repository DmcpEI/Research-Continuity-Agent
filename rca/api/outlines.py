"""The routes of outlines (step 72c)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, BeforeValidator, Field

from rca.api.written_notes import as_kept
from rca.store.notebook import EntryChangedError, UnknownItemError, whole
from rca.store.outlines import OutlineStore, UnknownSectionError


def _whole(value: object) -> object:
    return whole(value) if isinstance(value, str) else value


def _as_kept(value: object) -> object:
    return as_kept(whole(value)) if isinstance(value, str) else value


SectionId = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{8,64}$")]
ItemId = Annotated[str, BeforeValidator(_whole), Field(min_length=1, max_length=500)]
Title = Annotated[str, BeforeValidator(_whole), Field(min_length=1, max_length=500)]
Text = Annotated[str, BeforeValidator(_as_kept), Field(max_length=100_000)]


class SectionLine(BaseModel):
    """A section of those that are made at once; `depth`: from 1, in the one they are made in."""

    title: Title
    depth: int = Field(ge=1, le=100)


class NewSection(BaseModel):
    """Without `parent` an outline."""

    # From the app: one sent again after a reply that was lost is not a second one.
    id: SectionId | None = None
    parent: str | None = None
    before: str | None = None
    title: Title
    sections: list[SectionLine] = Field(default_factory=list, max_length=500)


class SectionChange(BaseModel):
    title: Title | None = None
    text: Text | None = None
    # What the text was when typing began. Another one is not replaced.
    text_before: Text | None = None


class SectionMove(BaseModel):
    parent: str
    before: str | None = None


class Placing(BaseModel):
    """`into` puts them in a section, `out_of` takes them out of one; both move them."""

    items: list[ItemId] = Field(min_length=1, max_length=1000)
    into: str | None = None
    out_of: str | None = None
    before: str | None = None


@contextmanager
def _told() -> Iterator[None]:
    """What went wrong, as the app shows it."""
    try:
        yield
    except UnknownSectionError as exc:
        raise HTTPException(404, "This section is no longer there.") from exc
    except UnknownItemError as exc:
        detail = "What you chose is no longer in your notebook or library."
        raise HTTPException(404, detail) from exc
    except EntryChangedError as exc:
        raise HTTPException(409, "This was changed in another window.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def outline_routes(store: OutlineStore) -> APIRouter:
    router = APIRouter()

    @router.get("/outlines")
    def get_outlines() -> dict[str, Any]:
        return {"outlines": store.outlines()}

    @router.post("/outlines/sections")
    def add_section(new: NewSection) -> dict[str, str]:
        with _told():
            lines = [(line.title, line.depth) for line in new.sections]
            own = store.add(new.title, new.parent, own=new.id, before=new.before, sections=lines)
        return {"id": own}

    @router.patch("/outlines/sections/{own}")
    def change_section(own: str, change: SectionChange) -> dict[str, str]:
        with _told():
            store.change(own, **change.model_dump())
        return {"id": own}

    @router.post("/outlines/sections/{own}/move")
    def move_section(own: str, move: SectionMove) -> dict[str, str]:
        with _told():
            store.move(own, move.parent, move.before)
        return {"id": own}

    @router.delete("/outlines/sections/{own}")
    def remove_section(own: str) -> dict[str, str]:
        """Also fine when it is gone already: two windows can remove the same one."""
        store.remove(own)
        return {"id": own}

    @router.patch("/outlines/items")
    def place_items(placing: Placing) -> dict[str, list[str]]:
        with _told():
            store.place(
                placing.items, into=placing.into, out_of=placing.out_of, before=placing.before
            )
        return {"items": placing.items}

    @router.get("/outlines/{own}")
    def get_outline(own: str) -> dict[str, Any]:
        """An outline, or one of its sections with those in it."""
        with _told():
            return store.outline(own)

    return router
