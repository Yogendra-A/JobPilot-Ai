"""Database-only SQLite snapshots and offline recovery."""
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
from time import monotonic
from uuid import uuid4

from .database import ingestion_lock

NAME = re.compile(r"jobpilot-\d{8}T\d{12}Z-[a-f0-9]{8}\.db")


def inspect(path: Path) -> dict:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        healthy = db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        foreign_keys = db.execute("PRAGMA foreign_key_check").fetchone()
        revisions = db.execute("SELECT version_num FROM alembic_version").fetchall()
        if not healthy or foreign_keys or len(revisions) != 1:
            raise ValueError("Database integrity or schema metadata check failed.")
        return {"name": path.name, "revision": revisions[0][0], "bytes":path.stat().st_size}


def copy_database(source, destination):
    deadline = monotonic() + 30

    def progress(_status, _remaining, _total):
        if monotonic() >= deadline:
            raise TimeoutError("SQLite snapshot exceeded the 30-second budget.")

    source.backup(destination, pages=128, progress=progress, sleep=.05)


class Backups:
    def __init__(self, database: Path, directory: Path):
        self.database = database.resolve()
        self.directory = directory.absolute()
        if self.directory.resolve() != self.directory:
            raise ValueError("Backup directory cannot redirect outside its configured path.")

    def resolve(self, name: str) -> Path:
        path = self.directory / name
        if not NAME.fullmatch(name) or path.resolve() != path or not path.is_file():
            raise ValueError("Choose a backup from the local backup list.")
        return path

    def list(self):
        return [path.name for path in sorted(self.directory.glob("jobpilot-*.db"),reverse=True)
                if NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file()]

    def create(self, keep: int | None = None):
        if keep is not None and keep < 1:
            raise ValueError("Retention must keep at least one backup.")
        with ingestion_lock(self.directory / "snapshot.db"):
            return self._copy(keep)

    def _copy(self, keep=None):
        self.directory.mkdir(parents=True,exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = self.directory / f"jobpilot-{stamp}-{uuid4().hex[:8]}.db"
        temporary = path.with_suffix(".pending")
        try:
            with closing(sqlite3.connect(self.database.as_uri()+"?mode=ro",uri=True)) as source, \
                    closing(sqlite3.connect(temporary)) as destination:
                copy_database(source,destination)
            metadata = inspect(temporary)
            os.replace(temporary,path)
        finally:
            temporary.unlink(missing_ok=True)
        if keep:
            for name in self.list()[keep:]:
                self.resolve(name).unlink()
        return metadata | {"name":path.name}

    def preview(self, name):
        candidate = inspect(self.resolve(name))
        current = inspect(self.database)
        return {"backup":candidate,"current":current,"compatible":current["revision"]==candidate["revision"],
                "replacement":"All SQLite records are replaced. Resume files and encrypted OAuth grants stay on disk."}

    def restore(self, name, confirmation):
        if confirmation != name:
            raise ValueError("Repeat the exact backup filename to confirm replacement.")
        with ingestion_lock(self.database.with_suffix(".server.db")), \
                ingestion_lock(self.database.with_suffix(".automation.db")), ingestion_lock(self.database), \
                ingestion_lock(self.directory / "snapshot.db"):
            if not self.preview(name)["compatible"]:
                raise ValueError("Backup and current database revisions differ.")
            prior = self._copy()
            with closing(sqlite3.connect(self.resolve(name).as_uri()+"?mode=ro",uri=True)) as source, \
                    closing(sqlite3.connect(self.database,timeout=1)) as target:
                copy_database(source,target)
            return {"restored":inspect(self.database),"pre_restore":prior}

