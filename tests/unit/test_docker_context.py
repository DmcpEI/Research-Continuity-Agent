"""What `docker build` sends from this repository: only what the image runs (step 31a).

`.dockerignore` listed some private paths but not `eval/external/` (18 GiB of papers and
benchmark libraries) or `docs/PLAN.md`, and the Dockerfile copies the whole context, so a local
build put them in the image. Docker itself decides here, not a reimplementation of its rules:
BuildKit exports the filtered context of a tree with planted dummy files.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# What the Dockerfile and `cli.rca_demo` need, plus the license that must travel with copies.
SHIPPED = {
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "LICENSE",
    "rca/__init__.py",
    "rca/store/migrations/schema.sql",
    "rca/mcp_servers/filesystem/tests/test_server.py",
    "cli/rca_demo.py",
    "demo/papers.json",
    "frontend/dist/index.html",
    "frontend/dist/assets/index-abc.js",
}
PRIVATE = {
    "eval/external/scale/lib/graph.sqlite3",
    "eval/external/qasper/papers/p.pdf",
    "eval/results/run_20260101T000000Z.json",
    "eval/harness.py",
    "docs/PLAN.md",
    "docs/RCA Research Assistant.html",
    "docs/EVAL.md",
    ".rca/graph.sqlite3",
    ".rca-demo/papers/p.pdf",
    "data/notes.md",
    ".env",
    ".env.production",
    ".agent_handoff/CURRENT_STATE.md",
    ".claude/settings.local.json",
    "CLAUDE.md",
    ".git/config",
    "frontend/node_modules/react/index.js",
    "frontend/src/App.tsx",
    "tests/unit/test_x.py",
    "rca/__pycache__/main.cpython-311.pyc",
    "rca/store/.DS_Store",
    "notes-from-a-meeting.txt",  # a file nobody listed yet stays out too
    # inside the shipped paths (review): hidden files, databases, installs; dist is served over HTTP
    "rca/.env",
    "cli/.env.production",
    "rca/local.sqlite3",
    "rca/scratch.db",
    "rca/.pytest_cache/v/cache",
    "rca/node_modules/x.js",
    "frontend/dist/.env",
    "frontend/dist/assets/.hidden",
}


def _docker() -> str | None:
    docker = shutil.which("docker")
    if docker is None:
        return None
    try:
        ready = subprocess.run([docker, "info"], capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:  # Docker Desktop still starting: treat as not available
        return None
    return docker if ready.returncode == 0 else None


def test_the_build_context_holds_only_what_the_image_runs(tmp_path: Path) -> None:
    docker = _docker()
    if docker is None:
        if os.environ.get("CI"):
            pytest.fail("docker is needed in CI to check the build context")
        pytest.skip("docker not available")
    context = tmp_path / "context"
    for name in SHIPPED | PRIVATE:
        path = context / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    shutil.copy(REPO / ".dockerignore", context / ".dockerignore")
    out = tmp_path / "out"

    built = subprocess.run(
        [docker, "build", "--quiet", "--output", f"type=local,dest={out}", "-f", "-", str(context)],
        input=b"FROM scratch\nCOPY . /\n",
        capture_output=True,
        timeout=300,
    )

    assert built.returncode == 0, built.stderr.decode(errors="replace")
    sent = {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()}
    assert sent == SHIPPED, {"leaked": sorted(sent - SHIPPED), "missing": sorted(SHIPPED - sent)}


def test_a_docker_that_does_not_answer_counts_as_not_available(monkeypatch) -> None:
    import test_docker_context as module

    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=60)

    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(module.subprocess, "run", hang)

    assert module._docker() is None
