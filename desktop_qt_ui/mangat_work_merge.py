"""Confirm library work links while retaining provider IDs and chapter files."""

from difflib import SequenceMatcher
from urllib.parse import urlsplit

from desktop_qt_ui.mangat_catalog import search_text
from desktop_qt_ui.mangat_store import ID


def work_url(work_id, description):
    if ID.fullmatch(work_id):
        return f"https://mangadex.org/title/{work_id}"
    try:
        url = urlsplit(description or "")
    except ValueError:
        return ""
    if url.scheme in ("https", "http") and url.hostname and not url.username and not url.password:
        return url.geturl()
    return ""


def work_urls(db, work):
    rows = db.execute("""
        SELECT id,description FROM works
        WHERE id=? OR id IN (SELECT alias FROM browser_work_redirects WHERE work=?)
        ORDER BY id<>?, id
    """, (work, work, work))
    return list(dict.fromkeys(url for row in rows if (url := work_url(*row))))


def title_key(title):
    return "".join(letter for letter in search_text(title or "") if letter.isalnum())


def merge_choices(db, work):
    source = db.execute("SELECT title FROM works WHERE id=?", (work,)).fetchone()
    if not source:
        return []
    key = title_key(source[0])
    choices = []
    for row in db.execute("""
        SELECT id,title,description FROM works
        WHERE id<>? AND id NOT IN (SELECT alias FROM browser_work_redirects)
    """, (work,)):
        name = row["title"] or row["id"]
        candidate = title_key(name)
        match = bool(key and key == candidate)
        score = SequenceMatcher(None, key, candidate).ratio() if key and candidate else 0
        url = work_url(row["id"], row["description"])
        choices.append((row["id"], name, url, match, score))
    return sorted(choices, key=lambda row: (-row[4], row[1].casefold(), row[0]))


def merge_destination(selected, other):
    # Keep MangaDex feeds, totals and primary metadata on the MangaDex work.
    return (other, selected) if ID.fullmatch(other) and not ID.fullmatch(selected) else (selected, other)
