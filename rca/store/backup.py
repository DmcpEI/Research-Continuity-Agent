"""One zip that holds a whole library, and how to put it back (step 62)."""

from __future__ import annotations

import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from typing import IO

from rca.config.settings import Settings

HOW_TO_RESTORE = """This is a copy of an RCA library: papers, notes, experiments, questions and
answers, the search index and the settings changed in the app.

To put it back:
1. Stop RCA.
2. Move what is at these places out of the way, if anything is, and put the parts of this folder
   there, under these names:
{places}
3. Start RCA.

These were the places when the backup was made. If RCA now runs with other folders, put the parts
there: it finds the uploaded files again when it starts.

Not in here: papers added from the command line, which RCA reads where they are, and what was asked
in Tasks, which is not kept.
"""


def write_backup(target: IO[bytes], settings: Settings, uploads: Path, name: str) -> None:
    """Write the zip. The databases are copied by SQLite itself, so one in use is copied whole."""
    with (
        zipfile.ZipFile(
            target, "w", zipfile.ZIP_DEFLATED, compresslevel=1, strict_timestamps=False
        ) as zipped,
        tempfile.TemporaryDirectory(prefix="rca-backup-") as scratch,
    ):

        def add(path: Path, place: str) -> None:
            # A link is not followed: it can lead anywhere.
            if path.is_symlink() or not path.is_file():
                return
            if place.endswith(".sqlite3"):  # whatever its own file is called
                copy = Path(scratch) / "copy.sqlite3"
                copy.unlink(missing_ok=True)
                with (
                    closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db,
                    closing(sqlite3.connect(copy)) as copied,
                ):
                    db.backup(copied)
                path = copy
            zipped.write(path, f"{name}/{place}")

        # Each part and where RCA reads it. These may be links: the user put them there.
        parts = {
            "graph.sqlite3": settings.graph_db_path.resolve(),
            "experiments.sqlite3": settings.experiment_db_path.resolve(),
            "settings.json": (settings.data_dir / "settings.json").resolve(),
            "vectors": settings.vector_dir.resolve(),
            "uploads": uploads.resolve(),
        }
        for place, part in parts.items():
            add(part, place)
            for path in sorted(part.rglob("*")) if part.is_dir() else []:
                # SQLite's own side files are already in the copy.
                if not path.name.startswith((".incoming-", ".earlier-")) and not path.name.endswith(
                    ("-wal", "-shm", "-journal")
                ):
                    add(path, f"{place}/{path.relative_to(part).as_posix()}")
        places = "\n".join(f"   {place}: {part}" for place, part in parts.items())
        zipped.writestr(f"{name}/HOW-TO-RESTORE.txt", HOW_TO_RESTORE.format(places=places))
