"""Which part of a document a passage comes from: references, appendix or a contents page (step 37).

Read from the text alone, as extracted. A references heading line ("References", "VIII. REFERENCES",
"Bibliography", "## References") opens a references region, and an appendix or supplementary
heading after it opens an appendix. Where a references list ends is often not marked (a lettered
appendix title, the next chapter), so a passage in a references region counts as references only
when it reads like a bibliography: years and publication words such as "Proc.", "arXiv", "pp.".
On the 25 lib25x and 40 QASPER papers that kept 511 of 529 reference passages and let 47 of 2,392
body passages through (docs/EVAL.md, "Sections (step 37)"); a body passage is only tested when it
follows a references heading.
"""

from __future__ import annotations

import re

_REFERENCES = re.compile(
    r"^(?:#{1,6}\s*)?(?:(?:\d{1,2}|[IVX]{1,5})\.?\s+)?"
    r"(?:(?:bibliographical\s+)?references|bibliography|literature cited|works cited)\s*:?$",
    re.I,
)
# An appendix or supplementary heading, with any dashes, numbering or a short title around it.
_APPENDIX = re.compile(
    r"^[\W_]*(?:(?:\d{1,2}|[IVX]{1,5}|[A-Z])\.?\s+)?(?:appendix|appendices|supplementary)\b"
    r"[^\n]{0,70}?[\W_]*$",
    re.I,
)
_LEADER = re.compile(r"(?:\.\s?){4,}\s*\d+\s*$")
_YEAR = re.compile(r"\b(?:19|20)\d\d[a-z]?\b")
_VENUE = re.compile(
    r"\b(?:Proceedings|Proc\.|Conference|Conf\.|Journal|Trans\.|Transactions|arXiv|preprint|pp\."
    r"|vol\.|doi|URL|https?://|IEEE|ACM|Springer|PMLR|NeurIPS|ICRA|IROS|CVPR|ICML|ICLR|Letters"
    r"|Press)",
    re.I,
)


def section_spans(content: str) -> list[tuple[int, int, str]]:
    """(start, end, kind) for each references and appendix region, kind "references" or
    "appendix"; offsets index `content`. Text before the first references heading is in none."""
    spans: list[tuple[int, int, str]] = []
    open_at: int | None = None
    open_kind = ""
    offset = 0
    for line in content.split("\n"):
        stripped = line.strip()
        kind = (
            "references"
            if _REFERENCES.match(stripped)
            else "appendix"
            if open_at is not None and _APPENDIX.match(stripped)
            else None
        )
        if kind is not None and kind != open_kind:
            if open_at is not None:
                spans.append((open_at, offset, open_kind))
            open_at, open_kind = offset, kind
        offset += len(line) + 1
    if open_at is not None:
        spans.append((open_at, len(content), open_kind))
    return spans


def _reads_like_bibliography(text: str) -> bool:
    per_kchar = 1000 / max(len(text), 1)
    years = len(_YEAR.findall(text)) * per_kchar
    return years >= 2.5 and len(_VENUE.findall(text)) * per_kchar >= 1


def chunk_section(spans: list[tuple[int, int, str]], text: str, start: int, end: int) -> str | None:
    """The section of the passage text[start:end]: "contents" when at least half of its lines (two
    or more) end in dotted leaders; else the region holding at least half of it, a references
    region only if the passage reads like a bibliography; else None (the body)."""
    lines = [line for line in text.split("\n") if line.strip()]
    if len(lines) >= 2 and sum(bool(_LEADER.search(line)) for line in lines) * 2 >= len(lines):
        return "contents"
    length = max(end - start, 1)
    for span_start, span_end, kind in spans:
        if (min(end, span_end) - max(start, span_start)) * 2 >= length:
            if kind == "references" and not _reads_like_bibliography(text):
                return None
            return kind
    return None
