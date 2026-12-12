"""First launch setup for the desktop Reader and translator."""

from pathlib import Path
import logging
import os

from PyQt6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QProgressBar, QScrollArea, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, PrimaryPushButton, PushButton, SimpleCardWidget, TitleLabel, isDarkTheme, themeColor,
)

from manga_translator.mangat_embedding_install import InstallCancelled, database_ready, install_embedding, model_ready
from manga_translator.mangat_rag import EmbeddingConnection, research_path
from ui.widgets.motion_curves import motion_enabled, spring_curve
from ui.widgets.wheel_filter import NoWheelComboBox


class StepProgress(QWidget):
    """Qt adaptation of DesignBookmark's Step progress."""

    def __init__(self, count, parent=None):
        super().__init__(parent)
        self.count = count
        self.step = 0
        self.position = 0.0
        self.setFixedHeight(28)
        self.animation = QVariantAnimation(self, duration=380)
        self.animation.valueChanged.connect(self._update_position)

    def _update_position(self, position):
        self.position = position
        self.update()

    def go_to(self, step):
        self.step = step
        self.animation.stop()
        if motion_enabled(self):
            self.animation.setStartValue(self.position)
            self.animation.setEndValue(float(step))
            self.animation.setEasingCurve(spring_curve(290, 28, 380))
            self.animation.start()
        else:
            self._update_position(float(step))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = themeColor()
        track = self.palette().color(QPalette.ColorRole.WindowText)
        track.setAlpha(65)
        start, end, y = 12, self.width() - 12, self.height() / 2
        spacing = (end - start) / (self.count - 1)
        painter.setPen(QPen(track, 2))
        painter.drawLine(QPointF(start, y), QPointF(end, y))
        painter.setPen(QPen(accent, 3))
        progress = min(self.count - 1, max(0, self.position))
        painter.drawLine(QPointF(start, y), QPointF(start + progress * spacing, y))
        for index in range(self.count):
            x = start + index * spacing
            checked = index < self.step
            active = index <= self.step
            painter.setPen(QPen(accent if active else track, 2))
            painter.setBrush(accent if checked else self.palette().window())
            painter.drawEllipse(QRectF(x - 7, y - 7, 14, 14))
            if checked:
                painter.setPen(QPen(QColor("#101820") if accent.lightness() > 150 else QColor("white"), 1.5))
                painter.drawLine(QPointF(x - 3, y), QPointF(x - 1, y + 2))
                painter.drawLine(QPointF(x - 1, y + 2), QPointF(x + 3, y - 2))


class EditorPreview(QLabel):
    def paintEvent(self, event):
        pixmap = self.pixmap()
        if pixmap is None or pixmap.isNull():
            super().paintEvent(event)
            return
        size = pixmap.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(0, 0, size.width(), size.height())
        target.moveCenter(QRectF(self.rect()).center())
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))


class EmbeddingInstallThread(QThread):
    progress = pyqtSignal(str, int)

    def __init__(self, need_model, parent):
        super().__init__(parent)
        self.need_model = need_model
        self.result = None

    def run(self):
        previous = None

        def progress(phase, percent):
            nonlocal previous
            if previous != (phase, percent):
                previous = (phase, percent)
                self.progress.emit(phase, percent)

        try:
            install_embedding(research_path(), self.need_model, progress, self.isInterruptionRequested)
            self.result = "installed"
        except InstallCancelled:
            self.result = "cancelled"
        except Exception as error:
            logging.getLogger(__name__).warning("Embedding setup failed", exc_info=True)
            self.result = "space" if str(error) == "insufficient-space" else "failed"


class FirstRunSetup(QDialog):
    STEPS = ("Welcome", "Editor", "Preferences", "API connection", "Embedding", "Ready")
    TITLES = ("Welcome to MangaT", "Edit with precision", "Make MangaT yours",
              "Connect when you want to translate", "Add translation context", "Start reading")
    DESCRIPTIONS = (
        "Import manga, read it in your library, and translate dialogue into your chosen language.",
        "Fine-tune translated images with tools for text, formatting and masks.",
        "Choose the language of the app and the language you want to read translations in.",
        "Reading and importing work without an API key. Set up a connection before using translation that requires a provider.",
        "Use Vietnamese dialogue examples to guide tone and forms of address in Reader translations.",
        "Open the library to import your first manga. You can change these preferences any time.",
    )

    def __init__(self, parent, config, translate, locales, current_locale, languages):
        super().__init__(parent)
        self.config = config
        self.translate = translate
        self.step = 0
        self.open_api = False
        self.embedding_thread = None
        self.embedding_result = None
        self.embedding_present = False
        self.embedding_needs_db = True
        self.embedding_needs_model = True
        self.close_after_install = False
        self._original_locale = config.app.ui_language
        self._current_locale = current_locale
        self.setModal(True)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#202124" if isDarkTheme() else "#f6f7fa"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#ffffff" if isDarkTheme() else "#16191f"))
        self.setPalette(palette)
        available = parent.screen().availableGeometry()
        self.resize(min(900, int(available.width() * .85)), min(620, int(available.height() * .85)))
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 20, 26, 20)
        layout.setSpacing(10)

        self.step_label = CaptionLabel(self)
        layout.addWidget(self.step_label)
        self.progress = StepProgress(len(self.STEPS), self)
        layout.addWidget(self.progress)
        self.title = TitleLabel(self)
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self.description = BodyLabel(self)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)

        self.welcome = SimpleCardWidget(self)
        welcome_layout = QVBoxLayout(self.welcome)
        welcome_layout.setContentsMargins(14, 12, 14, 12)
        welcome_row = QHBoxLayout()
        welcome_layout.addLayout(welcome_row)
        self.icon = QLabel(self.welcome)
        self.icon.setPixmap(parent.windowIcon().pixmap(64, 64))
        welcome_row.addWidget(self.icon)
        self.story = BodyLabel(self.welcome)
        self.story.setWordWrap(True)
        welcome_row.addWidget(self.story, 1)
        samples = QHBoxLayout()
        welcome_layout.addLayout(samples)
        self.source_card = self._sample_card(samples, "Original", "またね！")
        samples.addWidget(BodyLabel("→", self.welcome))
        self.translation_card = self._sample_card(samples, "Translation", "See you later!")
        layout.addWidget(self.welcome)
        self.features = SimpleCardWidget(self)
        features_layout = QVBoxLayout(self.features)
        features_layout.setContentsMargins(16, 12, 16, 12)
        features_layout.setSpacing(6)
        self.features_title = BodyLabel(self.features)
        self.features_list = CaptionLabel(self.features)
        self.features_list.setWordWrap(True)
        features_layout.addWidget(self.features_title)
        features_layout.addWidget(self.features_list)
        layout.addWidget(self.features)

        self.editor_card = SimpleCardWidget(self)
        editor_layout = QVBoxLayout(self.editor_card)
        editor_layout.setContentsMargins(16, 14, 16, 14)
        self.editor_image = EditorPreview(self.editor_card)
        self.editor_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.editor_image.setMinimumHeight(120)
        self.editor_image.setSizePolicy(self.editor_image.sizePolicy().Policy.Ignored,
                                        self.editor_image.sizePolicy().Policy.Ignored)
        self.editor_caption = CaptionLabel(self.editor_card)
        self.editor_caption.setWordWrap(True)
        editor_layout.addWidget(self.editor_image, 1)
        editor_layout.addWidget(self.editor_caption)
        layout.addWidget(self.editor_card, 1)
        self._editor_snapshot = None

        self.preferences = QWidget(self)
        form = QFormLayout(self.preferences)
        form.setContentsMargins(0, 0, 0, 0)
        self.locale = NoWheelComboBox(self.preferences)
        self.locale.addItem("", userData="auto")
        for code, name in locales:
            self.locale.addItem(name, userData=code)
        self.locale.setCurrentIndex(max(0, self.locale.findData(self._original_locale)))
        self.target = NoWheelComboBox(self.preferences)
        for code, name in languages:
            self.target.addItem(name, userData=code)
        self.target.setCurrentIndex(max(0, self.target.findData(config.translator.target_lang)))
        self.locale_label = BodyLabel(self.preferences)
        self.target_label = BodyLabel(self.preferences)
        form.addRow(self.locale_label, self.locale)
        form.addRow(self.target_label, self.target)
        self.device = CaptionLabel(self.preferences)
        self.device.setWordWrap(True)
        form.addRow(self.device)
        layout.addWidget(self.preferences)

        self.api_details = BodyLabel(self)
        self.api_details.setWordWrap(True)
        layout.addWidget(self.api_details)
        self.cockpit_tip = SimpleCardWidget(self)
        tip_layout = QVBoxLayout(self.cockpit_tip)
        tip_layout.setContentsMargins(16, 14, 16, 14)
        self.tip_title = BodyLabel(self.cockpit_tip)
        self.tip_text = BodyLabel(self.cockpit_tip)
        self.tip_text.setWordWrap(True)
        tip_layout.addWidget(self.tip_title)
        tip_layout.addWidget(self.tip_text)
        layout.addWidget(self.cockpit_tip)
        self.api_scroll = QScrollArea(self)
        self.api_scroll.setWidgetResizable(True)
        self.api_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.api_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.api_page = None
        if getattr(parent, "main_view", None) is not None:
            from ui.main_page.pages.api_connections_page import ApiConnectionsPage

            class SetupApiPage(ApiConnectionsPage):
                def hideEvent(self, event):
                    self.timer.stop()
                    QWidget.hideEvent(self, event)

            self.api_page = SetupApiPage(parent.main_view, self.api_scroll)
            self.api_page.search.hide()
            self.api_page.use_engine.hide()
            self.api_page.route_title.parentWidget().hide()
            self.api_page.rows_host.hide()
            page_layout = self.api_page.layout()
            page_layout.removeItem(self.api_page.editor_host)
            page_layout.insertLayout(0, self.api_page.editor_host)
            page_layout.addWidget(self.cockpit_tip)
            self.api_scroll.setWidget(self.api_page)
        layout.addWidget(self.api_scroll, 1)
        self.embedding_card = SimpleCardWidget(self)
        embedding_layout = QVBoxLayout(self.embedding_card)
        embedding_layout.setContentsMargins(16, 14, 16, 14)
        self.embedding_details = BodyLabel(self.embedding_card)
        self.embedding_details.setWordWrap(True)
        self.embedding_status = CaptionLabel(self.embedding_card)
        self.embedding_status.setWordWrap(True)
        self.embedding_progress = QProgressBar(self.embedding_card)
        self.embedding_progress.hide()
        embedding_layout.addWidget(self.embedding_details)
        embedding_layout.addWidget(self.embedding_status)
        embedding_layout.addWidget(self.embedding_progress)
        layout.addWidget(self.embedding_card)
        self.summary = BodyLabel(self)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.page_spacer = layout.count()
        layout.addStretch(1)
        self.setup_layout = layout

        footer = QHBoxLayout()
        self.back = PushButton(self)
        self.back.clicked.connect(lambda: self._show_step(self.step - 1))
        footer.addWidget(self.back)
        footer.addStretch(1)
        self.alternate = PushButton(self)
        self.alternate.clicked.connect(self._alternate_action)
        footer.addWidget(self.alternate)
        self.next = PrimaryPushButton(self)
        self.next.setDefault(True)
        self.next.clicked.connect(self._next_step)
        footer.addWidget(self.next)
        layout.addLayout(footer)
        self.locale.currentIndexChanged.connect(self._refresh_text)
        self._show_step(0)

    def _sample_card(self, row, caption, text):
        card = SimpleCardWidget(self.welcome)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 9, 10, 9)
        label = CaptionLabel(card)
        sample = BodyLabel(card)
        sample.setWordWrap(True)
        layout.addWidget(label)
        layout.addWidget(sample)
        row.addWidget(card, 1)
        return caption, text, label, sample

    def _t(self, text, **values):
        code = self.locale.currentData()
        locale = self._current_locale if code == "auto" else code
        return self.translate(text, locale, **values)

    def _refresh_text(self):
        current = self.step
        self.setWindowTitle(self._t("Set up MangaT"))
        self.step_label.setText(self._t("Step {step} of {total} · {name}", step=current + 1,
                                        total=len(self.STEPS), name=self._t(self.STEPS[current])))
        self.title.setText(self._t(self.TITLES[current]))
        self.description.setText(self._t(self.DESCRIPTIONS[current]))
        self.story.setText(self._t("Add a manga link in the Library or open image files from your computer."))
        self.features_title.setText(self._t("Your manga workspace"))
        self.features_list.setText(self._t("Library for reading  ·  AI-assisted translation  ·  Detailed image editor"))
        for caption, text, label, sample in (self.source_card, self.translation_card):
            label.setText(self._t(caption))
            sample.setText(self._t(text))
        self.locale.setItemText(0, self._t("Follow System"))
        self.locale_label.setText(self._t("Interface language"))
        self.target_label.setText(self._t("Target language"))
        self.locale.setAccessibleName(self.locale_label.text())
        self.target.setAccessibleName(self.target_label.text())
        self.device.setText(self._t(
            "{device} · Detection {detection} px · Cleanup {cleanup} px · {batch} images per batch. Adjust later in Settings.",
            device="GPU" if self.config.cli.use_gpu else "CPU",
            detection=self.config.detector.detection_size,
            cleanup=self.config.inpainter.inpainting_size,
            batch=self.config.cli.batch_size,
        ))
        self.api_details.setText(self._t("In API Connections, choose your provider and model. Add a key if required, and enter a base URL if you use a custom endpoint."))
        self.editor_caption.setText(self._t("Edit dialogue and text styles, adjust masks, and review the image before export."))
        self.tip_title.setText(self._t("Tip · Use Cockpit"))
        self.tip_text.setText(self._t("If you have a ChatGPT account, you can use Cockpit Tools to set up a local API connection. Availability and usage limits depend on your account."))
        self.summary.setText(self._t("Interface: {interface}  ·  Translate into: {target}",
                                     interface=self.locale.currentText(), target=self.target.currentText()))
        self.back.setText(self._t("Back"))
        self.alternate.setText(self._t("Open API Connections" if current == 3 else "Skip setup"))
        self.next.setText(self._t(("Get started", "Continue", "Continue", "Continue",
                                  "Install embedding", "Open the Library")[current]))
        if current == 4:
            self._refresh_embedding()

    def _show_step(self, step):
        self.step = step
        self.welcome.setVisible(step == 0)
        self.features.setVisible(step == 0)
        self.editor_card.setVisible(step == 1)
        if step == 1:
            self._show_editor_image()
        self.preferences.setVisible(step == 2)
        self.api_details.setVisible(step == 3 and self.api_page is None)
        self.cockpit_tip.setVisible(step == 3)
        self.api_scroll.setVisible(step == 3 and self.api_page is not None)
        if step == 3 and self.api_page is not None and self.api_page.editor is None:
            self.api_page.refresh()
            self.api_page.use_engine.hide()
            self.api_page.open_editor()
        fills_page = step == 1 or (step == 3 and self.api_page is not None)
        self.setup_layout.setStretch(self.page_spacer, int(not fills_page))
        self.embedding_card.setVisible(step == 4)
        if step == 4:
            self._check_embedding()
        self.summary.setVisible(step == 5)
        self.back.setEnabled(step > 0)
        self.alternate.setVisible(step in (0, 3, 4))
        self.progress.go_to(step)
        self._refresh_text()
        if step == 3 and self.api_page is not None:
            QTimer.singleShot(0, self._scroll_api_to_top)
        else:
            self.next.setFocus()

    def _scroll_api_to_top(self):
        if self.step == 3:
            self.api_scroll.verticalScrollBar().setValue(0)

    def _next_step(self):
        if self.step == 4 and not self.embedding_present:
            self._start_embedding()
        elif self.step == 5:
            self.accept()
        else:
            self._show_step(self.step + 1)

    def _alternate_action(self):
        if self.step == 0:
            self.reject()
        elif self.step == 3:
            self.open_api = True
            self._show_step(4)
        elif self.embedding_thread:
            self._cancel_embedding()
        else:
            self._show_step(5)

    def _check_embedding(self):
        config_service = getattr(self.parent(), "config_service", None)
        environment = {**os.environ, **(config_service.load_env_vars() if config_service else {})}
        self.embedding_needs_db = not database_ready(research_path())
        self.embedding_needs_model = not (EmbeddingConnection.from_env(environment).is_configured() or model_ready())
        self.embedding_present = not (self.embedding_needs_db or self.embedding_needs_model)

    def _refresh_embedding(self):
        running = self.embedding_thread is not None
        cancelling = running and self.embedding_thread.isInterruptionRequested()
        if self.embedding_present:
            details = "MangaT found a compatible embedding database and model or connection."
        elif not self.embedding_needs_model:
            details = "Download the research database (about 1.3 GB) and use your existing embedding connection."
        elif not self.embedding_needs_db:
            details = "MangaT found a compatible database. Download the remaining files (about 1.2 GB) to enable local embedding."
        else:
            details = "Download about 2.5 GB to enable local retrieval. No embedding API key is required."
        self.embedding_details.setText(self._t(details))
        messages = {
            "installed": "Embedding is ready for Reader translations.",
            "failed": "The download could not be installed. Try again or continue setup.",
            "space": "There is not enough free disk space to install embedding.",
            "cancelled": "Download cancelled. You can retry or continue setup.",
        }
        self.embedding_status.setText(self._t("Cancelling…" if cancelling else
            "Some translation workflows still require a translator connection." if not self.embedding_result else
            messages[self.embedding_result]))
        self.embedding_progress.setVisible(running)
        self.embedding_progress.setAccessibleName(self._t("Embedding install progress"))
        self.back.setEnabled(not running)
        self.next.setEnabled(not running)
        self.next.setText(self._t("Continue" if self.embedding_present else
                                 "Try again" if self.embedding_result in ("failed", "space") else "Install embedding"))
        self.alternate.setVisible(not self.embedding_present or running)
        self.alternate.setEnabled(not cancelling)
        self.alternate.setText(self._t("Cancel download" if running else "Skip for now"))

    def _start_embedding(self):
        if self.embedding_thread is not None:
            return
        self.embedding_result = None
        self.embedding_thread = EmbeddingInstallThread(self.embedding_needs_model, self)
        self.embedding_thread.progress.connect(self._embedding_progress)
        self.embedding_thread.finished.connect(self._embedding_finished)
        self.embedding_progress.setRange(0, 0)
        self._refresh_embedding()
        self.embedding_status.setText(self._t("Preparing download…"))
        self.embedding_thread.start()

    def _embedding_progress(self, phase, percent):
        if self.embedding_thread is None or self.embedding_thread.isInterruptionRequested():
            return
        labels = {"database": "Downloading the embedding database…",
                  "extract": "Extracting the embedding database…", "model": "Downloading files for local embedding…"}
        self.embedding_status.setText(self._t(labels[phase]))
        self.embedding_progress.setRange(0, 0 if percent < 0 else 100)
        if percent >= 0:
            self.embedding_progress.setValue(percent)

    def _embedding_finished(self):
        thread = self.embedding_thread
        self.embedding_thread = None
        self.embedding_result = thread.result
        thread.deleteLater()
        if self.close_after_install:
            super().reject()
            return
        self._check_embedding()
        self._refresh_embedding()
        self.next.setFocus()

    def _cancel_embedding(self):
        self.embedding_thread.requestInterruption()
        self._refresh_embedding()

    def reject(self):
        if self.embedding_thread:
            self.close_after_install = True
            self._cancel_embedding()
        else:
            super().reject()

    def _show_editor_image(self):
        if self._editor_snapshot is None:
            path = Path(__file__).resolve().parents[1] / "assets" / "onboarding" / "editor.png"
            self._editor_snapshot = QPixmap(str(path))
        if self._editor_snapshot and not self._editor_snapshot.isNull():
            self.editor_image.setPixmap(self._editor_snapshot)
        else:
            self.editor_image.setText(self._t("Open Editor from the sidebar to fine-tune your images."))
