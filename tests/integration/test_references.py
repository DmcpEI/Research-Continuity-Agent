"""Step 74a: the details of a reference, kept with the paper."""

import io
import sqlite3
import zipfile

import pytest

from rca.contracts.reference import Reference
from rca.flows.fetch_flow import FetchError
from tests.integration.test_paper_work import Library, library  # noqa: F401
from tests.pdf_fixtures import make_pdf

TEXT = "arXiv:2309.09182v2 [cs.RO] 11 Jan 2024. Robots pack crates into large boxes every day."
FOUND = Reference(title="Boxbot", authors=["Dai, Z.", "Asghar, A."], year="2023")
EMPTY = Reference().model_dump()


def read(library: Library, paper: str) -> dict:  # noqa: F811
    reply = library.client.get(f"/references/{paper}")
    assert reply.status_code == 200, reply.text
    return reply.json()


def keep(library: Library, paper: str, before: dict | None = None, **details):  # noqa: F811
    body = {"reference": details, "before": before}
    return library.client.patch(f"/references/{paper}", json=body)


def look_up(library: Library, paper: str, identifier: str = "2309.09182"):  # noqa: F811
    body = {"source_id": paper, "identifier": identifier}
    return library.client.post("/references/lookup", json=body)


def test_details_that_fit_the_title_are_kept_at_once(library) -> None:  # noqa: F811
    paper, asked = library.add("boxbot.pdf", TEXT), []
    library.find = lambda identifier: asked.append(identifier) or FOUND
    assert read(library, paper) == {"reference": None, "identifier": "arXiv:2309.09182"}

    answer = look_up(library, paper, "arXiv:2309.09182").json()
    kept = FOUND.model_dump() | {"key": "dai2023boxbot"}
    assert answer == {"found": kept, "fits": True, "is_kept": True}
    assert read(library, paper)["reference"] == kept
    assert library.client.get("/sources").json()[0]["reference"] == kept
    assert asked == ["arXiv:2309.09182"]  # the number, and nothing of the paper

    # Another time they are only shown: the user may have changed them.
    library.find = lambda _: FOUND.model_copy(update={"year": "2024"})
    answer = look_up(library, paper).json()
    assert (answer["found"]["year"], answer["is_kept"]) == ("2024", False)
    assert read(library, paper)["reference"] == kept


def test_details_of_another_paper_are_only_shown(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    library.find = lambda _: FOUND.model_copy(update={"title": "Another paper"})
    answer = look_up(library, paper).json()
    assert (answer["fits"], answer["is_kept"]) == (False, False)
    library.find = lambda _: Reference(title="Boxbot")  # a record that says nothing
    assert look_up(library, paper).json()["is_kept"] is False
    assert read(library, paper)["reference"] is None


def test_while_the_user_writes_nothing_is_kept_by_itself(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    library.find = lambda _: FOUND
    body = {"source_id": paper, "identifier": "2309.09182", "may_keep": False}
    answer = library.client.post("/references/lookup", json=body).json()
    assert (answer["found"]["year"], answer["fits"], answer["is_kept"]) == ("2023", True, False)
    assert read(library, paper)["reference"] is None


def test_what_a_later_version_kept_can_be_changed(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    keep(library, paper, year="2023")
    with sqlite3.connect(library.settings.graph_db_path) as connection:
        connection.execute("UPDATE paper_work SET reference = json_set(reference, '$.isbn', '1')")
    now = read(library, paper)["reference"]
    assert keep(library, paper, now, **(now | {"year": "2024"})).status_code == 200


def test_why_there_was_no_look_up(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    note = library.add("a.md")

    def nothing(_: str):
        raise FetchError(404, "arXiv has no paper 2309.09182.")

    library.find = nothing
    refused = look_up(library, paper)
    assert (refused.status_code, refused.json()["detail"]) == (
        404,
        "arXiv has no paper 2309.09182.",
    )
    assert look_up(library, note).status_code == 404
    assert library.client.get(f"/references/{note}").status_code == 404
    library.find = lambda _: pytest.fail("asked")
    assert library.client.patch("/settings", json={"enable_downloads": False}).status_code == 200
    assert look_up(library, paper).status_code == 403


def test_a_paper_removed_while_it_is_looked_up(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)

    def slow(_: str) -> Reference:
        library.client.delete(f"/sources/{paper}")
        return FOUND

    library.find = slow
    assert look_up(library, paper).status_code == 404
    assert keep(library, paper, year="2020").status_code == 404
    assert library.add("boxbot.pdf", TEXT) == paper
    assert read(library, paper)["reference"] is None


def test_the_key_stays_and_is_no_others(library) -> None:  # noqa: F811
    one, other = library.add("boxbot.pdf", TEXT), library.add("boxbot two.pdf", TEXT + " Again.")
    first = keep(library, one, title="Boxbot", authors=["Dai, Z."], year="2023").json()["reference"]
    assert first["key"] == "dai2023boxbot"
    second = keep(library, other, title="Boxbot", authors=["Dai, Z."], year="2023").json()
    assert second["reference"]["key"] == "dai2023boxbotb"

    changed = keep(library, one, first, title="Boxbot", authors=["Dai, Zhirui"], year="2024").json()
    assert changed["reference"]["key"] == "dai2023boxbot"  # a thesis cites it so
    now = changed["reference"]
    assert keep(library, one, now, **(now | {"key": "Mine:24"})).status_code == 200
    taken = keep(library, other, second["reference"], **(second["reference"] | {"key": "MINE:24"}))
    assert taken.status_code == 422
    assert "“MINE:24” is the key of “boxbot”" in taken.json()["detail"]


def test_two_windows(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    first = keep(library, paper, year="2023").json()["reference"]
    assert keep(library, paper, year="2020").status_code == 409  # it did not see the first
    again = keep(library, paper, year="2023")  # sent twice, as after a reply that was lost
    assert (again.status_code, again.json()["reference"]) == (200, first)
    assert keep(library, paper, first, year="2024").status_code == 200
    assert keep(library, paper, first, year="2025").status_code == 409
    assert read(library, paper)["reference"]["year"] == "2024"


def test_they_can_be_emptied_and_what_is_wrong_is_refused(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    first = keep(library, paper, year="2023").json()["reference"]
    assert keep(library, paper, first, year="now").status_code == 422
    second = keep(library, paper, first, title="Only a title", key="Mine24").json()["reference"]
    assert (second["title"], second["key"], second["year"]) == ("Only a title", "Mine24", "")
    assert keep(library, paper, second).json() == {"reference": None}
    assert read(library, paper)["reference"] is None


def test_they_outlast_a_new_version_and_a_restart_and_go_with_the_paper(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    kept = keep(library, paper, year="2023", authors=["Dai, Z."]).json()["reference"]
    library.client.patch(f"/paper-work/{paper}", json={"notes": "Mine."})
    path = library.folder / "papers" / "boxbot.pdf"
    path.parent.mkdir()
    for text in (TEXT, TEXT + " A new version."):
        path.write_bytes(make_pdf([text]))
        assert library.ingest.ingest_path(path).source_id == paper
    library.open()
    assert read(library, paper)["reference"] == kept
    assert library.work(paper)["notes"] == "Mine."

    zipped = zipfile.ZipFile(io.BytesIO(library.client.get("/library/backup").content))
    name = next(name for name in zipped.namelist() if name.endswith("graph.sqlite3"))
    copy = library.folder / "copy.sqlite3"
    copy.write_bytes(zipped.read(name))
    with sqlite3.connect(copy) as connection:
        ((backed_up,),) = connection.execute("SELECT reference FROM paper_work").fetchall()
    assert '"Dai, Z."' in backed_up

    library.client.delete(f"/sources/{paper}")
    library.add("boxbot.pdf", TEXT)
    assert read(library, paper)["reference"] is None


def test_a_library_of_an_earlier_version(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    library.client.patch(f"/paper-work/{paper}", json={"notes": "Mine."})
    with sqlite3.connect(library.settings.graph_db_path) as connection:
        connection.execute("ALTER TABLE paper_work DROP COLUMN reference")
    library.open()
    assert read(library, paper)["reference"] is None
    assert keep(library, paper, year="2023").status_code == 200
    assert library.work(paper)["notes"] == "Mine."


def test_a_paper_whose_pdf_is_gone_can_have_details(library) -> None:  # noqa: F811
    paper = library.add("boxbot.pdf", TEXT)
    for pdf in library.folder.rglob("*.pdf"):
        pdf.unlink()
    assert read(library, paper) == {"reference": None, "identifier": ""}
    assert keep(library, paper, year="2023").status_code == 200
