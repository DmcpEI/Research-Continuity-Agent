"""Scale and distractors (step 16): the same questions against a library 10x and 100x bigger.

    pick       list open-licence arXiv papers near the thesis (cs.RO, cs.CV, cs.CL) from
               arXiv's OAI-PMH records and write the pinned, seeded list
    build      add the first N papers of that list to a copy of the library (fetch the pinned
               PDF, ingest; manifest with seconds per paper; resumes)
    summarize  hit@5 and rerank-gate refusals per split from a
               collect_retrieval_features.py run against one library

Design: docs/PLAN.md, "Step 16: scale and distractors, design". PDFs are never committed.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_qasper import build_library, check_library, library_settings, paced  # noqa: E402
from rca.config.settings import get_settings  # noqa: E402
from rca.flows.fetch_flow import FetchedPaper, _download_first, file_stem  # noqa: E402
from rca.flows.generate_flow import GenerateFlow, rerank_gate_threshold  # noqa: E402

OAI = "https://oaipmh.arxiv.org/oai"
CATEGORIES = {"cs.RO", "cs.CV", "cs.CL"}
# CC BY 4.0, CC BY-SA 4.0 and CC0, compared without scheme and trailing slash.
LICENCES = {
    "creativecommons.org/licenses/by/4.0",
    "creativecommons.org/licenses/by-sa/4.0",
    "creativecommons.org/publicdomain/zero/1.0",
}
GATE = rerank_gate_threshold(get_settings().reranker_input)
_OAI_NS = "{http://www.openarchives.org/OAI/2.0/}"
_RAW_NS = "{http://arxiv.org/OAI/arXivRaw/}"
_PLAIN_ID = re.compile(r"^\d{4}\.\d{4,5}$")


def parse_records(xml: str) -> tuple[list[dict], str | None]:
    """The arXivRaw records of one ListRecords page, and the token for the next page."""
    root = ET.fromstring(xml)
    error = root.find(f"{_OAI_NS}error")
    if error is not None:
        if error.get("code") == "noRecordsMatch":
            return [], None
        # Anything else (a bad token, a set the server does not know) must not pass for the end.
        raise ValueError(f"OAI-PMH error {error.get('code')}: {(error.text or '').strip()}")
    records = []
    for raw in root.iter(f"{_RAW_NS}arXivRaw"):
        versions = sorted(
            raw.findall(f"{_RAW_NS}version"),
            key=lambda v: int(re.sub(r"\D", "", v.get("version", "")) or 0),
        )
        try:
            first = parsedate_to_datetime(versions[0].findtext(f"{_RAW_NS}date", ""))
        except (IndexError, TypeError, ValueError):  # no versions or an unreadable date
            continue
        if first.tzinfo is None:
            first = first.replace(tzinfo=UTC)
        records.append(
            {
                "arxiv": (raw.findtext(f"{_RAW_NS}id") or "").strip(),
                "version": versions[-1].get("version", ""),
                "title": " ".join((raw.findtext(f"{_RAW_NS}title") or "").split()),
                "categories": (raw.findtext(f"{_RAW_NS}categories") or "").split(),
                "license": (raw.findtext(f"{_RAW_NS}license") or "").strip() or None,
                "first_submitted": first.astimezone(UTC).date().isoformat(),
            }
        )
    token = root.find(f".//{_OAI_NS}resumptionToken")
    return records, (token.text.strip() if token is not None and token.text else None)


def _licence_key(url: str | None) -> str:
    return re.sub(r"^https?://", "", url or "").rstrip("/")


def eligible(record: dict, start: str, end: str) -> bool:
    """Primary category near the thesis, an open licence, first submitted in [start, end]."""
    return (
        bool(_PLAIN_ID.match(record["arxiv"]))
        and re.fullmatch(r"v\d+", record["version"] or "") is not None
        and record["categories"][:1] != []
        and record["categories"][0] in CATEGORIES
        and _licence_key(record["license"]) in LICENCES
        and start <= record["first_submitted"] <= end
    )


def normalise_title(title: str) -> str:
    """Letters and digits only, so "Restock_and_straightening" and "Restockandstraightening"
    match the arXiv title "Restock and Straightening"."""
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def same_title(title: str, normalised_other: str, shortest: int = 20) -> bool:
    """Equal, or one contains the other: a library file named after a title without its
    subtitle ("..._for_Intelligent_Retail" for "...Retail: A Survey") is the same paper."""
    mine = normalise_title(title)
    if min(len(mine), len(normalised_other)) < shortest:
        return mine == normalised_other
    return mine in normalised_other or normalised_other in mine


def _version_number(record: dict) -> int:
    return int(record["version"][1:])


def pick(
    records: list[dict],
    exclude_ids: set[str],
    exclude_titles: set[str],
    seed: int,
    start: str,
    end: str,
) -> list[dict]:
    """Eligible papers not already in the library, once each, in a seeded order: the first N
    of the list are the distractors of a library with N more papers, so sizes are nested."""
    titles = [normalise_title(t) for t in exclude_titles]
    unique: dict[str, dict] = {}
    for record in records:
        if (
            eligible(record, start, end)
            and record["arxiv"] not in exclude_ids
            and not any(same_title(record["title"], t) for t in titles)
        ):
            kept = unique.get(record["arxiv"])
            if kept is None or _version_number(record) > _version_number(kept):
                unique[record["arxiv"]] = record  # listed twice: keep the newer version
    order = sorted(unique.values(), key=lambda r: r["arxiv"])
    random.Random(seed).shuffle(order)
    return order


def pdf_fetcher(get, now=lambda: datetime.now(UTC).isoformat()):
    """fetch(record) for build_library: the pinned PDF only, since the list already holds the
    title and licence (one arXiv request per paper instead of three)."""

    def fetch(record: dict) -> FetchedPaper:
        if not _PLAIN_ID.match(record["arxiv"]) or not re.fullmatch(r"v\d+", record["version"]):
            raise ValueError(f"not a pinned arXiv ID: {record['arxiv']!r} {record['version']!r}")
        pinned = f"{record['arxiv']}{record['version']}"
        url = f"https://arxiv.org/pdf/{pinned}"
        pdf, url, license_url = _download_first([(url, record["license"])], get)
        return FetchedPaper(
            pdf=pdf,
            # The arXiv ID keeps two papers with the same title apart.
            file_name=f"{file_stem(record['title'])}_{pinned}.pdf",
            title=record["title"],
            origin={
                "kind": "arxiv",
                "identifier": pinned,
                "url": url,
                "license": license_url,
                "fetched_at": now(),
            },
        )

    return fetch


def _fraction(hits: int, n: int) -> str:
    return f"{hits}/{n}"


def retrieval_summary(rows: list[dict], ids: set[str], gate: float = GATE) -> dict:
    """Hit@5 on answerable questions and the refusals before any answer is written, for the
    questions in `ids`: the rerank gate (max rerank score <= gate and not about one named paper,
    as in GenerateFlow; no scores means it cannot fire) or no hit good enough for the context
    ("empty retrieval")."""
    rows = [r for r in rows if r["id"] in ids]
    skipped = [r for r in rows if "skipped" in r]
    scored = [r for r in rows if "skipped" not in r]
    answerable = [r for r in scored if r["answerable"]]
    unanswerable = [r for r in scored if not r["answerable"]]

    def refused(group: list[dict]) -> int:
        return sum(
            (
                r["rerank_max"] is not None
                and r["rerank_max"] <= gate
                and not r.get("about_named_paper")  # step 48; absent in older files
            )
            or r.get("context_hits") == 0
            for r in group
        )

    if scored and all(r["rerank_max"] is None for r in scored):
        raise ValueError("No row has rerank scores: the reranker was off, so the gate never ran.")

    multi = [r for r in answerable if r.get("n_expected_sources", 0) > 1]
    return {
        "answerable": len(answerable),
        "hit_at_5": _fraction(
            sum(bool(r["expected_source_hit"]) for r in answerable), len(answerable)
        ),
        # Step 38: every paper of a multi-paper question; None for files from before.
        "multi_paper_all_sources_at_5": (
            _fraction(sum(bool(r["all_expected_sources_hit"]) for r in multi), len(multi))
            if multi
            else None
        ),
        "answerable_refused_before_answer": _fraction(refused(answerable), len(answerable)),
        "unanswerable": len(unanswerable),
        "unanswerable_refused_before_answer": _fraction(refused(unanswerable), len(unanswerable)),
        "skipped": len(skipped),
    }


# --- commands ---------------------------------------------------------------------------------


def _list_records(start: str, end: str, get) -> list[dict]:
    records: list[dict] = []
    query = {"verb": "ListRecords", "metadataPrefix": "arXivRaw", "set": "cs"}
    query |= {"from": start, "until": end}
    while True:
        page, token = parse_records(get(f"{OAI}?{urlencode(query)}").decode("utf-8"))
        records.extend(page)
        print(f"{len(records)} records listed", flush=True)
        if not token:
            return records
        query = {"verb": "ListRecords", "resumptionToken": token}


def cmd_pick(args) -> int:
    from rca.flows.fetch_flow import http_get

    # OAI-PMH datestamps are last-change dates, so list from the window's start on and keep
    # papers first submitted inside it.
    from rca.store.graph_store import GraphStore

    # Every check before the listing, which takes minutes and does not resume.
    if not args.start <= args.end <= args.until:
        raise SystemExit("Need --start <= --end <= --until.")
    library = library_settings(args.library.resolve())
    if not Path(library.graph_db_path).exists():
        raise SystemExit(f"No library at {library.graph_db_path}.")
    with GraphStore(library.graph_db_path).connect() as connection:
        titles = {t for (t,) in connection.execute("SELECT title FROM nodes WHERE kind = 'paper'")}
    if not titles:
        raise SystemExit("The library has no papers, so none would be excluded.")
    demo = json.loads((ROOT / "demo/papers.json").read_text())["papers"]
    exclude_ids = {re.sub(r"v\d+$", "", p["arxiv"]) for p in demo}
    records = _list_records(args.start, args.until, paced(http_get))
    picked = pick(records, exclude_ids, titles, args.seed, args.start, args.end)
    args.out.write_text(
        json.dumps(
            {
                "description": (
                    "Distractor papers for step 16 (eval/run_scale.py). arXiv primary category "
                    f"{', '.join(sorted(CATEGORIES))}, licence CC BY 4.0, CC BY-SA 4.0 or CC0 "
                    "(arXivRaw licence field), first submitted in submitted_window and not "
                    "changed after the end of oai_window (OAI-PMH lists by last change), pinned "
                    "to the latest version when listed, in a seeded order. PDFs are not stored "
                    "here."
                ),
                "listed_at": datetime.now(UTC).isoformat(),
                "oai_window": [args.start, args.until],
                "submitted_window": [args.start, args.end],
                "seed": args.seed,
                "records_listed": len(records),
                "papers": picked,
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n"
    )
    print(f"{len(picked)} papers -> {args.out}")
    return 0


def cmd_build(args) -> int:
    from rca.flows.fetch_flow import http_get
    from rca.flows.ingest_flow import IngestFlow

    papers = json.loads(args.list.read_text())["papers"]
    if len(papers) < args.distractors:
        raise SystemExit(f"The list has {len(papers)} papers, fewer than {args.distractors}.")
    papers = papers[: args.distractors]
    by_id = {f"{p['arxiv']}{p['version']}": p for p in papers}
    library = args.library.resolve()
    settings = library_settings(library)
    check_library(GenerateFlow(settings=settings), settings)
    fetch = pdf_fetcher(paced(http_get))
    ingest = IngestFlow(settings=settings)
    manifest_path = library / "manifest.json"
    earlier = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    distractor_sources = {m["source_id"] for m in earlier.values() if "source_id" in m}
    with ingest.graph_store.connect() as connection:
        before = {
            sid for (sid,) in connection.execute("SELECT id FROM nodes WHERE kind = 'paper'")
        } - distractor_sources
    started = time.perf_counter()
    manifest = build_library(list(by_id), library, lambda pid: fetch(by_id[pid]), ingest)
    done = [m for m in manifest.values() if "source_id" in m]
    # A "distractor" that resolved to a paper already in the library is that paper again.
    again = sorted(m["source_id"] for m in done if m["source_id"] in before)
    if again:
        print(f"NOT distractors, already in the library: {again}")
    print(
        f"{len(done)} of {len(by_id)} added, {len(by_id) - len(done)} failed,"
        f" {time.perf_counter() - started:.0f} s"
    )
    return 0


def cmd_summarize(args) -> int:
    features = json.loads(args.features.read_text())
    rows = features["rows"]
    # The gate for what the reranker read when the file was made; files from before the setting
    # (step 36) were scored on the excerpt.
    recorded = features.get("provenance", {}).get("settings", {}).get("reranker_input", "excerpt")
    gate = rerank_gate_threshold(recorded)
    result = {}
    for split in ("dev", "test"):
        ids = set(json.loads((ROOT / f"eval/splits/{split}.json").read_text())["ids"])
        result[split] = retrieval_summary(rows, ids, gate)
    print(json.dumps(result, indent=2))
    return 0


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("pick")
    p.add_argument("--library", type=Path, required=True, help="the 25-paper library copy")
    p.add_argument("--start", default="2025-01-01")
    p.add_argument("--end", default="2025-03-31", help="last first-submission date kept")
    p.add_argument("--until", default="2025-04-30", help="last OAI datestamp listed")
    p.add_argument("--seed", type=int, default=20261121)
    p.add_argument("--out", type=Path, default=ROOT / "eval/scale_papers.json")
    b = commands.add_parser("build")
    b.add_argument("--library", type=Path, required=True)
    b.add_argument("--list", type=Path, default=ROOT / "eval/scale_papers.json")
    b.add_argument("--distractors", type=_positive, required=True)
    s = commands.add_parser("summarize")
    s.add_argument("--features", type=Path, required=True)
    args = parser.parse_args(argv)
    return {"pick": cmd_pick, "build": cmd_build, "summarize": cmd_summarize}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
