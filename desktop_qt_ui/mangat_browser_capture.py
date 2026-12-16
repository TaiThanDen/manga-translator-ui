"""Receive reader images over the registered browser's native port."""

import base64
import errno
import filecmp
import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

if __package__:
    from . import mangat_store as store
else:
    import mangat_store as store

MAX_PAGES = 100
MAX_PAGE_BYTES = 24 * 1024 * 1024
MAX_CAPTURE_BYTES = 300 * 1024 * 1024
MAX_CHUNK_BYTES = 36 * 1024
PAGE_PATH = re.compile(r"/data(?:-saver)?/([a-f0-9]{32,128})/[A-Za-z0-9_-]+\.(?:jpe?g|png|webp|gif)", re.I)
COMIX_PATH = re.compile(
    r"/title/([a-z0-9]+)(?:-[a-z0-9-]+)?(?:/(\d+)(?:-chapter-[a-z0-9.,-]+)?)?/?",
    re.I,
)
MANHWABUDDY_CHAPTER = re.compile(r"(/manhwa/[^/]+)/chapter-[0-9]+(?:[.,-][0-9]+)?[a-z]?/?", re.I)
IMAGE_SUFFIXES = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


def field(message, key, limit):
    value = message.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


def rendered_source(request, key="source"):
    value = field(request, key, 1600)
    if not value or re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError("Địa chỉ trang đọc không hợp lệ.")
    parts = urlsplit(value)
    gunner_page = (
        key == "source" and parts.scheme == "https" and parts.netloc == "www.gunnerkrigg.com"
        and parts.path == "/" and re.fullmatch(r"p=[1-9]\d{0,5}", parts.query)
    )
    rice_boy_page = (
        key == "source" and parts.scheme == "https" and parts.netloc == "rice-boy.com"
        and parts.path == "/rb/index.php" and re.fullmatch(r"c=[0-9]{3}", parts.query)
    )
    if (parts.scheme not in ("https", "http") or not parts.hostname or
            parts.username is not None or parts.password is not None or (parts.query and not (gunner_page or rice_boy_page)) or parts.fragment):
        raise ValueError("Địa chỉ trang đọc không hợp lệ.")
    return parts.geturl()


def comix_series(source):
    try:
        url = urlsplit(source or "")
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc not in ("comix.li", "comix.to"):
        return None
    match = COMIX_PATH.fullmatch(url.path)
    if not match:
        return None
    return match[1].lower(), f"{url.scheme}://{url.netloc}/title/{url.path.split('/')[2]}"


def group_comix_works(db, work, series_id):
    # Keep aliases so selections by the old work ID remain valid. Chapter IDs
    # and file paths stay intact, including existing reads and translations.
    rows = db.execute("""
        SELECT id, description FROM works
        WHERE id LIKE 'local-work-tab-%' AND id<>?
          AND (description LIKE 'https://comix.li/title/%' OR description LIKE 'https://comix.to/title/%')
          AND NOT EXISTS (SELECT 1 FROM browser_work_redirects r WHERE r.alias=works.id)
        ORDER BY updated DESC, id
    """, (work,)).fetchall()
    for row in rows:
        source = comix_series(row["description"])
        if not source or source[0] != series_id:
            continue
        store.link_work(db, work, row["id"])


def linked_comix_destination(db, current, series_id):
    if store.canonical_work(db, current) != current:
        return store.canonical_work(db, current)
    rows = db.execute("""
        SELECT r.work, w.description FROM browser_work_redirects r
        JOIN works w ON w.id=r.alias
        WHERE w.description LIKE 'https://comix.li/title/%' OR w.description LIKE 'https://comix.to/title/%'
    """)
    destinations = {row["work"] for row in rows if (url := comix_series(row["description"])) and url[0] == series_id}
    if len(destinations) == 1:
        return store.link_work(db, destinations.pop(), current)
    return current


def linked_rendered_destination(db, work, source, title, number, pages):
    """Require matching page bytes from a numbered release before linking across hosts."""
    current = store.canonical_work(db, work)
    if current != work or not title or not number or len(pages) < 3:
        return current
    source_host = urlsplit(source).hostname
    rows = db.execute("""
        SELECT w.id, w.description, c.pages
        FROM works w JOIN chapters c ON c.work=w.id
        WHERE w.id LIKE 'local-work-tab-%' AND w.id<>? AND w.title=? COLLATE NOCASE AND c.number=?
        LIMIT 17
    """, (work, title, number)).fetchall()
    if len(rows) > 16:
        return current
    destinations = set()
    for row in rows:
        try:
            other = urlsplit(row["description"] or "")
            if other.scheme not in ("https", "http") or not other.hostname or other.hostname == source_host:
                continue
            existing = store.available_pages(row["pages"])
            if len(existing) == len(pages) and all(
                filecmp.cmp(old, new, shallow=False) for old, new in zip(existing, pages)
            ):
                destinations.add(row["id"])
        except (OSError, ValueError, TypeError):
            continue
    if len(destinations) == 1:
        return store.link_work(db, destinations.pop(), work)
    return current


def cache_cover(encoded, work):
    from io import BytesIO

    from PIL import Image

    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_CHUNK_BYTES * 4 // 3:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
        with Image.open(BytesIO(data), formats=("JPEG",)) as image:
            if image.width > 256 or image.height > 384:
                return None
            image.load()
        folder = store.library_root() / "covers" / work
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (hashlib.sha256(data).hexdigest() + ".jpg")
        if not path.is_file():
            with NamedTemporaryFile(dir=folder, delete=False) as output:
                temp = Path(output.name)
                try:
                    output.write(data)
                    output.close()
                    temp.replace(path)
                finally:
                    temp.unlink(missing_ok=True)
        return str(path)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def manhwabuddy_series(source):
    parts = urlsplit(source)
    match = MANHWABUDDY_CHAPTER.fullmatch(parts.path)
    if parts.scheme == "https" and parts.netloc.lower() == "manhwabuddy.com" and match:
        return "https://manhwabuddy.com" + match[1] + "/"
    return ""


def capture_source(request):
    mode = request.get("mode", "mangadex")
    series_url = ""
    if mode == "rendered":
        source_url = rendered_source(request)
        edition_key = source_url + "\n" + field(request, "chapter", 40)
        if request.get("seriesSource"):
            series_url = rendered_source(request, "seriesSource")
            chapter_site, series_site = urlsplit(source_url), urlsplit(series_url)
            if (chapter_site.scheme, chapter_site.netloc.lower()) != (series_site.scheme, series_site.netloc.lower()):
                raise ValueError("Danh sách chương phải nằm trên cùng website với chương.")
        buddy_series = manhwabuddy_series(source_url)
        if buddy_series and (not series_url or series_url.rstrip("/") == buddy_series.rstrip("/")):
            series_url = buddy_series
        if series_url and not comix_series(source_url):
            edition_key += "\nseries:" + series_url
    elif mode == "mangadex":
        edition_key = store.identifier(request.get("id"))
        source_url = f"https://mangadex.org/chapter/{edition_key}"
    else:
        raise ValueError("Chế độ gửi ảnh không hợp lệ.")
    return edition_key, source_url, series_url


def capture_work(request, edition_key, source_url, series_url):
    work_key = "series:" + series_url if series_url else edition_key
    comix = comix_series(source_url) if request.get("mode") == "rendered" else None
    if comix:
        work_key = f"comix:{comix[0]}"
    return browser_work_id(work_key)


def browser_work_id(key):
    return "local-work-tab-" + hashlib.sha256(key.encode()).hexdigest()[:20]


def merge_manhwabuddy_series(db, series_url, destination):
    legacy = browser_work_id("series:" + series_url.rstrip("/"))
    if (store.canonical_work(db, legacy) == legacy and
            db.execute("SELECT 1 FROM works WHERE id=?", (legacy,)).fetchone()):
        store.link_work(db, destination, legacy)


def save_capture_progress(capture, work, completed=0, total=0):
    now = int(time.time())
    with store.database() as db:
        db.execute("DELETE FROM browser_capture_progress WHERE expires <= ?", (now,))
        db.execute("""
            INSERT INTO browser_capture_progress VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET work=excluded.work, completed=excluded.completed,
                total=excluded.total, expires=excluded.expires
        """, (capture, work, completed, total, now + 600))


def stop_capture_progress(capture):
    with store.database() as db:
        db.execute("DELETE FROM browser_capture_progress WHERE id=?", (capture,))


def start_capture_progress(request):
    capture = store.identifier(request.get("captureId"))
    save_capture_progress(capture, capture_work(request, *capture_source(request)))


@contextmanager
def capture_progress(capture, work, count):
    save_capture_progress(capture, work, 0, count)
    try:
        yield
    finally:
        # A failed cleanup must not hide the transfer result. The entry expires.
        with suppress(OSError, sqlite3.Error):
            stop_capture_progress(capture)


def receive(request, read, reply):
    from PIL import Image

    edition_key, source_url, series_url = capture_source(request)
    work = capture_work(request, edition_key, source_url, series_url)
    capture = store.identifier(request["captureId"]) if "captureId" in request else str(uuid4())
    mode = request.get("mode", "mangadex")
    count = request.get("count")
    if type(count) is not int or not 1 <= count <= MAX_PAGES:
        raise ValueError("Mỗi lần nhập cần từ 1 đến 100 ảnh.")
    root = store.library_root() / "browser-captures"
    root.mkdir(parents=True, exist_ok=True)
    digests = [hashlib.sha256(edition_key.encode())]
    if series_url and series_url == manhwabuddy_series(source_url):
        # Reuse chapter IDs and saved translations created before URL normalization.
        digests.append(hashlib.sha256(edition_key.removesuffix("/").encode()))
    total = 0
    numbers, names, seen = [], [], set()
    chapter_hash = None

    with capture_progress(capture, work, count), TemporaryDirectory(prefix=".incoming-", dir=root) as staging:
        folder = Path(staging)
        reply({"ok": True})
        for index in range(1, count + 1):
            item = folder / f"{index:03d}.part"
            page_size = 0
            with item.open("wb") as output:
                frame = read()
                while frame.get("kind") == "chunk":
                    try:
                        chunk = base64.b64decode(frame.get("data", ""), validate=True)
                    except (ValueError, TypeError):
                        raise ValueError("Dữ liệu ảnh không hợp lệ.") from None
                    page_size += len(chunk)
                    total += len(chunk)
                    if not chunk or len(chunk) > MAX_CHUNK_BYTES or page_size > MAX_PAGE_BYTES:
                        raise ValueError("Kích thước ảnh hoặc gói dữ liệu không hợp lệ.")
                    if total > MAX_CAPTURE_BYTES:
                        raise ValueError("Ảnh từ tab vượt giới hạn 300 MiB mỗi lần nhập.")
                    for digest in digests:
                        digest.update(chunk)
                    output.write(chunk)
                    reply({"ok": True})
                    frame = read()

            number = frame.get("number")
            if (frame.get("kind") != "page" or not page_size or
                    (number is not None and (type(number) is not int or not 1 <= number <= 999))):
                raise ValueError("Thiếu thông tin trang ảnh.")
            if mode == "mangadex":
                url = store.asset_url(field(frame, "url", 700))
                parts = urlsplit(url)
                page_path = PAGE_PATH.fullmatch(parts.path)
                filename = parts.path.rsplit("/", 1)[-1]
                if not page_path or (chapter_hash and chapter_hash != page_path[1]) or filename in seen:
                    raise ValueError("Ảnh trùng hoặc không thuộc cùng một bộ trang MangaDex.")
                chapter_hash = page_path[1]
                seen.add(filename)
            try:
                with Image.open(item, formats=tuple(IMAGE_SUFFIXES)) as image:
                    if image.width * image.height > 32_000_000:
                        raise ValueError("Ảnh vượt giới hạn kích thước.")
                    suffix = IMAGE_SUFFIXES[image.format]
                    image.verify()
            except (OSError, Image.DecompressionBombError):
                raise ValueError("Tệp nhận được không phải ảnh hợp lệ.") from None
            target = item.with_suffix(suffix)
            item.rename(target)
            names.append(target.name)
            numbers.append(number)
            page_key = f":{page_size}:{number}:".encode()
            for digest in digests:
                digest.update(page_key)
            save_capture_progress(capture, work, index, count)
            reply({"ok": True})

        finish = read()
        if finish.get("kind") != "finish":
            raise ValueError("Lượt gửi ảnh chưa hoàn tất.")
        identity = digests[0].hexdigest()
        if len(digests) > 1:
            legacy_identity = digests[1].hexdigest()
            if not (root / identity).exists() and all((root / legacy_identity / name).is_file() for name in names):
                identity = legacy_identity
        (folder / "capture.json").write_text(json.dumps({
            "source": source_url,
            "chapter": field(request, "chapter", 40),
            "pages": [{"file": name, "source_page": number} for name, number in zip(names, numbers)],
        }, ensure_ascii=False), encoding="utf-8")
        destination = root / identity
        try:
            folder.rename(destination)
        except OSError as exc:
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not destination.is_dir():
                raise
        pages = [str(destination / name) for name in names]
        return register_capture(request, edition_key, source_url, identity, pages, numbers, series_url,
                                cover_data=finish.get("cover"))


def register_capture(request, edition_key, source_url, identity, pages, numbers, series_url="", *, cover_data=None):
    work = capture_work(request, edition_key, source_url, series_url)
    comix = comix_series(source_url) if request.get("mode") == "rendered" else None
    if comix:
        comix_id, series_url = comix
    chapter = "local-tab-" + identity[:24]
    name = field(request, "title", 400)
    number = field(request, "chapter", 40)
    title = f"Chương {number} · Ảnh từ tab" if number else "Ảnh từ tab"
    language = field(request, "language", 10).lower()
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2,4})?", language):
        language = ""
    if len(numbers) == 1 and numbers[0]:
        title += f" · Trang {numbers[0]}"
    elif len(numbers) > 1:
        title += f" · {len(numbers)} trang"

    cover = cache_cover(cover_data, work)
    with store.database() as db:
        db.execute(
            "INSERT INTO works(id,title,cover,original_lang,description) VALUES(?,?,?,NULL,?) "
            "ON CONFLICT(id) DO UPDATE SET title=coalesce(?,works.title), "
            "cover=coalesce(excluded.cover,works.cover), "
            "description=coalesce(?,works.description), updated=CURRENT_TIMESTAMP",
            (work, name or urlsplit(source_url).hostname, cover, series_url or source_url, name or None,
             series_url if comix else None),
        )
        if comix:
            destination = linked_comix_destination(db, work, comix_id)
        elif series_url:
            if series_url == manhwabuddy_series(source_url):
                merge_manhwabuddy_series(db, series_url, work)
            destination = linked_rendered_destination(db, work, source_url, name, number, pages)
        else:
            destination = store.canonical_work(db, work)
        if destination != work and cover:
            current = db.execute("SELECT cover FROM works WHERE id=?", (destination,)).fetchone()[0]
            if not current or not Path(current).is_file():
                db.execute("UPDATE works SET cover=? WHERE id=?", (cover, destination))
        work = destination
        if comix:
            group_comix_works(db, work, comix_id)
        db.execute(
            "INSERT OR IGNORE INTO chapters(id,work,number,title,language,groups_text,pages) "
            "VALUES(?,?,?,?,?,?,?)",
            (chapter, work, number, title, language, field(request, "group", 300), json.dumps(pages)),
        )
        batch = request.get("batchCapture") is True
        role = "download" if batch else "translate"
        metadata = '{"background":true}' if request.get("backgroundCapture") is True else None
        conflict = "DO NOTHING" if batch else "DO UPDATE SET state='pending', error='', metadata=excluded.metadata"
        db.execute(
            "INSERT INTO inbox(kind,item,role,metadata) VALUES('browser',?,?,?) "
            "ON CONFLICT(kind,item,role) " + conflict, (chapter, role, metadata)
        )
    return {"ok": True, "pages": len(pages)}
