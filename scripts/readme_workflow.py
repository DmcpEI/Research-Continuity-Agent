"""Take the README's picture of the workflow again (step 77): the real app, the real model, two
demo papers (CC BY 4.0) and a run of the fictional week. The screens are what the app showed; the last is the file it exports.

    uv run python scripts/readme_workflow.py --papers DIR --frames DIR

Needs Ollama, Chrome, and `img2webp` and `cwebp` (Homebrew: `webp`). Look at the frames before committing.
"""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.run_week import WEEK, Server, wait_for_offers  # noqa: E402
from tests.browser import chrome  # noqa: E402

IMAGES = ROOT / "docs" / "images"
WIDTH, HEIGHT, CAPTION = 1000, 640, 60  # whole pixels when made sharper
SHARP = 1.6  # pixels of the picture for one of the app
SECONDS = 4.5
ASK = "textarea[aria-label='Ask a question']"
FIRST = "Does constrained decoding improve accuracy on downstream tasks in JSONSchemaBench?"
QUESTION = "How much faster does the automata-based constraints paper compile its constraints?"
DECISION = "Compile the plan grammar with automata"
WHY = "Otter needs 420 ms for a plan, and the limit is 300 ms."
STEPS = {
    "refused": "Not in your papers: RCA says so. Keep it as an open question.",
    "offered": "Add a paper later, and RCA says that it may answer the question.",
    "answered": "Ask again: the answer, and the passage it is from.",
    "highlight": "Highlight what matters, with a note.",
    "decision": "Write down what you decide, with what it rests on.",
    "export": "Export the decision with all of its evidence.",
}


def size(page: chrome.Page, width: int, height: int) -> None:
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=width, height=height, deviceScaleFactor=SHARP, mobile=False,
    )  # fmt: skip


SCROLLER = """[...function* (e) { while ((e = e.parentElement)) yield e }(
  document.querySelector('.paper-page'))].find((e) => e.scrollHeight > e.clientHeight + 1)"""


def sentence_with(words: list[dict[str, Any]], text: str) -> tuple[int, int]:
    """The first and last word of the sentence that has `text`."""
    said = [word["text"] for word in words]
    at = next(place for place, word in enumerate(said) if text in word)
    first = next((place + 1 for place in range(at - 1, -1, -1) if said[place].endswith(".")), 0)
    return first, next(place for place in range(at, len(said)) if said[place].endswith("."))


def select(page: chrome.Page, words: list[dict[str, Any]], first: int, last: int) -> None:
    page.until("document.querySelector('.paper-page img')?.complete")
    top = words[first]["boxes"][0]["y"]
    left, up, width, height = page.run(f"""(() => {{
      const page = document.querySelector('.paper-page');
      ({SCROLLER}).scrollTop += page.getBoundingClientRect().height * {top} - 120;
      const r = page.getBoundingClientRect();
      return [r.x, r.y, r.width, r.height];
    }})()""")

    def middle(word: dict[str, Any]) -> tuple[float, float]:
        box = word["boxes"][-1]
        across, down = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        return left + across * width, up + down * height

    page.drag(middle(words[first]), middle(words[last]))


def take(page: chrome.Page, server: Server, papers: Path, folder: Path, down: Path) -> None:
    def shot(name: str) -> None:
        page.run("document.activeElement?.blur()")
        page.run("document.fonts.ready.then(() => new Promise((done) => setTimeout(done, 500)))")
        page.screenshot(folder / f"{name}.png")
        print(f"  {name}", flush=True)

    def ask(question: str) -> None:
        page.click("button", "New question")
        page.write(ASK, question)
        page.press("Enter")

    page.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(down))
    server.add_file(next(papers.glob("JSONSchemaBench*.pdf")))
    server.add_file(WEEK / "Otter.json")
    size(page, 1360, 850)
    page.open(server.url)
    ask(FIRST)
    page.sees("Cites ")
    page.click("button.cite", "1")
    page.click("aside button", "Open JSONSchemaBench")
    page.until("document.querySelectorAll('.page-mark').length > 0")
    shot("ask")

    size(page, WIDTH, HEIGHT)
    ask(QUESTION)
    page.sees("Keep as open question")
    shot("refused")
    page.click("button", "Keep as open question")
    page.sees("Kept as an open question.")

    paper = server.add_file(next(papers.glob("Automata-based*.pdf")))
    wait_for_offers(server)
    page.open(f"{server.url}/notebook")
    page.click(".notebook-offers button", "Show it")
    page.sees("Added since, and may answer this:")
    shot("offered")

    page.click(".entry-offer button", "Ask again")
    page.until(f"document.querySelector(\"{ASK}\")?.value.includes('automata')")
    page.click(ASK)
    page.press("Enter")
    page.sees("Cites ")
    page.click("button.cite", "1")
    shot("answered")
    page.click(".answer-foot button", "Use in…")
    page.call("Input.insertText", text=DECISION)
    page.click(".use-in button", "New decision")
    page.sees("Used in ")
    (asked,) = server.ask("GET", "/notebook?kind=question")["items"]
    server.ask("PATCH", f"/notebook/entries/{asked['id']}", {"status": "done"})

    page.click("nav a", "Library")
    page.click(".library-list button", "Automata-based")
    page.click("button", "Read the paper")
    page.click("button[aria-label='Full width']")
    words = server.ask("GET", f"/source-words/{paper}?page=1")["words"]
    select(page, words, *sentence_with(words, "7,000"))
    page.click(".selection-bar button", "Highlight")
    page.click(".highlight-kinds button", "Result")
    page.write(".highlight-card textarea", "Fast enough to build the grammar for each scene.")
    page.run(f"({SCROLLER}).scrollBy(0, 45)")  # past the authors' addresses
    shot("highlight")
    page.click(".highlight-card button", "Use in…")
    page.call("Input.insertText", text=DECISION[:12])
    page.click(".highlight-card .use-in button", DECISION)
    page.until("document.querySelector('.highlight-card .used-in') !== null")

    (entry,) = server.ask("GET", "/notebook?kind=decision")["items"]
    (otter,) = [one["id"] for one in server.ask("GET", "/sources") if one["title"] == "Otter"]
    server.ask("PATCH", f"/notebook/entries/{entry['id']}", {"text": WHY, "status": "done"})
    server.ask("PATCH", "/notebook/links", {"entry": entry["id"], "add": [f"source:{otter}"]})
    page.open(f"{server.url}/notebook?item={entry['id']}")
    page.sees("Otter")
    shot("decision")
    page.click(".entry-opened button", "Export")
    chrome.wait_until(lambda: list(down.glob("*.md")), "the export")
    (file,) = down.glob("*.md")
    chrome.wait_until(lambda: file.stat().st_size > 0, "the words of the export")
    page.run(f"""document.body.innerHTML = {json.dumps(FILE)};
      document.querySelector('header').textContent = {json.dumps(file.name)};
      document.querySelector('pre').textContent = {json.dumps(file.read_text())}""")
    shot("export")
    if page.errors:
        raise SystemExit(f"Errors on the page: {page.errors}")


FILE = """<header style="padding:14px 28px;border-bottom:1px solid #ccc;font-weight:600"></header>
<pre style="margin:0;padding:18px 28px;font:14px/21px ui-monospace,monospace;white-space:pre-wrap;
  height:567px;padding-bottom:0;overflow:hidden"></pre>"""
FRAME = """document.body.innerHTML = `<div style="font:600 20px/60px system-ui;padding:0 24px;height:60px;
  box-sizing:border-box;background:#191c1c;color:#fff;overflow:hidden">
  <span style="opacity:.65;margin-right:12px">${%d} / ${%d}</span>${%s}</div>
  <img src="data:image/png;base64,%s" style="display:block;width:100%%">`;
document.body.style.margin = 0;
document.querySelector('img').decode()"""


def put_together(page: chrome.Page, folder: Path) -> None:
    """Each screen under its caption, then all in one moving picture."""
    size(page, WIDTH, HEIGHT + CAPTION)
    page.call("Page.navigate", url="about:blank")
    frames = []
    for number, (name, caption) in enumerate(STEPS.items(), 1):
        image = base64.b64encode((folder / f"{name}.png").read_bytes()).decode()
        page.run(FRAME % (number, len(STEPS), json.dumps(caption), image))
        frames.append(folder / f"step-{number}.png")
        page.screenshot(frames[-1])
    each = ["-lossy", "-q", "80", "-m", "6", "-d", str(int(SECONDS * 1000))]
    command = ["img2webp", "-loop", "0", *each, *map(str, frames)]
    subprocess.run([*command, "-o", str(IMAGES / "workflow.webp")], check=True)
    still = ["cwebp", "-quiet", "-q", "85", str(folder / "ask.png")]
    subprocess.run([*still, "-o", str(IMAGES / "ask.webp")], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers", type=Path, required=True)
    parser.add_argument("--frames", type=Path, required=True, help="the single screens go here")
    args = parser.parse_args()
    chrome.WAIT = 25.0  # the real model
    binary = chrome.find_chrome()
    if not (binary and shutil.which("img2webp") and shutil.which("cwebp")):
        raise SystemExit("Chrome, img2webp and cwebp are needed")
    args.frames.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        library = Path(work) / "library"
        library.mkdir()
        server = Server(library)
        try:
            browser = chrome.Chrome(binary, Path(work) / "profile")
            try:
                page = browser.page()
                light = [{"name": "prefers-color-scheme", "value": "light"}]
                page.call("Emulation.setEmulatedMedia", features=light)
                try:
                    take(page, server, args.papers, args.frames, Path(work) / "down")
                except BaseException:
                    page.screenshot(args.frames / "failed.png")
                    raise
                put_together(page, args.frames)
            finally:
                browser.close()
        finally:
            server.stop()


if __name__ == "__main__":
    main()
