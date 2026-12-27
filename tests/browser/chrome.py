"""Drives the Chrome that is already installed, over its DevTools socket.

ponytail: about what these few journeys need (find by visible text, real clicks and keys, files,
dialogs). If they grow past that, Playwright does all of it and more, for one more dependency.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

WAIT = 15.0
_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
_MAC = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# Elements a person can see, by CSS selector and by the words on or beside them.
_FIND = """(selector, text) => [...document.querySelectorAll(selector)].filter((e) => {
  const words = [e.getAttribute('aria-label'), e.innerText, e.title, ...[...(e.labels ?? [])].map((l) => l.innerText)];
  return e.checkVisibility() && words.some((w) => (w ?? '').includes(text));
})"""


def find_chrome() -> str | None:
    if _MAC.exists():
        return str(_MAC)
    return next((path for name in _NAMES if (path := shutil.which(name))), None)


class Chrome:
    def __init__(self, binary: str, profile: Path) -> None:
        flags = ["--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}"]
        flags += ["--no-first-run", "--no-default-browser-check", "--window-size=1280,900"]
        flags += ["--disable-background-networking", "--disable-component-update"]
        if os.environ.get("CI"):
            flags.append("--no-sandbox")  # the runner's kernel does not allow it
        self._process = subprocess.Popen(
            [binary, *flags, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        ready = profile / "DevToolsActivePort"
        try:
            wait_until(
                lambda: ready.exists() and ready.read_text().count("\n") >= 1, "Chrome to start"
            )
            self.port = int(ready.read_text().splitlines()[0])
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def page(self) -> Page:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=5) as reply:
            tabs = json.load(reply)
        return Page(next(tab for tab in tabs if tab["type"] == "page")["webSocketDebuggerUrl"])

    @contextmanager
    def second_window(self) -> Iterator[Page]:
        """In front of the first, which `Page.bringToFront` shows again; the same storage."""
        place = f"http://127.0.0.1:{self.port}/json"
        new = urllib.request.Request(f"{place}/new?about:blank", method="PUT")
        with urllib.request.urlopen(new, timeout=5) as reply:
            tab = json.load(reply)
        page = Page(tab["webSocketDebuggerUrl"])
        try:
            yield page
        finally:
            page.close()
            urllib.request.urlopen(f"{place}/close/{tab['id']}", timeout=5).close()


class Page:
    """The one tab. Everything waits for what it needs, up to WAIT seconds."""

    def __init__(self, url: str) -> None:
        self._socket = connect(url, max_size=None)
        self._last = 0
        self.errors: list[str] = []
        self.requested: list[str] = []
        self.dialogs: list[str] = []
        self.choosers = 0  # file choosers opened, once Page.setInterceptFileChooserDialog is on
        for domain in ("Page", "Runtime", "Network", "Log", "DOM"):
            self.call(f"{domain}.enable")

    def close(self) -> None:
        self._socket.close()

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        number = self._send(method, params)
        while True:
            message = json.loads(self._socket.recv(timeout=WAIT))
            if message.get("id") == number:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message["result"]
            self._note(message)

    def _send(self, method: str, params: dict[str, Any]) -> int:
        self._last += 1
        self._socket.send(json.dumps({"id": self._last, "method": method, "params": params}))
        return self._last

    def _note(self, message: dict[str, Any]) -> None:
        params = message.get("params", {})
        match message.get("method"):
            case "Page.javascriptDialogOpening":
                self.dialogs.append(params["message"])
                self._send("Page.handleJavaScriptDialog", {"accept": True})
            case "Page.fileChooserOpened":
                self.choosers += 1
            case "Runtime.exceptionThrown":
                self.errors.append(json.dumps(params["exceptionDetails"])[:600])
            case "Log.entryAdded" if params["entry"]["level"] == "error":
                self.errors.append(f"{params['entry']['text']} {params['entry'].get('url', '')}")
            case "Network.requestWillBeSent":
                self.requested.append(params["request"]["url"])

    def run(self, script: str) -> Any:
        """The value of a JavaScript expression."""
        answer = self.call(
            "Runtime.evaluate", expression=script, returnByValue=True, awaitPromise=True
        )
        if "exceptionDetails" in answer:
            raise RuntimeError(json.dumps(answer["exceptionDetails"])[:600])
        return answer["result"].get("value")

    def open(self, url: str) -> None:
        self.call("Page.navigate", url=url)
        self.until("document.readyState === 'complete' && document.querySelector('main') !== null")

    def until(self, script: str, what: str | None = None) -> None:
        try:
            wait_until(lambda: self.run(script), what or script)
        except TimeoutError as exc:
            raise AssertionError(f"{exc}. The page shows:\n{self.text()}") from None

    def text(self) -> str:
        return self.run("document.body.innerText")

    def sees(self, text: str) -> None:
        self.until(f"document.body.innerText.includes({json.dumps(text)})", f"the text {text!r}")

    def misses(self, text: str) -> None:
        self.until(f"!document.body.innerText.includes({json.dumps(text)})", f"{text!r} to go")

    def _wait_for(self, selector: str, text: str) -> str:
        found = f"({_FIND})({json.dumps(selector)}, {json.dumps(text)})"
        self.until(f"{found}.length > 0", f"{selector} with {text!r}")
        return f"{found}[0]"

    def click(self, selector: str, text: str = "") -> None:
        """A click where the element is, which fails when something else lies on top of it."""
        element = self._wait_for(selector, text)
        place = f"""(() => {{
          const e = {element};
          if (!e || e.disabled) return null;
          e.scrollIntoView({{block: 'center', behavior: 'instant'}});
          const r = e.getClientRects()[0];
          const x = r.x + r.width / 2, y = r.y + r.height / 2;
          const top = document.elementFromPoint(x, y);
          return e.contains(top) || top?.contains(e) ? [x, y] : null;
        }})()"""
        self.until(f"{place} !== null", f"{selector} with {text!r} to be free to click")
        x, y = self.run(place)
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        for kind, (x, y) in (
            ("mousePressed", start),
            ("mouseMoved", ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)),
            ("mouseReleased", end),
        ):
            self.call(
                "Input.dispatchMouseEvent",
                **{"type": kind, "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1},
            )

    def write(self, selector: str, text: str) -> None:
        self.click(selector)
        self.call("Input.insertText", text=text)

    def press(self, key: str) -> None:
        codes = {"Enter": (13, "\r"), "Escape": (27, ""), "Tab": (9, "")}
        code, text = codes[key]
        for kind in ("keyDown", "keyUp"):
            typed = {"text": text} if text and kind == "keyDown" else {}
            self.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key=key,
                code=key,
                windowsVirtualKeyCode=code,
                **typed,
            )

    def choose(self, selector: str, label: str, option: str) -> None:
        """Picks from a native list, whose popup no script can open."""
        element = self._wait_for(selector, label)
        self.run(f"""(() => {{
          const e = {element};
          const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
          set.call(e, [...e.options].find((o) => o.text === {json.dumps(option)}).value);
          e.dispatchEvent(new Event('change', {{bubbles: true}}));
        }})()""")

    def give_files(self, selector: str, *paths: Path) -> None:
        root = self.call("DOM.getDocument")["root"]["nodeId"]
        node = self.call("DOM.querySelector", nodeId=root, selector=selector)["nodeId"]
        self.call("DOM.setFileInputFiles", nodeId=node, files=[str(path) for path in paths])

    def screenshot(self, path: Path) -> None:
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot")["data"]))


def wait_until(ready: Any, what: str) -> None:
    end = time.monotonic() + WAIT
    while not ready():
        if time.monotonic() > end:
            raise TimeoutError(f"Waited {WAIT:.0f} s for {what}")
        time.sleep(0.05)
