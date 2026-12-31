"""Look up the details of a paper by its arXiv ID or DOI (step 74a).

Only the identifier leaves the machine. arXiv has the names in two parts and the DOI of the
published version; doi.org hands a DOI on to whoever registered it (Crossref, DataCite) and gives
one form for all of them.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from rca.contracts.reference import (
    AUTHOR,
    LONGEST_NAME,
    MOST_AUTHORS,
    Reference,
    as_text,
    is_same_title,
    without_markup,
)
from rca.flows.fetch_flow import FetchError, http_get, parse_identifier

Get = Callable[[str], bytes]

_CSL = "application/vnd.citationstyles.csl+json"
_OAI = "{http://arxiv.org/OAI/arXiv/}"
_STAMP = re.compile(
    r"arXiv:\s*(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(\s*\[)?", re.I
)
_DOI = re.compile(r"\b10\.\d{4,9}/[^\s\"<>{}|\\^`]+", re.I)
# Not of a paper: those of funders, and what a template has where the DOI is to come.
_NO_PAPER = re.compile(r"^10\.13039/|n{4,}|x{4,}", re.I)
_TYPES = {
    "article-journal": "article",
    "journal-article": "article",
    "paper-conference": "inproceedings",
    "proceedings-article": "inproceedings",
    "book": "book",
    "monograph": "book",
    "edited-book": "book",
    "chapter": "incollection",
    "book-chapter": "incollection",
    "thesis": "thesis",
    "dissertation": "thesis",
    "report": "report",
}
_TIMEOUT = 20.0  # someone waits for it, and a record is small


def ask_arxiv(url: str) -> bytes:
    return http_get(url, timeout=_TIMEOUT)


def ask_doi(url: str) -> bytes:
    return http_get(url, accept=_CSL, timeout=_TIMEOUT)


def printed_identifier(first_page: str) -> str:
    """The arXiv ID or DOI that the first page gives the paper, or "". arXiv's stamp, "arXiv:… [cs.RO]",
    was right on all 2,297 papers it was tried on; any other number can be that of a paper it cites,
    so the title has to be compared."""
    named = list(_STAMP.finditer(first_page))
    if stamp := next((one for one in named if one.group(2)), None):
        return f"arXiv:{stamp.group(1)}"
    for found in _DOI.findall(re.sub("[\ufffe\x02]", "", first_page)):
        try:
            kind, identifier = parse_identifier(found)
        except FetchError:
            continue
        if kind == "arxiv" or not _NO_PAPER.search(identifier):
            return f"arXiv:{identifier}" if kind == "arxiv" else identifier
    return f"arXiv:{named[0].group(1)}" if named else ""


def look_up(text: str, arxiv: Get = ask_arxiv, doi: Get = ask_doi) -> Reference:
    """What arXiv or the registry of the DOI says about it; FetchError when there is nothing."""
    kind, identifier = parse_identifier(text)
    if kind == "doi":
        return _registered(identifier, doi)
    found, published = _on_arxiv(re.sub(r"v\d+$", "", identifier), arxiv)
    if published:
        # The authors named the version that was published: that is the one to cite.
        try:
            other = _registered(parse_identifier(published)[1], doi)
        except FetchError:
            return found
        # A record without its authors or year says less than that of arXiv.
        if other.authors and other.year and is_same_title(other.title, found.title):
            return other.model_copy(update={"arxiv": found.arxiv})
    return found


def _made(**values: Any) -> Reference:
    """A field that does not hold what it should is left empty: the others are of use."""
    try:
        return Reference(**values)
    except ValidationError as exc:
        wrong = {str(error["loc"][0]) for error in exc.errors()}
        return Reference(**{name: value for name, value in values.items() if name not in wrong})


def _on_arxiv(identifier: str, get: Get) -> tuple[Reference, str]:
    url = (
        "https://export.arxiv.org/oai2?verb=GetRecord"
        f"&identifier=oai:arXiv.org:{identifier}&metadataPrefix=arXiv"
    )
    return from_arxiv_record(_asked(get, url, "arXiv", identifier), identifier)


def from_arxiv_record(raw: bytes, identifier: str) -> tuple[Reference, str]:
    """The details in an OAI-PMH record, and the DOI of the published version or ""."""
    try:
        record = ElementTree.fromstring(raw).find(f".//{_OAI}arXiv")
    except (ElementTree.ParseError, LookupError, ValueError) as exc:  # also an unknown encoding
        raise FetchError(502, f"arXiv sent a reply that is not a record: {exc}") from exc
    if record is None:
        raise FetchError(404, f"arXiv has no paper {identifier}.")
    authors = []
    for author in record.iter(f"{_OAI}author"):
        family, given, suffix = (
            as_text(author.findtext(f"{_OAI}{part}")) for part in ("keyname", "forenames", "suffix")
        )
        authors.append(_written(family, suffix, given))
    # The number says when it came to arXiv; the dates of the record are those of its last version.
    number = identifier.rsplit("/", 1)[-1]
    century = "19" if "/" in identifier and number[:1] == "9" else "20"
    details = _made(
        title=as_text(record.findtext(f"{_OAI}title")),
        authors=_names(authors),
        year=f"{century}{number[:2]}",
        arxiv=identifier,
    )
    return details, (as_text(record.findtext(f"{_OAI}doi")).split() or [""])[0]


def _registered(identifier: str, get: Get) -> Reference:
    url = f"https://doi.org/{urllib.parse.quote(identifier, safe='/:;()._-')}"
    raw = _asked(get, url, "doi.org", identifier)
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise FetchError(502, f"doi.org sent a reply that is not a record: {exc}") from exc
    if not isinstance(record, dict):
        raise FetchError(502, "doi.org sent a reply that is not a record.")
    return from_csl(record, identifier)


def from_csl(record: dict[str, Any], identifier: str) -> Reference:
    title, subtitle = _first(record.get("title")), _first(record.get("subtitle"))
    if title and subtitle and not title.casefold().endswith(subtitle.casefold()):
        title = f"{title}: {subtitle}"
    people = record.get("author")
    authors = [_name(one) for one in people] if isinstance(people, list) else []
    return _made(
        type=_TYPES.get(str(record.get("type")), "misc"),
        title=title,
        authors=_names(authors),
        # The volume is that of the year it was printed; `issued` can be the year before, online.
        year=_year(record.get("published-print")) or _year(record.get("issued")),
        venue=_first(record.get("container-title")),
        volume=_word(record.get("volume")),
        number=_word(record.get("issue")),
        pages=_word(record.get("page")) or _word(record.get("article-number")),
        publisher=_first(record.get("publisher")),
        doi=identifier,
    )


def _first(value: object) -> str:
    """Crossref gives some texts as a list."""
    return without_markup(value[0] if isinstance(value, list) and value else value)


def _word(value: object) -> str:
    is_number = isinstance(value, int) and not isinstance(value, bool)
    return str(value) if is_number else without_markup(value)


def _name(person: object) -> str:
    if not isinstance(person, dict):
        return ""
    family = without_markup(person.get("family"))
    if not family:
        whole = person.get("literal") or person.get("name") or person.get("given")
        return _written(without_markup(whole), "", "")
    before = without_markup(person.get("non-dropping-particle") or person.get("dropping-particle"))
    parts = (without_markup(person.get(part)) for part in ("suffix", "given"))
    return _written(f"{before} {family}".strip(), *parts)


def _names(authors: list[str]) -> list[str]:
    fit = (name for name in authors if len(name) <= LONGEST_NAME and re.search(AUTHOR, name))
    return list(fit)[:MOST_AUTHORS]


def _written(family: str, suffix: str, given: str) -> str:
    """As BibTeX writes a name. One that is a whole, such as that of an institution, has no comma,
    or stands in braces."""
    given, _, after = given.partition(",")  # "Martin L., Jr."
    if given:
        family, _, before = family.partition(",")  # "King, Jr."
        parts = (family, f"{suffix or before} {after}", given)
        return ", ".join(filter(None, (" ".join(part.replace(",", " ").split()) for part in parts)))
    return f"{{{family}}}" if "," in family else family


def _year(issued: object) -> str:
    parts = issued.get("date-parts") if isinstance(issued, dict) else None
    while isinstance(parts, list):
        parts = parts[0] if parts else None
    return _word(parts)


def _asked(get: Get, url: str, who: str, identifier: str) -> bytes:
    try:
        return get(url)
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise FetchError(404, f"{who} has no record of {identifier}.") from exc
        if exc.code in (406, 415):  # a registry that gives no such records
            raise FetchError(404, f"There are no details to be had for {identifier}.") from exc
        raise FetchError(502, f"{who} answered HTTP {exc.code} for {identifier}.") from exc
    except Exception as exc:  # network, timeout
        raise FetchError(502, f"Could not reach {who}: {exc}") from exc
