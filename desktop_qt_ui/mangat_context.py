"""Read the context already stored for a single MangaT work."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from desktop_qt_ui import mangat_store
from desktop_qt_ui.ui.mangat_i18n import language_name


MEMORY_KINDS = {
    "short": "Ngắn hạn",
    "long": "Dài hạn",
    "address": "Xưng hô",
    "term": "Thuật ngữ",
    "style": "Văn phong",
}
KIND_NAMES = MEMORY_KINDS | {
    "summary": "Tóm tắt chương",
    "recent_address": "Xưng hô gần đây",
    "fact": "Chi tiết truyện",
    "reference_example": "Ví dụ tham khảo",
    "external_style_example": "Mẫu văn phong ngoài truyện",
}
SECTIONS = {
    "memory": ("Bộ nhớ truyện", "mục"),
    "references": ("Đối chiếu bản dịch", "ghi chú"),
    "runs": ("Lượt dịch", "lượt"),
}
ORIGINS = {
    "human_reference": "Ghi chú đã lưu",
    "ocr_verified": "Đã đối chiếu OCR",
    "machine_generated": "AI tạo",
    "image_ocr": "Đã đối chiếu OCR",
    "image_candidate": "Chưa xác nhận bằng OCR",
}
LOCAL_SOURCES = Path(__file__).resolve().parents[1] / "config" / "context-sources.local.json"


@dataclass(frozen=True)
class LinkedNote:
    work: str
    source: str
    source_id: int
    kind: str
    known_from: str
    target: str
    evidence: str
    origin: str = ""


@dataclass(frozen=True)
class ContextEntry:
    key: tuple
    section: str
    group: str
    title: str
    kind: str
    source: str
    content: str
    citation: str = ""
    release: str = ""
    page: int = 0
    memory_id: int | None = None
    collection: str = "Thư viện"
    paired_release: str = ""
    paired_page: int = 0
    linked_note: LinkedNote | None = None


def source_label(chapter, page=None, language=None):
    return " · ".join(filter(None, (
        f"Chương {chapter}" if chapter else "",
        f"Trang {page}" if page else "",
        language_name(language),
    )))


def note_list(value):
    try:
        data = json.loads(value)
    except (ValueError, TypeError):
        return []
    if isinstance(data, dict):
        data = data.get("context")
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def configured_source(work):
    if not LOCAL_SOURCES.is_file():
        return None
    sources = json.loads(LOCAL_SOURCES.read_text(encoding="utf-8"))
    value = sources.get(work) if isinstance(sources, dict) else None
    return (LOCAL_SOURCES.parent / value).resolve() if isinstance(value, str) and value else None


def linked_memory(path, work, *, include_edited=True):
    path = path.resolve()
    if not path.is_file() or path == (mangat_store.library_root() / "library.sqlite3").resolve():
        raise OSError("Missing context library")
    source = path.as_uri()
    with closing(sqlite3.connect(source + "?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        entries = memory_entries(db, work, source=source)
    if include_edited:
        return entries
    with mangat_store.database() as db:
        edited = {row[0] for row in db.execute(
            "SELECT source_id FROM context_overrides WHERE work=? AND source=?", (work, source)
        )}
    return [entry for entry in entries if entry.linked_note.source_id not in edited]


def memory_entries(db, work, *, source=""):
    columns = {row[1] for row in db.execute("PRAGMA table_info(memory)")}
    saved = db.execute("""
        SELECT m.*, c.id AS release_id, s.page, s.quote, s.model,
               c.number AS chapter, c.language
          FROM memory m LEFT JOIN memory_sources s ON s.memory_id=m.id
          LEFT JOIN chapters c ON c.id=s.release_id AND c.work=m.work
         WHERE m.work=? ORDER BY m.id DESC
    """, (work,))
    entries = []
    for row in saved:
        kind = KIND_NAMES.get(row["kind"], "Ghi chú")
        location = source_label(row["chapter"] or row["known_from"], row["page"], row["language"])
        origin = row["origin"] if "origin" in columns else ("ocr_verified" if row["quote"] else "")
        model = f"Mô hình: {row['model']}" if row["model"] else ""
        citation = "\n".join(filter(None, (row["evidence"], row["quote"], ORIGINS.get(origin), model)))
        linked = None
        if source:
            linked = LinkedNote(work, source, row["id"], row["kind"], row["known_from"],
                                row["target_language"] if "target_language" in columns else "",
                                row["evidence"], origin)
        entries.append(ContextEntry(
            ("linked" if source else "memory", row["id"]), "memory", kind, row["subject"], kind,
            location or "Ghi chú đã lưu", row["value"], citation,
            row["release_id"] or "", row["page"] or 0, None if source else row["id"],
            "Kho liên kết" if source else "Thư viện", linked_note=linked,
        ))
    return entries


def save_context_note(db, work, fields, *, memory_id=None, linked_entry=None):
    draft = linked_entry.linked_note if linked_entry else None
    first_edit = False
    if draft:
        if draft.work != work:
            raise ValueError("Bộ truyện đã thay đổi. Hãy mở lại mục ngữ cảnh.")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        existing = db.execute("""SELECT memory_id FROM context_overrides
                                 WHERE work=? AND source=? AND source_id=?""",
                              (work, draft.source, draft.source_id)).fetchone()
        memory_id = existing[0] if existing else None
        first_edit = existing is None
    if memory_id is None:
        cursor = db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language)
                               VALUES (?,?,?,?,?,?,?)""", (work, *fields))
        memory_id = cursor.lastrowid
    else:
        cursor = db.execute("""UPDATE memory SET kind=?,subject=?,value=?,known_from=?,evidence=?,
                              target_language=?,origin='human_reference' WHERE id=? AND work=?""",
                            (*fields, memory_id, work))
        if cursor.rowcount != 1:
            raise ValueError("Mục ngữ cảnh không còn trong bộ truyện này.")
    if first_edit:
        db.execute("""INSERT INTO context_overrides
                      (work,source,source_id,memory_id,release_id,page,source_label,citation)
                      VALUES (?,?,?,?,?,?,?,?)""",
                   (work, draft.source, draft.source_id, memory_id, linked_entry.release,
                    linked_entry.page, linked_entry.source, linked_entry.citation))
    return memory_id


def page_number(value):
    return value if type(value) is int and value > 0 else 0


def work_context(work):
    if not work:
        return []
    with mangat_store.database() as db:
        entries = memory_entries(db, work)
        overrides = {row["memory_id"]: row for row in db.execute(
            "SELECT * FROM context_overrides WHERE work=?", (work,)
        )}
        summaries = db.execute("""
            SELECT s.chapter, s.target, s.summary, c.number
              FROM chapter_summaries s JOIN chapters c ON c.id=s.chapter
             WHERE c.work=? ORDER BY s.rowid DESC
        """, (work,)).fetchall()
        references = db.execute("""
            SELECT n.rowid AS note_id, n.notes, r.id AS release, c.id AS source,
                   r.number, r.language
              FROM contrast_notes n JOIN chapters c ON c.id=n.source
              JOIN chapters r ON r.id=n.reference AND r.work=c.work
             WHERE c.work=? ORDER BY n.rowid DESC
        """, (work,)).fetchall()
        runs = db.execute("""
            SELECT s.id, s.target, s.context, s.created, c.number
              FROM continuation_snapshots s JOIN chapters c ON c.id=s.chapter
             WHERE c.work=? ORDER BY s.created DESC, s.rowid DESC
        """, (work,)).fetchall()

    for index, entry in enumerate(entries):
        if entry.memory_id in overrides:
            origin = overrides[entry.memory_id]
            citation = "\n\n".join(filter(None, (
                entry.citation, "Nguồn trước khi sửa\n" + origin["citation"] if origin["citation"] else "",
            )))
            entries[index] = replace(entry, collection="Bản sửa cục bộ", source=origin["source_label"],
                                     citation=citation, release=origin["release_id"], page=origin["page"])
    for row in summaries:
        chapter = f"Chương {row['number'] or '—'}"
        kind = KIND_NAMES["summary"]
        entries.append(ContextEntry(("summary", row["chapter"], row["target"]), "memory", kind,
                                    chapter, kind, source_label(row["number"], language=row["target"]),
                                    row["summary"], ORIGINS["machine_generated"]))
    for row in references:
        chapter = f"Chương {row['number'] or '—'}"
        for index, note in enumerate(note_list(row["notes"])):
            page = page_number(note.get("page"))
            kind = KIND_NAMES.get(note.get("kind"), "Ghi chú đối chiếu")
            citation = "\n".join(filter(None, (note.get("quote"), ORIGINS.get(note.get("evidence")))))
            entries.append(ContextEntry(("reference", row["note_id"], index), "references", chapter,
                                        note.get("subject") or kind, kind,
                                        source_label(row["number"], page, row["language"]),
                                        note.get("value") or "", citation, row["release"], page,
                                        paired_release=row["source"],
                                        paired_page=page_number(note.get("source_page"))))
    for row in runs:
        chapter = f"Chương {row['number'] or '—'}"
        notes = note_list(row["context"])
        saved_notes = []
        for note in notes:
            kind = KIND_NAMES.get(note.get("kind"), "Ngữ cảnh")
            subject, value = note.get("subject"), note.get("value") or ""
            page = None
            if note.get("kind") == "recent_address":
                subject = f"{note.get('speaker', '')} → {note.get('listener', '')}"
                page = note.get("page")
                value = (f"Cảnh · {note.get('scene', '')}\n"
                         f"Tự xưng · {note.get('self') or '—'}\n"
                         f"Gọi người nghe · {note.get('address') or '—'}")
            heading = " · ".join(filter(None, (kind, subject,
                                               source_label(note.get("known_from"), page),
                                               ORIGINS.get(note.get("origin")))))
            saved_notes.append(f"{heading}\n{value}")
        date = f"{row['created']} UTC" if row["created"] else ""
        entries.append(ContextEntry(("run", row["id"]), "runs", chapter, chapter,
                                    f"{len(notes)} mục", " · ".join(filter(None, (
                                            language_name(row["target"]), date,
                                    ))), "\n\n".join(saved_notes) or
                                    "Lượt này không có mục ngữ cảnh để hiển thị."))
    return entries
