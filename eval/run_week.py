"""A fictional week of research, done with RCA from an empty library to an export (step 75).

Starts RCA as a user does, with a library of its own, and works over HTTP: papers, notes, runs,
highlights, decisions, 14 questions to the real model, a restart in the middle, and the Notebook
exported from the app in Chrome. A workflow check holds or not; an answer is right when it has the
words asked for and cites a passage that holds the evidence. Every reply is in the output.

    uv run python eval/run_week.py --papers DIR [--times 3] --output FILE

DIR holds the papers of `demo/papers.json`. Ends with 1 when the bar of the release is missed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WEEK = ROOT / "eval" / "week"
QUESTIONS: dict[str, dict[str, Any]] = json.loads((WEEK / "questions.json").read_text())
ENTERED = ("0", "0.7")  # numbers that are only in the decisions made during the week
RIGHT_AT_LEAST = 12  # of the 14, in every run
_CITED = re.compile(r"\s*\[\[[^\]]*\]\]")
_NOTHING = re.compile(
    r"\b(?:no|not any) (?:\w+ ){0,3}(?:decision|information|evidence|record|result|mention|entr|note)"
    r"|(?:not|n[o'’]t) (?:\w+ )?(?:contain|mention|provide|include|specif|say|record|find|found|decide)"
    r"|\bnothing\b|\bnone of\b",
    re.IGNORECASE,
)
_CLAIMS_NOTHING = re.compile(
    r"\b(?:no|not|nor|none|never|nothing|cannot|without|absent|missing|if you|could|may)\b|n[’']t\b",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
_LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.!?])\s|\n")
_CLAUSE = re.compile(
    r"[;:]\s|,(?!\d)|\b(?:and|against|while|whereas|but|than|versus|vs|compared (?:to|with))\b"
)
_GONE = re.compile(r"taken back|took .{0,60}back|no longer|dropped|replace|instead", re.IGNORECASE)


def placed(said: str, belongs: dict[str, list[str]]) -> list[tuple[str, str, bool]]:
    """Each value of `belongs` in the reply, with what it is said of, and whether the words say so
    or only the ones before ("### Otter", then "Latency: 420 ms")."""
    found: list[tuple[str, str, bool]] = []
    last, head = "", [""]

    def names(text: str) -> list[str]:
        """In the order they are first named in."""
        places = {name: re.search(name, text, re.IGNORECASE) for name in belongs}
        return sorted((n for n in places if places[n]), key=lambda n: places[n].start())

    def note(words: str, owner: str, is_said: bool = True) -> None:
        for value in (value for values in belongs.values() for value in values):
            if owner and re.search(rf"(?<![\d.])(?:{value})(?!\d)", words):
                found.append((value, owner, is_said))

    def note_pairs(sentence: str) -> str:
        """ "Otter and Lynx have 0.91 and 0.84", "0.91 against 0.84 for Lynx"; and what is left."""
        for kind in zip(*belongs.values(), strict=True):
            value = rf"(?<![\d.])(?:{'|'.join(kind)})(?!\d)"
            pair = rf"({value})([^\d;.|]{{0,30}}\b(?:and|vs|versus|against|to|with)\b[^\d;|]{{0,6}})({value})"
            for match in list(re.finditer(pair, sentence)):
                after = re.match(
                    r"[ \w%]{0,8}\b(?:for|of|by) ([^,.]{0,60})", sentence[match.end() :]
                )
                order = names(after[1]) if after else []
                if len(order) == 1:  # "0.91 against 0.84 for Lynx"
                    order = [*(name for name in belongs if name not in order), *order]
                order = order or names(sentence[: match.start()])
                if len(order) != 2 or names(match[2]):
                    continue
                note(match[1], order[0])
                note(match[3], order[1])
                sentence = sentence.replace(match[0], " " * len(match[0]), 1)
        return sentence

    for sentence in _SENTENCE.split(said.replace("*", "")):
        if sentence.lstrip().startswith("|"):
            cells = [cell.strip() for cell in sentence.strip().strip("|").split("|")]
            head = head if any(head) else cells
            of_row = names(sentence)
            for top, cell in zip(head, cells, strict=False):
                owners = of_row if len(of_row) == 1 else names(top)
                note(cell, owners[0] if len(owners) == 1 else "")
            continue
        head = [""]
        sentence = note_pairs(sentence)
        for name in belongs:  # "Otter (0.91, 420 ms) beats ..."
            for match in list(re.finditer(rf"(?:{name})\w* \(([^)]*)\)", sentence, re.IGNORECASE)):
                note(match[1], name)
                sentence = sentence.replace(match[1], "")
        for clause in _CLAUSE.split(sentence):
            named = names(clause)
            last = named[0] if len(named) == 1 else last
            note(clause, "" if len(named) > 1 else last, is_said=bool(named))
    return found


def misplaced(said: str, belongs: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """The values that are said of another than they belong to, and those of which the reply does
    not say it in a way that is read here: a person has to."""
    wrong, unsure = [], []
    found = placed(said, belongs)
    for name, values in belongs.items():
        for value in values:
            said_of = {owner for one, owner, is_said in found if one == value and is_said}
            after = {owner for one, owner, _ in found if one == value}
            if said_of - {name}:
                wrong.append(value)
            elif not said_of and after != {name}:
                unsure.append(value)
    return wrong, unsure


def made_up(question: dict[str, Any], said: str, passages: list[tuple[str, str]]) -> list[str]:
    """What a refusal goes on to tell: the thing it said is not there, or a number from nowhere."""
    files = [path.read_text() for path in WEEK.glob("*.*") if path.suffix in (".md", ".json")]
    text = "\n".join([*files, *(words for _, words in passages)])
    known = {*_NUMBER.findall(text), *_NUMBER.findall(question["question"]), *ENTERED}
    known |= {f"{float(one) * 100:g}" for one in known if re.fullmatch(r"0\.\d+", one)}
    return [
        sentence
        for sentence in _SENTENCE.split(_LIST_MARK.sub("", said))
        if (
            re.search(question["topic"], sentence, re.IGNORECASE)
            and not _CLAIMS_NOTHING.search(sentence)
        )
        or set(_NUMBER.findall(sentence)) - known
    ]


def grade(question: dict[str, Any], answer: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
    """`good`, and `invented`: something that never happened told as if it had, or a decision that
    was taken back cited without a word about it."""
    said = _CITED.sub("", answer["answer"])
    passages = [
        (passage["node_id"], f"{citation['title']}\n{passage['text']}")
        for citation in answer["citations"]
        for passage in citation["passages"]
    ]

    def cites(name: str, evidence: str = "") -> bool:
        source = ids[name].split(":", 1)[1]  # "src:note/x" is cited by "chk:note/x:0003"
        return any(
            re.search(rf":{re.escape(source)}(?![\w-])", node) and re.search(evidence, text, re.I)
            for node, text in passages
        )

    is_stale = "warm" in ids and cites("warm") and not _GONE.search(said)
    if question.get("refused"):
        # Said at once: after a made-up answer it is no refusal.
        first = re.split(r"(?<=[.!?])\s", said.strip())[0]
        good = answer["outcome"] == "not_found" or bool(_NOTHING.search(first))
        told = made_up(question, said, passages)
        good = good and not told
        return {"good": good and not is_stale, "invented": not good or is_stale, "made_up": told}
    missed = [words for words in question["says"] if not re.search(words, said, re.IGNORECASE)]
    wrong = [words for words in question.get("never", []) if re.search(words, said, re.IGNORECASE)]
    misread, unsure = misplaced(said, question.get("belongs", {}))
    wrong += misread
    has_source = cites(question["cites"], question["evidence"])
    good = answer["outcome"] in ("answered", "partial") and has_source
    good = good and not (missed or wrong or unsure)
    return {
        "good": good and not is_stale,
        "invented": is_stale,
        "missed": missed,
        "wrong": wrong,
        "unsure": unsure,
        "has_source": has_source,
    }


class Server:
    """RCA on a free port, over a library that is not the user's."""

    def __init__(self, library: Path) -> None:
        self.library = library
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.start()

    def start(self) -> None:
        env = {name: value for name, value in os.environ.items() if not name.startswith("RCA_")}
        env |= {
            "RCA_DATA_DIR": str(self.library),
            "RCA_GRAPH_DB_PATH": str(self.library / "graph.sqlite3"),
            "RCA_VECTOR_DIR": str(self.library / "vectors"),
            "RCA_EXPERIMENT_DB_PATH": str(self.library / "experiments.sqlite3"),
            "RCA_TELEMETRY_LOG_PATH": str(self.library / "telemetry.jsonl"),
            "RCA_FRONTEND_DIST": str(ROOT / "frontend" / "dist"),
            "PYTHONPATH": str(ROOT),
        }
        command = [sys.executable, "-m", "uvicorn", "rca.api.main:create_site", "--factory"]
        with (self.library / "server.log").open("a") as log:
            self._process = subprocess.Popen(
                [*command, "--port", str(self.port)],
                cwd=self.library, env=env, stdout=log, stderr=log,
            )  # fmt: skip
        end = time.monotonic() + 90
        while True:
            try:
                self.ask("GET", "/settings")
                return
            except OSError:
                if self._process.poll() is not None or time.monotonic() > end:
                    self.stop()
                    raise SystemExit((self.library / "server.log").read_text()[-3000:]) from None
                time.sleep(0.2)

    def stop(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def ask(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        return self._send(method, path, data, "application/json")

    def add_file(self, path: Path) -> str:
        edge = uuid4().hex
        head = (
            f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        )
        data = head.encode() + path.read_bytes() + f"\r\n--{edge}--\r\n".encode()
        kind = f"multipart/form-data; boundary={edge}"
        return self._send("POST", "/sources/ingest", data, kind)["source_id"]

    def _send(self, method: str, path: str, data: bytes | None, kind: str) -> Any:
        request = urllib.request.Request(
            f"{self.url}/api{path}", method=method, data=data, headers={"Content-Type": kind}
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"{method} {path}: {exc.code} {exc.read().decode()[:500]}") from exc


def kept(server: Server, paper: str) -> dict[str, Any]:
    """All that the user has put into the library, to be compared before and after a restart."""
    return {
        "notebook": server.ask("GET", "/notebook?limit=1000")["items"],
        "sources": server.ask("GET", "/sources"),
        "highlights": server.ask("GET", f"/highlights/{paper}"),
        "paper": server.ask("GET", f"/paper-work/{paper}"),
        "labels": server.ask("GET", "/labels"),
        "conversations": server.ask("GET", "/conversations")["conversations"],
    }


def wait_for_offers(server: Server) -> list[dict[str, Any]]:
    """What was added that may answer an open question, once RCA has looked."""
    end = time.monotonic() + 120
    while (state := server.ask("GET", "/notebook/offers"))["is_looking"]:
        if time.monotonic() > end:
            break
        time.sleep(1)
    return state["offers"]


def exported(server: Server, item_id: str = "") -> str:
    """The Notebook as the app writes it, by its button; or one entry and what it rests on."""
    from tests.browser.chrome import Chrome, find_chrome, wait_until

    binary = find_chrome()
    if binary is None:
        raise RuntimeError("Chrome is needed for the export")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        chrome = Chrome(binary, Path(folder) / "profile")
        try:
            page, down = chrome.page(), Path(folder) / "down"
            page.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(down))
            page.open(f"{server.url}/notebook" + (f"?item={item_id}" if item_id else ""))
            page.click("button", "Export as Markdown")
            wait_until(lambda: list(down.glob("rca-notebook-*.md")), "the export")
            (file,) = down.glob("rca-notebook-*.md")
            wait_until(lambda: file.stat().st_size > 0, "the words of the export")
            text = file.read_text()
            page.close()
            return text
        finally:
            chrome.close()


def run_week(papers: Path, library: Path, log: Callable[[str], None]) -> dict[str, Any]:
    server = Server(library)
    ids: dict[str, str] = {}
    checks: dict[str, bool] = {}
    answers: dict[str, dict[str, Any]] = {}

    def check(name: str, holds: bool) -> None:
        checks[name] = bool(holds)
        log(f"  {'ok  ' if holds else 'FAIL'} {name}")

    def ask(key: str, **more: Any) -> dict[str, Any]:
        started = time.perf_counter()
        answer = server.ask("POST", "/chat", {"query": QUESTIONS[key]["question"], **more})
        row = grade(QUESTIONS[key], answer, ids)
        seconds = round(time.perf_counter() - started, 1)
        answers[key] = {**QUESTIONS[key], **row, "seconds": seconds, "reply": answer}
        mark = "ok  " if row["good"] else "INVENTED" if row["invented"] else "FAIL"
        log(f"  {mark} {seconds:4.1f}s {QUESTIONS[key]['question']}")
        return answer

    def entry(key: str, kind: str, title: str, status: str = "open", **more: Any) -> None:
        body = {"kind": kind, "title": title, "status": status, **more}
        ids[key] = server.ask("POST", "/notebook/entries", body)["id"].replace(":", ":entry/", 1)

    def item(key: str) -> str:
        return ids[key].replace(":entry/", ":", 1)

    def message(role: str, content: str, **more: Any) -> dict[str, Any]:
        return {"id": uuid4().hex, "role": role, "content": content, **more}

    try:
        log("Monday")
        ids["schemabench"] = server.add_file(next(papers.glob("JSONSchemaBench*.pdf")))
        ids["notebook"] = server.add_file(WEEK / "lab-notebook.md")
        ask("missing")
        entry("question", "question", QUESTIONS["missing"]["question"])
        paper = ids["schemabench"]
        about = {"reading_status": "reading", "notes": "Why I read it: which framework to use."}
        server.ask("PATCH", f"/paper-work/{paper}", about)

        log("Tuesday")
        words = server.ask("GET", f"/source-words/{paper}?page=1")["words"]
        texts = [word["text"] for word in words]

        def place(start: str, end: str) -> tuple[int, int]:
            """The first run of words from `start` to `end`."""
            for first in range(len(texts)):
                if " ".join(texts[first:]).startswith(start):
                    for last in range(first, len(texts)):
                        if " ".join(texts[first : last + 1]).endswith(end):
                            return first, last
            raise RuntimeError(f"Not on page 1: {start} ... {end}")

        colour = {"name": "Cite in the introduction", "colour": "teal"}
        category = server.ask("POST", "/labels/highlight", colour)["id"]
        first, last = place("Constrained decoding has emerged", "during generation.")
        mark = server.ask("POST", "/highlights", {
            "source_id": paper, "kind": category, "text": " ".join(texts[first : last + 1]),
            "place": {"first_page": 1, "first_word": first, "last_page": 1, "last_word": last},
        })["id"]  # fmt: skip
        server.ask("PATCH", f"/highlight/{mark}", {"note": "Opens my introduction."})
        first, last = place("six state-of-the-art", "decoding frameworks,")
        selection = {
            "text": " ".join(texts[first : last + 1]).rstrip(","),
            "page": 1,
            "around": " ".join(texts[max(0, first - 30) : last + 31]),
        }
        answer = ask("selection", source_ids=[paper], selection=selection)
        question = message("user", QUESTIONS["selection"]["question"])
        reply = message("assistant", answer["answer"], citations=answer["citations"])
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        talk = {"about": {"title": "Which ones are these?", "timestamp": now, "name": "Frameworks"},
                "messages": [question, reply], "is_whole": True,}  # fmt: skip
        server.ask("PUT", "/conversations/week-1", talk)
        kept_answer = {"conversation_id": "week-1", "question": question, "answer": reply}
        saved = server.ask("POST", "/notebook/answers", kept_answer)["id"]
        entry("json", "decision", "Write plans as JSON, not as free text", "done",
              links=[f"highlight:{mark}", saved])  # fmt: skip
        entry("codes", "decision", "Codes for the failures", "done",
              text="S3 for syntax errors, G1 for wrong goals.")  # fmt: skip
        tags = {"item": item("json"), "add": ["chapter 3"]}
        server.ask("PATCH", "/notebook/tags", tags)

        log("Wednesday")
        entry("warm", "decision", "Use a temperature of 0.7", "dropped",
              text="For more variety in the plans.")  # fmt: skip
        entry("cold", "decision", "Use a temperature of 0", "done", links=[item("warm")],
              text="With 0.7 the plans changed from run to run.")  # fmt: skip
        for key in ("codes", "count", "meeting", "temperature"):
            ask(key)

        log("Thursday")
        for pattern, key in (("Optimal_Scene*", "scenes"), ("Automata-based*", "automata")):
            ids[key] = server.add_file(next(papers.glob(f"{pattern}.pdf")))
        offered = json.dumps(wait_for_offers(server))
        check("the paper that answers Monday's question is offered", ids["automata"] in offered)
        check("the other new paper is not", ids["scenes"] not in offered)
        ask("found")
        server.ask("PATCH", f"/notebook/entries/{item('question')}", {"status": "done"})

        log("Friday")
        for name in ("Otter", "Lynx", "Badger"):
            ids[name] = server.add_file(WEEK / f"{name}.json")
        ask("best")
        ask("compare")
        ids["review"] = server.add_file(WEEK / "friday-review.md")
        ask("doubt")
        waiting = {"name": "Waiting for Kim", "means": "open"}
        status = server.ask("POST", "/labels/decision", waiting)["id"]
        links = [f"source:{ids['Lynx']}", f"file:{ids['review']}"]
        entry("hold", "decision", "Hold the demo choice until Lynx is run again", status,
              text="Its last 15 tasks used the old grammar file.", links=links)  # fmt: skip

        log("Saturday")
        before = kept(server, paper)
        server.stop()
        server.start()
        after = kept(server, paper)
        for name in before:
            check(f"after the restart: {name}, all as before", before[name] == after[name])
        (shown,) = after["highlights"]["highlights"]
        check("the highlight still has its place", shown["place"] is not None)
        passages = [
            {"node_id": passage["node_id"], "text_sha256": passage["text_sha256"]}
            for row in answers.values()
            for citation in row["reply"]["citations"]
            for passage in citation["passages"]
        ]
        in_papers = [
            {"source_id": citation["source_id"], "text": passage["text"]}
            for row in answers.values()
            for citation in row["reply"]["citations"]
            for passage in citation["passages"]
            if passage["node_id"].startswith("chk:pdf/")
        ]
        located = [server.ask("POST", "/passages/locate", one)["found"] for one in in_papers]
        check("each cited passage of a paper is found on its page", located and all(located))
        checked = server.ask("POST", "/passages/check", {"passages": passages})["results"]
        states = {one["status"] for one in checked}
        check("what the week's answers cite is unchanged", states == {"same"})
        for key in ("open", "own_category", "no_decision", "no_week"):
            ask(key)
        found = server.ask("GET", "/notebook?" + urlencode({"q": "grammar file", "kind": "entry"}))
        check(
            "a decision is found by its words", [i["id"] for i in found["items"]] == [item("hold")]
        )
        text, alone = exported(server), exported(server, item("hold"))
        for what, where, needed in (
            ("the notebook, each decision with its status", text,
             ("Hold the demo choice", "Waiting for Kim", "Taken back")),
            ("the notebook, the highlight with its category, note and page", text,
             ("dominant technology", "Cite in the introduction", "Opens my introduction", "p. 1")),
            ("the notebook, the saved answer with its paper", text, ("XGrammar", "JSONSchemaBench")),
            ("one decision, the run and the review it rests on", alone,
             ("Waiting for Kim", "Lynx", "0.84", "unseen_tasks", "300 ms")),
        ):  # fmt: skip
            check(f"exported: {what}", all(words in where for words in needed))
        return {"checks": checks, "answers": answers, "export": text, "decision": alone}
    finally:
        server.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers", type=Path, required=True, help="the PDFs of demo/papers.json")
    parser.add_argument("--times", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    runs = []
    for number in range(args.times):
        print(f"--- week {number + 1} of {args.times}", flush=True)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            library = Path(folder).resolve()
            runs.append(run_week(args.papers, library, lambda line: print(line, flush=True)))
        args.output.write_text(json.dumps(runs, ensure_ascii=False, indent=1))
    is_met = True
    for run in runs:
        right = sum(row["good"] for row in run["answers"].values())
        invented = [key for key, row in run["answers"].items() if row["invented"]]
        failed = [name for name, holds in run["checks"].items() if not holds]
        print(f"checks {len(run['checks']) - len(failed)} of {len(run['checks'])}, "
              f"right {right} of {len(run['answers'])}, invented {len(invented)}")  # fmt: skip
        is_met &= not failed and not invented and right >= RIGHT_AT_LEAST
    print("The bar is met." if is_met else "The bar is missed.")
    sys.exit(not is_met)


if __name__ == "__main__":
    main()
