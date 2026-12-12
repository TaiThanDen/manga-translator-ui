"""
Shared theme metadata for the desktop Qt UI.

Keep this module free of Qt imports so config/state code can reuse the same
theme registry as the runtime styling layer.
"""

import re
from pathlib import Path
from tempfile import NamedTemporaryFile

THEME_OPTIONS = (
    ("light", "Light"),
    ("dark", "Dark"),
    ("gray", "Gray"),
    ("ocean", "Ocean"),
    ("forest", "Forest"),
    ("sunset", "Sunset"),
    ("rose", "Rose"),
    ("system", "Follow System"),
)

DEFAULT_THEME = "light"
AVAILABLE_THEMES = tuple(theme_key for theme_key, _ in THEME_OPTIONS if theme_key != "system")
VALID_THEMES = frozenset(theme_key for theme_key, _ in THEME_OPTIONS)
VALID_THEME_PREFERENCES = frozenset(AVAILABLE_THEMES)


def companion_theme_path():
    from mangat_store import settings_dir

    return settings_dir() / "companion-theme"


def read_companion_theme():
    try:
        with companion_theme_path().open(encoding="ascii") as source:
            mode, accent = source.read(32).split()
    except (OSError, UnicodeError, ValueError):
        return None
    if mode in ("light", "dark") and re.fullmatch(r"#[a-fA-F0-9]{6}", accent):
        return {"mode": mode, "accent": accent}
    return None


def _companion_language_path():
    return companion_theme_path().with_name("companion-language")


def read_companion_language():
    try:
        with _companion_language_path().open(encoding="ascii") as source:
            language = source.read(8).strip()
    except (OSError, UnicodeError):
        return None
    return language if language in ("vi", "en") else None


def save_companion_language(locale):
    language = "vi" if locale == "vi_VN" else "en"
    _write_companion_preference(_companion_language_path(), language)


def save_companion_theme(mode, accent):
    _write_companion_preference(companion_theme_path(), f"{mode} {accent}")


def _write_companion_preference(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(f"{value}\n")
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
