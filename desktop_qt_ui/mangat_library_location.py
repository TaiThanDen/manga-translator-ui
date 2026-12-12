"""Copy and validate a MangaT library before publishing its new location."""

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import mangat_store as store


class LibraryLocationError(ValueError):
    def __init__(self, key, **values):
        super().__init__(key.format(**values))
        self.key = key
        self.values = values


def check_writable(root):
    # Test the filesystem itself, including read-only mounts and removable drives.
    with NamedTemporaryFile(prefix=".mangat-write-", dir=root) as probe:
        probe.write(b"MangaT")
        probe.flush()


def copy_verified(source, target):
    if source.is_symlink():
        raise LibraryLocationError("Cannot move symbolic link {name}.", name=source.name)
    if source.is_dir():
        target.mkdir()
        for entry in source.iterdir():
            copy_verified(entry, target / entry.name)
        return
    if not source.is_file():
        raise LibraryLocationError("Cannot copy file {name}.", name=source.name)
    shutil.copyfile(source, target)
    with source.open("rb") as original, target.open("rb") as copy:
        if hashlib.file_digest(original, "sha256").digest() != hashlib.file_digest(copy, "sha256").digest():
            raise LibraryLocationError("The copy of {name} does not match the original.", name=source.name)


def relocated_path(value, source, destination):
    if isinstance(value, str) and Path(value).is_absolute():
        relative = Path(value)
        if relative.is_relative_to(source):
            suffix = relative.relative_to(source)
            if ".." not in suffix.parts:
                return str(destination / suffix)
    return value


def rewrite_sidecars(staging, source, destination):
    def rewrite(value):
        if isinstance(value, dict):
            return {relocated_path(key, source, destination): rewrite(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        return relocated_path(value, source, destination)

    for sidecar in staging.rglob("*_translations.json"):
        content = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        updated = rewrite(content)
        if content != updated:
            sidecar.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")


def verify_database(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise LibraryLocationError("The SQLite integrity check failed.")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise LibraryLocationError("The SQLite database has missing related records.")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"works", "chapters", "translations", "memory", "inbox"} <= tables:
        raise LibraryLocationError("The selected folder does not contain a valid MangaT library database.")


def rewrite_database(db, source, staging, destination):
    def rewrite(value):
        copied = relocated_path(value, source, staging)
        if copied != value and not Path(copied).is_file():
            raise LibraryLocationError("Library file {name} is missing.", name=Path(value).name)
        return relocated_path(value, source, destination)

    columns = [("works", "cover"), ("translations", "path"), ("chapters", "pages")]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='chapter_memory_jobs'").fetchone():
        columns.append(("chapter_memory_jobs", "paths"))
    for table, field in columns:
        for rowid, value in db.execute(f"SELECT rowid, {field} FROM {table}").fetchall():
            if not value:
                continue
            if field in ("pages", "paths"):
                paths = json.loads(value)
                updated = [rewrite(path) for path in paths]
                if updated == paths:
                    continue
                updated = json.dumps(updated, ensure_ascii=False)
            else:
                updated = rewrite(value)
                if updated == value:
                    continue
            db.execute(f"UPDATE {table} SET {field}=? WHERE rowid=?", (updated, rowid))


def readonly_database(root):
    return closing(sqlite3.connect((root / store.DB_NAME).as_uri() + "?mode=ro", uri=True))


def move_library(destination, *, history=None):
    destination = Path(destination).resolve(strict=True)
    with store.companion_gate():
        current = store.library_root()
        source = current.resolve()
        if source == destination:
            return False
        if source.is_relative_to(destination) or destination.is_relative_to(source):
            raise LibraryLocationError("Choose a folder outside the current library.")
        if not destination.is_dir() or any(destination.iterdir()):
            raise LibraryLocationError("Choose an empty folder for the library.")
        check_writable(destination)
        if not (source / store.DB_NAME).is_file():
            # The original default has never been opened.
            with store.database():
                pass
        with TemporaryDirectory(prefix=".mangat-copy-", dir=destination) as temporary:
            staging = Path(temporary)
            skip = {store.DB_NAME, "app.lock", "native-host", "native-host.log",
                    *(store.DB_NAME + suffix for suffix in ("-wal", "-shm", "-journal"))}
            for entry in source.iterdir():
                if entry.name not in skip:
                    copy_verified(entry, staging / entry.name)
            with readonly_database(source) as original, closing(sqlite3.connect(staging / store.DB_NAME)) as copy:
                original.backup(copy)
                with copy:
                    # Older records may have been saved via a symlink to the original root.
                    rewrite_database(copy, current, staging, destination)
                    if source != current:
                        rewrite_database(copy, source, staging, destination)
                    if history:
                        copy.execute("""
                            CREATE TABLE IF NOT EXISTS reading_history (
                                work TEXT PRIMARY KEY REFERENCES works(id),
                                chapter TEXT NOT NULL REFERENCES chapters(id)
                            )
                        """)
                        copy.executemany("""
                            INSERT OR IGNORE INTO reading_history(work,chapter)
                            SELECT work,id FROM chapters WHERE work=? AND id=?
                        """, history.items())
                verify_database(copy)
            rewrite_sidecars(staging, current, destination)
            if source != current:
                rewrite_sidecars(staging, source, destination)

            if any(entry != staging for entry in destination.iterdir()):
                raise LibraryLocationError("Files were added to the destination while the library was being copied.")
            published = []
            try:
                for entry in staging.iterdir():
                    target = destination / entry.name
                    entry.rename(target)
                    published.append(target)
                store.save_library_location(destination)
            except BaseException:
                # Only roll back entries published by this copy. The original remains usable.
                for entry in published:
                    entry.rename(staging / entry.name)
                raise
    return True


def open_existing_library(destination):
    destination = Path(destination).resolve(strict=True)
    with store.companion_gate():
        check_writable(destination)
        uri = (destination / store.DB_NAME).as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            verify_database(db)
            # A writable directory can contain a read-only SQLite file.
            version = db.execute("PRAGMA user_version").fetchone()[0]
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA user_version = {version}")
            db.rollback()
        store.save_library_location(destination)
