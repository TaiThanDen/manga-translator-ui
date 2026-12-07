from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, TitleLabel

from ui.secondary_pages.rich_text_rules_editor import RichTextRulesEditorPanel
from ui.widgets.motion_widgets import UnderlinePivot


def create_rich_text_rules_page(self) -> QWidget:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(18, 16, 18, 14)
    layout.setSpacing(12)

    header = CardWidget()
    header_layout = QVBoxLayout(header)
    header_layout.setContentsMargins(16, 12, 16, 12)
    header_layout.setSpacing(4)
    self.rich_text_rules_page_title_label = TitleLabel(self._t("Rich Text Rules"))
    self.rich_text_rules_page_subtitle_label = BodyLabel()
    self.rich_text_rules_page_subtitle_label.setWordWrap(True)
    header_layout.addWidget(self.rich_text_rules_page_title_label)
    header_layout.addWidget(self.rich_text_rules_page_subtitle_label)
    layout.addWidget(header)

    pivot = UnderlinePivot(page)
    pivot.addItem("text", "")
    pivot.addItem("lettering", "")
    pivot.setCurrentItem("text")
    layout.addWidget(pivot, alignment=Qt.AlignmentFlag.AlignLeft)

    stack = QStackedWidget(page)
    self.rich_text_rules_editor_panel = RichTextRulesEditorPanel(t_func=self._t)
    stack.addWidget(self.rich_text_rules_editor_panel)
    # Keep the text editor's startup path independent of the Reader and library.
    presets = QWidget(stack)
    presets_layout = QVBoxLayout(presets)
    presets_layout.setContentsMargins(0, 0, 0, 0)
    stack.addWidget(presets)
    layout.addWidget(stack, 1)
    panel = None

    def refresh_texts():
        pivot.setItemText("text", self._t("By text"))
        pivot.setItemText("lettering", self._t("Dialogue styles"))
        subtitle = ("Browse Reader styles and choices remembered for each series"
                    if pivot.currentRouteKey() == "lettering" else
                    "Automatically style text matched after replacement rules are applied")
        self.rich_text_rules_page_subtitle_label.setText(self._t(subtitle))
        if panel is not None:
            panel.refresh_ui_texts()

    def select(route):
        nonlocal panel
        if route == "lettering" and panel is None:
            from ui.secondary_pages.lettering_presets_panel import LetteringPresetsPanel

            panel = LetteringPresetsPanel(self._t, presets)
            presets_layout.addWidget(panel)
        stack.setCurrentIndex(1 if route == "lettering" else 0)
        refresh_texts()

    pivot.currentItemChanged.connect(select)
    self.refresh_rich_text_rules_page_texts = refresh_texts
    refresh_texts()
    return page
