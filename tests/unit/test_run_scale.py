import json
from types import SimpleNamespace

import pytest

from eval import run_scale as rs
from rca.flows.fetch_flow import FetchError

CC_BY = "http://creativecommons.org/licenses/by/4.0/"


def _record_xml(
    arxiv_id="2403.01234",
    categories="cs.RO cs.CV",
    license_url=CC_BY,
    dates=("Fri, 1 Mar 2024 10:00:00 GMT", "Tue, 5 Mar 2024 10:00:00 GMT"),
    title="Packing  Robots\n  in Clutter",
):
    versions = "".join(
        f'<version version="v{n}"><date>{date}</date><size>1kb</size></version>'
        for n, date in enumerate(dates, 1)
    )
    licence = f"<license>{license_url}</license>" if license_url else ""
    return f"""
    <record><header><identifier>oai:arXiv.org:{arxiv_id}</identifier></header>
      <metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/">
        <id>{arxiv_id}</id>{versions}<title>{title}</title>
        <categories>{categories}</categories>{licence}
      </arXivRaw></metadata></record>"""


def _page(*records, token=""):
    resumption = f'<resumptionToken cursor="0">{token}</resumptionToken>' if token else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords>
    {"".join(records)}{resumption}</ListRecords></OAI-PMH>"""


def test_parse_records_reads_id_latest_version_licence_and_first_date():
    records, token = rs.parse_records(_page(_record_xml(), token="abc|1001"))

    assert token == "abc|1001"
    assert records == [
        {
            "arxiv": "2403.01234",
            "version": "v2",
            "title": "Packing Robots in Clutter",
            "categories": ["cs.RO", "cs.CV"],
            "license": CC_BY,
            "first_submitted": "2024-03-01",
        }
    ]


def test_parse_records_has_no_token_on_the_last_page_and_skips_a_record_without_versions():
    records, token = rs.parse_records(_page(_record_xml(dates=())))

    assert records == []
    assert token is None


def _rec(**extra):
    base = {
        "arxiv": "2403.01234",
        "version": "v1",
        "title": "A paper",
        "categories": ["cs.CL"],
        "license": CC_BY,
        "first_submitted": "2024-03-10",
    }
    return base | extra


@pytest.mark.parametrize(
    ("record", "ok"),
    [
        (_rec(), True),
        (_rec(license="https://creativecommons.org/licenses/by-sa/4.0"), True),
        (_rec(license="http://creativecommons.org/publicdomain/zero/1.0/"), True),
        (_rec(license="http://arxiv.org/licenses/nonexclusive-distrib/1.0/"), False),
        (_rec(license="http://creativecommons.org/licenses/by-nc-sa/4.0/"), False),
        (_rec(license=None), False),
        (_rec(categories=["cs.LG", "cs.RO"]), False),  # primary category is the first one
        (_rec(first_submitted="2023-12-31"), False),
        (_rec(arxiv="../../etc/passwd"), False),
    ],
)
def test_eligible_needs_primary_category_open_licence_window_and_a_plain_id(record, ok):
    assert rs.eligible(record, "2024-03-01", "2024-04-30") is ok


def test_normalise_title_matches_a_file_name_title_to_an_arxiv_title():
    assert rs.normalise_title("JSONSchemaBench_A_Rigorous_Benchmark") == rs.normalise_title(
        "JSONSchemaBench: A rigorous benchmark"
    )


def test_pick_filters_excludes_library_papers_dedupes_and_nests_sizes():
    records = [_rec(arxiv=f"2403.{n:05d}", title=f"Paper {n}") for n in range(40)]
    records += [records[3]]  # listed twice by OAI
    records += [_rec(arxiv="2403.99999", title="JSONSchemaBench: A Rigorous Benchmark")]
    records += [_rec(arxiv="2403.88888", license=None)]

    picked = rs.pick(
        records,
        exclude_ids={"2403.00007"},
        exclude_titles={"JSONSchemaBench_A_Rigorous_Benchmark"},
        seed=5,
        start="2024-03-01",
        end="2024-04-30",
    )
    ids = [r["arxiv"] for r in picked]

    assert len(ids) == len(set(ids)) == 39
    assert "2403.00007" not in ids and "2403.99999" not in ids and "2403.88888" not in ids
    again = rs.pick(
        list(reversed(records)),
        {"2403.00007"},
        {"JSONSchemaBench_A_Rigorous_Benchmark"},
        5,
        "2024-03-01",
        "2024-04-30",
    )
    assert [r["arxiv"] for r in again] == ids  # input order does not matter


def test_fetcher_downloads_the_pinned_pdf_with_a_unique_name():
    calls = []

    def get(url):
        calls.append(url)
        return b"%PDF-1.7 body"

    fetch = rs.pdf_fetcher(get, now=lambda: "2026-11-21T00:00:00+00:00")
    paper = fetch(_rec(arxiv="2403.01234", version="v3", title="Same: Title"))

    assert calls == ["https://arxiv.org/pdf/2403.01234v3"]
    assert paper.file_name == "Same_Title_2403.01234v3.pdf"
    assert paper.origin == {
        "kind": "arxiv",
        "identifier": "2403.01234v3",
        "url": "https://arxiv.org/pdf/2403.01234v3",
        "license": CC_BY,
        "fetched_at": "2026-11-21T00:00:00+00:00",
    }


def test_fetcher_refuses_a_reply_that_is_not_a_pdf():
    fetch = rs.pdf_fetcher(lambda url: b"<html>rate limited</html>", now=lambda: "t")

    with pytest.raises(FetchError):
        fetch(_rec())


GATE = rs.GATE  # GenerateFlow's threshold, so the summary follows it when it moves


def _row(qid, answerable, hit, rerank_max):
    return SimpleNamespace(
        id=qid, answerable=answerable, expected_source_hit=hit, rerank_max=rerank_max
    ).__dict__


def test_retrieval_summary_counts_hits_and_gate_refusals_within_a_split():
    rows = [
        _row("a1", True, True, 2.0),
        _row("a2", True, False, GATE),  # at the threshold: refused, as in GenerateFlow
        _row("a3", True, True, GATE - 1.4),
        _row("n1", False, None, GATE - 0.4),
        _row("n2", False, None, 1.0),
        _row("n3", False, None, None),  # no rerank scores: the gate cannot fire
        _row("other", True, False, GATE - 5.0),  # not in the split
        {"id": "c1", "answerable": True, "skipped": "conversational"},
    ]

    summary = rs.retrieval_summary(rows, {"a1", "a2", "a3", "n1", "n2", "n3", "c1"})

    assert summary == {
        "answerable": 3,
        "hit_at_5": "2/3",
        "multi_paper_all_sources_at_5": None,  # these rows predate step 38
        "answerable_refused_before_answer": "2/3",
        "unanswerable": 3,
        "unanswerable_refused_before_answer": "1/3",
        "skipped": 1,
    }


def test_the_gate_does_not_refuse_a_question_about_one_named_paper():
    rows = [_row(i, True, True, GATE - 1) | {"about_named_paper": i == "a1"} for i in ("a1", "a2")]

    summary = rs.retrieval_summary(rows, {"a1", "a2"})
    no_context = rs.retrieval_summary([rows[0] | {"context_hits": 0}], {"a1"})

    assert summary["answerable_refused_before_answer"] == "1/2"
    assert no_context["answerable_refused_before_answer"] == "1/1"


def test_parse_records_raises_on_an_oai_error_except_no_records():
    error = (
        '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="{}">x</error></OAI-PMH>'
    )

    assert rs.parse_records(error.format("noRecordsMatch")) == ([], None)
    with pytest.raises(ValueError, match="badResumptionToken"):
        rs.parse_records(error.format("badResumptionToken"))


def test_parse_records_skips_an_unreadable_date_and_orders_versions_by_number():
    bad = _record_xml(arxiv_id="2403.00001", dates=("not a date",))
    # Versions listed out of order, and v10 must beat v2 (not a string comparison).
    shuffled = _record_xml(arxiv_id="2403.00003", dates=()).replace(
        "</id>",
        "</id>"
        '<version version="v10"><date>Sun, 10 Mar 2024 10:00:00 GMT</date></version>'
        '<version version="v1"><date>Fri, 1 Mar 2024 10:00:00 GMT</date></version>'
        '<version version="v2"><date>Sat, 2 Mar 2024 10:00:00 GMT</date></version>',
    )

    records, _ = rs.parse_records(_page(bad, shuffled))

    assert [(r["arxiv"], r["version"], r["first_submitted"]) for r in records] == [
        ("2403.00003", "v10", "2024-03-01")
    ]


def test_normalise_title_ignores_missing_spaces():
    assert rs.normalise_title("Restockandstraighteningsystem") == rs.normalise_title(
        "Restock and Straightening System"
    )


def test_fetcher_refuses_an_unpinned_or_odd_id_before_any_request():
    calls = []
    fetch = rs.pdf_fetcher(lambda url: calls.append(url) or b"%PDF", now=lambda: "t")

    for record in (_rec(arxiv="2403.01234", version=""), _rec(arxiv="../x", version="v1")):
        with pytest.raises(ValueError):
            fetch(record)
    assert calls == []


def test_retrieval_summary_counts_an_empty_context_as_refused_and_needs_rerank_scores():
    rows = [
        _row("a1", True, True, 1.0) | {"context_hits": 0},
        _row("a2", True, True, 1.0) | {"context_hits": 3},
    ]

    assert rs.retrieval_summary(rows, {"a1", "a2"})["answerable_refused_before_answer"] == "1/2"
    with pytest.raises(ValueError, match="reranker was off"):
        rs.retrieval_summary([_row("a1", True, True, None)], {"a1"})


def test_same_title_catches_a_library_file_named_without_the_subtitle():
    library = rs.normalise_title("AI-Powered_Robotic_Systems_for_Intelligent_Retail")

    assert rs.same_title("AI-Powered Robotic Systems for Intelligent Retail: A Survey", library)
    assert not rs.same_title("Robotic Systems", library)  # too short to count as containment
    assert not rs.same_title("Vision Transformers for Retail Shelf Monitoring", library)


def test_pick_keeps_the_newer_version_of_a_paper_listed_twice():
    records = [_rec(version="v1"), _rec(version="v3"), _rec(version="v2")]

    for order in (records, list(reversed(records))):
        picked = rs.pick(order, set(), set(), 1, "2024-03-01", "2024-04-30")
        assert [r["version"] for r in picked] == ["v3"]


def test_build_needs_at_least_one_distractor():
    with pytest.raises(SystemExit):
        rs.main(["build", "--library", "x", "--distractors", "-5"])


def test_pick_checks_its_arguments_before_listing(tmp_path, monkeypatch):
    listed = []
    monkeypatch.setattr(rs, "_list_records", lambda *a: listed.append(a) or [])

    for argv in (
        ["--start", "2025-02-01", "--end", "2025-01-31"],
        ["--end", "2025-05-31", "--until", "2025-04-30"],
        [],  # no library at tmp_path
    ):
        with pytest.raises(SystemExit):
            rs.main(["pick", "--library", str(tmp_path), "--out", str(tmp_path / "o"), *argv])
    assert listed == []


def test_summarize_judges_a_features_file_at_the_gate_of_the_reranker_input_it_recorded(
    tmp_path, capsys
):
    # Step 36: window scores run higher than excerpt scores, so an old (excerpt) file must not be
    # judged at the window's gate. Files from before the setting existed read the excerpt.
    split = json.loads((rs.ROOT / "eval/splits/dev.json").read_text())["ids"][0]
    row = {**_row(split, True, True, -5.0), "context_hits": 3}
    refused = {}
    for name, settings in (
        ("excerpt", {"reranker_input": "excerpt"}),
        ("window", {"reranker_input": "window"}),
        ("old", {}),
    ):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"provenance": {"settings": settings}, "rows": [row]}))
        rs.main(["summarize", "--features", str(path)])
        refused[name] = json.loads(capsys.readouterr().out)["dev"][
            "answerable_refused_before_answer"
        ]
    assert refused == {"excerpt": "0/1", "window": "1/1", "old": "0/1"}


def test_retrieval_summary_counts_multi_paper_questions_only_when_every_paper_is_found():
    rows = [
        {**_row("m1", True, True, 2.0), "n_expected_sources": 2, "all_expected_sources_hit": False},
        {**_row("m2", True, True, 2.0), "n_expected_sources": 2, "all_expected_sources_hit": True},
        {**_row("s1", True, True, 2.0), "n_expected_sources": 1, "all_expected_sources_hit": True},
    ]
    summary = rs.retrieval_summary(rows, {"m1", "m2", "s1"})
    assert summary["hit_at_5"] == "3/3"
    assert summary["multi_paper_all_sources_at_5"] == "1/2"
    # Files from before step 38 do not record it.
    old = rs.retrieval_summary([_row("m1", True, True, 2.0)], {"m1"})
    assert old["multi_paper_all_sources_at_5"] is None
