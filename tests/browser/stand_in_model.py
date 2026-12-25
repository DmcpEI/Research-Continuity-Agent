"""An Ollama that always says the same, so the journeys test RCA and not a model."""

from __future__ import annotations

import json
import re
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODELS = ("qwen3.5:4b", "qwen3.5:2b")
ANSWER = "The bagger seals porous boxes in nine of ten tries [[1]]."
WRITTEN_OUT = "How often does the bagger seal porous boxes when it rains?"  # a follow-up
REFUSAL = "The context does not contain information about that."


def _embedding(text: str) -> list[float]:
    vector = [0.01] * 64
    for word in re.findall(r"\w+", text.lower()):
        vector[zlib.crc32(word.encode()) % 64] += 1.0
    return vector


class _Handler(BaseHTTPRequestHandler):
    server: StandInModel

    def log_message(self, *_args: Any) -> None:
        pass

    def _reply(self, *lines: dict[str, Any], pause: float = 0.0) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        for line in lines:
            self.wfile.write(json.dumps(line).encode() + b"\n")
            self.wfile.flush()
            time.sleep(pause)

    def do_GET(self) -> None:
        self._reply({"models": [{"name": name, "model": name} for name in MODELS]})

    def do_POST(self) -> None:
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/embeddings":
            self._reply({"embedding": _embedding(asked["prompt"])})
            return
        self.server.asked.append(asked)
        last = asked["messages"][-1]
        if asked.get("tools") and last["role"] != "tool":
            call = {"name": "search_knowledge_base", "arguments": {"query": last["content"]}}
            message = {"role": "assistant", "content": "", "tool_calls": [{"function": call}]}
            self._reply({"message": message, "done": True})
        elif asked.get("stream"):
            # The question follows the passages it is asked of.
            question = last["content"].rsplit("Question:", 1)[-1]
            words = (REFUSAL if "salary" in question else ANSWER).split(" ")
            pieces = [{"message": {"content": f"{word} "}, "done": False} for word in words]
            self._reply(*pieces, {"message": {"content": ""}, "done": True}, pause=0.02)
        else:
            text = "The passages speak of a bagger." if last["role"] == "tool" else ""
            if "question" in (asked.get("format") or {}).get("properties", {}):
                text = json.dumps({"question": WRITTEN_OUT})
            self._reply({"message": {"role": "assistant", "content": text}, "done": True})


class StandInModel(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.asked: list[dict[str, Any]] = []
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.shutdown()
        self.server_close()
