"""Qt-free reader logic for MangaT: paging, chapter choices, resume and page status.

Everything here is pure Python so it can be unit-tested without a display.
The Library widget owns the Qt wiring and calls into these helpers.
"""

from pathlib import Path


def clamp_index(index, count):
    """Keep a stored resume index inside the chapter's page range."""
    return max(0, min(index, count - 1)) if count > 0 else 0


def page_step(index, step, count):
    """Where a page step lands: inside the chapter, or on a neighbouring chapter."""
    target = index + step
    if 0 <= target < count:
        return ("page", target)
    if count:
        return ("chapter", step)
    return None


def keyboard_step(step, direction, mode):
    """Left/right keys flip with reading direction, except in vertical scroll."""
    return -step if direction == "rtl" and mode != "vertical" else step


def chapter_choices(rows, current, order):
    """One edition per chapter number, preferring the current chapter and its group."""
    choices = {}
    ranked = sorted(rows, key=lambda r: (r["id"] == current["id"],
                                          r["groups_text"] == current["groups_text"], r["id"]))
    for row in ranked:
        number = order(row["number"])
        if number >= 0:
            choices[number] = row
    options = [choices[key] for key in sorted(choices)]
    if all(row["id"] != current["id"] for row in options):
        options.append(current)
    return options


def chapter_move_plan(index, direction, count, catalog_ready, catalog_pending):
    """Decide what a chapter step does: select, fetch the catalog, or report an edge."""
    target = index + direction
    if 0 <= target < count:
        return ("select", target)
    if not catalog_ready and not catalog_pending:
        return ("fetch_catalog", direction)
    if catalog_ready:
        return ("edge", direction)
    return None


class PageState:
    """What the reader is really showing for one page (FR-14, FR-04).

    kind is one of:
      source          - source edition requested and readable
      translated      - translated page exists and is shown
      fallback_source - translation requested but absent for this page; source shown
      missing         - the file that would be shown cannot be found
    """

    def __init__(self, kind, path, source_path, translated_path=None):
        self.kind = kind
        self.path = path
        self.source_path = source_path
        self.translated_path = translated_path

    @property
    def readable(self):
        return self.kind != "missing"

    def __eq__(self, other):
        return (isinstance(other, PageState)
                and (self.kind, self.path) == (other.kind, other.path))

    def __repr__(self):
        return f"PageState({self.kind!r}, {self.path!r})"


def page_state(index, pages, versions, language, exists=None):
    """Resolve the file shown for a page and why. Never blocks reading."""
    exists = exists or (lambda path: Path(path).is_file())
    source = pages[index]
    translated = versions.get(index) if language else None
    if language and translated:
        kind, path = "translated", translated
    elif language:
        kind, path = "fallback_source", source
    else:
        kind, path = "source", source
    if not exists(path):
        kind = "missing"
    return PageState(kind, path, source, translated)


def display_paths(pages, versions):
    """Per-page path list for the strip: translation where it exists, else source."""
    return [versions.get(index, path) for index, path in enumerate(pages)]


def compare_paths(pages, versions, index):
    """Side-by-side pair for FR-04: (source, translated-or-None)."""
    return pages[index], versions.get(index)


def spread_groups(count, double, offset=False, wide=()):
    """Pages shown together. A wide page (already a spread) always stands alone.

    With offset=True the first page (cover) stands alone so later pairs line up.
    """
    groups, page = [], 0
    while page < count:
        pairs = (double and not (offset and page == 0) and page not in wide
                 and page + 1 < count and page + 1 not in wide)
        groups.append((page, page + 1) if pairs else (page,))
        page += 2 if pairs else 1
    return groups


def spread_index(groups, page):
    """Which group holds this page; 0 when it is not found."""
    for number, group in enumerate(groups):
        if page in group:
            return number
    return 0


def spread_step(groups, page, step):
    """Move by whole groups: land on a group's first page, or hand over to the chapter."""
    if not groups:
        return None
    target = spread_index(groups, page) + step
    if 0 <= target < len(groups):
        return ("page", groups[target][0])
    return ("chapter", step)


def edition_summary(chapter, work):
    """Language facts for FR-02/FR-12 from stored columns only.

    The original language comes from works.original_lang. It is never guessed
    from the edition language, so a translated edition cannot masquerade as
    the original. Relay detection needs a dedicated column and is not derived.
    """
    original = ((work or {}).get("original_lang") or "").strip()
    edition = (chapter.get("language") or "").strip()
    return {
        "edition_language": edition,
        "original_language": original,
        "original_known": bool(original),
        "edition_is_original": bool(original and edition and original == edition),
    }


class ResumeDebouncer:
    """Coalesce resume writes so scrolling does not hit SQLite per page.

    `write(chapter, index)` persists; `schedule()` (re)starts a single-shot
    timer that later calls `flush`. A different chapter flushes the old one first.
    """

    def __init__(self, write, schedule):
        self._write = write
        self._schedule = schedule
        self._pending = None

    @property
    def pending(self):
        return self._pending

    def note(self, chapter, index):
        if self._pending and self._pending[0] != chapter:
            self.flush()
        self._pending = (chapter, index)
        self._schedule()

    def flush(self):
        pending, self._pending = self._pending, None
        if pending:
            self._write(*pending)
