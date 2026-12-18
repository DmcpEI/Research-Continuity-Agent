"""scripts/check_dist.sh: frontend/dist must be the build of the code being checked (step 31b)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_dist.sh"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    dist = tmp_path / "frontend" / "dist" / "assets"
    dist.mkdir(parents=True)
    (dist / "index-abc.js").write_text("built", encoding="utf-8")
    (tmp_path / "frontend" / "dist" / "index.html").write_text("<html>", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=User A",
        "-c",
        "user.email=a@example.invalid",
        "commit",
        "-qm",
        "x",
    )
    return tmp_path


def _check(repo: Path) -> int:
    # Run from frontend/, as CI and the hook do.
    return subprocess.run(
        ["bash", str(SCRIPT)], cwd=repo / "frontend", capture_output=True
    ).returncode


def test_the_committed_build_passes(repo: Path) -> None:
    assert _check(repo) == 0


@pytest.mark.parametrize(
    "stale",
    [
        lambda dist: (dist / "index.html").write_text("<html>new", encoding="utf-8"),  # rebuilt
        lambda dist: (dist / "assets" / "index-abc.js").unlink(),  # asset renamed away
        lambda dist: (dist / "assets" / "index-new.js").write_text("x", encoding="utf-8"),  # new
    ],
    ids=["changed", "deleted", "untracked"],
)
def test_a_build_that_differs_from_the_commit_fails(repo: Path, stale) -> None:
    stale(repo / "frontend" / "dist")
    assert _check(repo) == 1


def test_changes_outside_dist_do_not_count(repo: Path) -> None:
    (repo / "frontend" / "notes.md").write_text("x", encoding="utf-8")
    assert _check(repo) == 0
