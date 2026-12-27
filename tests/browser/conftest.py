"""The built app in a real browser: `frontend/dist` as it is committed, a server of its own on an
empty library, and a stand-in for the model."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.browser.chrome import Chrome, Page, find_chrome
from tests.browser.stand_in_model import StandInModel

REPO = Path(__file__).resolve().parents[2]


class App:
    def __init__(self, root: Path, model: StandInModel) -> None:
        self.root, self.model = root, model
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.start()

    def start(self) -> None:
        library = self.root / ".rca"
        env = {name: value for name, value in os.environ.items() if not name.startswith("RCA_")}
        env |= {
            "RCA_DATA_DIR": str(library),
            "RCA_GRAPH_DB_PATH": str(library / "graph.sqlite3"),
            "RCA_VECTOR_DIR": str(library / "vectors"),
            "RCA_EXPERIMENT_DB_PATH": str(library / "experiments.sqlite3"),
            "RCA_TELEMETRY_LOG_PATH": str(library / "telemetry.jsonl"),
            "RCA_FILESYSTEM_ROOT": str(self.root),
            "RCA_WORKSPACE_ROOT": str(self.root),
            "RCA_LLM_BASE_URL": self.model.url,
            "RCA_EMBEDDING_BASE_URL": self.model.url,
            "RCA_FRONTEND_DIST": str(REPO / "frontend" / "dist"),
            "RCA_ENABLE_RERANKER": "false",  # a model of its own, which would be downloaded
            "PYTHONPATH": str(REPO),
        }
        self.log = self.root / "server.log"
        command = [sys.executable, "-m", "uvicorn", "rca.api.main:create_site", "--factory"]
        with self.log.open("a") as log:
            self._process = subprocess.Popen(
                [*command, "--port", str(self.port)], cwd=self.root, env=env, stdout=log, stderr=log
            )
        end = time.monotonic() + 60
        while True:
            try:
                self.ask("GET", "/settings")
                return
            except OSError:
                if self._process.poll() is not None or time.monotonic() > end:
                    self.stop()
                    pytest.fail(f"The server did not start:\n{self.log.read_text()[-3000:]}")
                time.sleep(0.1)

    def stop(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def ask(self, method: str, path: str, body: object = None) -> object:
        request = urllib.request.Request(
            f"{self.url}/api{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as reply:
            return json.load(reply)


@pytest.fixture(scope="session")
def chrome(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Chrome]:
    binary = find_chrome()
    if binary is None:
        if os.environ.get("CI"):
            pytest.fail("Chrome is needed in CI for the browser tests")
        pytest.skip("Chrome not installed")
    browser = Chrome(binary, tmp_path_factory.mktemp("chrome"))
    yield browser
    browser.close()


@pytest.fixture(scope="session")
def server(chrome: Chrome, tmp_path_factory: pytest.TempPathFactory) -> Iterator[App]:  # noqa: ARG001
    """One for all journeys, which start in 2 s each; skipped without Chrome."""
    model = StandInModel()
    running = App(tmp_path_factory.mktemp("rca"), model)
    yield running
    running.stop()
    model.close()


@pytest.fixture
def app(server: App) -> App:
    """The server on an empty library with the settings it starts with."""
    for source in server.ask("GET", "/sources"):
        server.ask("DELETE", f"/sources/{source['id']}")
    for conversation in server.ask("GET", "/conversations")["conversations"]:
        server.ask("DELETE", f"/conversations/{conversation['id']}")
    for answer in server.ask("GET", "/notebook/answers")["answers"]:
        server.ask("DELETE", f"/notebook/answers/{answer['id']}")
    for entry in server.ask("GET", "/notebook?kind=entry&limit=1000")["items"]:
        server.ask("DELETE", f"/notebook/entries/{entry['id']}")
    server.ask("PATCH", "/settings", {"answer_length": "balanced"})
    server.model.asked.clear()
    return server


@pytest.fixture
def page(chrome: Chrome, app: App) -> Iterator[Page]:
    tab = chrome.page()
    tab.call("Storage.clearDataForOrigin", origin=app.url, storageTypes="local_storage")
    tab.open(app.url)
    yield tab
    tab.text()  # takes in what the browser still had to tell
    own = [url for url in tab.requested if not url.startswith((app.url, "data:", "blob:"))]
    errors = tab.errors
    tab.call("Page.navigate", url="about:blank")
    tab.close()
    # On every journey: nothing goes wrong unseen, and nothing leaves this computer.
    assert (errors, [url for url in own if url != "about:blank"]) == ([], [])
