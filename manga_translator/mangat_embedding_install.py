"""Install optional Reader embedding assets in the user's app data directory."""

from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

DATABASE_NAME = "canonical_rag_v2_vec.sqlite3"
DATABASE_URL = ("https://github.com/TaiThanDen/MangaT/releases/download/v3.0.7/"
                "MangaT-Embedding-Qwen512.zip")
DATABASE_SHA256 = "71db9064137b7303b1578b541cf95b51141bc83a695b3230582877ab07bd9c1c"
MODEL_REVISION = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
MODEL_URL = f"https://huggingface.co/Qwen/Qwen3-Embedding-0.6B/resolve/{MODEL_REVISION}"
MODEL_FILES = ("config.json", "tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt", "model.safetensors")
MODEL_SHA256 = "0437e45c94563b09e13cb7a64478fc406947a93cb34a7e05870fc8dcd48e23fd"
CHUNK_SIZE = 1024 * 1024


def embedding_directory():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "MangaT"
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support/MangaT"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "mangat"
    return base / "embedding"


def managed_model():
    return embedding_directory() / f"qwen3-0.6b-{MODEL_REVISION[:7]}"


def model_ready():
    model = managed_model()
    return all((model / name).is_file() for name in MODEL_FILES)


def database_ready(path):
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("SELECT vectors FROM vec_turns_vector_chunks00 LIMIT 0")
            db.execute("SELECT chunk_id, chunk_offset FROM vec_turns_rowids LIMIT 0")
            db.execute("SELECT m.vec_rowid, t.text FROM vec_turn_map m "
                       "JOIN dialogue_turns t ON t.turn_id=m.turn_id LIMIT 0")
            return True
    except (OSError, sqlite3.Error):
        return False


class InstallCancelled(Exception):
    pass


def _check_cancelled(cancelled):
    if cancelled():
        raise InstallCancelled()


def _copy(source, destination, total, report, cancelled, checksum=None):
    digest = hashlib.sha256() if checksum else None
    size = 0
    with destination.open("wb") as stream:
        while block := source.read(CHUNK_SIZE):
            _check_cancelled(cancelled)
            stream.write(block)
            if digest:
                digest.update(block)
            size += len(block)
            report(min(100, 100 * size // total) if total else -1)
    _check_cancelled(cancelled)
    if (total and size != total) or (digest and digest.hexdigest() != checksum):
        raise OSError("Embedding asset failed verification")


def _download(url, destination, report, cancelled, checksum=None):
    _check_cancelled(cancelled)
    request = Request(url, headers={"User-Agent": "MangaT"})
    report(-1)
    with urlopen(request, timeout=12) as source:
        total = int(source.headers.get("Content-Length") or 0)
        _copy(source, destination, total, report, cancelled, checksum)


def install_embedding(existing_db, need_model, report, cancelled):
    root = embedding_directory()
    root.mkdir(parents=True, exist_ok=True)
    need_db = not database_ready(existing_db)
    need_model = need_model and not model_ready()
    required = (3_500_000_000 if need_db else 0) + (1_300_000_000 if need_model else 0)
    if shutil.disk_usage(root).free < required:
        raise OSError("insufficient-space")

    with TemporaryDirectory(prefix=".download-", dir=root) as temporary:
        staging = Path(temporary)
        if need_db:
            archive = staging / "database.zip"
            _download(DATABASE_URL, archive, lambda value: report("database", value), cancelled, DATABASE_SHA256)
            database = staging / DATABASE_NAME
            with ZipFile(archive) as zipped:
                member = zipped.getinfo(DATABASE_NAME)
                with zipped.open(member) as source:
                    _copy(source, database, member.file_size,
                          lambda value: report("extract", value), cancelled)
            if not database_ready(database):
                raise OSError("Incompatible embedding database")
            _check_cancelled(cancelled)
            database.replace(root / DATABASE_NAME)
            archive.unlink()

        if need_model:
            model = staging / "model"
            model.mkdir()
            for name in MODEL_FILES:
                checksum = MODEL_SHA256 if name == "model.safetensors" else None
                _download(f"{MODEL_URL}/{name}", model / name,
                          lambda value: report("model", value), cancelled, checksum)
            _check_cancelled(cancelled)
            # Only this installer writes the managed model directory. A complete
            # concurrent install can be reused without replacing its files.
            try:
                model.rename(managed_model())
            except OSError:
                if not model_ready():
                    raise
