"""Read-only projections of the local MangaT series catalog."""

from collections import defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import unicodedata

from desktop_qt_ui.mangat_store import available_pages, numbered_chapter


def search_text(value):
    folded = unicodedata.normalize("NFKD", value.casefold()).replace("đ", "d")
    return "".join(letter for letter in folded if not unicodedata.combining(letter))


def language_tag(value):
    return (value or "").strip().lower().replace("_", "-")


@dataclass
class CatalogWork:
    id: str
    title: str
    cover: str
    original: str
    description: str
    status: str
    tags: dict[str, str]
    chapter_total: int | None
    translated: int = 0
    downloaded: int = 0
    editions: set[str] = field(default_factory=set)


def read_catalog(db, target):
    works = {
        row["id"]: CatalogWork(
            row["id"], row["title"] or row["id"], row["cover"] or "",
            language_tag(row["original_lang"]), row["description"] or "",
            row["status"] or "", dict(json.loads(row["tags"] or "[]")), row["total"],
        )
        for row in db.execute("""
            SELECT w.id,w.title,w.cover,w.original_lang,w.description,m.status,m.tags,t.total
            FROM works w LEFT JOIN work_catalog m ON w.id=m.work
            LEFT JOIN mangadex_chapter_totals t ON w.id=t.work
            WHERE NOT EXISTS (SELECT 1 FROM browser_work_redirects r WHERE r.alias=w.id)
            ORDER BY w.updated DESC, w.title, w.id
        """)
    }
    outputs = defaultdict(dict)
    for row in db.execute("SELECT chapter,page,path FROM translations WHERE language=?", (target,)):
        outputs[row["chapter"]][row["page"]] = row["path"]
    translated = defaultdict(set)
    for row in db.execute("""
        SELECT id, work, number, language, pages FROM chapters WHERE trim(pages) NOT IN ('[]', '')
    """):
        work = works.get(row["work"])
        if work is None:
            continue
        try:
            pages = available_pages(row["pages"])
        except (OSError, ValueError, TypeError):
            continue
        if pages:
            work.downloaded += 1
            work.editions.add(language_tag(row["language"]))
        # Check every page index, even if the original image files have moved.
        saved = outputs.get(row["id"])
        if not saved:
            continue
        source = json.loads(row["pages"])
        number = numbered_chapter(row["number"])
        if number is not None and isinstance(source, list) and source and all(
            saved.get(index) and Path(saved[index]).is_file() for index in range(len(source))
        ):
            translated[work.id].add(number)
    for work in works.values():
        work.translated = len(translated[work.id])
    return list(works.values())


@dataclass(frozen=True)
class CatalogQuery:
    keyword: str = ""
    sort: str = ""
    tag: str = ""
    original: str = ""
    edition: str = ""
    status: str = ""
    availability: str = ""

    def results(self, works):
        words = search_text(self.keyword).split()

        def matches(work):
            title = search_text(work.title)
            return (
                all(word in title for word in words)
                and (not self.tag or self.tag in work.tags)
                and (not self.original or self.original == work.original)
                and (not self.edition or self.edition in work.editions)
                and (not self.status or self.status == work.status)
                and (not self.availability or bool(work.downloaded) == (self.availability == "downloaded"))
            )

        results = [work for work in works if matches(work)]
        if self.sort == "title":
            results.sort(key=lambda work: search_text(work.title))
        elif self.sort == "downloaded":
            results.sort(key=lambda work: work.downloaded, reverse=True)
        return results
