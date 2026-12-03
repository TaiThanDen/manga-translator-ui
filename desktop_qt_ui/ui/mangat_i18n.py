"""Vietnamese UI strings for MangaT screens, loaded from locales/vi_VN.json.

The library and reader use Vietnamese by default. A missing key falls back
to the key itself.
"""

import json
from pathlib import Path

LOCALE_DIR = Path(__file__).resolve().parents[1] / "locales"
DEFAULT_LOCALE = "vi_VN"
_cache = {}


def load(locale=DEFAULT_LOCALE, directory=None):
    directory = Path(directory or LOCALE_DIR)
    cache_key = (locale, str(directory))
    if cache_key not in _cache:
        try:
            data = json.loads((directory / f"{locale}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        _cache[cache_key] = {key: value for key, value in data.items()
                             if isinstance(key, str) and isinstance(value, str)}
    return _cache[cache_key]


def tr(key, *, locale=DEFAULT_LOCALE, directory=None, **values):
    text = load(locale, directory).get(key, key)
    try:
        return text.format(**values) if values else text
    except (KeyError, IndexError, ValueError):
        return text
