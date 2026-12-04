from enum import Enum
from pathlib import Path

from PyQt6.QtCore import QRectF
from qfluentwidgets import FluentIconBase, Theme, isDarkTheme


_ASSETS = Path(__file__).parent / "assets" / "sidebar-icons"


class SidebarIcon(FluentIconBase, Enum):
    TRANSLATION = "translation"
    SETTINGS = "settings"
    API = "api"
    PROMPTS = "prompts"
    REPLACE = "replace"
    FORMAT = "format"
    BATCH = "batch"
    ABOUT = "about"
    LIBRARY = "library"
    EDITOR = "editor"

    def path(self, theme=Theme.AUTO) -> str:
        dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
        variant = "dark" if dark else "light"
        return str(_ASSETS / variant / f"{self.value}.png")

    def render(self, painter, rect, theme=Theme.AUTO, indexes=None, **attributes):
        self.icon(theme).paint(painter, QRectF(rect).toRect())
