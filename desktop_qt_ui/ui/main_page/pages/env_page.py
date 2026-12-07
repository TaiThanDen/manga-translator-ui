from PyQt6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QBoxLayout, QGraphicsOpacityEffect, QStackedWidget, QStyle, QTabBar, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    HorizontalSeparator, PrimaryPushButton, ScrollArea, ThemeColor, TitleLabel,
    isDarkTheme, qconfig, setCustomStyleSheet, themeColor,
)

from desktop_qt_ui.ui.mangat_reader_controls import (
    DARK_CARD_BACKGROUND, DARK_READER_BACKGROUND, DARK_READER_BORDER, DARK_READER_INK,
    DARK_READER_MUTED,
)


def api_motion_enabled(widget):
    return widget.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration, widget=widget) > 0


def reveal_api_content(widget):
    if not widget.isVisible() or not api_motion_enabled(widget):
        return
    previous = widget.findChild(QPropertyAnimation, "apiReveal", Qt.FindChildOption.FindDirectChildrenOnly)
    if previous is not None:
        previous.stop()
        previous.deleteLater()
    effect = QGraphicsOpacityEffect(widget, opacity=0.62)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setObjectName("apiReveal")
    animation.setDuration(150)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def finish():
        animation.setObjectName("")
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)
        animation.deleteLater()

    animation.finished.connect(finish)
    animation.start()


class ApiTabBar(QTabBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("apiTabs")
        self.setExpanding(False)
        self.setDrawBase(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.indicator = QRectF()
        # The indicator is painted, so interpolate its rectangle without laying out any controls.
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(165)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._set_indicator)
        self.currentChanged.connect(self._move_indicator)

    def _indicator_rect(self, index):
        rect = self.tabRect(index)
        return QRectF(rect.left() + 8, self.height() - 3, max(0, rect.width() - 16), 3)

    def _set_indicator(self, rect):
        self.indicator = rect
        self.update()

    def _move_indicator(self, index):
        target = self._indicator_rect(index)
        self.animation.stop()
        if self.indicator.isEmpty() or not self.isVisible() or not api_motion_enabled(self):
            self._set_indicator(target)
            return
        self.animation.setStartValue(self.indicator)
        self.animation.setEndValue(target)
        self.animation.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.animation.stop()
        self._set_indicator(self._indicator_rect(self.currentIndex()))

    def tabLayoutChange(self):
        super().tabLayoutChange()
        if hasattr(self, "animation") and self.animation.state() != self.animation.State.Running:
            self._set_indicator(self._indicator_rect(self.currentIndex()))

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(themeColor())
        painter.drawRoundedRect(self.indicator, 1.5, 1.5)


class ApiTabStack(QStackedWidget):
    """Slide the selected scroll area inside the stack's clipped bounds."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(200)
        self._slide.setEndValue(0)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(self._position_page)

    def slide_to(self, index):
        previous = self.currentIndex()
        if index == previous or self.widget(index) is None:
            return
        self._finish_slide()
        self.setCurrentIndex(index)
        if previous < 0 or not self.isVisible() or not api_motion_enabled(self):
            return

        distance = min(64, self.width() // 5)
        forward = (index > previous) != self.isRightToLeft()
        offset = distance if forward else -distance
        self._slide.setStartValue(offset)
        self._position_page(offset)
        self._slide.start()

    def _position_page(self, offset):
        if page := self.currentWidget():
            page.move(self.contentsRect().topLeft() + QPoint(offset, 0))

    def _finish_slide(self):
        if self._slide.state() == self._slide.State.Running:
            self._slide.stop()
            self._position_page(0)

    def hideEvent(self, event):
        self._finish_slide()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._finish_slide()


class ApiActionButton(PrimaryPushButton):
    def __init__(self, text):
        super().__init__()
        self.setText(text)
        self.setObjectName("apiPrimary")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tint = 0
        self.hover_fade = QVariantAnimation(self)
        self.hover_fade.setDuration(110)
        self.hover_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hover_fade.valueChanged.connect(self._set_tint)
        self.apply_accent()
        qconfig.themeChanged.connect(self.apply_accent)
        qconfig.themeColorChanged.connect(self.apply_accent)

    def apply_accent(self):
        background = themeColor().darker(150)
        pressed = background.darker(118).name()
        color = background.name()
        style = f"""
            PrimaryPushButton {{ background: {color}; color: white; border: 1px solid {color}; }}
            PrimaryPushButton:hover {{ background: {color}; color: white; }}
            PrimaryPushButton:pressed {{ background: {pressed}; color: white; }}
        """
        setCustomStyleSheet(self, style + "PrimaryPushButton:focus { border: 2px solid #173653; }",
                            style + "PrimaryPushButton:focus { border: 2px solid #c5e3ff; }")

    def _set_tint(self, value):
        self.tint = value
        self.update()

    def _fade_hover(self, target):
        self.hover_fade.stop()
        if api_motion_enabled(self):
            self.hover_fade.setStartValue(self.tint)
            self.hover_fade.setEndValue(target)
            self.hover_fade.start()
        else:
            self._set_tint(target)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._fade_hover(24)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._fade_hover(0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.tint and not self.isDown():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, self.tint))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 4, 4)


class ApiPage(QWidget):
    def __init__(self):
        super().__init__()
        self.setProperty("apiWorkspace", True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.header_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.header_layout.setSpacing(12)
        self.apply_theme()
        qconfig.themeChanged.connect(self.apply_theme)
        qconfig.themeColorChanged.connect(self.apply_theme)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.header_layout.setDirection(
            QBoxLayout.Direction.LeftToRight if event.size().width() >= 720
            else QBoxLayout.Direction.TopToBottom
        )

    def apply_theme(self):
        dark = isDarkTheme()
        fg, muted = (DARK_READER_INK, DARK_READER_MUTED) if dark else ("#152337", "#4b5d75")
        accent = themeColor().name() if dark else ThemeColor.DARK_2.name()
        shade = themeColor()
        shade.setAlpha(40 if dark else 26)
        pale = shade.name(QColor.NameFormat.HexArgb)
        canvas = DARK_READER_BACKGROUND if dark else "#f6f9fd"
        surface, border = (DARK_CARD_BACKGROUND, DARK_READER_BORDER) if dark else ("#ffffff", "#d8e5f4")
        self.setStyleSheet(f"""
            QWidget[apiWorkspace="true"], QWidget#apiViewport, QWidget#apiTabContent {{ background: {canvas}; }}
            QLabel#apiPageTitle {{ color: {fg}; }}
            QTabBar#apiTabs::tab {{ background: transparent; color: {muted};
                padding: 11px 19px 13px; border: 0; }}
            QTabBar#apiTabs::tab:selected {{ color: {accent}; font-weight: 600; }}
            QWidget#apiPanel {{ background: {surface}; border: 1px solid {border}; border-radius: 9px; }}
            QFrame#apiRouteNode {{ background: {canvas}; border: 1px solid {border}; border-radius: 7px; }}
            QFrame#apiRouteNode[primaryRoute="true"] {{ background: {pale}; border-color: {accent}; }}
            QLabel#apiRouteDetail, QLabel#apiTableCaption {{ color: {muted}; }}
            QFrame#apiTableRule {{ background: {border}; border: 0; }}
            QWidget#apiTableHeader {{ background: {pale}; border-radius: 5px; }}
            QWidget#apiNoticeIcon {{ background: {pale}; border-radius: 10px; }}
            QLabel#apiStatus {{ background: {pale}; color: {muted}; border-radius: 6px; padding: 3px 7px; }}
            QLabel#apiStatus[state="available"] {{ background: {'#173b2e' if dark else '#e2f7e9'};
                color: {'#a9edc3' if dark else '#205638'}; }}
            QLabel#apiStatus[state="cooldown"] {{ background: {'#44341c' if dark else '#fff0d0'};
                color: {'#ffe0a2' if dark else '#7a4a00'}; }}
            QLabel#apiStatus[state="unavailable"] {{ background: {'#4a232e' if dark else '#ffe9ee'};
                color: {'#ffbecb' if dark else '#8d213b'}; }}
        """)


def _create_scroll_page():
    scroll = ScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(ScrollArea.Shape.NoFrame)
    scroll.enableTransparentBackground()
    scroll.viewport().setObjectName("apiViewport")
    container = QWidget(scroll, objectName="apiTabContent")
    container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 1, 2)
    layout.setSpacing(14)
    scroll.setWidget(container)
    return scroll, layout


def create_env_page(self) -> QWidget:
    from .api_connections_page import ApiConnectionsPage
    from .embedding_connections_page import EmbeddingConnectionsPage

    page = ApiPage()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(24, 20, 24, 16)
    layout.setSpacing(12)

    self.env_page_title_label = TitleLabel(self._t("API Connections"))
    self.env_page_title_label.setObjectName("apiPageTitle")
    page.header_layout.addWidget(self.env_page_title_label, 1)
    self.env_preset_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
    self.env_preset_layout.setSpacing(8)
    page.header_layout.addLayout(self.env_preset_layout)
    layout.addLayout(page.header_layout)

    self.env_tab_widget = ApiTabBar(page)
    self.env_tab_widget.setAccessibleName(self._t("API Connections"))
    self.env_stack = ApiTabStack(page)
    self.env_tab_title_keys = ("All API keys", "Translation", "OCR", "Colorization", "Render", "Embedding")
    layout.addWidget(self.env_tab_widget)
    layout.addWidget(HorizontalSeparator())
    layout.addWidget(self.env_stack, 1)

    key_page, key_layout = _create_scroll_page()
    self.api_connections_page = ApiConnectionsPage(self, key_page.widget())
    key_layout.addWidget(self.api_connections_page)
    key_layout.addStretch()
    self.env_stack.addWidget(key_page)
    self.env_tab_widget.addTab(self._t(self.env_tab_title_keys[0]))

    for title_key, page_attr, layout_attr in (
        ("Translation", "env_translation_page", "env_group_container_layout"),
        ("OCR", "env_ocr_page", "ocr_container_layout"),
        ("Colorization", "env_color_page", "color_container_layout"),
        ("Render", "env_render_page", "render_container_layout"),
    ):
        tab_page, tab_layout = _create_scroll_page()
        setattr(self, page_attr, tab_page)
        setattr(self, layout_attr, tab_layout)
        self.env_stack.addWidget(tab_page)
        self.env_tab_widget.addTab(self._t(title_key))

    embedding_scroll, embedding_layout = _create_scroll_page()
    self.embedding_connections_page = EmbeddingConnectionsPage(self)
    embedding_layout.addWidget(self.embedding_connections_page)
    embedding_layout.addStretch()
    self.env_stack.addWidget(embedding_scroll)
    self.env_tab_widget.addTab(self._t("Embedding"))

    def switch_tab(index):
        self.env_stack.slide_to(index)
        if index == 0:
            self.api_connections_page.refresh()
        for update in getattr(self, "_api_slot_summaries", ()):
            update()

    self.env_tab_widget.currentChanged.connect(switch_tab)
    return page
