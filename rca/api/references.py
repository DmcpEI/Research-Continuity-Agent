"""The routes of the details of a reference (step 74a)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from rca.contracts.nodes import Node, NodeKind
from rca.contracts.reference import Reference, is_same_title
from rca.extractors.pdf_extractor import UnreadablePDFError
from rca.extractors.pdf_pages import first_page_text
from rca.flows.fetch_flow import FetchError
from rca.flows.reference_flow import printed_identifier
from rca.store.graph_store import GraphStore, KeyTakenError, ReferenceChangedError

GONE = "This paper is not in your library."


class ReferenceLookup(BaseModel):
    source_id: str
    identifier: str = Field(max_length=500)
    # False while the user is writing: what is found is then only shown.
    may_keep: bool = True


class ReferenceChange(BaseModel):
    reference: Reference
    # What was kept when the form was opened. Another one is not replaced.
    before: Reference | None = None


def reference_routes(
    store: GraphStore,
    pdf_of: Callable[[str], Path],
    look_up: Callable[[str], Reference],
    may_ask: Callable[[], bool],
) -> APIRouter:
    router = APIRouter()

    def paper(source_id: str) -> Node:
        node = store.get_node(source_id)
        if node is None or node.kind is not NodeKind.paper:
            raise HTTPException(status_code=404, detail=GONE)
        return node

    @router.get("/references/{source_id:path}")
    def get_reference(source_id: str) -> dict[str, Any]:
        """What is kept, and the number that the paper itself or its download gives."""
        origin = paper(source_id).metadata.get("origin")
        known = origin.get("identifier") if isinstance(origin, dict) else ""
        if not known:
            try:
                known = printed_identifier(first_page_text(pdf_of(source_id)))
            except (HTTPException, UnreadablePDFError, OSError):
                known = ""  # the PDF is gone; the number can be typed
        return {"reference": store.reference(source_id), "identifier": known}

    @router.post("/references/lookup")
    def look_up_reference(asked: ReferenceLookup) -> dict[str, Any]:
        """Asks by the number alone. Kept at once only when nothing is yet and the title fits."""
        title = paper(asked.source_id).title
        if not may_ask():
            raise HTTPException(status_code=403, detail="Downloads are turned off in Settings.")
        try:
            found = look_up(asked.identifier)
        except FetchError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        fits = is_same_title(found.title, title)
        kept = None
        if (
            asked.may_keep and fits and (found.authors or found.year)
        ):  # a record of a title alone is no help
            try:
                kept = store.keep_reference(asked.source_id, found, before=None)
            except ReferenceChangedError:
                pass  # there is one: the user decides
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=GONE) from exc
        return {"found": kept or found, "fits": fits, "is_kept": kept is not None}

    @router.patch("/references/{source_id:path}")
    def change_reference(source_id: str, change: ReferenceChange) -> dict[str, Any]:
        paper(source_id)
        try:
            kept = store.keep_reference(source_id, change.reference, before=change.before)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=GONE) from exc
        except KeyTakenError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ReferenceChangedError as exc:
            detail = "Other details were kept for this paper in the meantime."
            raise HTTPException(status_code=409, detail=detail) from exc
        return {"reference": kept}

    return router
