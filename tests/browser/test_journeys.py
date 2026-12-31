"""What people do with RCA, start to finish, in the app as it is built and shipped.

Each journey also checks that the browser reported no error and asked no other computer for
anything (the `page` fixture).
"""

from __future__ import annotations

import json
import sqlite3
import time
import zipfile
from pathlib import Path

from tests.browser.chrome import Chrome, Page, wait_until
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
    # One press opens the file chooser; a browser refuses that when it is not part of the press.
    page.call("Page.setInterceptFileChooserDialog", enabled=True)
    page.click("button", "Add papers")
    page.until("location.pathname === '/library'")
    assert page.choosers == 1
    page.call("Page.setInterceptFileChooserDialog", enabled=False)
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")

    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")

    # A number stays on the line of its word, whatever the width; and the full stop after it too.
    alone = page.run("""(() => {
      const prose = document.querySelector('.answer-prose'), alone = [];
      const line = (node, at) => {
        const range = document.createRange();
        range.setStart(node, at);
        range.setEnd(node, at + 1);
        return range.getBoundingClientRect().bottom;
      };
      for (let width = 560; width > 200; width -= 1) {
        prose.style.width = `${width}px`;
        for (const cite of prose.querySelectorAll('.cite')) {
          const texts = document.createTreeWalker(prose, NodeFilter.SHOW_TEXT);
          let before, after;
          for (let node = texts.nextNode(); node; node = texts.nextNode()) {
            if (cite.contains(node) || !node.data.replace(/\\u2060/g, '')) continue;
            if (cite.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING) before = node;
            else after ??= node;
          }
          const own = cite.getBoundingClientRect().bottom;
          const word = before.data.replace(/\\u2060+$/, '').length - 1;
          if (Math.abs(line(before, word) - own) > 12 || (after && Math.abs(line(after, 0) - own) > 12))
            alone.push(width);
        }
      }
      prose.style.width = '';
      return alone;
    })()""")
    assert alone == []
    copied = page.run("""(() => {
      getSelection().selectAllChildren(document.querySelector('.answer-prose'));
      const text = getSelection().toString();
      getSelection().removeAllRanges();
      return text;
    })()""")
    assert "tries" in copied
    assert "\u2060" not in copied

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
    page.until(f"document.activeElement === document.querySelector({QUESTION!r})")

    # From another page too: the cursor is where the question goes.
    page.click("nav a", "Library")
    page.click("button", "New question")
    page.until(f"document.activeElement === document.querySelector({QUESTION!r})")


def test_a_question_the_library_does_not_answer_is_refused(page: Page, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "What salary does the bagger get?")
    page.sees("Your library does not answer this.")
    assert page.run("document.querySelector('button.cite') === null")


def test_a_follow_up_says_how_it_was_read(page: Page, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")
    page.misses("Read as:")
    ask(page, "And when it rains?")
    page.sees("Read as: “How often does the bagger seal porous boxes when it rains?”")


def test_a_paper_is_read_from_the_library_and_keeps_its_place(page: Page, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf([*PAGES, *PAGES, *PAGES, *PAGES]))
    page.sees("Added 1 of 1 file.")
    page.click("button.library-open", "bagger")
    count = 4 * len(PAGES)
    page.until(f"document.querySelectorAll('.paper-page').length === {count}")

    # What stands in the middle: the page and how far down it.
    middle = """(() => {
      const view = document.querySelector('.paper-pages');
      const at = view.scrollTop + view.clientHeight / 2;
      const pages = [...view.children];
      const index = pages.findIndex((page) => page.offsetTop + page.offsetHeight >= at);
      return index + 1 + (at - pages[index].offsetTop) / pages[index].offsetHeight;
    })()"""
    number = "document.querySelector('.paper-bar input').value"
    settled = "new Promise((done) => setTimeout(done, 300))"
    # Near the end: when the pages shrink, the browser itself moves the scroll there.
    page.run(
        f"document.querySelectorAll('.paper-page')[{count - 2}].scrollIntoView({{block: 'center'}});"
        f"{settled}"
    )
    place = page.run(middle)
    for press in ("Full width", "Side by side", "+", "+", "Full width", "Side by side", "−", "−"):
        page.click(".source-panel button", press)
        page.run(settled)
        assert abs(page.run(middle) - place) < 0.02, press
        assert int(page.run(number)) in (int(place), int(place) + 1), press
    page.run(f"document.querySelector('.paper-pages').scrollTop = 1e6; {settled}")
    assert page.run(number) == str(count)


def test_words_of_a_page_are_selected_and_copied(page: Page, app: App, tmp_path: Path) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    page.click("button", "bagger")
    page.until("document.querySelectorAll('.paper-page').length === 2")
    (source,) = app.ask("GET", "/sources")
    words = app.ask("GET", f"/source-words/{source['id']}?page=1")["words"]
    assert [word["text"] for word in words[:6]] == [
        "Bagging",
        "starts",
        "with",
        "a",
        "flat",
        "bag.",
    ]
    left, top, width, height = page.run("""(() => {
      const { x, y, width, height } = document.querySelector('.paper-page').getBoundingClientRect();
      return [x, y, width, height];
    })()""")

    def middle(word: int) -> tuple[float, float]:
        box = words[word]["boxes"][0]
        across, down = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        return left + across * width, top + down * height

    page.run("navigator.clipboard.writeText = async (text) => { window.copied = text }")
    page.until("document.querySelector('.paper-page img').complete")
    page.drag(middle(1), middle(4))
    page.click("button", "Copy quote")
    page.until("window.copied")
    assert page.run("window.copied") == "“starts with a flat” (bagger, p. 1)"
    page.click(".selection-bar button", "Highlight")
    page.click(".highlight-kinds button", "Method")
    page.write(".highlight-card textarea", "Why flat?")
    page.press("Escape")
    page.until("document.querySelector('.paper-highlights')?.innerText.includes('Why flat?')")
    page.run("location.reload()")
    page.until("document.querySelectorAll('.page-highlight.is-purple').length === 1")
    page.click(".paper-highlights button", "starts with a flat")
    page.until("document.activeElement.innerText === 'Method'")
    page.press("Escape")
    page.until("document.querySelector('.highlight-card') === null")
    page.click(".highlight-tag", "M")
    page.until("document.querySelector('.highlight-card') !== null")
    page.run("navigator.clipboard.writeText = async (text) => { window.copied = text }")
    page.click(".selection-bar button", "Ask about this")
    page.write("#question", "What does it start with?")
    page.press("Enter")
    page.until("document.querySelector('.turn .answer') !== null")
    assert "starts with a flat" in page.run("document.querySelector('.question-words').innerText")
    page.click(".question-words", "starts with a flat")
    page.until("document.querySelectorAll('.source-panel .page-mark').length > 0")


def test_a_passage_stays_in_view_beside_a_scrollbar_that_takes_room(
    page: Page, tmp_path: Path
) -> None:
    """As with a mouse on macOS, and on Windows and Linux; this browser hides its own."""
    texts = [f"Part {n} is about belt {n * 7} and arm {n * 13}. " * 25 for n in range(1, 12)]
    texts[7] = f"{FACT} " + texts[7]
    add(page, tmp_path, "bagger.pdf", make_pdf(texts))
    page.sees("Added 1 of 1 file.")
    page.run("""(() => {
      const style = document.createElement('style');
      style.textContent = '.paper-pages { overflow-y: auto; } .paper-pages:has(figure)'
        + ' { border-right: 15px solid transparent; }';
      document.head.append(style);
    })()""")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")
    page.click("aside button", "Open bagger, p")
    page.sees("Marked on page 8 of 11.")
    in_view = """(() => {
      const view = document.querySelector('.paper-pages').getBoundingClientRect();
      const mark = document.querySelector('.page-mark').getBoundingClientRect();
      return mark.top >= view.top && mark.bottom <= view.bottom;
    })()"""
    for press in (None, "Full width", "+", "+", "Side by side", "−", "−"):
        if press:
            page.click(".source-panel button", press)
        page.run("new Promise((done) => setTimeout(done, 300))")
        assert page.run(in_view), press
        assert page.run("document.querySelector('.paper-bar input').value") == "8", press
        # The question under a paper in full width can be neither seen nor reached.
        under = page.run(f"getComputedStyle(document.querySelector({QUESTION!r})).visibility")
        is_full = page.run("document.querySelector('.is-full-width') !== null")
        assert under == ("hidden" if is_full else "visible"), press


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


def test_a_note_is_written_in_two_windows_and_nothing_is_lost(
    page: Page, chrome: Chrome, app: App
) -> None:
    text, saved = "textarea.note-writing", ".note-bar [role=status]"
    page.open(f"{app.url}/library")
    page.click("button", "Notes 0")
    page.click("button", "New note")
    page.write("input.note-title", "Foam cups")
    page.press("Enter")
    page.write(text, "The gripper slips.")
    page.until(f"document.querySelector('{saved}').innerText === 'Saved'")
    (note,) = app.ask("GET", "/sources")
    assert note["title"] == "Foam cups"
    with chrome.second_window() as other:
        other.open(f"{app.url}/library?paper={note['id']}")
        other.click("button", "Write")
        other.write(text, " With tape it holds.")
        other.until(f"document.querySelector('{saved}').innerText === 'Saved'")
        page.call("Page.bringToFront")
        page.run(f"document.querySelector('{text}').focus()")
        page.write(text, " Only on foam.")
        if "With tape" not in page.run(f"document.querySelector('{text}').value"):
            # The window had not looked at the library again before the typing began.
            page.sees("This note was changed in another window.")
            page.click("button", "Save mine")
        page.until(f"document.querySelector('{saved}').innerText === 'Saved'")
        assert other.errors == []
    now = app.ask("GET", f"/note-text/{note['id']}")["text"]
    assert "Only on foam." in now
    versions = app.ask("GET", f"/note-versions/{note['id']}")["versions"]
    kept = [app.ask("GET", f"/note-version/{v['id']}/{note['id']}")["text"] for v in versions]
    assert any("With tape it holds." in text for text in [now, *kept])

    app.stop()
    app.start()
    page.open(f"{app.url}/library")
    page.click("button", "Notes 1")
    page.click("button.library-open", "Foam cups")
    page.sees("Only on foam.")
    page.errors = [error for error in page.errors if "409" not in error]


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


def test_questions_are_there_in_another_browser_and_after_a_restart(
    page: Page, app: App, tmp_path: Path
) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")
    kept = "JSON.parse(localStorage.getItem('rca-conversations')).messagesByConversation"
    page.until(f"Object.keys({kept}).length === 0")  # the library has it, so the browser lets go

    page.call("Storage.clearDataForOrigin", origin=app.url, storageTypes="local_storage")
    app.stop()
    app.start()
    page.open(app.url)
    page.click(".recent-open", "How often does the bagger seal porous boxes")
    page.sees("Cites 1 passage from 1 paper.")

    page.click("button[aria-label^='Delete “How often']")
    page.sees("Deleted “How often")
    page.open(app.url)
    page.sees("Questions you ask appear here.")
    assert app.ask("GET", "/conversations") == {"conversations": []}
    page.errors = [error for error in page.errors if "ERR_CONNECTION_REFUSED" not in error]


def test_what_an_earlier_version_kept_in_the_browser_is_taken_over(page: Page, app: App) -> None:
    said = [
        {"id": "u1", "role": "user", "content": "Is it dry?", "timestamp": "2026-12-01T10:00:00Z"},
        {"id": "a1", "role": "assistant", "content": "No.", "timestamp": "2026-12-01T10:00:09Z"},
    ]
    about = {"id": "conv-5", "title": "Is it dry", "timestamp": "2026-12-01T10:00:00Z"}
    old = {
        "conversations": [about | {"messageCount": 2}],
        "messagesByConversation": {"conv-5": said},
        "selectedSourceByConversation": {},
        "activeConversationId": "conv-5",
    }
    # From a page with the same browser store and no app that writes to it too.
    page.call("Page.navigate", url=f"{app.url}/api/settings")
    page.until("location.pathname === '/api/settings' && document.readyState === 'complete'")
    page.run(f"localStorage.setItem('rca-conversations', {json.dumps(json.dumps(old))})")
    page.open(app.url)
    page.sees("Is it dry?")
    page.until("!localStorage.getItem('rca-conversations').includes('Is it dry?')")
    [found] = app.ask("GET", "/conversations")["conversations"]
    assert found["about"] == {key: about[key] for key in ("title", "timestamp")}
    assert [message["content"] for message in found["messages"]] == ["Is it dry?", "No."]
    # The browser looked for an icon of that page, which has none.
    page.errors = [error for error in page.errors if "/favicon.ico" not in error]


def test_two_windows_keep_what_both_ask(
    page: Page, chrome: Chrome, app: App, tmp_path: Path
) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage")
    with chrome.second_window() as other:
        other.open(app.url)
        other.sees("Cites 1 passage")
        for window in (page, other):  # both ask, and are answered, in the same millisecond
            window.run("{ const now = Date.now(); Date.now = () => Math.ceil(now / 1e6) * 1e6 }")
        for window, question in ((page, "What seals foam cups?"), (other, "Which cartons slip?")):
            window.write(QUESTION, question)
            window.press("Enter")

        def kept() -> list[dict]:
            found = app.ask("GET", "/conversations")["conversations"]
            return found[0]["messages"] if found else []

        wait_until(lambda: len(kept()) == 6, "both answers in the library")
        assert [message["role"] for message in kept()] == ["user", "assistant"] * 3

        # Deleted in one window and asked on in the other: Undo gives back all of it.
        page.call("Page.bringToFront")
        page.sees("Which cartons slip?")
        page.click("button[aria-label^='Delete “How often']")
        page.sees("Deleted “How often")
        other.call("Page.bringToFront")
        ask(other, "Is the belt wet?")
        wait_until(lambda: len(kept()) == 8, "the last answer in the library")
        page.call("Page.bringToFront")
        page.click("button", "Undo")
        page.sees("Is the belt wet?")
        assert len(kept()) == 8
        assert page.run("document.querySelectorAll('.recent-open').length") == 1
        assert other.errors == []


def test_an_old_question_is_found_and_renamed(page: Page, chrome: Chrome, app: App) -> None:
    def said(number: int, question: str, answer: str) -> list[dict]:
        at = f"2026-12-0{number}T10:00:00Z"
        asked = {"id": f"q{number}", "role": "user", "content": question, "timestamp": at}
        reply = {"id": f"a{number}", "role": "assistant", "content": answer, "timestamp": at}
        return [asked, reply | {"outcome": "answered"}]

    long = "It depends on the belt.\n\n" * 40
    talks = {
        "old": said(1, "Why?", long)
        + said(2, "And wet?", "**Zürich** keeps it dry.")
        + said(3, "So?", long),
        "new": said(4, "Is it fast?", long),
    }
    for name, messages in talks.items():
        about = {
            "title": messages[0]["content"].rstrip("?"),
            "timestamp": messages[-1]["timestamp"],
        }
        change = {"about": about, "messages": messages, "is_whole": True}
        app.ask("PUT", f"/conversations/{name}", change)
    page.open(f"{app.url}/library")
    page.sees("Is it fast")
    page.write(".recent-find input", "zurich dry")
    page.sees("1 found")
    page.click(".recent-open", "Zürich keeps it dry")
    page.sees("Zürich keeps it dry.")
    top = "document.getElementById('turn-q2').getBoundingClientRect().top"
    page.until(f"Math.abs({top}) < 200", "the question at the top")

    # A click on the next result leaves the name field of this one, and lands where it was aimed.
    page.click("nav a", "Library")
    page.click(".recent-find input")
    page.press("Escape")
    page.write(".recent-find input", "belt")
    page.sees("2 found")
    page.click("button[aria-label='Rename “Is it fast”']")
    page.until("document.activeElement.closest('.recent-name') !== null", "the name field")
    page.click(".recent-open", "Why")
    page.until("location.pathname === '/'", "the result to open")

    with chrome.second_window() as other:
        other.open(app.url)
        other.sees("Is it fast")
        page.call("Page.bringToFront")
        page.click("button[aria-label='Rename “Why”']")
        page.write(".recent-name input", "Chapter 3")
        page.press("Enter")
        wait_until(
            lambda: "Chapter 3" in json.dumps(app.ask("GET", "/conversations")),
            "the name in the library",
        )
        other.call("Page.bringToFront")
        other.sees("Chapter 3")
        assert other.errors == []


def test_a_window_closed_after_a_deletion_does_not_delete_what_is_asked_later(
    page: Page, chrome: Chrome, app: App, tmp_path: Path
) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage")
    with chrome.second_window() as other:
        other.open(app.url)
        other.click("button[aria-label^='Delete “How often']")
        other.sees("Deleted “How often")  # Undo is still offered when it closes
    page.call("Page.bringToFront")
    ask(page, "What seals foam cups?")
    page.sees("What seals foam cups?")
    page.until(
        "!document.body.innerText.includes('Searching') && !document.querySelector('.pending')"
    )

    def asked() -> list[str]:
        found = app.ask("GET", "/conversations")["conversations"]
        said = [message for item in found for message in item["messages"]]
        return [message["content"] for message in said if message["role"] == "user"]

    wait_until(lambda: "What seals foam cups?" in asked(), "the question in the library")
    page.open(app.url)
    page.until(
        "JSON.parse(localStorage.getItem('rca-conversations')).deleted.length === 0"
        " && document.querySelectorAll('.recent-open').length === 1"
    )
    assert "What seals foam cups?" in asked()
    # "Deleted elsewhere", when it was asked before this window had looked at the list again.
    page.errors = [error for error in page.errors if "404 (Not Found)" not in error]


def test_what_was_kept_is_found_again_in_the_notebook(page: Page, app: App, tmp_path: Path) -> None:
    page.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(tmp_path / "down"))
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")
    save = ".save-button[aria-pressed='{}']"
    page.click(save.format("false"))
    page.until(f"document.querySelector({save.format('true')!r}) !== null")
    page.run("location.reload()")
    page.until(f"document.querySelector({save.format('true')!r}) !== null")

    (source,) = app.ask("GET", "/sources")
    place = {"first_page": 2, "first_word": 0, "last_page": 2, "last_word": 9}
    words = {"source_id": source["id"], "kind": "result", "place": place, "text": FACT}
    app.ask("POST", "/highlights", words)
    app.ask("PATCH", f"/paper-work/{source['id']}", {"notes": "Compare with the crate paper."})
    page.click("nav a", "Notebook")
    page.sees("3 entries")
    page.write(".notebook-bar input[type=search]", "compare CRATE")
    page.sees("1 of 3 entries")
    page.click(".notebook-tags button", "Add tag")
    page.call("Input.insertText", text="Chapter 3")
    page.press("Enter")
    page.until("document.querySelector('.notebook-tag')?.innerText.includes('Chapter 3')")
    page.press("Escape")
    page.click("button", "Show all")
    page.click(".notebook-open", "How often does the bagger")
    page.sees("Answered by")
    page.click(".notebook-answer button", "Open bagger, p")
    page.sees("Marked on page 2 of 2.")
    page.click(".notebook-open", FACT)
    page.until("document.querySelectorAll('.source-panel .page-highlight.is-green').length > 0")
    page.click("button", "Export as Markdown")
    wait_until(lambda: list((tmp_path / "down").glob("rca-notebook-*.md")), "the file")
    (file,) = (tmp_path / "down").glob("rca-notebook-*.md")
    wait_until(lambda: "Chapter 3" in file.read_text(), "the whole file")
    assert "Compare with the crate paper." in file.read_text()
    assert FACT in file.read_text()

    # The conversation and the paper go; the answer stays, and says what it has lost.
    for conversation in app.ask("GET", "/conversations")["conversations"]:
        app.ask("DELETE", f"/conversations/{conversation['id']}")
    app.ask("DELETE", f"/sources/{source['id']}")
    page.run("location.reload()")
    page.sees("1 entry")
    page.click(".notebook-open", "How often does the bagger")
    page.click(".notebook-answer button", "Open bagger, p")
    page.sees("This passage is no longer in your library.")
    page.sees("This source is no longer in your library.")


def test_a_decision_leads_to_what_it_rests_on_and_back(
    page: Page, app: App, tmp_path: Path
) -> None:
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    ask(page, "How often does the bagger seal porous boxes?")
    page.sees("Cites 1 passage from 1 paper.")
    page.click(".answer-foot button", "Use in…")
    page.call("Input.insertText", text="Seal porous boxes twice")
    page.click(".use-in button", "New decision")
    page.sees("Used in “Seal porous boxes twice”.")
    page.until("document.querySelector(\".save-button[aria-pressed='true']\") !== null")

    # A highlight, linked from its card in the paper.
    (source,) = app.ask("GET", "/sources")
    place = {"first_page": 2, "first_word": 0, "last_page": 2, "last_word": 9}
    words = {"source_id": source["id"], "kind": "result", "place": place, "text": FACT}
    app.ask("POST", "/highlights", words)
    page.click("nav a", "Library")
    page.click(".library-list button", "bagger")
    page.click(".paper-highlights button", FACT)
    page.click(".highlight-card button", "Use in…")
    page.call("Input.insertText", text="porous")
    page.click(".highlight-card .use-in button", "Seal porous boxes twice")
    page.until("document.querySelector('.highlight-card .used-in') !== null")

    # Back from the paper, and from there to each of the two.
    page.click("[aria-labelledby=paper-entries] .paper-questions button", "Seal porous boxes twice")
    page.sees("1 of 3 entries")
    page.sees("To decide")
    assert page.run("document.querySelectorAll('.entry-links li').length") == 2
    page.click(".entry-links button", FACT)
    page.until("document.querySelectorAll('.source-panel .page-highlight.is-green').length > 0")
    page.click(".entry-links button", "How often does the bagger")
    page.sees("Answered by")

    # Words written in the form are not lost to Escape, and the paper can go without the decision.
    page.click(".used-in button", "Seal porous boxes twice")
    page.click(".entry-opened button", "Edit")
    page.call("Input.insertText", text=", once each side")
    page.press("Enter")
    page.until("document.querySelector('dialog') === null")
    page.sees("Seal porous boxes twice, once each side")

    # Back with the form open: the page behind it goes, the form and the app stay usable.
    page.click("nav a", "Library")
    page.click("nav a", "Notebook")
    page.click(".library-add button", "New entry")
    page.call("Input.insertText", text="Half a thought")
    page.run("history.back()")
    page.until("location.pathname === '/library'")
    page.click(".entry-dialog button", "Cancel")
    page.until("document.querySelector('dialog') === null")
    assert "Discard what you wrote?" in page.dialogs
    page.click("nav a", "Notebook")
    page.click(".notebook-open", "Seal porous boxes twice, once each side")
    page.sees("Seal porous boxes twice, once each side")
    app.ask("DELETE", f"/sources/{source['id']}")
    page.run("location.reload()")
    page.click(".notebook-open", "Seal porous boxes twice, once each side")
    page.sees("no longer there")
    page.sees(FACT)


def test_a_question_without_an_answer_is_kept_and_comes_back(
    page: Page, app: App, tmp_path: Path
) -> None:
    add(page, tmp_path, "log.md", "The belt is fast.")
    page.sees("Added 1 of 1 file.")
    ask(page, "What salary does the operator get?")
    page.click("button", "Keep as open question")
    page.sees("Kept as an open question.")
    page.run("location.reload()")
    page.sees("Kept as an open question.")
    page.click(".keep-question button", "Open")
    page.sees("What salary does the operator get")
    page.sees("Open")

    # What the search would find: this server has no reranker, so it looks for nothing by itself.
    add(page, tmp_path, "bagger.pdf", make_pdf(PAGES))
    page.sees("Added 1 of 1 file.")
    (entry,) = app.ask("GET", "/notebook?kind=question")["items"]
    paper = next(one["id"] for one in app.ask("GET", "/sources") if one["kind"] == "paper")
    with sqlite3.connect(app.root / ".rca" / "graph.sqlite3") as library:
        look = (entry["id"].removeprefix("entry:"), paper, "2026-12-27", 3.0)
        library.execute("INSERT INTO looks VALUES (?, ?, ?, ?)", look)
    library.close()
    page.run("location.reload()")
    page.until("document.querySelector('.nav-count')?.textContent === '1'")
    page.click("nav a", "Notebook")
    page.click(".notebook-offers button", "Show it")
    page.sees("Added since, and may answer this:")
    page.click(".entry-offer button", "Ask again")
    page.until(f"document.querySelector(\"{QUESTION}\").value.includes('salary')")
    page.click("nav a", "Notebook")
    page.click(".entry-offer button", "Not now")
    page.until("document.querySelector('.nav-count') === null")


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


def test_a_name_without_spaces_stays_in_its_column(page: Page) -> None:
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1024,
        height=768,
        deviceScaleFactor=1,
        mobile=False,
    )
    # The names come from files, so any of these lines can hold one.
    for where, line in (
        ("Settings", ".setting-progress"),
        ("Tasks", ".examples button"),
        ("Library", ".library-empty"),
        ("Library", ".library-status"),
    ):
        page.click("nav a", where)
        found = f"document.querySelector('.page:not([hidden]) {line}')"
        page.until(f"{found} !== null")
        page.run(f"{found}.textContent = 'Bagging_With_Two_Arms_'.repeat(10)")
        assert page.run(f"{found}.scrollWidth <= {found}.clientWidth"), line


def test_an_upload_can_be_stopped_whatever_its_file_is_called(page: Page, tmp_path: Path) -> None:
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1024,
        height=768,
        deviceScaleFactor=1,
        mobile=False,
    )
    # The upload waits, as a long paper does.
    page.call("Fetch.enable", patterns=[{"urlPattern": "*/api/sources/ingest"}])
    name = "Grocery_Bagging_With_Two_Arms_" * 7 + ".md"
    add(page, tmp_path, name, "The belt is fast.")
    page.sees("Adding 1 of 1")
    right = page.run(
        "[...document.querySelectorAll('.library-status button')][0].getBoundingClientRect().right"
    )
    assert right <= 1024
    page.click(".library-status button", "Stop")
    page.sees("then stopping.")
    assert page.run("document.querySelector('.library').scrollWidth") <= 1024 - 200
    page.call("Fetch.disable")
    page.sees("Added 1 of 1 file.")
