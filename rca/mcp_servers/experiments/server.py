"""The experiment runs of the library, read-only, as MCP tools.

The same runs as in Ask (rca/retrieval/runs.py). Comparing them is a tool of the agent itself
(rca/agent/tools.py), as it asks the model what the question means.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import mcp.server.stdio
import mcp.types as types
from mcp.server import Server

from rca.flows.runs_flow import write_answer
from rca.retrieval.runs import Run, RunQuery, Runs, shown
from rca.store.graph_store import read_experiment_passages

NO_RUNS = "There are no experiment runs in the library. Runs are JSON or YAML files added there."
_MOST_LISTED = 100

TOOLS = [
    types.Tool(
        name="list_runs",
        description=(
            "The user's own experiment runs: name, status and date of each, newest first, and "
            "the names of their values (metrics and settings)."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="get_run",
        description="Every value of one experiment run: status, metrics, settings, error",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "the run's name or ID"}},
            "required": ["name"],
        },
    ),
]


class RunTools:
    """The tools, on the library as it is at each call."""

    def __init__(self, graph_db: str | Path, overlap: int = 150) -> None:
        self.graph_db = Path(graph_db)
        self.overlap = overlap

    def runs(self) -> Runs:
        if not self.graph_db.exists():
            return Runs({})
        address = f"{self.graph_db.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(address, uri=True)) as connection:
            return Runs(read_experiment_passages(connection), self.overlap)

    @staticmethod
    def _run_named(runs: Runs, name: str) -> list[Run]:
        wanted = name.strip().removeprefix("[[").removesuffix("]]").casefold()
        found = [
            run
            for run in runs.runs
            if wanted
            in (
                run.name.casefold(),
                run.title.casefold(),
                run.id,
                run.id.rpartition("/")[2],
                runs.passage_with(run, None)[0],
            )
        ]
        if not found:
            known = ", ".join(run.name for run in runs.runs[:_MOST_LISTED])
            raise ValueError(f"there is no run named {name[:200]!r}. The runs are: {known}")
        return found

    def list_runs(self) -> str:
        runs = self.runs()
        if not runs.runs:
            return NO_RUNS
        lines = [f"{len(runs.runs)} runs, newest first (name | status | date | cite_as):"]
        for run in runs.runs[:_MOST_LISTED]:
            tag = f"[[{runs.passage_with(run, None)[0]}]]"
            lines.append(f"{run.name} | {run.state} | {run.date or 'no date'} | {tag}")
        if len(runs.runs) > _MOST_LISTED:
            lines.append(f"... and {len(runs.runs) - _MOST_LISTED} more")
        measures = runs.measures
        lines.append(f"Numbers they have: {', '.join(measures) or 'none'}")
        for name, values in runs.fields.items():
            if name not in measures and name not in ("name", "title"):
                some = ", ".join(shown(value)[:60] for value in values[:6])
                lines.append(f"{name}: {some}{', ...' if len(values) > 6 else ''}")
        return "\n".join(lines)

    def get_run(self, name: str) -> str:
        runs = self.runs()
        if not runs.runs:
            return NO_RUNS
        query = RunQuery(kind="list", runs=[run.id for run in self._run_named(runs, name)])
        return write_answer(runs.compare(query), runs)[0]


def make_server(graph_db: str | Path, overlap: int = 150) -> Server:
    tools = RunTools(graph_db, overlap)
    handlers: dict[str, Callable[..., str]] = {
        "list_runs": tools.list_runs,
        "get_run": tools.get_run,
    }
    server = Server("experiments")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return TOOLS

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
        if name not in handlers:
            return [types.TextContent(type="text", text=f"Unknown tool: {name}")]
        try:
            text = handlers[name](**arguments)
        except Exception as error:
            text = f"Error: {error}"
        return [types.TextContent(type="text", text=text)]

    return server


async def main(graph_db: str, overlap: int) -> None:
    server = make_server(graph_db, overlap)
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    import sys

    graph_db = sys.argv[1] if len(sys.argv) > 1 else ".rca/graph.sqlite3"
    asyncio.run(main(graph_db, int(sys.argv[2]) if len(sys.argv) > 2 else 150))
