"""Receive reader images over the registered browser's native port."""

import base64
import errno
import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit

import mangat_store as store

MAX_PAGES = 100
MAX_PAGE_BYTES = 24 * 1024 * 1024
MAX_CAPTURE_BYTES = 300 * 1024 * 1024
MAX_CHUNK_BYTES = 36 * 1024
PAGE_PATH = re.compile(r"/data(?:-saver)?/([a-f0-9]{32,128})/[A-Za-z0-9_-]+\.(?:jpe?g|png|webp|gif)", re.I)
IMAGE_SUFFIXES = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


def field(message, key, limit):
    value = message.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


def rendered_source(request, key="source"):
    value = field(request, key, 1600)
    if not value or re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError("Địa chỉ trang đọc không hợp lệ.")
    parts = urlsplit(value)
    if (parts.scheme not in ("https", "http") or not parts.hostname or
            parts.username is not None or parts.password is not None or parts.query or parts.fragment):
        raise ValueError("Địa chỉ trang đọc không hợp lệ.")
    return parts.geturl()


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


def receive(request, read, reply):
    from PIL import Image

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
            edition_key += "\nseries:" + series_url
    elif mode == "mangadex":
        edition_key = store.identifier(request.get("id"))
        source_url = f"https://mangadex.org/chapter/{edition_key}"
    else:
        raise ValueError("Chế độ gửi ảnh không hợp lệ.")
    count = request.get("count")
    if type(count) is not int or not 1 <= count <= MAX_PAGES:
        raise ValueError("Mỗi lần nhập cần từ 1 đến 100 ảnh.")
    root = store.library_root() / "browser-captures"
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(edition_key.encode())
    total = 0
    numbers, names, seen = [], [], set()
    chapter_hash = None

    with TemporaryDirectory(prefix=".incoming-", dir=root) as staging:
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
            digest.update(f":{page_size}:{number}:".encode())
            reply({"ok": True})

        finish = read()
        if finish.get("kind") != "finish":
            raise ValueError("Lượt gửi ảnh chưa hoàn tất.")
        identity = digest.hexdigest()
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
    work_key = "series:" + series_url if series_url else edition_key
    edition = hashlib.sha256(work_key.encode()).hexdigest()[:20]
    work = "local-work-tab-" + edition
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
            "cover=coalesce(excluded.cover,works.cover), updated=CURRENT_TIMESTAMP",
            (work, name or urlsplit(source_url).hostname, cover, series_url or source_url, name or None),
        )
        db.execute(
            "INSERT OR IGNORE INTO chapters(id,work,number,title,language,groups_text,pages) "
            "VALUES(?,?,?,?,?,?,?)",
            (chapter, work, number, title, language, field(request, "group", 300), json.dumps(pages)),
        )
        conflict = "DO NOTHING" if request.get("batchCapture") is True else "DO UPDATE SET state='pending', error=''"
        db.execute(
            "INSERT INTO inbox(kind,item,role,metadata) VALUES('browser',?,'translate',NULL) "
            "ON CONFLICT(kind,item,role) " + conflict, (chapter,)
        )
    return {"ok": True, "pages": len(pages)}
