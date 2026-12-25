"""One zip that holds a whole library, and how to put it back (step 62)."""

from __future__ import annotations

import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from rca.config.settings import Settings

HOW_TO_RESTORE = """This is a copy of an RCA library: papers, notes, experiments, the search index
and the settings changed in the app.

To put it back:
1. Stop RCA.
2. Move the folder RCA keeps its data in out of the way. It is
   {data_dir}
3. Put this folder in its place, under that name.
4. Start RCA.

Not in here: the questions and answers, which the browser keeps, and papers added from the command
line, which RCA reads where they are. Uploaded files come back at
{upload_dir}
"""


def write_backup(target: Path, settings: Settings, uploads: Path, name: str) -> None:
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
            if path.suffix == ".sqlite3":
                copy = Path(scratch) / "copy.sqlite3"
                copy.unlink(missing_ok=True)
                with (
                    closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db,
                    closing(sqlite3.connect(copy)) as copied,
                ):
                    db.backup(copied)
                path = copy
            zipped.write(path, f"{name}/{place}")

        add(settings.graph_db_path, "graph.sqlite3")
        add(settings.experiment_db_path, "experiments.sqlite3")
        add(settings.data_dir / "settings.json", "settings.json")
        for folder, place in ((settings.vector_dir, "vectors"), (uploads, "uploads")):
            for path in sorted(folder.rglob("*")):
                # SQLite's own side files are already in the copy; a dotfile is an upload under way.
                if not path.name.startswith(".") and not path.name.endswith(
                    ("-wal", "-shm", "-journal")
                ):
                    add(path, f"{place}/{path.relative_to(folder).as_posix()}")
        zipped.writestr(
            f"{name}/HOW-TO-RESTORE.txt",
            HOW_TO_RESTORE.format(
                data_dir=settings.data_dir.resolve(), upload_dir=uploads.resolve()
            ),
        )
