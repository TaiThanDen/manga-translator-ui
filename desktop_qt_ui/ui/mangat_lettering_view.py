"""The Reader's select, redraw and review interaction."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from random import Random
import sqlite3
from time import monotonic
from types import SimpleNamespace

import numpy as np
from PyQt6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CheckBox, PrimaryPushButton, PushButton, setCustomStyleSheet, setFont

from desktop_qt_ui import mangat_lettering as lettering
from desktop_qt_ui.ui.mangat_egl_wave import EglWave, WaveUnavailable
from desktop_qt_ui.ui.mangat_import_mosaic import REVEAL_MS, mosaic_tiles
from desktop_qt_ui.ui.mangat_lettering_image_fx import LetteringImageEffect
from desktop_qt_ui.ui.mangat_translation_overlay import FALLBACK_WAVE_SECONDS, TranslationOverlay, smooth
from ui.widgets.motion_curves import motion_enabled


DUST_SECONDS = .95
COMPACT_ACTION = "QPushButton { padding: 3px 10px; }"
NEUTRAL_ACTION = """
QPushButton {
    background: #4f4f4f; color: #f5f5f5; border: 1px solid #3d3d3d;
    border-radius: 6px;
}
QPushButton:focus { border-color: #989898; }
QPushButton:hover { background: #626262; border-color: #989898; }
QPushButton:pressed { background: #424242; }
"""
STYLE_NAMES = {
    "white_outline": "Xám đậm, viền trắng",
    "soft_outline": "Xám, viền trắng mảnh",
    "strong_outline": "Xám đen, viền trắng dày",
    "gray_plain": "Xám, không viền",
    "black_plain": "Đen, không viền",
    "white_ink": "Trắng, viền tối",
    "black_white_outline": "Đen, viền trắng",
    "white_plain": "Trắng, không viền",
    "source_color": "Giữ màu chữ nguồn",
    "black_bold": "Đen đậm, không viền",
    "black_bold_italic": "Đen đậm nghiêng, không viền",
    "black_italic": "Đen nghiêng, không viền",
}


def _image(rgb):
    rgb = np.ascontiguousarray(rgb)
    height, width = rgb.shape[:2]
    return QImage(rgb.data, width, height, rgb.strides[0], QImage.Format.Format_RGB888).copy()


class LetteringOverlay(QWidget):
    def __init__(self, viewport, page):
        super().__init__(viewport)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.art = _image(page.translated)
        self.regions = page.regions
        self.bounds = QRectF()
        self.wave = None
        self.image_fx = None
        self.phase = "pick"
        self.choosing_destination = False
        self.started = monotonic()
        self.active = None
        self.animating = motion_enabled(self)
        self.particles = []
        self.replacement = QImage()
        self.incoming = QImage()
        self.cleaned = QImage()
        self.outgoing = QImage()

    def place(self, viewport, bounds):
        if self.parentWidget() is not viewport:
            self.setParent(viewport)
        self.setGeometry(viewport.rect())
        self.bounds = QRectF(bounds)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def begin(self):
        if not self.animating:
            return
        self.transition("wave")
        if LetteringImageEffect.available():
            try:
                self.image_fx = LetteringImageEffect(self, QRect(0, 0, 100, 70))
            except ImportError:
                pass
        self.wave_effect = SimpleNamespace(
            bounds=self.bounds.toRect(), pixmap=QPixmap.fromImage(self.art), source=self.art.rect(),
            blur=QPixmap.fromImage(self.art.scaled(36, 54)),
        )
        if EglWave.available():
            self.wave = EglWave("lettering", self.wave_effect)

    def close_wave(self):
        if self.wave:
            self.wave.close()
            self.wave = None

    def close_image_fx(self):
        if self.image_fx:
            self.image_fx.close()
            self.image_fx = None

    def transition(self, phase):
        self.phase = phase
        self.started = monotonic()
        self.update()

    def target(self, bounds):
        x0, y0, x1, y1 = bounds
        sx = self.bounds.width() / self.art.width()
        sy = self.bounds.height() / self.art.height()
        return QRectF(self.bounds.x() + x0 * sx, self.bounds.y() + y0 * sy, (x1 - x0) * sx, (y1 - y0) * sy)

    def hit(self, point):
        if self.phase != "pick":
            return None
        matches = [(self.target(region.bounds), region) for region in self.regions]
        return min((item for item in matches if item[0].contains(point)),
                   key=lambda item: item[0].width() * item[0].height(), default=(None, None))[1]

    def redraw(self, region, old, clean):
        self.active = region
        self.outgoing, self.cleaned = _image(old), _image(clean)
        self.replacement = QImage()
        self.incoming = QImage()
        rng = Random(region.index + 31)
        height, width = old.shape[:2]
        ys, xs = np.where(np.max(np.abs(old.astype(np.int16) - clean), axis=2) > 16)
        indices = rng.sample(range(len(xs)), min(320, len(xs)))
        self.particles = [
            (xs[i] / width, ys[i] / height, rng.uniform(9, 38), rng.uniform(-28, 9),
             rng.uniform(.55, 1.75), QColor(*map(int, old[ys[i], xs[i]])))
            for i in indices
        ]
        if self.image_fx:
            self.image_fx.prepare(self.target(region.bounds).toRect())
        self.transition("dust" if self.animating else "loading")

    def finish_reveal(self):
        self.replacement = self.incoming
        self.incoming = QImage()
        if self.image_fx:
            self.image_fx.hide()
        self.transition("review")

    def tick_wave(self, elapsed):
        if self.wave:
            try:
                self.wave.tick(monotonic())
                if not self.wave.completed and elapsed < 4:
                    self.update()
                    return
            except (OSError, AttributeError, WaveUnavailable, RuntimeError):
                self.close_wave()
                self.started = monotonic()
                return
            completed = self.wave.completed
            self.close_wave()
            self.transition("pick" if completed else "wave")
        elif elapsed >= FALLBACK_WAVE_SECONDS:
            self.transition("pick")
        else:
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        elapsed = monotonic() - self.started
        if self.phase == "wave":
            painter.setClipRect(self.bounds)
            if self.wave:
                if not self.wave.image.isNull():
                    painter.drawImage(self.bounds, self.wave.image)
            else:
                effect = self.wave_effect
                effect.bounds = self.bounds.toRect()
                TranslationOverlay.paint_fallback_wave(painter, effect, min(1., elapsed / FALLBACK_WAVE_SECONDS))
            return

        visible = (self.active,) if self.active else self.regions
        targets = QPainterPath()
        targets.setFillRule(Qt.FillRule.WindingFill)
        for region in visible:
            targets.addRect(self.target(region.bounds).intersected(self.bounds))
        page = QPainterPath()
        page.addRect(self.bounds)
        painter.fillPath(page.subtracted(targets), QColor(10, 14, 22, 58 if self.choosing_destination else 174))
        if self.active is None:
            painter.setPen(QPen(QColor(134, 198, 241, 180), 1))
            for region in visible:
                painter.drawRoundedRect(self.target(region.bounds), 4, 4)
            return

        target = self.target(self.active.bounds)
        content = self.replacement if self.phase == "review" else self.cleaned
        painter.drawImage(target, content)
        if self.phase == "dust":
            progress = smooth(elapsed / DUST_SECONDS)
            painter.save()
            painter.setOpacity(1 - progress)
            painter.drawImage(target, self.outgoing)
            painter.restore()
            painter.setPen(Qt.PenStyle.NoPen)
            for x, y, vx, vy, radius, color in self.particles:
                painter.setOpacity((1 - progress) * min(1, elapsed * 13))
                painter.setBrush(color)
                painter.drawEllipse(QPointF(target.left() + x * target.width() + vx * progress,
                                            target.top() + y * target.height() + vy * progress), radius, radius)
        elif self.phase in ("loading", "reveal") and self.animating:
            reveal = elapsed * 1000 / REVEAL_MS if self.phase == "reveal" else 0
            painter.setClipRect(target)
            if reveal and self.image_fx is None:
                painter.drawImage(target, self.incoming)
            for cell, level in mosaic_tiles(round(target.width()) + 2, round(target.height()) + 2, elapsed, reveal):
                painter.fillRect(QRectF(cell).translated(target.left() - 1, target.top() - 1),
                                 QColor(23 + level * 4, 30 + level * 5, 42 + level * 6, 225))


class ReaderLettering(QObject):
    def __init__(self, reader, layout):
        super().__init__(reader)
        self.reader = reader
        self.overlay = None
        self.key = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-lettering")
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self.tick)
        self.toggle = PushButton("Sửa kiểu chữ")
        self.toggle.clicked.connect(self.start_or_cancel)
        layout.addWidget(self.toggle)
        self.panel = QWidget()
        tools = QVBoxLayout(self.panel)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)
        self.hint = CaptionLabel()
        self.hint.setWordWrap(True)
        tools.addWidget(self.hint)
        self.sample = QLabel()
        self.sample.setAccessibleName("Vùng chữ trên ảnh nguồn")
        self.sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tools.addWidget(self.sample)
        self.choose_target = PushButton("Chọn ô đích trên ảnh")
        self.choose_target.clicked.connect(self.pick_destination)
        tools.addWidget(self.choose_target)
        self.choose_target.hide()
        self.choose_erase = PushButton("Chỉ nét chữ còn sót")
        self.choose_erase.clicked.connect(self.pick_erase_point)
        tools.addWidget(self.choose_erase)
        self.choose_erase.hide()
        layout.addWidget(self.panel)
        self.panel.hide()
        self.toggle.setEnabled(False)

        # A viewport sibling can take mouse input while the artwork overlay remains transparent.
        self.actions = QWidget(reader.scroll.viewport())
        self.actions.setObjectName("mangatLetteringActions")
        self.actions.setStyleSheet("QWidget#mangatLetteringActions { background: transparent; border: none; }")
        self.actions.setAccessibleName("Duyệt kiểu chữ")
        controls = QVBoxLayout(self.actions)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(4)
        actions = QHBoxLayout()
        actions.setSpacing(5)
        self.cancel_button = PushButton("Hủy")
        self.cancel_button.clicked.connect(self.cancel)
        self.retry = PushButton("Tạo lại")
        self.retry.clicked.connect(self.regenerate)
        self.confirm = PrimaryPushButton("Xác nhận")
        self.confirm.clicked.connect(self.save)
        for action in (self.cancel_button, self.retry, self.confirm):
            action.setProperty("mangatCompactAction", True)
            setFont(action, 12, QFont.Weight.DemiBold)
            action.setMinimumHeight(29)
            style = COMPACT_ACTION if action is self.confirm else COMPACT_ACTION + NEUTRAL_ACTION
            setCustomStyleSheet(action, style, style)
            actions.addWidget(action)
        controls.addLayout(actions)
        self.remember = CheckBox("Ghi nhớ kiểu cho truyện này")
        self.remember.setToolTip("Tự áp dụng ở các lượt dịch sau khi vùng chữ nguồn có cùng kiểu đã nhận diện.")
        setFont(self.remember, 12)
        setCustomStyleSheet(
            self.remember,
            "CheckBox { background: #f2f2f2; border-radius: 6px; padding: 3px 7px; spacing: 5px; }",
            "CheckBox { background: #303030; border-radius: 6px; padding: 3px 7px; spacing: 5px; }",
        )
        controls.addWidget(self.remember, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.actions.hide()

    def update_page(self, path):
        reader = self.reader
        key = (reader.chapter_id, reader.version.currentData(), reader.index, path)
        if self.key is not None and self.key != key:
            self.cancel()
        self.toggle.setEnabled(bool(path and not reader.active_translation))

    def start_or_cancel(self):
        if self.key is not None:
            self.cancel()
            return
        reader = self.reader
        if not reader.pages or reader.active_translation:
            return
        chapter, language, index = reader.chapter_id, reader.version.currentData(), reader.index
        path = reader.saved_translation_paths(chapter, language).get(index)
        if not path:
            return
        self.key = (chapter, language, index, path)
        reader.fullscreen_escape.setEnabled(True)
        reader.reader_click_timer.stop()
        reader.pending_reader_click = None
        self.toggle.setText("Thoát sửa kiểu chữ")
        self.panel.show()
        self.sample.hide()
        self.choose_target.hide()
        self.choose_erase.hide()
        self.remember.hide()
        self.actions.hide()
        self.hint.setText("Đang mở dữ liệu dàn chữ…")
        QTimer.singleShot(0, self.show_controls)
        self.future = self.executor.submit(lettering.load_lettering_page, reader.pages[index], path, language)
        self.timer.start()

    def cancel(self):
        self.timer.stop()
        self.key = None
        self.actions.hide()
        self.reader.fullscreen_escape.setEnabled(self.reader.fullscreen_state is not None)
        if getattr(self, "future", None):
            self.future.cancel()
        self.future = None
        if self.overlay:
            self.overlay.close_wave()
            self.overlay.close_image_fx()
            self.overlay.hide()
            self.overlay.deleteLater()
            self.overlay = None
        self.page = self.region = self.draft = None
        self.toggle.setText("Sửa kiểu chữ")
        self.panel.hide()

    def sync(self):
        if not self.overlay:
            return
        viewport, bounds = self.reader.lettering_artwork()
        if bounds.isEmpty():
            self.overlay.hide()
            self.actions.hide()
        else:
            self.overlay.place(viewport, bounds)
            self.place_actions()

    def place_actions(self):
        overlay = self.overlay
        if overlay.phase != "review" or not overlay.isVisible():
            self.actions.hide()
            return
        viewport = overlay.parentWidget()
        available = viewport.rect().adjusted(8, 8, -8, -12)
        panel = self.reader.reader_panel
        if panel.isVisible() and panel.is_open:
            panel_left = viewport.mapFromGlobal(panel.mapToGlobal(QPoint())).x()
            available.setRight(min(available.right(), panel_left - 8))
        target = overlay.target(overlay.active.bounds).toAlignedRect()
        if not available.intersects(target):
            self.actions.hide()
            return
        if self.actions.parentWidget() is not viewport:
            self.actions.setParent(viewport)
        self.actions.adjustSize()
        width, height = self.actions.width(), self.actions.height()
        if width > available.width() or height > available.height():
            self.actions.hide()
            return
        x = max(available.left(), min(target.center().x() - width // 2, available.right() - width + 1))
        y = target.bottom() + 8
        if y + height > available.bottom() + 1:
            y = max(available.top(), target.top() - height - 7)
        self.actions.move(x, y)
        self.actions.show()
        self.actions.raise_()

    def show_controls(self):
        if self.key is not None and self.panel.isVisible():
            self.reader.reader_tools.ensureWidgetVisible(self.hint, 0, 12)

    def click(self, global_point):
        if self.key is None:
            return False
        if self.overlay:
            local = self.overlay.mapFromGlobal(global_point)
            if self.overlay.phase == "review" and self.pending_action:
                bounds = self.overlay.bounds
                if bounds.contains(QPointF(local)):
                    width, height = self.overlay.art.width(), self.overlay.art.height()
                    x = min(width-1, int((local.x()-bounds.x())*width/bounds.width()))
                    y = min(height-1, int((local.y()-bounds.y())*height/bounds.height()))
                    if self.pending_action == "target":
                        self.destination = (x, y)
                        self.erase_points = []
                    else:
                        self.erase_points.append((x, y))
                    self.pending_action = None
                    self.regenerate(advance=False)
                return True
            region = self.overlay.hit(QPointF(local))
            if region:
                self.select(region)
        return True

    def select(self, region):
        self.region = region
        self.appearance, self.ink = lettering.inspect_lettering(self.page, region)
        self.styles = lettering.candidate_styles(self.page, region, self.appearance)
        self.attempt = -1
        self.preview = None
        self.revision = None
        self.destination = None
        self.erase_points = []
        self.pending_action = None
        self.remember.setChecked(False)
        lines = region.source_lines.reshape(-1, 2)
        left, top = np.maximum(np.floor(lines.min(axis=0)).astype(int) - 4, 0)
        right, bottom = np.ceil(lines.max(axis=0)).astype(int) + 5
        crop = self.page.source[top:bottom, left:right]
        if crop.size:
            self.sample.setPixmap(QPixmap.fromImage(_image(crop)).scaled(
                178, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            ))
            self.sample.show()
        self.regenerate()

    def pick_destination(self):
        self.pending_action = "target"
        self.overlay.choosing_destination = True
        self.overlay.update()
        self.confirm.setEnabled(False)
        self.hint.setText("Bấm vào lòng ô muốn đặt lời dịch.")

    def pick_erase_point(self):
        self.pending_action = "erase"
        self.overlay.choosing_destination = False
        self.overlay.update()
        self.confirm.setEnabled(False)
        self.hint.setText("Bấm trực tiếp vào nét chữ còn sót trong lòng ô.")

    def regenerate(self, *, advance=True):
        if not self.overlay or self.future is not None:
            return
        if advance:
            self.attempt = (self.attempt + 1) % len(self.styles)
        self.style = self.styles[self.attempt]
        self.draft = None
        self.pending_action = None
        self.overlay.choosing_destination = False
        self.actions.hide()
        self.choose_target.hide()
        self.choose_erase.hide()
        self.remember.hide()
        self.hint.setText("Đang vẽ lại chữ đã chọn…")
        previous, clean, _ = lettering.lettering_patches(self.page, self.region)
        if self.preview is not None and self.revision is not None and self.revision.bounds == self.region.bounds:
            previous = self.preview
        self.overlay.redraw(self.region, previous, clean)
        self.future = self.executor.submit(lettering.preview_dialogue, self.page, self.region, self.style, self.ink,
                                           destination=self.destination, erase_points=tuple(self.erase_points))
        self.timer.start()

    def tick(self):
        if self.overlay is None:
            if not self.future.done():
                return
            try:
                self.page = self.future.result()
            except (OSError, ValueError, TypeError, KeyError) as error:
                self.cancel()
                self.reader.status.setText(str(error))
                self.reader.status.show()
                return
            self.future = None
            viewport, bounds = self.reader.lettering_artwork()
            self.overlay = LetteringOverlay(viewport, self.page)
            self.overlay.place(viewport, bounds)
            if not bounds.isEmpty():
                self.overlay.begin()
            self.hint.setText("Bấm vào một vùng chữ sáng để xem kiểu mới.")
        overlay = self.overlay
        elapsed = monotonic() - overlay.started
        if overlay.image_fx and overlay.active and not overlay.image_fx.step(
            overlay.target(overlay.active.bounds).toRect(), overlay.phase in ("loading", "reveal"),
        ):
            overlay.close_image_fx()
        if overlay.phase == "wave":
            overlay.tick_wave(elapsed)
        elif overlay.phase == "dust" and elapsed >= DUST_SECONDS:
            overlay.transition("loading")
        elif overlay.phase == "loading" and self.future.done():
            try:
                self.revision = self.future.result()
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
                self.hint.setText(str(error))
                if isinstance(error, lettering.DialogueNeedsInput):
                    self.pending_action = error.action
                    overlay.choosing_destination = error.action == "target"
                overlay.replacement = overlay.outgoing
                overlay.close_image_fx()
                overlay.transition("review")
            else:
                self.preview, self.draft = self.revision.pixels, self.revision.data
                if self.revision.bounds != self.region.bounds:
                    visual_region = replace(self.region, bounds=self.revision.bounds)
                    x, y, right, bottom = self.revision.bounds
                    overlay.redraw(visual_region, self.page.translated[y:bottom, x:right], self.revision.background)
                else:
                    overlay.cleaned = _image(self.revision.background)
                overlay.incoming = _image(self.preview)
                if overlay.image_fx and overlay.image_fx.state == "loading":
                    overlay.image_fx.reveal(overlay.incoming)
                else:
                    overlay.close_image_fx()
                if overlay.animating:
                    overlay.transition("reveal")
                else:
                    overlay.finish_reveal()
            finally:
                self.future = None
        elif overlay.phase == "reveal":
            if overlay.image_fx and overlay.image_fx.state == "visible":
                overlay.finish_reveal()
            elif overlay.image_fx is None and elapsed * 1000 >= REVEAL_MS:
                overlay.finish_reveal()
        if overlay.phase == "review":
            self.confirm.setEnabled(self.draft is not None)
            dialogue = bool(self.revision and self.revision.note)
            can_reflow = (self.region.data.get("direction", "h") == "h"
                          and self.region.data.get("perspective_quad") is None)
            self.choose_target.setVisible(can_reflow)
            self.choose_erase.setVisible(dialogue or self.pending_action == "erase")
            if self.draft is not None:
                description = f"{STYLE_NAMES[self.style]} · {self.attempt + 1}/{len(self.styles)}"
                if self.revision.note:
                    description = f"{self.revision.note}\n{description}"
                self.hint.setText(description)
                self.remember.setVisible(self.appearance is not None and self.key[1] == "VIN")
            self.place_actions()
            QTimer.singleShot(0, self.show_controls)
        overlay.update()
        if overlay.phase in ("pick", "review"):
            self.timer.stop()

    def save(self):
        if self.draft is None or not self.overlay or self.overlay.phase != "review":
            return
        chapter, language, index, path = self.key
        reader = self.reader
        try:
            lettering.publish_lettering(
                chapter, reader.reader_row["work"], language, index, path, self.page, self.region,
                self.preview, self.draft, appearance=self.appearance if self.remember.isChecked() else None,
                style=self.style, revision=self.revision,
            )
        except (OSError, sqlite3.Error, ValueError) as error:
            self.hint.setText(str(error))
            return
        self.cancel()
        reader.render_page()
