"""The Reader's select, redraw and review interaction."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from math import exp, pi, sin
import os
from random import Random
import sqlite3
from time import monotonic
from types import SimpleNamespace

import numpy as np
from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QImage, QLinearGradient, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CheckBox, PrimaryPushButton, PushButton, setCustomStyleSheet, setFont

from desktop_qt_ui import mangat_lettering as lettering
from desktop_qt_ui.ui.mangat_egl_wave import EglWave, WaveUnavailable
from desktop_qt_ui.ui.mangat_import_mosaic import REVEAL_MS, mosaic_tiles
from desktop_qt_ui.ui.mangat_lettering_image_fx import LetteringImageEffect
from desktop_qt_ui.ui.mangat_translation_overlay import smooth
from desktop_qt_ui.ui.mangat_web_wave import STARTUP_TIMEOUT, WebWave, web_wave_available
from ui.widgets.motion_curves import motion_enabled


DUST_SECONDS = .95
LETTERING_HISTORY_KEYS = ("Ctrl+Z", "Ctrl+Shift+Z")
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


FALLBACK_WAVE_SECONDS = 0.75


class LetteringOverlay(QWidget):
    def __init__(self, viewport, page):
        super().__init__(viewport)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.art = _image(page.translated)
        self.draw_base = False
        self.regions = page.regions
        self.bounds = QRectF()
        self.wave = None
        self.web_wave = None
        self.image_fx = None
        self.phase = "pick"
        self.choosing_destination = False
        self.outline = []
        self.drawing_action = None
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
        if self.web_wave:
            self.wave_effect.bounds = self.bounds.toRect()
            self.web_wave.update_positions({"lettering": self.wave_effect})
        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def begin(self):
        if not self.animating:
            return
        if LetteringImageEffect.available():
            try:
                self.image_fx = LetteringImageEffect(self, QRect(0, 0, 100, 70))
            except ImportError:
                pass
        self.wave_effect = SimpleNamespace(
            bounds=self.bounds.toRect(), pixmap=QPixmap.fromImage(self.art), source=self.art.rect(),
        )
        if EglWave.available():
            self.wave = EglWave("lettering", self.wave_effect)
            self.transition("wave")
        else:
            self.start_web_wave()

    def start_web_wave(self):
        if web_wave_available():
            try:
                self.web_wave = WebWave(self, {"lettering": self.wave_effect}, self.finish_web_wave)
            except ImportError:
                pass
            else:
                self.transition("wave")
                return
        self.finish_wave_startup_failure()

    def finish_wave_startup_failure(self):
        self.transition("fallback_wave")

    def finish_web_wave(self, wave, _ended):
        if self.web_wave is wave and wave.closed:
            self.web_wave = None
            if wave.start_failed:
                self.finish_wave_startup_failure()
            else:
                self.transition("pick")

    def close_wave(self):
        if self.wave:
            self.wave.close()
            self.wave = None
        if self.web_wave:
            wave, self.web_wave = self.web_wave, None
            wave.close()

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
        if self.wave is None:
            return
        try:
            self.wave.tick(monotonic())
            if not self.wave.completed and (self.wave.started is not None or elapsed < STARTUP_TIMEOUT):
                self.update()
                return
        except (OSError, AttributeError, WaveUnavailable, RuntimeError):
            pass
        try_web = not self.wave.completed and self.wave.image.isNull()
        self.close_wave()
        self.transition("pick")
        if try_web:
            self.start_web_wave()

    def paint_fallback_wave(self, painter, progress):
        bounds = self.bounds
        center = bounds.bottom() - progress * bounds.height()
        band = min(52.0, bounds.height() * 0.18)
        painter.setClipRect(bounds)
        painter.setOpacity(sin(progress * pi))
        source = QRectF(self.art.rect())
        for offset in range(-int(band), int(band), 3):
            y = center + offset
            if bounds.top() <= y < bounds.bottom():
                relative = offset / band
                shift = 12 * sin(relative * 2.3) * exp(-3 * relative ** 2)
                sy = (y - bounds.top()) * source.height() / bounds.height()
                painter.drawImage(QRectF(bounds.left() + shift, y, bounds.width(), 3),
                                  self.art, QRectF(0, sy, source.width(), 3 * source.height() / bounds.height()))
        glow = QLinearGradient(0, center - band, 0, center + band)
        glow.setColorAt(0, QColor(162, 92, 255, 0))
        glow.setColorAt(0.42, QColor(197, 109, 241, 107))
        glow.setColorAt(0.51, QColor(194, 231, 255, 178))
        glow.setColorAt(0.64, QColor(106, 211, 241, 85))
        glow.setColorAt(1, QColor(106, 211, 241, 0))
        painter.fillRect(QRectF(bounds.left(), center - band, bounds.width(), band * 2), glow)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.draw_base:
            painter.drawImage(self.bounds, self.art)
        elapsed = monotonic() - self.started
        if self.phase == "fallback_wave":
            self.paint_fallback_wave(painter, min(1, elapsed / FALLBACK_WAVE_SECONDS))
            return
        if self.phase == "wave":
            painter.setClipRect(self.bounds)
            if self.wave and not self.wave.image.isNull():
                painter.drawImage(self.bounds, self.wave.image)
            return

        visible = (self.active,) if self.active else self.regions
        targets = QPainterPath()
        targets.setFillRule(Qt.FillRule.WindingFill)
        for region in visible:
            targets.addRect(self.target(region.bounds).intersected(self.bounds))
        page = QPainterPath()
        page.addRect(self.bounds)
        painter.fillPath(page.subtracted(targets), QColor(10, 14, 22, 58 if self.choosing_destination else 174))
        if self.drawing_action:
            painter.fillRect(self.bounds, QColor(10, 14, 22, 40))
            if self.outline:
                path = QPainterPath(self.target((*self.outline[0], *self.outline[0])).topLeft())
                for point in self.outline[1:]:
                    path.lineTo(self.target((*point, *point)).topLeft())
                path.closeSubpath()
                color = QColor(97, 193, 255) if self.drawing_action == "target" else QColor(255, 145, 108)
                painter.setClipRect(self.bounds)
                painter.setPen(QPen(color, 2, Qt.PenStyle.DashLine))
                color.setAlpha(65)
                painter.setBrush(color)
                painter.drawPath(path)
            return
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


@dataclass(frozen=True)
class LetteringStep:
    attempt: int
    target: tuple[tuple[int, int], ...] | None
    erasures: tuple[tuple[tuple[int, int], ...], ...]


class LetteringReview(QObject):
    def __init__(self, parent, layout, viewport):
        super().__init__(parent)
        self.overlay = None
        self.key = None
        self.future = self.page = self.region = self.draft = None
        self.steps = []
        self.step_index = -1
        self.undo_shortcut, self.redo_shortcut = (
            QShortcut(QKeySequence(key), parent, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
            for key in LETTERING_HISTORY_KEYS
        )
        self.undo_shortcut.activated.connect(lambda: self.restore_step(-1))
        self.redo_shortcut.activated.connect(lambda: self.restore_step(1))
        for shortcut in (self.undo_shortcut, self.redo_shortcut):
            shortcut.setAutoRepeat(False)
            shortcut.setEnabled(False)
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
        self.choose_target = PushButton("Khoanh vùng đặt chữ")
        self.choose_target.clicked.connect(self.pick_destination)
        tools.addWidget(self.choose_target)
        self.choose_target.hide()
        self.choose_erase = PushButton("Khoanh vùng chữ thừa")
        self.choose_erase.clicked.connect(self.pick_erase_point)
        tools.addWidget(self.choose_erase)
        self.choose_erase.hide()
        layout.addWidget(self.panel)
        self.panel.hide()
        self.toggle.setEnabled(False)

        # A viewport sibling can take mouse input while the artwork overlay remains transparent.
        self.actions = QWidget(viewport)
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
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.save)
        for action in (self.cancel_button, self.retry, self.confirm):
            action.setProperty("mangatCompactAction", True)
            setFont(action, 12, QFont.Weight.DemiBold)
            action.setMinimumHeight(29)
            style = COMPACT_ACTION if action is self.confirm else COMPACT_ACTION + NEUTRAL_ACTION
            setCustomStyleSheet(action, style, style)
            actions.addWidget(action)
        controls.addLayout(actions)
        self.remember = CheckBox("Ghi nhớ kiểu cho mọi truyện")
        self.remember.setToolTip("Tự áp dụng ở các lượt dịch sau khi vùng chữ nguồn có cùng kiểu đã nhận diện.")
        setFont(self.remember, 12)
        setCustomStyleSheet(
            self.remember,
            "CheckBox { background: #f2f2f2; border-radius: 6px; padding: 3px 7px; spacing: 5px; }",
            "CheckBox { background: #303030; border-radius: 6px; padding: 3px 7px; spacing: 5px; }",
        )
        controls.addWidget(self.remember, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.actions.hide()

    def start(self, key, load_page, *args):
        self.key = key
        self.toggle.setText("Thoát sửa kiểu chữ")
        self.panel.show()
        for widget in (self.sample, self.choose_target, self.choose_erase, self.remember, self.actions):
            widget.hide()
        self.hint.setText("Đang mở dữ liệu dàn chữ…")
        QTimer.singleShot(0, self.show_controls)
        self.future = self.executor.submit(load_page, *args)
        self.timer.start()

    def cancel(self):
        self.timer.stop()
        self.key = None
        self.steps.clear()
        self.step_index = -1
        self.update_history_shortcuts()
        self.actions.hide()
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
        viewport, bounds = self.artwork()
        if bounds.isEmpty():
            self.overlay.hide()
            self.actions.hide()
        else:
            self.overlay.place(viewport, bounds)
            self.place_actions()

    def place_actions(self):
        overlay = self.overlay
        if overlay.phase != "review" or not overlay.isVisible() or overlay.drawing_action:
            self.actions.hide()
            return
        viewport = overlay.parentWidget()
        available = viewport.rect().adjusted(8, 8, -8, -12)
        self.limit_actions(viewport, available)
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

    def limit_actions(self, viewport, available):
        pass

    def show_controls(self):
        pass

    def can_remember(self):
        return False

    def load_failed(self, message):
        self.hint.setText(message)
        self.panel.show()

    def click(self, global_point):
        if self.key is None:
            return False
        if self.overlay:
            local = self.overlay.mapFromGlobal(global_point)
            region = self.overlay.hit(QPointF(local))
            if region:
                self.select(region)
        return True

    def draw_event(self, event):
        overlay = self.overlay
        if not overlay or not overlay.drawing_action or overlay.bounds.isEmpty():
            return False
        kind = event.type()
        click = kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick)
        if not ((click and event.button() == Qt.MouseButton.LeftButton)
                or (kind == QEvent.Type.MouseMove and overlay.outline)):
            return False
        pos = overlay.mapFromGlobal(event.globalPosition().toPoint())
        bounds = overlay.bounds
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            overlay.outline = []
            if not bounds.contains(QPointF(pos)):
                return True
        elif not overlay.outline:
            return True
        width, height = overlay.art.width(), overlay.art.height()
        point = (max(0, min(width-1, round((pos.x()-bounds.x())*width/bounds.width()))),
                 max(0, min(height-1, round((pos.y()-bounds.y())*height/bounds.height()))))
        if not overlay.outline or point != overlay.outline[-1]:
            overlay.outline.append(point)
        if kind == QEvent.Type.MouseButtonRelease:
            outline = tuple(overlay.outline)
            try:
                lettering.drawn_region(outline, self.page.clean.shape)
            except ValueError as error:
                overlay.outline = []
                self.hint.setText(str(error))
            else:
                if overlay.drawing_action == "target":
                    self.target_outline = outline
                else:
                    self.erase_outlines.append(outline)
                self.end_drawing()
                self.regenerate(advance=False)
        overlay.update()
        return True

    def select(self, region):
        self.region = region
        self.appearance, self.ink = lettering.inspect_lettering(self.page, region)
        self.styles = lettering.candidate_styles(self.page, region, self.appearance)
        self.attempt = -1
        self.steps.clear()
        self.step_index = -1
        self.preview = None
        self.revision = None
        target = region.data.get("reader_drawn_target")
        self.target_outline = tuple(map(tuple, target)) if target else None
        self.erase_outlines = []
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
        self.begin_drawing("target", "Giữ chuột và khoanh vùng muốn đặt chữ. Thả chuột để xem lại.")

    def pick_erase_point(self):
        self.begin_drawing("erase", "Giữ chuột và khoanh phần chữ cần xóa. Thả chuột để xem lại.")

    def begin_drawing(self, action, hint):
        overlay = self.overlay
        if not overlay or overlay.phase != "review":
            return
        if overlay.drawing_action == action:
            self.end_drawing()
            self.hint.setText(self.review_hint)
            self.place_actions()
            return
        self.end_drawing()
        overlay.drawing_action = action
        overlay.choosing_destination = True
        button = self.choose_target if action == "target" else self.choose_erase
        button.setText("Hủy khoanh vùng")
        self.actions.hide()
        self.hint.setText(hint)
        overlay.update()

    def end_drawing(self):
        self.overlay.drawing_action = None
        self.overlay.outline = []
        self.overlay.choosing_destination = False
        self.choose_target.setText("Khoanh vùng đặt chữ")
        self.choose_erase.setText("Khoanh vùng chữ thừa")
        self.overlay.update()

    def update_history_shortcuts(self):
        ready = bool(self.key is not None and self.overlay and self.overlay.phase == "review")
        self.undo_shortcut.setEnabled(ready and self.step_index > 0)
        self.redo_shortcut.setEnabled(ready and self.step_index + 1 < len(self.steps))

    def restore_step(self, offset):
        index = self.step_index + offset
        if not self.overlay or self.overlay.phase != "review" or not 0 <= index < len(self.steps):
            return
        self.end_drawing()
        self.step_index = index
        step = self.steps[index]
        self.attempt = step.attempt
        self.target_outline = step.target
        self.erase_outlines = list(step.erasures)
        self.regenerate(advance=False, record=False)

    def regenerate(self, *, advance=True, record=True):
        if not self.overlay or self.future is not None:
            return
        if advance:
            self.attempt = (self.attempt + 1) % len(self.styles)
        if record:
            step = LetteringStep(self.attempt, self.target_outline, tuple(self.erase_outlines))
            if self.step_index < 0 or step != self.steps[self.step_index]:
                self.steps[self.step_index + 1:] = [step]
                self.step_index += 1
        self.style = self.styles[self.attempt]
        self.draft = None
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
        self.update_history_shortcuts()
        self.future = self.executor.submit(lettering.preview_dialogue, self.page, self.region, self.style, self.ink,
                                           target_outline=self.target_outline, erase_outlines=tuple(self.erase_outlines))
        self.timer.start()

    def tick(self):
        if self.overlay is None:
            if not self.future.done():
                return
            try:
                self.page = self.future.result()
            except (OSError, ValueError, TypeError, KeyError) as error:
                self.cancel()
                self.load_failed(str(error))
                return
            self.future = None
            viewport, bounds = self.artwork()
            self.overlay = self.make_overlay(viewport, self.page)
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
        elif overlay.phase == "fallback_wave":
            if elapsed >= FALLBACK_WAVE_SECONDS:
                overlay.transition("pick")
            else:
                overlay.update()
        elif overlay.phase == "dust" and elapsed >= DUST_SECONDS:
            overlay.transition("loading")
        elif overlay.phase == "loading" and self.future.done():
            try:
                self.revision = self.future.result()
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
                self.hint.setText(str(error))
                if isinstance(error, lettering.DialogueNeedsInput):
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
            self.update_history_shortcuts()
            self.confirm.setEnabled(self.draft is not None)
            can_reflow = (self.region.data.get("direction", "h") == "h"
                          and self.region.data.get("perspective_quad") is None)
            self.choose_target.setVisible(can_reflow)
            self.choose_erase.show()
            if self.draft is not None:
                description = f"{STYLE_NAMES[self.style]} · {self.attempt + 1}/{len(self.styles)}"
                if self.revision.note:
                    description = f"{self.revision.note}\n{description}"
                if self.can_remember() and self.appearance is None:
                    description += "\nChưa nhận diện được kiểu chữ nguồn để áp dụng lại."
                self.hint.setText(description)
                self.remember.setVisible(self.can_remember())
                self.remember.setEnabled(self.appearance is not None)
            self.review_hint = self.hint.text()
            self.place_actions()
            QTimer.singleShot(0, self.show_controls)
        overlay.update()
        if overlay.phase in ("pick", "review"):
            self.timer.stop()

    def make_overlay(self, viewport, page):
        return LetteringOverlay(viewport, page)

    def has_draft(self):
        return self.draft is not None and self.overlay and self.overlay.phase == "review"


class ReaderLettering(LetteringReview):
    def __init__(self, reader, layout):
        self.reader = reader
        super().__init__(reader, layout, reader.scroll.viewport())

    def artwork(self):
        return self.reader.lettering_artwork()

    def cancel(self):
        super().cancel()
        self.reader.fullscreen_escape.setEnabled(self.reader.fullscreen_state is not None)

    def limit_actions(self, viewport, available):
        panel = self.reader.reader_panel
        if panel.isVisible() and panel.is_open:
            panel_left = viewport.mapFromGlobal(panel.mapToGlobal(QPoint())).x()
            available.setRight(min(available.right(), panel_left - 8))

    def can_remember(self):
        return self.key[1] == "VIN"

    def load_failed(self, message):
        self.reader.status.setText(message)
        self.reader.status.show()

    def show_controls(self):
        if self.key is not None and self.panel.isVisible():
            self.reader.reader_tools.ensureWidgetVisible(self.hint, 0, 12)

    def update_page(self, path):
        reader = self.reader
        key = (reader.chapter_id, reader.version.currentData(), reader.index, path)
        pending = self.page_pending()
        if self.key is not None and (self.key != key or pending):
            self.cancel()
        self.toggle.setEnabled(bool(path and not pending))
        self.toggle.setToolTip("Trang này đang được dịch lại. Có thể sửa khi bản dịch mới đã lưu."
                               if path and pending else "")

    def page_pending(self):
        reader = self.reader
        if not reader.active_translation or not 0 <= reader.index < len(reader.pages):
            return False
        chapter, language, indices, _ = reader.active_translation
        if not language:
            return chapter == reader.chapter_id
        # Inpainting and layout checkpoints are keyed by source path, so a
        # worker rewriting a different language of this same page also matters.
        source = os.path.normcase(os.path.abspath(reader.pages[reader.index]))
        index = indices.get(source)
        return index is not None and index not in reader.translation_pages_ready

    def start_or_cancel(self):
        if self.key is not None:
            self.cancel()
            return
        reader = self.reader
        if not reader.pages or self.page_pending():
            return
        chapter, language, index = reader.chapter_id, reader.version.currentData(), reader.index
        path = reader.saved_translation_paths(chapter, language).get(index)
        if not path:
            return
        reader.fullscreen_escape.setEnabled(True)
        reader.reader_click_timer.stop()
        reader.pending_reader_click = None
        self.start((chapter, language, index, path), lettering.load_lettering_page, reader.pages[index], path, language)

    def save(self):
        if not self.has_draft():
            return
        chapter, language, index, path = self.key
        reader = self.reader
        try:
            lettering.publish_lettering(
                chapter, language, index, path, self.page, self.region,
                self.preview, self.draft, appearance=self.appearance if self.remember.isChecked() else None,
                style=self.style, revision=self.revision,
            )
        except (OSError, sqlite3.Error, ValueError) as error:
            self.hint.setText(str(error))
            return
        self.cancel()
        reader.render_page()
