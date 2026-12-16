#!/usr/bin/python3
"""Chrome's stdio host. The Qt app owns network and translation jobs."""

import base64
import hashlib
import json
import os
import sqlite3
import struct
import subprocess
import sys
import time
import traceback
from contextlib import closing
from pathlib import Path

from mangat_store import (
    DB_NAME, FILENAME, HOST, ID, LibraryBusy, LibraryUnavailable, companion_gate, database,
    available_pages, enqueue, identifier, library_root, save_chapter_total, settings_dir,
)
from theme_registry import read_companion_language, read_companion_theme


RUNTIME = Path(__file__).resolve().parents[1]
LOG_LIMIT = 64 * 1024
PROTOCOL = 2
STATUS_LIMIT = 50
BATCH_LIMIT = 50
COVER_LIMIT = 600 * 1024
KINDS = ("title", "chapter", "pair", "status", "batch")
ACTIVE = ("pending", "processing")
# (profile folder under the config base, always write). Chrome keeps its existing behaviour;
# the other browsers are only written when their profile folder already exists.
LINUX_BROWSERS = (("google-chrome", True), ("chromium", False),
                  ("BraveSoftware/Brave-Browser", False), ("microsoft-edge", False))
MAC_BROWSERS = (("Google/Chrome", True), ("Chromium", False),
                ("BraveSoftware/Brave-Browser", False), ("Microsoft Edge", False))
WINDOWS_KEYS = (r"Software\Google\Chrome", r"Software\Chromium",
                r"Software\BraveSoftware\Brave-Browser", r"Software\Microsoft\Edge")


def origin():
    manifest = json.loads((RUNTIME / "mangat_extension/manifest.json").read_text(encoding="utf-8"))
    prefix = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    return "chrome-extension://" + prefix.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop")) + "/"


def venv_python():
    if os.environ.get("MANGAT_INSTALLED_ENTRY"):
        return Path(sys.executable)
    return RUNTIME / (".venv/Scripts/python.exe" if sys.platform == "win32" else ".venv/bin/python")


def manifest_dirs(platform=None, home=None, config=None):
    """Native-messaging folders to write on Linux and macOS."""
    platform = platform or sys.platform
    home = Path(home) if home else Path.home()
    if platform == "darwin":
        base, browsers = home / "Library/Application Support", MAC_BROWSERS
    else:
        base = Path(config or os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        browsers = LINUX_BROWSERS
    return [base / name / "NativeMessagingHosts" for name, always in browsers
            if always or (base / name).is_dir()]


def registry_key(base):
    return "\\".join((base, "NativeMessagingHosts", HOST))


def windows_files():
    folder = settings_dir() / "native-host"
    return folder / (HOST + ".json"), folder / "mangat_native.bat"


def host_manifest(path):
    return json.dumps({
        "name": HOST, "description": "MangaT local library", "type": "stdio",
        "allowed_origins": [origin()], "path": str(path),
    }, indent=2) + "\n"


def install():
    script = Path(__file__).resolve()
    if sys.platform == "win32":
        import winreg
        manifest, wrapper = windows_files()
        manifest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        python = venv_python()
        python = python if python.is_file() else Path(sys.executable)
        lines = ["@echo off", '"%s" "%s" %%*' % (python, script)]
        wrapper.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
        manifest.write_text(host_manifest(wrapper))
        for base in WINDOWS_KEYS:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, registry_key(base)) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest))
        print(manifest)
    else:
        for folder in manifest_dirs():
            target = folder / (HOST + ".json")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(host_manifest(script))
            print(target)
    print(origin())


def uninstall():
    if sys.platform == "win32":
        import winreg
        for base in WINDOWS_KEYS:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, registry_key(base))
            except FileNotFoundError:
                pass
        for path in windows_files():
            path.unlink(missing_ok=True)
    else:
        for folder in manifest_dirs():
            target = folder / (HOST + ".json")
            if target.is_file():
                target.unlink()
                print(target)


def log_error(error):
    """Best-effort diagnostics: error class, SQLite code and code location. Never the message,
    which can carry paths, IDs or request content."""
    try:
        frames = traceback.extract_tb(error.__traceback__)
        place = "?"
        if frames:
            place = "%s:%s in %s" % (Path(frames[-1].filename).name, frames[-1].lineno, frames[-1].name)
        code = getattr(error, "sqlite_errorname", "")
        line = "%s %s%s at %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), type(error).__name__,
                                   " " + code if code else "", place)
        folder = settings_dir()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        log = folder / "native-host.log"
        if log.is_file() and log.stat().st_size > LOG_LIMIT:
            log.write_text("")
        with log.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except Exception:
        pass  # Logging must never turn into a second failure.


def failure(error):
    """A reply for Chrome that never echoes request content or file paths."""
    if isinstance(error, (LibraryBusy, LibraryUnavailable)):
        return str(error)
    if isinstance(error, sqlite3.Error):
        return "Thư viện MangaT đang bận hoặc không ghi được. Thử lại sau."
    if isinstance(error, json.JSONDecodeError):
        return "Yêu cầu từ Chrome không phải JSON hợp lệ."
    if type(error) is ValueError:
        return str(error)
    if isinstance(error, ValueError):
        return "Yêu cầu từ Chrome không hợp lệ."
    if isinstance(error, OSError):
        return "Không truy cập được thư viện hoặc không mở được MangaT."
    return "MangaT gặp lỗi không mong đợi."


def launch(python, *, background=False):
    entry = os.environ.get("MANGAT_INSTALLED_ENTRY")
    command = [str(python), "-I", "-B", entry] if entry else [str(python), "-m", "desktop_qt_ui.main"]
    with open(os.devnull, "wb") as output:
        options = {"cwd": RUNTIME, "stdin": subprocess.DEVNULL, "stdout": output, "stderr": output}
        if background:
            options["env"] = {**os.environ, "MANGAT_BACKGROUND_IMPORT": "1"}
        if sys.platform == "win32":
            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            options["creationflags"] = 0x00000008 | 0x00000200
        else:
            options["start_new_session"] = True
        subprocess.Popen(command, **options)


def known_state(kind, item, role):
    with database() as db:
        row = db.execute("SELECT state FROM inbox WHERE kind=? AND item=? AND role=?",
                         (kind, item, role)).fetchone()
        if row and row["state"] == "done" and kind == "chapter":
            chapter = db.execute("SELECT pages FROM chapters WHERE id=?", (item,)).fetchone()
            if not chapter or not available_pages(chapter["pages"]):
                return "failed"  # Allow recovery when previously imported files are missing.
    return row["state"] if row else None


def classify(error):
    text = (error or "").lower()
    if "giới hạn yêu cầu" in text:
        return "rate"
    if "website ngoài" in text:
        return "external"
    return "other" if text else ""


def status(chapter=None):
    """Read-only summary of the inbox for the popup. Never returns request metadata."""
    if chapter is not None:
        identifier(chapter)
    with database() as db:
        rows = db.execute(
            "SELECT inbox.id, inbox.kind, inbox.item, inbox.role, inbox.metadata, inbox.state, "
            "inbox.error, chapters.number AS chapter_number, "
            "CASE WHEN inbox.item = ? AND inbox.state = 'done' THEN chapters.pages END AS local_pages, "
            "inbox_progress.completed, inbox_progress.total "
            "FROM inbox "
            "LEFT JOIN chapters ON inbox.kind = 'chapter' AND chapters.id = inbox.item "
            "LEFT JOIN inbox_progress ON inbox_progress.job = inbox.id AND inbox.state <> 'pending' "
            "ORDER BY CASE WHEN inbox.kind = 'chapter' AND inbox.item = ? THEN 0 "
            "WHEN inbox.state = 'processing' THEN 1 ELSE 2 END, inbox.id DESC LIMIT ?", (chapter, chapter, STATUS_LIMIT)
        ).fetchall()
    jobs = []
    for row in rows:
        error = row["error"] or ""
        job = {"id": row["id"], "kind": row["kind"], "item": row["item"], "role": row["role"],
               "state": row["state"], "error": error[:200], "code": classify(error)}
        if row["chapter_number"]:
            job["chapter"] = row["chapter_number"][:40]
        if row["total"]:
            job["completed"] = row["completed"]
            job["total"] = row["total"]
        if row["kind"] == "chapter" and row["item"] == chapter and row["state"] == "done":
            pages = available_pages(row["local_pages"])
            if pages:
                job.update(completed=len(pages), total=len(pages))
            else:
                job.update(state="failed", error="Thiếu ảnh đã lưu. Hãy thử tải lại.", code="other")
        if row["kind"] == "pair":
            try:
                job["reference"] = identifier(json.loads(row["metadata"] or "null")["reference"])
            except (TypeError, KeyError, ValueError):
                pass
        jobs.append(job)
    return {"ok": True, "protocol": PROTOCOL, "jobs": jobs, "appearance": read_companion_theme()}


def batch(request, python):
    ids, role = request.get("ids"), request.get("role") or "translate"
    if not isinstance(ids, list) or not 0 < len(ids) <= BATCH_LIMIT:
        raise ValueError("Danh sách chương phải có từ 1 đến %d mục." % BATCH_LIMIT)
    if role not in ("translate", "reference"):
        raise ValueError("Yêu cầu nhập không hợp lệ.")
    ids = list(dict.fromkeys(identifier(item) for item in ids))
    queued = duplicate = 0
    for item in ids:
        state = known_state("chapter", item, role)
        if state is not None and state != "failed" and not request.get("force"):
            duplicate += 1
            continue
        enqueue("chapter", item, role, None)
        queued += 1
    launch(python)
    return {"ok": True, "queued": queued, "duplicate": duplicate}


def read_request():
    header = sys.stdin.buffer.read(4)
    if len(header) != 4:
        raise ValueError("Không nhận được yêu cầu từ Chrome.")
    length, = struct.unpack("=I", header)
    if not 0 < length <= 65536:
        raise ValueError("Yêu cầu vượt giới hạn kích thước.")
    payload = sys.stdin.buffer.read(length)
    if len(payload) != length:
        raise ValueError("Dữ liệu từ Chrome chưa đầy đủ.")
    return json.loads(payload)


def write_reply(reply):
    payload = json.dumps(reply).encode()
    sys.stdout.buffer.write(struct.pack("=I", len(payload)) + payload)
    sys.stdout.buffer.flush()


def read_capture_frame():
    frame = read_request()
    if not isinstance(frame, dict):
        raise ValueError("Dữ liệu ảnh từ Chrome không hợp lệ.")
    return frame


def cached_cover(request):
    item = identifier(request.get("id"))
    kind = request.get("page")
    if kind not in ("title", "chapter"):
        raise ValueError("Loại trang MangaDex không hợp lệ.")
    root = library_root()
    library = root / DB_NAME
    if not library.is_file():
        return {"ok": True}
    manga = request.get("mangaId")
    title = request.get("title")
    with closing(sqlite3.connect(library.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if kind == "title":
            work = item
        else:
            chapter = db.execute("SELECT work FROM chapters WHERE id=?", (item,)).fetchone()
            work = chapter[0] if chapter else manga
        row = None
        if isinstance(work, str) and ID.fullmatch(work):
            row = db.execute("SELECT id,cover FROM works WHERE id=?", (work,)).fetchone()
        elif kind == "chapter" and isinstance(title, str) and 0 < len(title) <= 400:
            rows = db.execute("SELECT id,cover FROM works WHERE title=? COLLATE NOCASE AND length(id)=36 LIMIT 2",
                              (title,)).fetchall()
            if len(rows) == 1:
                row = rows[0]
        if not row or not ID.fullmatch(row[0]) or not row[1]:
            return {"ok": True}
        try:
            path = Path(row[1]).resolve(strict=True)
            if path.parent.parent != root.resolve() / "covers" or not FILENAME.fullmatch(path.name):
                return {"ok": True}
            if path.parent.name != row[0] and not db.execute("""
                SELECT 1 FROM browser_work_redirects WHERE alias=? AND work=?
            """, (path.parent.name, row[0])).fetchone():
                return {"ok": True}
            if not path.is_file():
                return {"ok": True}
            with path.open("rb") as image:
                data = image.read(COVER_LIMIT + 1)
        except (OSError, RuntimeError, sqlite3.OperationalError):
            return {"ok": True}
    if len(data) > COVER_LIMIT:
        return {"ok": True}
    mime = next((mime for prefix, mime in (
        (b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"),
        (b"GIF87a", "gif"), (b"GIF89a", "gif"),
    ) if data.startswith(prefix)), None)
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        mime = "webp"
    if mime:
        return {"ok": True, "cover": "data:image/" + mime + ";base64," + base64.b64encode(data).decode("ascii")}
    return {"ok": True}


def reader_ai(request):
    roles, rows = request.get("roles"), request.get("candidates")
    if (not isinstance(roles, list) or not 1 <= len(roles) <= 5
            or (roles != ["step"] and not all(role in ("reader", "title", "cover", "catalog", "chapters") for role in roles))
            or not isinstance(rows, list) or not 1 <= len(rows) <= 300):
        raise ValueError("Dữ liệu nhận diện trang không hợp lệ.")
    candidates = []
    for index, row in enumerate(rows):
        if (not isinstance(row, dict) or row.get("id") != index
                or row.get("kind") not in (("open", "use_groups", "use_image", "reveal") if roles == ["step"] else ("reader", "title", "image", "link"))
                or not isinstance(row.get("label"), str) or len(row["label"]) > 180):
            raise ValueError("Dữ liệu nhận diện trang không hợp lệ.")
        candidates.append(dict(id=index, kind=row["kind"], label=row["label"]))
    entry = os.environ.get("MANGAT_INSTALLED_ENTRY")
    command = ([str(venv_python()), "-I", "-B", entry, "--reader-ai"] if entry else
               [str(venv_python()), "-m", "desktop_qt_ui.mangat_reader_ai"])
    try:
        run = subprocess.run(command, cwd=RUNTIME, input=json.dumps(dict(roles=roles, candidates=candidates)),
                             text=True, encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=90 if roles == ["step"] else 55, check=True)
        return {"ok": True, "selection": json.loads(run.stdout)}
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 29:
            raise ValueError("API AI đã giới hạn yêu cầu (HTTP 429). Hãy thử lại sau.") from None
        raise ValueError("Không gọi được model nhận diện đã cấu hình trong MangaT.") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("Không gọi được model nhận diện đã cấu hình trong MangaT.") from None


def handle(caller):
    if caller != origin():
        raise ValueError("Tiện ích Chrome không được đăng ký.")
    request = read_request()
    if isinstance(request, dict) and request.get("kind") == "ui-language":
        return {"ok": True, "uiLanguage": read_companion_language()}
    if isinstance(request, dict) and request.get("kind") == "reader-ai":
        return reader_ai(request)
    with companion_gate():
        return handle_request(request)


def art_search(request):
    import re
    folder = settings_dir() / "art-search"
    job = (folder / "active").read_text(encoding="ascii")
    if not re.fullmatch(r"[0-9a-f]{32}", job):
        raise ValueError("Yêu cầu tìm ảnh không hợp lệ.")
    query = folder / (job + ".jpg")
    if not query.exists():
        raise ValueError("Mở vùng tìm ảnh trong MangaT trước.")
    if request["kind"] == "art-query":
        return {"ok": True, "job": job, "image": base64.b64encode(query.read_bytes()).decode("ascii")}
    if request.get("job") != job:
        raise ValueError("Vùng chọn đã thay đổi.")
    from io import BytesIO
    from PIL import Image
    data = base64.b64decode(request["image"], validate=True)
    with Image.open(BytesIO(data)) as image:
        if image.format != "JPEG" or max(image.size) > 1600:
            raise ValueError("Ảnh đối chiếu không hợp lệ.")
        image.verify()
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile(dir=folder, delete=False) as output:
        output.write(data)
    Path(output.name).replace(folder / (job + ".result"))
    return {"ok": True}


def handle_request(request):
    if isinstance(request, dict) and request.get("kind") in ("art-query", "art-result"):
        return art_search(request)
    if isinstance(request, dict) and request.get("kind") == "status":
        return status(request.get("chapter"))
    if isinstance(request, dict) and request.get("kind") == "cover":
        return cached_cover(request)
    if isinstance(request, dict) and request.get("kind") == "chapter-total":
        with database() as db:
            save_chapter_total(db, request.get("id"), request.get("total"))
        return {"ok": True}
    if isinstance(request, dict) and request.get("kind") in ("browser-capture-start", "browser-capture-stop"):
        from mangat_browser_capture import start_capture_progress, stop_capture_progress

        if request["kind"] == "browser-capture-start":
            start_capture_progress(request)
        else:
            stop_capture_progress(identifier(request.get("captureId")))
        return {"ok": True}
    if not isinstance(request, dict) or request.get("kind") not in (*KINDS, "browser-capture"):
        raise ValueError("Chỉ nhận link truyện hoặc chapter MangaDex.")
    python = venv_python()
    if not python.is_file():
        raise ValueError("MangaT chưa có môi trường Python.")
    if request["kind"] == "browser-capture":
        from mangat_browser_capture import receive

        result = receive(request, read_capture_frame, write_reply)
        launch(python, background=request.get("backgroundCapture") is True)
        return result
    if request["kind"] == "batch":
        return batch(request, python)
    identifier(request.get("id"))
    state = known_state(request["kind"], request["id"], request.get("role"))
    if state is not None and state != "failed" and not request.get("force"):
        if state in ACTIVE:
            launch(python)  # Make sure the app is running to pick the job up.
        return {"ok": True, "duplicate": state}
    enqueue(request["kind"], request.get("id"), request.get("role"), request.get("metadata"))
    launch(python)
    return {"ok": True}


def main(argv):
    if argv[1:] == ["--register-chrome"]:
        install()
        return 0
    if argv[1:] == ["--unregister-chrome"]:
        uninstall()
        return 0
    if sys.platform == "win32":
        import msvcrt
        for stream in (sys.stdin, sys.stdout):
            msvcrt.setmode(stream.fileno(), os.O_BINARY)
    try:
        reply = handle(argv[1] if len(argv) > 1 else "")
    except Exception as error:  # Chrome must always get a JSON reply, never "host has exited".
        log_error(error)
        reply = {"ok": False, "error": failure(error)}
    write_reply(reply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
