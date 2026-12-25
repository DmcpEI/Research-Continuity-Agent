"""What people do with RCA, start to finish, in the app as it is built and shipped.

Each journey also checks that the browser reported no error and asked no other computer for
anything (the `page` fixture).
"""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

from tests.browser.chrome import Page
from tests.browser.conftest import App
from tests.pdf_fixtures import make_pdf

FACT = "The bagger seals porous boxes in nine of ten tries."
PAGES = [
    "Bagging starts with a flat bag. A camera finds the rim and two grippers pull it apart. "
    + "The bag is held open by the frame while the arm turns towards the belt. " * 4,
    f"{FACT} Foam cups are closed more often. "
    + "Wet cartons slip and need a second try before the bag can be closed. " * 4,
]
QUESTION = "textarea[aria-label='Ask a question']"


def add(page: Page, folder: Path, name: str, data: bytes | str) -> None:
    path = folder / name
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    page.click("nav a", "Library")
    page.give_files("input[type=file]", path)


def ask(page: Page, question: str) -> None:
    page.click("nav a", "Ask")
    page.write(QUESTION, question)
    page.press("Enter")


def test_a_first_paper_is_added_asked_about_and_read(page: Page, app: App, tmp_path: Path) -> None:
    page.sees("Your library is empty.")
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")

    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")

    # The number leads to the passage, and the passage to its page with the words marked.
    page.click("button.cite", "1")
    page.until("document.activeElement.getAttribute('aria-label') === 'Passage 1'")
    page.click("aside button", "Open bagger, p")
    page.until("document.querySelector('.page-mark') !== null", "the mark on the page")
    marked = page.run("document.querySelector('.page-mark').closest('figure').innerHTML")
    assert "/pages/2" in marked
    page.press("Escape")
    page.click("button", "Back to passages")
    page.until("document.querySelector('[aria-label=Source]') === null")
    page.until("document.activeElement.getAttribute('aria-label').startsWith('Open bagger')")

    # Closed, the panel gives its room back until the passages are asked for.
    page.click("button", "Close passages")
    page.until("document.querySelector('.chat-view .source-panel') === null")
    page.click("button", "Show passages")
    page.until("document.activeElement.getAttribute('aria-label') === 'Passage 1'")

    # It is all still there after a reload.
    page.open(app.url)
    page.sees("Cites 1 passage from 1 paper.")
    page.click("button", "New question")
    page.misses("Cites 1 passage")


def test_a_question_the_library_does_not_answer_is_refused(page: Page, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "What salary does the bagger get?")
    page.sees("Your library does not answer this.")
    assert page.run("document.querySelector('button.cite') === null")


def test_notes_are_kept_apart_updated_and_removed(page: Page, tmp_path: Path) -> None:
    add(page, tmp_path, "C++ notes.md", "The gripper code is slow.")
    page.sees("Added 1 of 1 file.")
    add(page, tmp_path, "C# notes.md", "The belt code is fast.")
    page.sees("Notes 2")
    add(page, tmp_path, "C# notes.md", "The belt code is slow too.")
    page.sees("1 replaced an earlier version.")
    add(page, tmp_path, "broken.json", "{oops")
    page.sees("broken.json is not valid JSON")

    page.click("nav a", "Library")
    page.click("button", "Notes 2")
    page.click("button", "Remove “C++ notes”")
    page.sees("Removed “C++ notes”.")
    assert "Remove “C++ notes” from your library?" in page.dialogs[0]
    page.sees("Notes 1")
    page.click("button.library-open", "C# notes")
    page.sees("The belt code is slow too.")
    # What the browser says about the refused file is expected here.
    page.errors = [error for error in page.errors if "422" not in error]


def test_a_setting_acts_at_once_and_after_a_restart(page: Page, app: App, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    page.click("nav a", "Settings")
    page.choose(".setting select", "Usual length", "Concise")
    page.sees("Saved")

    def last_prompt() -> str:
        return app.model.asked[-1]["messages"][-1]["content"]

    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage")
    assert "Keep the answer short" in last_prompt()

    app.stop()
    app.start()
    page.open(app.url + "/settings")
    page.until("[...document.querySelectorAll('select')].some((s) => s.value === 'concise')")
    page.click("button", "New question")
    app.model.asked.clear()
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage")
    assert "Keep the answer short" in last_prompt()
    # The page asked while the server was away.
    page.errors = [error for error in page.errors if "ERR_CONNECTION_REFUSED" not in error]


def test_a_backup_can_be_downloaded(page: Page, tmp_path: Path) -> None:
    page.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(tmp_path / "down"))
    add(page, tmp_path, "log.md", "The belt is fast.")
    page.sees("Added 1 of 1 file.")
    page.click("nav a", "Settings")
    page.click("button", "Download a backup")
    page.sees("Saved as rca-backup-")
    # The browser may still be writing it when the page has handed it over.
    end = time.monotonic() + 10
    while not (files := list((tmp_path / "down").glob("rca-backup-*.zip"))):
        assert time.monotonic() < end, "no file came"
        time.sleep(0.05)
    assert len(files) == 1
    with zipfile.ZipFile(files[0]) as archive:
        parts = {name.split("/", 1)[1] for name in archive.namelist()}
    assert {"graph.sqlite3", "vectors/chroma.sqlite3", "uploads/log.md"} <= parts


def test_a_task_shows_what_it_did(page: Page, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    page.click("nav a", "Tasks")
    page.write("textarea[aria-label='Describe a task']", "Search for the bagger")
    page.press("Enter")
    page.sees("The passages speak of a bagger.")
    page.sees("search_knowledge_base · success")
    page.sees("Finished with an answer.")
