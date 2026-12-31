"""Step 74a: the number of a paper, and what arXiv and doi.org say about it."""

import json
import urllib.error

import pytest

from rca.contracts.reference import Reference, as_text, is_same_title, new_key
from rca.flows import reference_flow
from rca.flows.fetch_flow import FetchError
from rca.flows.reference_flow import from_csl, look_up, printed_identifier

RECORD = """<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><GetRecord>
<record><metadata><arXiv xmlns="http://arxiv.org/OAI/arXiv/"><id>2309.09182</id>
<created>2024-01-11</created><authors>
<author><keyname>García Ricardez</keyname><forenames>G. A.</forenames></author>
<author><keyname>King</keyname><forenames>M. L.</forenames><suffix>Jr</suffix></author>
<author><keyname>A Consortium</keyname></author></authors>
<title>Optimal Scene
  Graph Planning</title>{more}</arXiv></metadata></record></GetRecord></OAI-PMH>"""
ERROR = (
    '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="idDoesNotExist"/></OAI-PMH>'
)
CSL = {
    "type": "journal-article",
    "title": "Optimal Scene Graph Planning",
    "author": [{"family": "Dai", "given": "Zhirui"}],
    "issued": {"date-parts": [[2023, 12, 4]]},
    "published-print": {"date-parts": [[2024, 2]]},
    "container-title": "IEEE Robotics &amp; Automation Letters",
    "volume": "9",
    "issue": 2,
    "page": "1-8",
    "publisher": "IEEE",
}


def _web(answers):
    asked = []

    def get(url: str) -> bytes:
        asked.append(url)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()

    get.asked = asked
    return get


def _arxiv(more: str = ""):
    return _web([RECORD.replace("{more}", more).encode()])


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("Title\narXiv:2210.17217v2  [cs.RO]  19 Mar 2023", "arXiv:2210.17217"),
        ("arXiv:hep-ex/9901001v1 [hep-ex] 4 Jan 1999", "arXiv:hep-ex/9901001"),
        ("doi: 10.1109/TRO.2021.3097261.", "10.1109/TRO.2021.3097261"),
        ("(https://doi.org/10.3390/bio\ufffemimetics9120747)", "10.3390/biomimetics9120747"),
        ("10.1145/nnnnnnn.nnnnnnn and 10.3390/xxxxx", ""),
        ("Funder 10.13039/100007270) and 10.1145/3728310", "10.1145/3728310"),
        ("10.48550/arXiv.2501.10868", "arXiv:2501.10868"),
        # The stamp first: it was never wrong, a DOI can be that of another paper.
        ("See 10.1145/3728310.\narXiv:2210.17217v2 [cs.RO]", "arXiv:2210.17217"),
        ("Section 10.12 of 2210.17217", ""),
        # One it cites comes before its own.
        ("as in arXiv:1706.03762. 10.1145/3728310", "10.1145/3728310"),
        ("as in arXiv:1706.03762.\narXiv:2210.17217v2 [cs.RO] 19 Mar 2023", "arXiv:2210.17217"),
        ("Preprint arXiv:2210.17217", "arXiv:2210.17217"),
        ("", ""),
    ],
)
def test_the_number_on_the_first_page(page, expected):
    assert printed_identifier(page) == expected


def test_arxiv_gives_names_in_their_parts_and_the_year_of_its_number():
    get = _arxiv()
    found = look_up("arXiv:2309.09182v2", arxiv=get, doi=_web([]))
    assert found == Reference(
        title="Optimal Scene Graph Planning",
        authors=["García Ricardez, G. A.", "King, Jr, M. L.", "A Consortium"],
        year="2023",  # not that of the last version
        arxiv="2309.09182",
    )
    assert "oai:arXiv.org:2309.09182&" in get.asked[0]


@pytest.mark.parametrize(("number", "year"), [("hep-ex/9901001", "1999"), ("cs/0112017", "2001")])
def test_the_year_of_an_old_number(number, year):
    assert look_up(number, arxiv=_arxiv(), doi=_web([])).year == year


def test_the_published_version_is_cited_when_the_authors_named_it():
    get = _web([CSL])
    found = look_up("2309.09182", arxiv=_arxiv("<doi>10.1109/LRA.2023.1</doi>"), doi=get)
    assert found == Reference(
        type="article",
        title="Optimal Scene Graph Planning",
        authors=["Dai, Zhirui"],
        year="2024",
        venue="IEEE Robotics & Automation Letters",
        volume="9",
        number="2",
        pages="1-8",
        publisher="IEEE",
        doi="10.1109/LRA.2023.1",
        arxiv="2309.09182",
    )
    assert get.asked == ["https://doi.org/10.1109/LRA.2023.1"]


@pytest.mark.parametrize(
    "answer",
    [
        CSL | {"title": "Another paper"},
        CSL | {"title": "Optimal Scene Graph Planning in Speech"},
        CSL | {"author": None},
        CSL | {"issued": None, "published-print": None},
        OSError("timed out"),
        b"<html>",
        b"[" * 200_000,
        [1],
    ],
    ids=lambda answer: repr(answer)[:40],
)
def test_else_the_version_on_arxiv_is(answer):
    found = look_up("2309.09182", arxiv=_arxiv("<doi>10.1109/LRA.2023.1</doi>"), doi=_web([answer]))
    assert (found.type, found.year, found.doi, found.arxiv) == ("misc", "2023", "", "2309.09182")
    wrong = _arxiv("<doi>see the journal</doi>")
    assert look_up("2309.09182", arxiv=wrong, doi=_web([])).arxiv == "2309.09182"


def test_what_a_record_does_not_say_is_empty_and_what_is_odd_is_left_out():
    assert from_csl({}, "10.1/x") == Reference()  # not a DOI either
    odd = {
        "type": "posted-content",
        "title": [
            "<i>In vitro</i> &lt;b&gt;tests&lt;/b&gt; &amp;amp; k<n and m>n vector<int>",
            "x",
        ],
        "subtitle": ["Two years on"],
        "author": [
            None,
            {"name": "A Consortium"},
            {"literal": "Robots, Inc."},
            {"family": "Berg", "non-dropping-particle": "van den", "given": "A.\u0000\u200b"},
            {"family": "King", "suffix": "Jr."},
            {"family": "King", "given": "Martin L., Jr."},
            {"family": "Acme, Inc.", "given": "A."},
            {"family": "D" * 400},
            {"family": "King, Jr.", "given": "M. L."},
            {"name": "*"},
            {"name": "—"},
            {},
        ],
        "issued": {"date-parts": [[None]]},
        "volume": True,
        "page": None,
        "article-number": "e12",
        "publisher": 3,
        "container-title": [],
    }
    assert from_csl(odd, "10.1234/x") == Reference(
        title="In vitro tests & k<n and m>n vector<int>: Two years on",
        authors=[
            "A Consortium",
            "{Robots, Inc.}",
            "van den Berg, A.",
            "King",
            "King, Jr., Martin L.",
            "Acme, Inc., A.",
            "King, Jr., M. L.",
        ],
        pages="e12",
        doi="10.1234/x",
    )
    # One field that is too long takes no other with it.
    long = from_csl(CSL | {"volume": "9" * 60}, "10.1234/x")
    assert (long.volume, long.authors, long.year) == ("", ["Dai, Zhirui"], "2024")
    many = from_csl(CSL | {"author": [{"family": f"A{n}"} for n in range(11_000)]}, "10.1234/x")
    assert len(many.authors) == 10_000
    assert from_csl({"subtitle": "Alone"}, "10.1234/x").title == ""


def _status(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://doi.org/x", code, "no", None, None)


@pytest.mark.parametrize(
    ("answer", "status"),
    [(_status(404), 404), (_status(406), 404), (_status(500), 502), (OSError("x"), 502)]
    + [(b"<html>", 502), ([1], 502), (b"[" * 200_000, 502)],
    ids=lambda value: repr(value)[:40],
)
def test_why_there_are_no_details(answer, status):
    with pytest.raises(FetchError) as error:
        look_up("10.1234/x", arxiv=_web([]), doi=_web([answer]))
    assert error.value.status == status


@pytest.mark.parametrize(
    ("answer", "status"),
    [(ERROR.encode(), 404), (b"busy", 502)]
    + [
        (f'<?xml version="1.0" encoding="{one}"?><a/>'.encode(), 502)
        for one in ("utf-7", "hex", "no")
    ],
)
def test_why_arxiv_has_none(answer, status):
    with pytest.raises(FetchError) as error:
        look_up("2309.09182", arxiv=_web([answer]), doi=_web([]))
    assert error.value.status == status


def test_doi_org_is_asked_for_a_record_and_not_for_the_page(monkeypatch):
    asked = []
    monkeypatch.setattr(
        reference_flow, "http_get", lambda url, accept, timeout: asked.append(accept) or b"{}"
    )
    look_up("10.1234/x")
    assert asked == ["application/vnd.citationstyles.csl+json"]


@pytest.mark.parametrize(
    ("one", "other", "is_same"),
    [
        ("AutoBag: Learning to Open", "Autobag — learning to open", True),
        ("Attention Is All You Need", "Attention Is All You Need In Speech Separation", False),
        ("Éclair", "Eclair", True),
        ("LLM-Pack: Intuitive Grocery", "IPACK: Intuitive Grocery", False),
        ("Packing", "Packing with a robot", False),  # too short to say
        ("Grasping in deep clutter: Part I", "Grasping in deep clutter: Part II", False),
        ("Programming in C++", "Programming in C#", False),
        ("", "", False),
        ("抓取", "抓取", True),
    ],
)
def test_which_titles_name_one_paper(one, other, is_same):
    assert is_same_title(one, other) is is_same


def test_keys_are_plain_and_no_two_are_the_same():
    paper = Reference(title="On the Ångström scale", authors=["Sørensen-Łuk, P."], year="2024")
    assert new_key(paper, "", []) == "sorensenluk2024angstrom"
    assert new_key(paper, "", ["sorensenluk2024angstrom"]) == "sorensenluk2024angstromb"
    taken = {new_key(paper, "", []) + end for end in ["", *"bcdefghijklmnopqrstuvwxyz", "-27"]}
    assert new_key(paper, "", taken) == "sorensenluk2024angstrom-28"
    assert new_key(Reference(), "The 3D of it", []) == "3d"
    assert new_key(Reference(authors=["王, 伟"]), "抓取", []) == "paper"


def test_a_reference_takes_only_what_a_file_can_hold():
    kept = Reference(title=" A\n b\u0000\ud800 ", url="https://a.org/x")
    assert (kept.title, kept.url) == ("A b", "https://a.org/x")
    assert Reference(of_a_later_version="x") == Reference()
    for wrong in (
        {"year": "24"},
        {"key": "a,b"},
        {"key": "a b"},
        {"url": "javascript:x"},
        {"doi": "see"},
        {"authors": [""]},
        {"authors": [", A."]},
        {"year": "1٢٣٤"},
    ):
        with pytest.raises(ValueError):
            Reference(**wrong)
    assert as_text(3) == ""
