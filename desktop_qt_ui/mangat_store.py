"""MangaT's local chapter library and browser inbox."""

import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

HOST = "com.mangat.library"
DB_NAME = "library.sqlite3"
ROOT = Path(os.environ.get("MANGAT_LIBRARY_DIR") or
            Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "mangat")
ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
FILENAME = re.compile(r"[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp|gif)", re.I)
URL = re.compile(r"https://mangadex\.org/(title|chapter)/([^/?#]+)(?:[/?#].*)?")
# Seconds to wait for a lock held by another connection before sqlite3 raises OperationalError.
DB_TIMEOUT = 10


class LibraryUnavailable(OSError):
    pass


class LibraryBusy(OSError):
    pass


def settings_dir():
    override = os.environ.get("MANGAT_LIBRARY_SETTINGS_DIR")
    if override:
        return Path(override).expanduser().absolute()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "MangaT"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/MangaT"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "mangat"


def selected_library():
    try:
        path = Path((settings_dir() / "library-location").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except UnicodeError as error:
        raise LibraryUnavailable("Không đọc được vị trí thư viện đã lưu.") from error
    if not path.is_absolute():
        raise LibraryUnavailable("Không đọc được vị trí thư viện đã lưu.")
    return path


def require_library(root):
    if not (root / DB_NAME).is_file():
        raise LibraryUnavailable("Không tìm thấy thư viện đã chọn. Hãy gắn lại ổ đĩa hoặc mở thư viện có sẵn.")
    return root


def default_library():
    return ROOT.expanduser().absolute()


def library_root(*, require_available=True):
    selected = selected_library()
    if selected is None:
        return default_library()
    return require_library(selected) if require_available else selected


def save_library_location(root):
    folder = settings_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(str(root))
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(folder / "library-location")
    finally:
        temporary.unlink(missing_ok=True)


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("ID MangaDex không hợp lệ.")
    return value


def canonical_work(db, work):
    row = db.execute("SELECT work FROM browser_work_redirects WHERE alias=?", (work,)).fetchone()
    return row[0] if row else work


def link_work(db, destination, source):
    """Move library ownership inside the caller's write transaction."""
    destination, source = canonical_work(db, destination), canonical_work(db, source)
    if destination == source:
        return destination
    rows = {row["id"]: row["cover"] for row in db.execute(
        "SELECT id,cover FROM works WHERE id IN (?,?)", (destination, source))}
    if len(rows) != 2:
        raise ValueError("work not found")

    for table in ("chapters", "memory"):
        db.execute(f"UPDATE {table} SET work=? WHERE work=?", (destination, source))
    for table in ("reading_history", "reader_lettering_samples", "context_overrides", "work_catalog"):
        # Keep the original source preference when the destination already has its own.
        db.execute(f"UPDATE OR IGNORE {table} SET work=? WHERE work=?", (destination, source))
    if rows[source] and (not rows[destination] or not Path(rows[destination]).is_file()):
        db.execute("UPDATE works SET cover=? WHERE id=?", (rows[source], destination))
    db.execute("UPDATE browser_work_redirects SET work=? WHERE work=?", (destination, source))
    db.execute("INSERT INTO browser_work_redirects(alias,work) VALUES(?,?)", (source, destination))
    db.execute("UPDATE works SET updated=CURRENT_TIMESTAMP WHERE id=?", (destination,))
    return destination


@contextmanager
def database():
    selected = selected_library()
    if selected is None:
        root = default_library()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(root / DB_NAME, timeout=DB_TIMEOUT)
    else:
        root = require_library(selected)
        db = sqlite3.connect((root / DB_NAME).as_uri() + "?mode=rw", uri=True, timeout=DB_TIMEOUT)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS inbox (
                id INTEGER PRIMARY KEY, kind TEXT, item TEXT, role TEXT, metadata TEXT,
                state TEXT DEFAULT 'pending', error TEXT DEFAULT '',
                UNIQUE (kind, item, role)
            );
            CREATE TABLE IF NOT EXISTS inbox_progress (
                job INTEGER PRIMARY KEY REFERENCES inbox(id) ON DELETE CASCADE,
                completed INTEGER NOT NULL, total INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS browser_capture_progress (
                id TEXT PRIMARY KEY, work TEXT NOT NULL,
                completed INTEGER NOT NULL, total INTEGER NOT NULL, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS works (
                id TEXT PRIMARY KEY, title TEXT, cover TEXT, original_lang TEXT,
                description TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS browser_work_redirects (
                alias TEXT PRIMARY KEY REFERENCES works(id) ON DELETE CASCADE,
                work TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS work_catalog (
                work TEXT PRIMARY KEY REFERENCES works(id) ON DELETE CASCADE,
                status TEXT, tags TEXT NOT NULL DEFAULT '[]'
            );
            -- The extension can look up a MangaDex title before it is imported.
            CREATE TABLE IF NOT EXISTS mangadex_chapter_totals (
                work TEXT PRIMARY KEY, total INTEGER NOT NULL CHECK(total BETWEEN 0 AND 100000)
            );
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY, work TEXT NOT NULL, volume TEXT, number TEXT,
                title TEXT, language TEXT, groups_text TEXT, pages TEXT DEFAULT '[]',
                reference INTEGER DEFAULT 0, resume INTEGER DEFAULT 0,
                FOREIGN KEY(work) REFERENCES works(id)
            );
            CREATE TABLE IF NOT EXISTS reading_history (
                work TEXT PRIMARY KEY REFERENCES works(id),
                chapter TEXT NOT NULL REFERENCES chapters(id)
            );
            CREATE TABLE IF NOT EXISTS chapter_reading_progress (
                chapter TEXT PRIMARY KEY REFERENCES chapters(id) ON DELETE CASCADE,
                furthest_page INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memory (
                id INTEGER PRIMARY KEY, work TEXT NOT NULL, kind TEXT NOT NULL,
                subject TEXT NOT NULL, value TEXT NOT NULL, known_from TEXT NOT NULL,
                evidence TEXT NOT NULL, target_language TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(work) REFERENCES works(id)
            );
            CREATE TABLE IF NOT EXISTS translations (
                chapter TEXT, language TEXT, page INTEGER, path TEXT,
                PRIMARY KEY(chapter, language, page)
            );
            CREATE TABLE IF NOT EXISTS reader_lettering_samples (
                work TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE,
                language TEXT NOT NULL, appearance TEXT NOT NULL, style TEXT NOT NULL,
                chapter TEXT NOT NULL, page INTEGER NOT NULL, region INTEGER NOT NULL,
                PRIMARY KEY(work, language, appearance)
            );
            CREATE TABLE IF NOT EXISTS reader_global_lettering_samples (
                language TEXT NOT NULL, appearance TEXT NOT NULL, style TEXT NOT NULL,
                PRIMARY KEY(language, appearance)
            );
            CREATE TABLE IF NOT EXISTS reader_ocr_styles (
                chapter TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
                page INTEGER NOT NULL, revision TEXT NOT NULL, style TEXT NOT NULL,
                PRIMARY KEY(chapter, style)
            );
            CREATE TABLE IF NOT EXISTS memory_sources (
                memory_id INTEGER PRIMARY KEY REFERENCES memory(id),
                release_id TEXT NOT NULL REFERENCES chapters(id),
                page INTEGER NOT NULL, quote TEXT NOT NULL,
                provider TEXT NOT NULL, model TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS context_overrides (
                work TEXT NOT NULL REFERENCES works(id),
                source TEXT NOT NULL,
                source_id INTEGER NOT NULL,
                memory_id INTEGER NOT NULL UNIQUE REFERENCES memory(id) ON DELETE CASCADE,
                release_id TEXT NOT NULL,
                page INTEGER NOT NULL,
                source_label TEXT NOT NULL,
                citation TEXT NOT NULL,
                PRIMARY KEY (work, source, source_id)
            );
            CREATE TABLE IF NOT EXISTS edition_pairs (
                source TEXT NOT NULL REFERENCES chapters(id),
                reference TEXT NOT NULL REFERENCES chapters(id),
                PRIMARY KEY(source, reference)
            );
            CREATE TABLE IF NOT EXISTS continuation_snapshots (
                id TEXT PRIMARY KEY, chapter TEXT NOT NULL REFERENCES chapters(id),
                target TEXT NOT NULL, context TEXT NOT NULL,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS chapter_summaries (
                chapter TEXT NOT NULL REFERENCES chapters(id),
                target TEXT NOT NULL, revision TEXT NOT NULL, summary TEXT NOT NULL,
                PRIMARY KEY(chapter, target)
            );
            CREATE TABLE IF NOT EXISTS chapter_address_observations (
                chapter TEXT NOT NULL REFERENCES chapters(id),
                target TEXT NOT NULL, revision TEXT NOT NULL, observations TEXT NOT NULL,
                PRIMARY KEY(chapter, target)
            );
            CREATE TABLE IF NOT EXISTS contrast_notes (
                source TEXT NOT NULL, reference TEXT NOT NULL, revision TEXT NOT NULL,
                notes TEXT NOT NULL, PRIMARY KEY(source, reference, revision)
            );
            CREATE TABLE IF NOT EXISTS reader_previews (
                run TEXT PRIMARY KEY REFERENCES continuation_snapshots(id),
                page INTEGER NOT NULL, model TEXT NOT NULL, lines TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chapter_memory_jobs (
                revision TEXT PRIMARY KEY REFERENCES continuation_snapshots(id),
                chapter TEXT NOT NULL REFERENCES chapters(id), target TEXT NOT NULL,
                paths TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                provider TEXT NOT NULL DEFAULT ''
            );
        """)
        if "target_language" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
            try:
                db.execute("ALTER TABLE memory ADD COLUMN target_language TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:
                if "target_language" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
                    raise
        if "origin" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
            # Provenance label: human_reference | ocr_verified | machine_generated.
            # Safe migration: existing rows keep working; rows with a recorded source are
            # relabelled once, using the release they came from.
            try:
                db.execute("ALTER TABLE memory ADD COLUMN origin TEXT NOT NULL DEFAULT 'human_reference'")
            except sqlite3.OperationalError:
                if "origin" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
                    raise
            else:
                db.execute("""
                    UPDATE memory SET origin=CASE WHEN EXISTS (
                        SELECT 1 FROM memory_sources s JOIN chapters c ON c.id=s.release_id
                        WHERE s.memory_id=memory.id AND c.reference=1
                    ) THEN 'ocr_verified' ELSE 'machine_generated' END
                    WHERE EXISTS (SELECT 1 FROM memory_sources s WHERE s.memory_id=memory.id)
                """)
        if "provider" not in {row[1] for row in db.execute("PRAGMA table_info(chapter_memory_jobs)")}:
            try:
                db.execute("ALTER TABLE chapter_memory_jobs ADD COLUMN provider TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:
                if "provider" not in {row[1] for row in db.execute("PRAGMA table_info(chapter_memory_jobs)")}:
                    raise
        with db:
            yield db
    finally:
        db.close()


def _try_lock(handle, windows):
    """True when this process now owns the lock, False when another instance holds it."""
    if windows:
        import msvcrt
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def acquire_instance_lock():
    """Keep one desktop instance even while the library is changing or disconnected."""
    return acquire_lock(settings_dir() / "desktop.lock")


def acquire_lock(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        if _try_lock(handle, sys.platform == "win32"):
            return handle
    except BaseException:
        handle.close()
        raise
    handle.close()
    return None


@contextmanager
def companion_gate():
    """Keep native requests and library changes from crossing the same cutover."""
    handle = acquire_lock(settings_dir() / "library-operations.lock")
    if handle is None:
        raise LibraryBusy("Thư viện đang bận. Hãy thử lại sau khi tải hoặc chuyển dữ liệu xong.")
    try:
        yield
    finally:
        handle.close()


def enqueue(kind, item, role="translate", metadata=None):
    identifier(item)
    if (kind not in ("title", "chapter", "catalog", "pair")
            or role not in ("translate", "reference", "download")
            or (role == "download" and kind not in ("chapter", "catalog"))):
        raise ValueError("Yêu cầu nhập không hợp lệ.")
    if kind == "pair":
        identifier(metadata.get("reference") if isinstance(metadata, dict) else None)
        if item == metadata["reference"]:
            raise ValueError("Chọn hai bản phát hành khác nhau.")
    with database() as db:
        db.execute("""
            INSERT INTO inbox(kind,item,role,metadata) VALUES(?,?,?,?)
            ON CONFLICT(kind,item,role) DO UPDATE SET metadata=excluded.metadata,
                state='pending', error='' WHERE inbox.state IN ('failed','done')
        """, (kind, item, role, json.dumps(metadata, ensure_ascii=False)))


def available_pages(stored_pages):
    paths = json.loads(stored_pages or "[]")
    return paths if paths and all(Path(path).is_file() for path in paths) else []


def numbered_chapter(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value.strip()):
        return None
    return Decimal(value)


def save_chapter_total(db, work, total):
    identifier(work)
    if type(total) is not int or not 0 <= total <= 100000:
        raise ValueError("Tổng số chương không hợp lệ.")
    db.execute("""
        INSERT INTO mangadex_chapter_totals(work,total) VALUES(?,?)
        ON CONFLICT(work) DO UPDATE SET total=excluded.total
    """, (work, total))


def choose_text(values):
    values = values if isinstance(values, dict) else {}
    return next((v.strip()[:4000] for v in
                 (values.get("vi"), values.get("en"), *values.values())
                 if isinstance(v, str) and v.strip()), "")


def asset_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.username or parts.password
            or parts.port not in (None, 443) or parts.query or parts.fragment
            or not (host in ("uploads.mangadex.org", "mangadex.network")
                    or host.endswith(".mangadex.network"))):
        raise ValueError("Máy chủ ảnh MangaDex chưa được hỗ trợ.")
    return url


class MangaDex:
    def __init__(self):
        import requests
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers["User-Agent"] = "MangaT/0.1 (local reader)"

    def api(self, route):
        with self.http.get("https://api.mangadex.org" + route, timeout=(8, 20),
                           allow_redirects=False, stream=True) as result:
            self.check(result)
            return json.loads(self.read(result, 4 * 1024 * 1024))

    @staticmethod
    def check(response):
        if response.status_code == 429:
            raise ValueError("MangaDex đang giới hạn yêu cầu. Thử lại sau.")
        if response.status_code != 200:
            raise ValueError(f"MangaDex HTTP {response.status_code}.")

    @staticmethod
    def read(response, limit):
        body = bytearray()
        for chunk in response.iter_content(65536):
            body.extend(chunk)
            if len(body) > limit:
                raise ValueError("Dữ liệu MangaDex vượt giới hạn kích thước.")
        return body

    def image(self, url, path):
        from PIL import Image
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            return
        temp = path.with_suffix(".part")
        with self.http.get(asset_url(url), timeout=(8, 30), stream=True,
                           allow_redirects=False) as result:
            self.check(result)
            temp.write_bytes(self.read(result, 24 * 1024 * 1024))
        try:
            with Image.open(temp, formats=["JPEG", "PNG", "WEBP", "GIF"]) as image:
                if image.width * image.height > 32_000_000:
                    raise ValueError("Trang ảnh vượt giới hạn kích thước.")
                image.verify()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def work(self, work_id, browser):
        data = self.api(f"/manga/{work_id}?includes[]=cover_art")["data"]
        attrs = data["attributes"]
        filename = next((row.get("attributes", {}).get("fileName") for row in
                         data["relationships"] if row["type"] == "cover_art"), None)
        title = choose_text(attrs["title"])
        if isinstance(browser, dict) and browser.get("id") == work_id:
            title = choose_text(browser.get("titles")) or title
            if browser.get("cover") == filename:
                filename = browser["cover"]
        cover = None
        if isinstance(filename, str) and FILENAME.fullmatch(filename):
            path = library_root() / "covers" / work_id / filename
            try:
                self.image(f"https://uploads.mangadex.org/covers/{work_id}/{filename}.256.jpg", path)
                cover = str(path)
            except (OSError, ValueError):
                pass  # A missing thumbnail should not prevent a chapter import.
        tags = {}
        if isinstance(attrs.get("tags"), list):
            for tag in attrs["tags"]:
                if not isinstance(tag, dict) or not isinstance(tag.get("id"), str):
                    continue
                details = tag.get("attributes")
                name = choose_text(details.get("name")) if isinstance(details, dict) else ""
                if name:
                    tags[tag["id"]] = name
        status = attrs.get("status")
        with database() as db:
            db.execute("""
                INSERT INTO works(id,title,cover,original_lang,description) VALUES(?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                  cover=coalesce(excluded.cover,works.cover), original_lang=excluded.original_lang,
                  description=excluded.description, updated=CURRENT_TIMESTAMP
            """, (work_id, title or work_id, cover, attrs.get("originalLanguage"),
                  choose_text(attrs.get("description"))))
            db.execute("""
                INSERT INTO work_catalog(work,status,tags) VALUES(?,?,?)
                ON CONFLICT(work) DO UPDATE SET status=excluded.status, tags=excluded.tags
            """, (work_id, status if isinstance(status, str) else None, json.dumps(tags, ensure_ascii=False)))

    @staticmethod
    def chapter_record(db, data, work):
        attrs = data["attributes"]
        groups = [row.get("attributes", {}).get("name") or row["id"]
                  for row in data["relationships"] if row["type"] == "scanlation_group"]
        db.execute("""
            INSERT INTO chapters(id,work,volume,number,title,language,groups_text)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                volume=excluded.volume, number=excluded.number, title=excluded.title,
                language=excluded.language, groups_text=excluded.groups_text
        """, (identifier(data["id"]), canonical_work(db, work), attrs.get("volume"), attrs.get("chapter"),
              attrs.get("title"), attrs.get("translatedLanguage"), ", ".join(groups)))

    def catalog(self, work):
        numbers = set()
        for offset in range(0, 10000, 100):
            feed = self.api(f"/manga/{work}/feed?limit=100&offset={offset}"
                            "&includes[]=scanlation_group&order[chapter]=desc")
            items = feed["data"]
            numbers.update(number for item in items
                           if (number := numbered_chapter(item["attributes"].get("chapter"))) is not None)
            complete = offset + len(items) >= feed["total"] and (bool(items) or offset == 0)
            with database() as db:
                for item in items:
                    self.chapter_record(db, item, work)
                if complete:
                    save_chapter_total(db, work, len(numbers))
            if complete or not items:
                return
        raise ValueError("Đã tải 10.000 bản phát hành đầu tiên của danh sách chương.")

    def chapter(self, item, role, browser, progress=None):
        with database() as db:
            local = db.execute("SELECT work,pages FROM chapters WHERE id=?", (item,)).fetchone()
            cached = available_pages(local["pages"]) if local else []
            if cached and role == "reference":
                db.execute("UPDATE chapters SET reference=1 WHERE id=?", (item,))
        if cached:
            if progress:
                progress(len(cached), len(cached))
            return local["work"]

        data = self.api(f"/chapter/{item}?includes[]=scanlation_group")["data"]
        work = identifier(next(row["id"] for row in data["relationships"] if row["type"] == "manga"))
        self.work(work, browser)
        with database() as db:
            self.chapter_record(db, data, work)
            if role == "reference":
                db.execute("UPDATE chapters SET reference=1 WHERE id=?", (item,))
        if data["attributes"].get("externalUrl"):
            raise ValueError("Chương dẫn ra website ngoài MangaDex.")
        delivery = self.api(f"/at-home/server/{item}")
        chapter = delivery["chapter"]
        base = asset_url(delivery["baseUrl"]).rstrip("/")
        digest, names = chapter["hash"], chapter["data"]
        if not re.fullmatch(r"[a-f0-9]{32,128}", digest) or not 0 < len(names) <= 500:
            raise ValueError("Danh sách ảnh của chương không hợp lệ.")
        paths = []
        total = len(names)
        if progress:
            progress(0, total)
        for index, name in enumerate(names, 1):
            if not FILENAME.fullmatch(name):
                raise ValueError("Tên ảnh MangaDex không hợp lệ.")
            path = library_root() / "pages" / item / digest / f"{index:04d}{Path(name).suffix.lower()}"
            self.image(f"{base}/data/{digest}/{name}", path)
            paths.append(str(path))
            if progress:
                progress(index, total)
        with database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id=?", (json.dumps(paths), item))
            return canonical_work(db, work)

    def process(self, job, progress=None):
        if job["kind"] == "browser":
            with database() as db:
                row = db.execute("SELECT work FROM chapters WHERE id=?", (job["item"],)).fetchone()
            if row is None:
                raise ValueError("Không tìm thấy ảnh đã nhập từ tab.")
            return row["work"]
        if job["kind"] == "pair":
            return self.pair(job["item"], json.loads(job["metadata"])["reference"])
        if job["kind"] == "chapter":
            return self.chapter(job["item"], job["role"], json.loads(job["metadata"]), progress)
        self.work(job["item"], json.loads(job["metadata"]))
        if job["kind"] in ("title", "catalog"):
            self.catalog(job["item"])
        with database() as db:
            return canonical_work(db, job["item"])

    def pair(self, source, reference):
        source, reference = identifier(source), identifier(reference)
        releases = [self.api(f"/chapter/{item}")["data"] for item in (source, reference)]
        works = [next((r["id"] for r in release["relationships"] if r["type"] == "manga"), None)
                 for release in releases]
        en, vi = (r["attributes"] for r in releases)
        if (not works[0] or works[0] != works[1] or en["translatedLanguage"] != "en"
                or vi["translatedLanguage"] != "vi" or order(en.get("chapter")) < 0
                or order(en.get("chapter")) != order(vi.get("chapter"))):
            raise ValueError("Cần hai bản Anh và Việt của cùng truyện, cùng số chương.")
        work = self.chapter(source, "translate", None)
        self.chapter(reference, "reference", None)
        with database() as db:
            db.execute("INSERT OR IGNORE INTO edition_pairs VALUES (?,?)", (source, reference))
        return work


def order(value):
    try:
        number = Decimal(value)
        return number if number.is_finite() else Decimal("-1")
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("-1")


def has_vietnamese_reference(db, work):
    """Check for a locally available Vietnamese edition saved as a reference."""
    rows = db.execute(
        "SELECT pages FROM chapters WHERE work=? AND language='vi' AND reference=1 AND pages<>'[]'",
        (work,),
    )
    for (stored_pages,) in rows:
        pages = json.loads(stored_pages)
        if pages and all(Path(path).is_file() for path in pages):
            return True
    return False


def memory_is_earlier(kind, known_from, chapter):
    return ((known_from == "" and kind in ("term", "style", "address"))
            or (known_from != "" and 0 <= order(known_from) < order(chapter)))


def eligible_memory(db, work, chapter, language=""):
    rows = db.execute("SELECT * FROM memory WHERE work=? AND target_language IN ('',?) ORDER BY id DESC",
                      (work, language))
    return [dict(row) for row in rows if memory_is_earlier(row["kind"], row["known_from"], chapter)]
