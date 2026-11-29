"""MangaT's local chapter library and browser inbox."""

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

HOST = "com.mangat.library"
ROOT = Path(os.environ.get("MANGAT_LIBRARY_DIR") or
            Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "mangat")
ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
FILENAME = re.compile(r"[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp|gif)", re.I)
URL = re.compile(r"https://mangadex\.org/(title|chapter)/([^/?#]+)(?:[/?#].*)?")


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("ID MangaDex không hợp lệ.")
    return value


@contextmanager
def database():
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(ROOT / "library.sqlite3")
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS inbox (
                id INTEGER PRIMARY KEY, kind TEXT, item TEXT, role TEXT, metadata TEXT,
                state TEXT DEFAULT 'pending', error TEXT DEFAULT '',
                UNIQUE (kind, item, role)
            );
            CREATE TABLE IF NOT EXISTS works (
                id TEXT PRIMARY KEY, title TEXT, cover TEXT, original_lang TEXT,
                description TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY, work TEXT NOT NULL, volume TEXT, number TEXT,
                title TEXT, language TEXT, groups_text TEXT, pages TEXT DEFAULT '[]',
                reference INTEGER DEFAULT 0, resume INTEGER DEFAULT 0,
                FOREIGN KEY(work) REFERENCES works(id)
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
            CREATE TABLE IF NOT EXISTS memory_sources (
                memory_id INTEGER PRIMARY KEY REFERENCES memory(id),
                release_id TEXT NOT NULL REFERENCES chapters(id),
                page INTEGER NOT NULL, quote TEXT NOT NULL,
                provider TEXT NOT NULL, model TEXT NOT NULL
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
                paths TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending'
            );
        """)
        if "target_language" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
            try:
                db.execute("ALTER TABLE memory ADD COLUMN target_language TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:
                if "target_language" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
                    raise
        with db:
            yield db
    finally:
        db.close()


def enqueue(kind, item, role="translate", metadata=None):
    identifier(item)
    if kind not in ("title", "chapter", "catalog", "pair") or role not in ("translate", "reference"):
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
            path = ROOT / "covers" / work_id / filename
            try:
                self.image(f"https://uploads.mangadex.org/covers/{work_id}/{filename}.256.jpg", path)
                cover = str(path)
            except (OSError, ValueError):
                pass  # A missing thumbnail should not prevent a chapter import.
        with database() as db:
            db.execute("""
                INSERT INTO works(id,title,cover,original_lang,description) VALUES(?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                  cover=coalesce(excluded.cover,works.cover), original_lang=excluded.original_lang,
                  description=excluded.description, updated=CURRENT_TIMESTAMP
            """, (work_id, title or work_id, cover, attrs.get("originalLanguage"),
                  choose_text(attrs.get("description"))))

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
        """, (identifier(data["id"]), work, attrs.get("volume"), attrs.get("chapter"),
              attrs.get("title"), attrs.get("translatedLanguage"), ", ".join(groups)))

    def catalog(self, work):
        for offset in range(0, 10000, 100):
            feed = self.api(f"/manga/{work}/feed?limit=100&offset={offset}"
                            "&includes[]=scanlation_group&order[chapter]=desc")
            with database() as db:
                for item in feed["data"]:
                    self.chapter_record(db, item, work)
            if offset + len(feed["data"]) >= feed["total"] or not feed["data"]:
                return
        raise ValueError("Đã tải 10.000 bản phát hành đầu tiên của danh sách chương.")

    def chapter(self, item, role, browser):
        data = self.api(f"/chapter/{item}?includes[]=scanlation_group")["data"]
        work = identifier(next(row["id"] for row in data["relationships"] if row["type"] == "manga"))
        self.work(work, browser)
        with database() as db:
            self.chapter_record(db, data, work)
            if role == "reference":
                db.execute("UPDATE chapters SET reference=1 WHERE id=?", (item,))
            cached = json.loads(db.execute("SELECT pages FROM chapters WHERE id=?", (item,)).fetchone()[0])
        if cached and all(Path(path).is_file() for path in cached):
            return work
        if data["attributes"].get("externalUrl"):
            raise ValueError("Chương dẫn ra website ngoài MangaDex.")
        delivery = self.api(f"/at-home/server/{item}")
        chapter = delivery["chapter"]
        base = asset_url(delivery["baseUrl"]).rstrip("/")
        digest, names = chapter["hash"], chapter["data"]
        if not re.fullmatch(r"[a-f0-9]{32,128}", digest) or not 0 < len(names) <= 500:
            raise ValueError("Danh sách ảnh của chương không hợp lệ.")
        paths = []
        for index, name in enumerate(names, 1):
            if not FILENAME.fullmatch(name):
                raise ValueError("Tên ảnh MangaDex không hợp lệ.")
            path = ROOT / "pages" / item / digest / f"{index:04d}{Path(name).suffix.lower()}"
            self.image(f"{base}/data/{digest}/{name}", path)
            paths.append(str(path))
        with database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id=?", (json.dumps(paths), item))
        return work

    def process(self, job):
        if job["kind"] == "pair":
            return self.pair(job["item"], json.loads(job["metadata"])["reference"])
        if job["kind"] == "chapter":
            return self.chapter(job["item"], job["role"], json.loads(job["metadata"]))
        self.work(job["item"], json.loads(job["metadata"]))
        if job["kind"] in ("title", "catalog"):
            self.catalog(job["item"])
        return job["item"]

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


def eligible_memory(db, work, chapter, language=""):
    rows = db.execute("SELECT * FROM memory WHERE work=? AND target_language IN ('',?) ORDER BY id DESC",
                      (work, language))
    current = order(chapter)
    return [dict(row) for row in rows if
            (row["known_from"] == "" and row["kind"] in ("term", "style", "address"))
            or (row["known_from"] != "" and 0 <= order(row["known_from"]) < current)]
