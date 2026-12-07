"""Detect source updates across the desktop worker's lazy import boundary."""

import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[2]


def translation_source_snapshot(root):
    if getattr(sys, "frozen", False):
        return {}
    engine = root / "manga_translator"
    sources = (
        root / "desktop_qt_ui" / "app_logic.py",
        engine / "config.py",
        engine / "manga_translator.py",
        engine / "api_connections.py",
        engine / "runtime_api_resolver.py",
        *sorted((engine / "translators").glob("*.py")),
    )
    snapshot = {}
    for path in sources:
        try:
            metadata = path.stat()
        except FileNotFoundError:
            continue
        snapshot[path.relative_to(root)] = (metadata.st_mtime_ns, metadata.st_size, metadata.st_ino)
    return snapshot


_SESSION_SOURCES = translation_source_snapshot(_ROOT)


def changed_translation_source(root=_ROOT, *, baseline=_SESSION_SOURCES):
    current = translation_source_snapshot(root)
    for relative_path in sorted(baseline.keys() | current.keys()):
        if baseline.get(relative_path) != current.get(relative_path):
            return relative_path
    return None
