"""Import local images, folders and archives into the MangaT library (FR-01).

Qt-free. Uses only existing tables: one local work plus one chapter per source.
The edition language and the original language stay unknown (empty / NULL):
nothing is inferred from a file name.
"""

import hashlib
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from desktop_qt_ui import mangat_store
from desktop_qt_ui.mangat_store import database
from desktop_qt_ui.ui.mangat_i18n import tr

ARCHIVE_EXTENSIONS = frozenset({".pdf", ".epub", ".cbz", ".cbr", ".zip"})
FALLBACK_IMAGES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})


def image_extensions():
    try:
        from manga_translator.image_formats import SUPPORTED_IMAGE_EXTENSIONS
        return frozenset(SUPPORTED_IMAGE_EXTENSIONS)
    except Exception:
        return FALLBACK_IMAGES


def natural_key(text):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(text))]


def local_id(path):
    digest = hashlib.sha256(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:20]
    return f"local-{digest}"


def collect_pages(path, extract_dir):
    """Return the ordered page image paths for an image, folder or archive."""
    path = Path(path)
    extension = path.suffix.lower()
    images = image_extensions()
    if path.is_dir():
        found = [p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in images]
        found.sort(key=lambda p: natural_key(p.relative_to(path).as_posix()))
        return [str(p) for p in found]
    if path.is_file() and extension in images:
        return [str(path)]
    if path.is_file() and extension in ARCHIVE_EXTENSIONS:
        from desktop_qt_ui.utils.archive_extractor import extract_images_from_archive
        extracted, _ = extract_images_from_archive(str(path), str(extract_dir))
        return sorted(extracted, key=natural_key)
    raise ValueError(tr("local.unsupported"))


def import_local(path, *, root=None):
    """Register a local source as a library chapter. Returns ids and the page count."""
    path = Path(path).expanduser()
    if not path.exists():
        raise ValueError(tr("local.missing"))
    path = path.resolve()
    chapter = local_id(path)
    work = "local-work-" + chapter[len("local-"):]
    root = Path(root or mangat_store.library_root())
    folder = root / "local" / chapter
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".import-", dir=folder) as temporary:
        staging = Path(temporary)
        collected = collect_pages(path, staging / "extracted")
        if not collected:
            raise ValueError(tr("local.empty"))
        pages = []
        for index, name in enumerate(collected):
            original = Path(name).resolve()
            copy = staging / "page"
            shutil.copyfile(original, copy)
            with copy.open("rb") as image:
                digest = hashlib.file_digest(image, "sha256").hexdigest()
            target = folder / "pages" / f"{index:04d}-{digest}" / original.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file():
                copy.replace(target)
            pages.append(str(target))
    title = path.name if path.is_dir() else path.stem
    import json
    with database() as db:
        db.execute("""
            INSERT INTO works(id,title,original_lang,description) VALUES(?,?,NULL,'')
            ON CONFLICT(id) DO UPDATE SET title=excluded.title, updated=CURRENT_TIMESTAMP
        """, (work, title))
        db.execute("""
            INSERT INTO chapters(id,work,volume,number,title,language,groups_text,pages,reference,resume)
            VALUES(?,?,'','',?,'','',?,0,0)
            ON CONFLICT(id) DO UPDATE SET pages=excluded.pages, title=excluded.title
        """, (chapter, work, title, json.dumps(pages)))
    return {"work": work, "chapter": chapter, "pages": len(pages), "title": title}
