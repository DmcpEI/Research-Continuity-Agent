"""Tool registry for the RCA agent loop."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Callable
from time import perf_counter
from typing import Any

import mcp.types as mcp_types

from rca.agent.contracts import ToolCallStatus, ToolCallTrace
from rca.agent.mcp import MCPClientManager
from rca.config.settings import Settings, get_settings
from rca.flows.retrieve_flow import RetrieveFlow
from rca.flows.runs_flow import ask_filter, with_run_tags, write_answer
from rca.llm.client import LLMClient
from rca.retrieval.runs import Runs, runs_of

logger = logging.getLogger(__name__)

# About one chunk; keeps five results within a small model's context across a few tool turns.
# A table shown with its column names may be longer, up to table_rows.MAX_SHOWN.
PASSAGE_CHARS = 1200


class KnowledgeBaseAdapter:
    """Native adapter around RetrieveFlow for agent tool use."""

    def __init__(
        self,
        settings: Settings | None = None,
        retrieve_flow: RetrieveFlow | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.retrieve_flow = retrieve_flow or RetrieveFlow(settings=self.settings)

    def search(self, query: str, limit: int = 5) -> str:
        """Top passages with the ID to cite and their text (bounded), like the chat prompt gets."""
        bundle = self.retrieve_flow.retrieve(query, limit=limit)
        if not bundle.hits:
            return "No relevant documents found."

        lines: list[str] = []
        for index, hit in enumerate(bundle.hits[:limit], start=1):
            text = (hit.text or hit.excerpt).strip()
            if len(text) > PASSAGE_CHARS:
                text = text[:PASSAGE_CHARS].rstrip() + "…"
            text = hit.named_text or text  # bounded where it is built
            lines.append(f"RESULT {index}")
            lines.append(f"cite_as: [[{hit.node_id}]]")
            lines.append(f"source_id: {self._to_source_id(hit.node_id)}")
            lines.append(f"title: {hit.title}")
            lines.append(f"score: {hit.score:.3f}")
            lines.append(f"text: {text}")
            lines.append("")
        return "\n".join(lines).strip()

    @staticmethod
    def _to_source_id(node_id: str) -> str:
        if node_id.startswith("src:"):
            return node_id
        if node_id.startswith("chk:"):
            return re.sub(r":\d+$", "", node_id.replace("chk:", "src:", 1))
        return node_id


# Search results expose these IDs; models sometimes treat them as file paths.
KNOWLEDGE_BASE_ID_PREFIXES = ("src:", "chk:")
FILESYSTEM_PATH_TOOLS = frozenset({"read_text_file", "list_directory", "search_text"})
MAX_ECHOED_ID = 200


def _as_knowledge_base_id(path: Any) -> str | None:
    """The source/chunk ID a path argument really is, also in [[citation]] form, else None."""
    if not isinstance(path, str):
        return None
    candidate = path.strip().removeprefix("[[").removesuffix("]]").strip()
    if not candidate.startswith(KNOWLEDGE_BASE_ID_PREFIXES):
        return None
    return candidate[:MAX_ECHOED_ID]


COMPARE_RUNS = "compare_runs"
RUN_TOOLS = frozenset({COMPARE_RUNS, "list_runs", "get_run"})


def _compare_runs_tool(runs: Runs) -> dict[str, Any]:
    names = ", ".join(run.name for run in runs.runs[:40])
    more = f" and {len(runs.runs) - 40} more" if len(runs.runs) > 40 else ""
    return {
        "type": "function",
        "function": {
            "name": COMPARE_RUNS,
            "description": (
                "Answers a question about the user's own experiment runs: the best or fastest or "
                "latest run, a ranking, a difference, an average, how many. The numbers are "
                "worked out from the files, so report them as given and keep the [[...]] tags. "
                f"The user's runs are: {names}{more}."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question about the runs, in the user's own words",
                    }
                },
                "required": ["question"],
            },
        },
    }


class ToolRegistry:
    """Unified tool registry: native knowledge base + MCP tools."""

    def __init__(
        self,
        settings: Settings | None = None,
        knowledge_base_search: Callable[[str, int], str] | None = None,
        mcp_manager: MCPClientManager | None = None,
        retrieve_flow: RetrieveFlow | None = None,
        llm: Callable[[], LLMClient] | None = None,
    ) -> None:
        """`llm`: the model that reads what a question asks of the runs; without it they can be
        listed and read, not compared."""
        self.settings = settings or get_settings()
        self._llm = llm
        self._graph_store = getattr(retrieve_flow, "graph_store", None)
        if knowledge_base_search is not None and retrieve_flow is not None:
            raise ValueError("Pass knowledge_base_search or retrieve_flow, not both")
        if knowledge_base_search is None:
            # Pass the caller's retrieve flow so agent search shares its vector store.
            self._knowledge_base_search = KnowledgeBaseAdapter(
                self.settings, retrieve_flow=retrieve_flow
            ).search
        else:
            self._knowledge_base_search = knowledge_base_search
        self._mcp_manager = mcp_manager or MCPClientManager(self.settings)
        self._tools: dict[str, dict[str, Any]] = {}
        self._handlers: dict[str, Callable[..., str]] = {}
        # The servers whose tools are listed; None before the first load.
        self._loaded_servers: tuple[str, ...] | None = None
        self._register_knowledge_base()

    def ollama_tool_definitions(self) -> list[dict[str, Any]]:
        self._ensure_mcp_tools_loaded()
        runs = self._runs()
        return [*self._tools.values(), *([_compare_runs_tool(runs)] if runs else [])]

    def _runs(self) -> Runs | None:
        """The runs of the library as it is now; None when there is nothing to compare. A library
        that cannot be read now is no reason to stop a task that may not need them."""
        if self._llm is None or self._graph_store is None:
            return None
        try:
            runs = runs_of(self._graph_store, self.settings.chunk_overlap)
        except sqlite3.Error:
            logger.warning("Reading the runs of the library failed", exc_info=True)
            return None
        return runs if runs and runs.runs else None

    def cite_runs(self, answer: str) -> str:
        """The answer with a citation at each run it names."""
        runs = self._runs()
        return with_run_tags(answer, runs) if runs else answer

    def _compare_runs(self, question: str) -> str:
        """The answer of Ask (rca/flows/runs_flow.py): code does the comparing."""
        runs = self._runs()
        if runs is None or self._llm is None:
            return "No experiment runs can be read from the library now."
        asked, _ = ask_filter(self._llm(), question, runs)
        if asked is None:
            return (
                "This is not something the runs can be compared by. "
                "Use list_runs or get_run to read them."
            )
        return write_answer(runs.compare(asked), runs, question)[0]

    def call(self, tool_name: str, arguments: dict[str, Any]) -> ToolCallTrace:
        self._ensure_mcp_tools_loaded()
        started = perf_counter()

        # Path guards: redirect calls that cannot work. They report status error so the
        # agent eval counts them as invalid; the model only sees the guidance text.
        raw_path = arguments.get("path")
        if tool_name in FILESYSTEM_PATH_TOOLS and tool_name in self._handlers:
            source_id = _as_knowledge_base_id(raw_path)
            if source_id is not None:
                cite = KnowledgeBaseAdapter._to_source_id(source_id)
                return ToolCallTrace(
                    tool_name=tool_name,
                    input=arguments,
                    output=(
                        f"'{source_id}' is a knowledge-base source ID, not a file path. "
                        "Answer from the `search_knowledge_base` passages and cite it as "
                        f"[[{cite}]]; run another `search_knowledge_base` query for more detail."
                    ),
                    status=ToolCallStatus.error,
                    duration_ms=(perf_counter() - started) * 1000.0,
                )
            if (
                tool_name == "read_text_file"
                and isinstance(raw_path, str)
                and raw_path.strip().lower().endswith(".pdf")
            ):
                return ToolCallTrace(
                    tool_name=tool_name,
                    input=arguments,
                    output=(
                        "This is a PDF file. Use `search_knowledge_base` to query its content "
                        "instead of reading it directly."
                    ),
                    status=ToolCallStatus.error,
                    duration_ms=(perf_counter() - started) * 1000.0,
                )

        handler = self._handlers.get(tool_name)
        if tool_name == COMPARE_RUNS:
            handler = self._compare_runs
        if handler is None:
            return ToolCallTrace(
                tool_name=tool_name,
                input=arguments,
                output=f"Unknown tool: {tool_name}",
                status=ToolCallStatus.error,
                duration_ms=(perf_counter() - started) * 1000.0,
            )

        try:
            result = handler(**arguments)
            output = result if isinstance(result, str) else json.dumps(result, default=str)
            status = ToolCallStatus.success
        except Exception as exc:
            output = f"Error: {exc}"
            status = ToolCallStatus.error

        return ToolCallTrace(
            tool_name=tool_name,
            input=arguments,
            output=output,
            status=status,
            duration_ms=(perf_counter() - started) * 1000.0,
        )

    def close(self) -> None:
        self._mcp_manager.close()

    def _register_knowledge_base(self) -> None:
        self._tools["search_knowledge_base"] = {
            "type": "function",
            "function": {
                "name": "search_knowledge_base",
                "description": (
                    "Search the RCA research knowledge base for relevant passages. "
                    "Use this before answering research questions. Each result has the passage "
                    "text and a cite_as tag ([[chk:...]] or [[src:...]]): answer from the text "
                    "and cite with that tag. These IDs are citations, not file paths."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query"},
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of results to return",
                            "default": 5,
                        },
                    },
                    "required": ["query"],
                },
            },
        }
        self._handlers["search_knowledge_base"] = self._knowledge_base_search

    def _ensure_mcp_tools_loaded(self) -> None:
        servers = self._enabled_server_names()
        if servers == self._loaded_servers:
            return

        # Also when file access was switched on or off since (step 62): a running task loses the
        # tools too. Built aside and swapped in, so another task never sees half a list.
        name = "search_knowledge_base"
        tools, handlers = {name: self._tools[name]}, {name: self._handlers[name]}
        for server_name in servers:
            for tool in self._mcp_manager.list_tools(server_name):
                tools[tool.name] = self._to_ollama_tool_definition(tool)
                handlers[tool.name] = self._build_mcp_handler(tool.name)
        self._tools, self._handlers = tools, handlers
        self._loaded_servers = servers

    def _enabled_server_names(self) -> tuple[str, ...]:
        servers = ["experiments"]
        if self.settings.enable_filesystem_tools:
            servers.insert(0, "filesystem")
        return tuple(servers)

    def _build_mcp_handler(self, tool_name: str) -> Callable[..., str]:
        def handler(**arguments: Any) -> str:
            return self._mcp_manager.call_tool(tool_name, arguments)

        return handler

    @staticmethod
    def _to_ollama_tool_definition(tool: mcp_types.Tool) -> dict[str, Any]:
        parameters = tool.inputSchema or {"type": "object", "properties": {}}
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                "parameters": parameters,
            },
        }
