"""Provider-agnostic LLM interface."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from rca.config.settings import get_settings


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatResponse(BaseModel):
    text: str
    raw: dict[str, Any] = Field(default_factory=dict)


def stopped_at_length(raw: Any) -> bool:
    """Whether the server stopped the reply at its token limit (Ollama `done_reason`, OpenAI-style
    `finish_reason`), so the text may end mid-sentence. Anything unreadable counts as finished."""
    if not isinstance(raw, dict):
        return False
    if raw.get("done_reason") == "length":
        return True
    choices = raw.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    return isinstance(first, dict) and first.get("finish_reason") == "length"


class ToolChatResponse(BaseModel):
    text: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class LLMClient(ABC):
    """Small interface that providers can implement."""

    @abstractmethod
    def chat(self, messages: list[ChatMessage]) -> ChatResponse:
        raise NotImplementedError

    @abstractmethod
    def embed(self, texts: list[str], dimensions: int = 32) -> list[list[float]]:
        raise NotImplementedError

    def chat_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> ChatResponse:
        """Chat whose reply should follow a JSON schema. Providers without structured output
        get a plain chat; callers must still validate the reply."""
        del schema
        return self.chat(messages)

    def chat_stream(
        self, messages: list[ChatMessage], on_token: Callable[[str], None]
    ) -> ChatResponse:
        """Chat that hands each piece of the reply to `on_token` as it arrives (pieces may be
        empty). If `on_token` raises, the call stops there. Providers without streaming hand
        over the whole reply once."""
        response = self.chat(messages)
        on_token(response.text)
        return response

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ToolChatResponse:
        raise NotImplementedError


class EchoLLMClient(LLMClient):
    """Deterministic stub client for local development."""

    def chat(self, messages: list[ChatMessage]) -> ChatResponse:
        prompt = messages[-1].content if messages else ""
        return ChatResponse(text=f"[stubbed-llm] {prompt}", raw={"message_count": len(messages)})

    def embed(self, texts: list[str], dimensions: int = 32) -> list[list[float]]:
        return [_stable_embedding(text, dimensions) for text in texts]

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ToolChatResponse:
        del tools
        prompt = ""
        for message in reversed(messages):
            content = message.get("content")
            if isinstance(content, str) and content:
                prompt = content
                break
        return ToolChatResponse(
            text=f"[stubbed-llm] {prompt}",
            tool_calls=[],
            raw={
                "message": {
                    "role": "assistant",
                    "content": f"[stubbed-llm] {prompt}",
                    "tool_calls": [],
                },
                "message_count": len(messages),
            },
        )


def _stable_embedding(text: str, dimensions: int) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    values = list(digest)
    vector = []
    for index in range(dimensions):
        vector.append(values[index % len(values)] / 255.0)
    return vector


class OllamaLLMClient(LLMClient):
    """Default Ollama client with optional OpenAI-compatible API support."""

    def __init__(
        self,
        base_url: str,
        model: str,
        options: dict[str, Any] | None = None,
        embedding_model: str | None = None,
        api_key: str | None = None,
        api_style: str | None = None,
        think: bool = False,
        keep_alive: int | str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embedding_model = embedding_model or get_settings().embedding_model
        self.api_key = api_key or "ollama"
        self.api_style = api_style
        self.think = think
        # None leaves Ollama's own default (5m); see Settings.llm_keep_alive.
        self.keep_alive = keep_alive
        self.options = {"temperature": 0, "num_predict": 512}
        if options:
            self.options.update(options)

    def chat(self, messages: list[ChatMessage]) -> ChatResponse:
        return self._chat(messages, schema=None)

    def chat_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> ChatResponse:
        return self._chat(messages, schema=schema)

    # A JSON reply can quote the text it checks; cut short it is invalid JSON, so it gets
    # twice the room of a normal answer.
    _JSON_MIN_PREDICT = 1024

    def _chat(self, messages: list[ChatMessage], schema: dict[str, Any] | None) -> ChatResponse:
        options = dict(self.options)
        limit = options.get("num_predict")
        if schema is not None and isinstance(limit, int) and 0 < limit < self._JSON_MIN_PREDICT:
            options["num_predict"] = self._JSON_MIN_PREDICT
        if self._api_style == "openai":
            payload = {
                "model": self.model,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "temperature": options.get("temperature", 0),
                "max_tokens": options.get("num_predict"),
                "stream": False,
            }
            if schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "reply", "schema": schema},
                }
            result = self._post_json(self._openai_path("chat/completions"), payload, timeout=120)
            text = self._extract_openai_text(result)
        else:
            payload = {
                "model": self.model,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "stream": False,
                "think": self.think,
                "options": options,
                **self._keep_alive_field(),
            }
            if schema is not None:
                payload["format"] = schema
            result = self._post_json("/api/chat", payload, timeout=120)
            text = result["message"]["content"]
        return ChatResponse(text=text, raw=result)

    def chat_stream(
        self, messages: list[ChatMessage], on_token: Callable[[str], None]
    ) -> ChatResponse:
        if self._api_style == "openai":
            return super().chat_stream(messages, on_token)
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            "think": self.think,
            "options": self.options,
            **self._keep_alive_field(),
        }
        parts: list[str] = []
        last: dict[str, Any] = {}
        # Leaving this block (on_token raising included) closes the connection, and Ollama
        # stops generating when its client hangs up.
        with self._open("/api/chat", payload, timeout=120) as response:
            for line in response:
                if not line.strip():
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    chunk = None
                if not isinstance(chunk, dict):
                    raise RuntimeError(f"Ollama sent an unexpected line: {line[:200]!r}")
                if "error" in chunk:
                    raise RuntimeError(f"Ollama stopped the reply: {chunk['error']}")
                message = chunk.get("message")
                piece = message.get("content") if isinstance(message, dict) else None
                piece = piece if isinstance(piece, str) else ""
                parts.append(piece)
                last = chunk
                on_token(piece)
        if last.get("done") is not True:
            # The connection closed before Ollama finished: a partial reply, not a whole one.
            raise RuntimeError("The Ollama stream ended before the reply was done.")
        text = "".join(parts)
        return ChatResponse(
            text=text, raw={**last, "message": {"role": "assistant", "content": text}}
        )

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ToolChatResponse:
        normalized_messages = [self._normalize_tool_message(message) for message in messages]

        if self._api_style == "openai":
            payload = {
                "model": self.model,
                "messages": normalized_messages,
                "tools": tools,
                "temperature": self.options.get("temperature", 0),
                "max_tokens": self.options.get("num_predict"),
                "stream": False,
            }
            result = self._post_json(self._openai_path("chat/completions"), payload, timeout=120)
            message = self._extract_openai_message(result)
            return ToolChatResponse(
                text=self._extract_openai_message_text(message),
                tool_calls=self._extract_openai_tool_calls(message),
                raw=result,
            )

        payload = {
            "model": self.model,
            "messages": normalized_messages,
            "tools": tools,
            "stream": False,
            "think": self.think,
            "options": self.options,
            **self._keep_alive_field(),
        }
        result = self._post_json("/api/chat", payload, timeout=120)
        message = result.get("message", {})
        if not isinstance(message, dict):
            raise RuntimeError("Ollama tool-calling response did not include a message object.")
        tool_calls = message.get("tool_calls", [])
        if not isinstance(tool_calls, list):
            tool_calls = []
        text = message.get("content")
        return ToolChatResponse(
            text=text if isinstance(text, str) else "",
            tool_calls=tool_calls,
            raw=result,
        )

    def embed(self, texts: list[str], dimensions: int = 768) -> list[list[float]]:
        if self._api_style == "openai":
            payload = {"model": self.embedding_model, "input": texts}
            if dimensions:
                payload["dimensions"] = dimensions
            result = self._post_json(self._openai_path("embeddings"), payload, timeout=120)
            data = result.get("data")
            if not isinstance(data, list):
                raise RuntimeError(
                    "OpenAI-compatible embedding response did not include a 'data' list."
                )
            vectors: list[list[float]] = []
            for item in data:
                embedding = item.get("embedding") if isinstance(item, dict) else None
                if not isinstance(embedding, list):
                    raise RuntimeError(
                        "OpenAI-compatible embedding item did not include an 'embedding' vector."
                    )
                vectors.append([float(value) for value in embedding])
            return vectors

        del dimensions  # Ollama controls embedding dimensionality based on the selected model.
        vectors: list[list[float]] = []
        for text in texts:
            result = self._post_json(
                "/api/embeddings",
                {"model": self.embedding_model, "prompt": text, **self._keep_alive_field()},
                timeout=120,
            )
            embedding = result.get("embedding")
            if not isinstance(embedding, list):
                raise RuntimeError(
                    "Ollama embedding response did not include an 'embedding' vector."
                )
            vectors.append([float(value) for value in embedding])
        return vectors

    def _keep_alive_field(self) -> dict[str, int | str]:
        return {} if self.keep_alive is None else {"keep_alive": self.keep_alive}

    @property
    def _api_style(self) -> str:
        if self.api_style in {"ollama", "openai"}:
            return self.api_style
        parsed = urlparse(self.base_url)
        if parsed.path.rstrip("/").endswith("/v1"):
            return "openai"
        if self.api_key and self.api_key != "ollama":
            return "openai"
        return "ollama"

    def _openai_path(self, suffix: str) -> str:
        parsed = urlparse(self.base_url)
        if parsed.path.rstrip("/").endswith("/v1"):
            return f"/{suffix}"
        return f"/v1/{suffix}"

    @staticmethod
    def _extract_openai_text(result: dict[str, Any]) -> str:
        return OllamaLLMClient._extract_openai_message_text(
            OllamaLLMClient._extract_openai_message(result)
        )

    @staticmethod
    def _extract_openai_message(result: dict[str, Any]) -> dict[str, Any]:
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("OpenAI-compatible chat response did not include any choices.")
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        if not isinstance(message, dict):
            raise RuntimeError("OpenAI-compatible chat response did not include a message object.")
        return message

    @staticmethod
    def _extract_openai_message_text(message: dict[str, Any]) -> str:
        content = message.get("content")
        if isinstance(content, str):
            return content
        if content is None:
            return ""
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if (
                    isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                ):
                    parts.append(item["text"])
            if parts:
                return "\n".join(parts)
        raise RuntimeError("OpenAI-compatible chat response did not include text content.")

    @staticmethod
    def _extract_openai_tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
        tool_calls = message.get("tool_calls", [])
        return tool_calls if isinstance(tool_calls, list) else []

    @staticmethod
    def _normalize_tool_message(message: dict[str, Any]) -> dict[str, Any]:
        normalized = dict(message)
        content = normalized.get("content")
        if content is None:
            normalized["content"] = ""
        elif not isinstance(content, str):
            normalized["content"] = json.dumps(content, sort_keys=True)

        role = normalized.get("role")
        if role == "tool" and not normalized.get("tool_name"):
            raise ValueError("Tool result messages must include 'tool_name'.")
        return normalized

    def _post_json(self, path: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
        with self._open(path, payload, timeout) as response:
            return json.loads(response.read())

    def _open(self, path: str, payload: dict[str, Any], timeout: int):
        import urllib.error
        import urllib.request

        data = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
        if self.api_key and self.api_key != "ollama":
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers,
        )
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            # Keep the server's message (e.g. '"gemma3:12b" does not support thinking');
            # urllib's own text is only "HTTP Error 400: Bad Request".
            try:
                body = exc.read().decode("utf-8", "replace").strip()[:500]
            except Exception:
                body = ""
            message = f"HTTP Error {exc.code}: {exc.reason}"
            raise RuntimeError(f"{message}: {body}" if body else message) from exc
