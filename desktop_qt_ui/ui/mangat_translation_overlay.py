"""Paint loading and translation feedback in Reader."""

from dataclasses import dataclass
import logging
from math import exp, pi, sin, tau
from random import Random
from time import monotonic

from PyQt6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtQml import QJSEngine, QJSValue
from PyQt6.QtWidgets import QWidget
from qfluentwidgets import themeColor
from ui.widgets.motion_curves import motion_enabled, spring_curve

from desktop_qt_ui.ui.mangat_egl_wave import EglWave, WaveUnavailable
from desktop_qt_ui.ui.mangat_web_wave import ASSETS, WebWave, web_wave_available

logger = logging.getLogger(__name__)
REVEAL_SECONDS = 0.36
QT_WAVE_SECONDS = 0.75
random = Random(72)
DOTS = tuple(
    (random.random(), random.random(), random.random() * tau, random.uniform(0.7, 2.0))
    for _ in range(32)
)


def smooth(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3 - 2 * value)


def paint_qt_wave(painter, bounds, pixmap, source, progress):
    """Sweep a band of displaced artwork upward using Qt's raster painter."""
    if bounds.isEmpty() or source.isEmpty():
        return
    center = bounds.bottom() - progress * bounds.height()
    band = min(52.0, bounds.height() * 0.18)
    scale = source.height() / bounds.height()
    painter.save()
    painter.setClipRect(bounds, Qt.ClipOperation.IntersectClip)
    painter.setOpacity(sin(progress * pi))
    for offset in range(-int(band), int(band), 3):
        y = max(bounds.top(), center + offset)
        height = min(bounds.bottom(), center + offset + 3) - y
        if height <= 0:
            continue
        relative = offset / band
        shift = 12 * sin(relative * 2.3) * exp(-3 * relative ** 2)
        sy = source.top() + (y - bounds.top()) * scale
        painter.drawPixmap(QRectF(bounds.left() + shift, y, bounds.width(), height),
                           pixmap, QRectF(source.left(), sy, source.width(), height * scale))
    glow = QLinearGradient(0, center - band, 0, center + band)
    glow.setColorAt(0, QColor(162, 92, 255, 0))
    glow.setColorAt(0.42, QColor(197, 109, 241, 107))
    glow.setColorAt(0.51, QColor(194, 231, 255, 178))
    glow.setColorAt(0.64, QColor(106, 211, 241, 85))
    glow.setColorAt(1, QColor(106, 211, 241, 0))
    painter.fillRect(QRectF(bounds.left(), center - band, bounds.width(), band * 2), glow)
    painter.restore()


@dataclass
class PageEffect:
    bounds: QRect
    pixmap: QPixmap
    source: QRect
    blur: QPixmap
    started: float
    finished: float | None = None
    progress: int | None = None
    prior_progress: int = 0
    progress_changed: float = 0.0
    reveal_started: float | None = None
    qt_wave_started: float | None = None


class WorkingBadge:
    def __init__(self, parent):
        self.parent = parent
        self.engine = self.orb_frame = None
        self._milestone_motion = spring_curve(160, 22, 400)

    def paint(self, painter, visible, elapsed, text, *, minimum_width=198,
              progress=None, prior=0, since_change=0, pulse=False):
        if visible.width() < 146 or visible.height() < 46:
            return
        if self.engine is None:
            self.engine = QJSEngine(self.parent)
            script = ASSETS / "dist" / "orbs.js"
            if script.is_file():
                self.engine.evaluate(script.read_text(encoding="utf-8"), str(script))
            engine = self.engine.globalObject().property("ThinkingOrbsEngine")
            self.orb_frame = engine.property("workingOrb")

        font = QFont(painter.font())
        font.setPixelSize(18)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        width = max(minimum_width, painter.fontMetrics().horizontalAdvance(text) + 90)
        scale = min(1.0, (visible.width() - 16) / width, (visible.height() - 6) / 72)
        painter.translate(visible.center())
        painter.scale(scale, scale)
        pill = QRectF(-width / 2, -36, width, 72)
        painter.setPen(QColor(255, 255, 255, 14))
        painter.setBrush(QColor(29, 29, 29, 245))
        painter.drawRoundedRect(pill, 36, 36)
        painter.setPen(Qt.PenStyle.NoPen)
        dots = self.orb_frame.call([QJSValue(elapsed)]).toVariant() if self.orb_frame.isCallable() else ()
        for x, y, radius, gray, alpha in dots or ():
            gray = int(gray)
            painter.setBrush(QColor(gray, gray, gray, round(255 * min(1, max(0, alpha)))))
            painter.drawEllipse(QPointF(pill.left() + 11 + x * 0.78, -25 + y * 0.78),
                                radius * 0.78, radius * 0.78)
        animated = motion_enabled(self.parent)
        # Kokonut's Thinking text uses a brief emphasis while work is pending.
        alpha = round(205 + 45 * sin(elapsed * tau / 1.6)) if pulse and animated else 255
        painter.setPen(QColor(244, 247, 252, alpha))
        painter.drawText(pill.adjusted(76, -12 if progress is not None else 0, -14, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        if progress is not None:
            self._paint_milestones(painter, pill.left() + 82, progress, prior, since_change, animated)

    def _paint_milestones(self, painter, left, progress, prior, since_change, animated):
        # Step Progress's spring line and checks reflect committed phases.
        phase = min(1.0, max(0, since_change / .4))
        blend = self._milestone_motion.valueForProgress(phase) if animated else 1
        shown = min(progress, max(0, prior + (progress - prior) * blend)) if progress >= prior else progress
        spacing, y = 28, 17
        tone, pending = themeColor(), QColor("#676d75")
        painter.setPen(QPen(pending, 2))
        painter.drawLine(QPointF(left, y), QPointF(left + spacing * 3, y))
        painter.setPen(QPen(tone, 2))
        painter.drawLine(QPointF(left, y), QPointF(left + spacing * min(3, max(0, shown / 25 - 1)), y))
        for slot in range(4):
            center = QPointF(left + slot * spacing, y)
            complete = shown + .25 >= (slot + 1) * 25
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tone if complete else pending)
            painter.drawEllipse(center, 5, 5)
            if complete:
                mark = QPainterPath(center + QPointF(-2.5, 0))
                mark.lineTo(center + QPointF(-.75, 1.8))
                mark.lineTo(center + QPointF(2.6, -1.7))
                painter.setPen(QPen(QColor("#171b20"), 1.15))
                painter.drawPath(mark)


class ChapterLoading(QWidget):
    def __init__(self, text):
        super().__init__()
        self.setAccessibleName(text)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge = WorkingBadge(self)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)
        self.started = 0.0
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self.raise_()
        self.started = monotonic()
        if motion_enabled(self):
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        elapsed = monotonic() - self.started if self.timer.isActive() else 0.0
        self.badge.paint(painter, QRectF(self.rect()), elapsed, self.accessibleName())


class TranslationOverlay(QWidget):
    """A mouse-transparent overlay which only animates visible, affected pages."""

    def __init__(self, viewport):
        super().__init__(viewport)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.effects = {}
        self.egl_wave = None
        self.web_wave = None
        self.badge = WorkingBadge(self)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        self.hide()

    def sync(self, artwork, pending, ready, *, wave_key=None, progress=None):
        now = monotonic()
        progress = progress or {}
        effects = {}
        for key, bounds, pixmap, source in artwork:
            if pixmap.isNull() or not bounds.intersects(self.parentWidget().rect()):
                continue
            old = self.effects.get(key)
            if key in pending:
                finished = None
                previous = old if old and old.finished is None and key != wave_key else None
            elif old and (old.finished is not None or key in ready):
                finished = old.finished if old.finished is not None else now
                previous = old
            else:
                continue
            reveal_started = previous.reveal_started if previous and previous.finished is not None else None
            if reveal_started is not None and now - reveal_started >= REVEAL_SECONDS:
                continue
            if (previous and pixmap.cacheKey() == previous.pixmap.cacheKey()
                    and source == previous.source):
                blur = previous.blur
            else:
                # A small smooth sample softens the displayed artwork without
                # applying a graphics effect to the interactive reader surface.
                blur = pixmap.copy(source).scaled(
                    QSize(36, 54), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            percent = 100 if finished is not None else progress.get(key[1])
            same_progress = previous is not None and percent == previous.progress
            effects[key] = PageEffect(bounds, pixmap, source, blur,
                                      previous.started if previous else now,
                                      finished,
                                      percent,
                                      previous.prior_progress if same_progress else
                                      (previous.progress or 0) if previous else 0,
                                      previous.progress_changed if same_progress else now,
                                      reveal_started, previous.qt_wave_started if previous else None)
        self.effects = effects
        self.setGeometry(self.parentWidget().rect())
        self.setVisible(bool(effects))
        if effects:
            self.raise_()
        if wave_key in effects and motion_enabled(self):
            self.stop_egl_wave()
            if self.web_wave:
                self.web_wave.close()
            if EglWave.available():
                self.egl_wave = EglWave(wave_key, effects[wave_key])
            else:
                self.start_web_wave(wave_key)
        if self.web_wave:
            self.web_wave.sync(effects)
        self.tick()

    def set_page_progress(self, key, percent):
        effect = self.effects.get(key)
        if effect and effect.finished is None and effect.progress != percent:
            effect.prior_progress = effect.progress or 0
            effect.progress_changed = monotonic()
            effect.progress = percent
            self.update(effect.bounds)

    def start_web_wave(self, key):
        if web_wave_available():
            try:
                self.web_wave = WebWave(self, {key: self.effects[key]}, self.finish_wave)
            except ImportError:
                self.web_wave = None
            else:
                return
        self.start_qt_wave(key)

    def start_qt_wave(self, key):
        effect = self.effects.get(key)
        if effect and effect.finished is None and motion_enabled(self):
            effect.qt_wave_started = monotonic()

    def stop_egl_wave(self):
        if self.egl_wave:
            self.egl_wave.close()
            self.egl_wave = None

    def finish_wave(self, wave, _ended):
        if self.web_wave is wave and wave.closed:
            self.web_wave = None
            if wave.start_failed:
                for key in _ended:
                    self.start_qt_wave(key)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.effects:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.stop_egl_wave()
        if self.web_wave:
            self.web_wave.close()
        super().hideEvent(event)

    def tick(self):
        now = monotonic()
        self.effects = {key: effect for key, effect in self.effects.items()
                        if effect.reveal_started is None or now - effect.reveal_started < REVEAL_SECONDS}
        if self.egl_wave:
            key = self.egl_wave.key
            effect = self.effects.get(key)
            if effect is None or effect.finished is not None:
                self.stop_egl_wave()
            else:
                try:
                    self.egl_wave.tick(now)
                except (OSError, AttributeError, WaveUnavailable) as error:
                    logger.warning("MangaT wave switched from EGL: %s", error)
                    had_frame = not self.egl_wave.image.isNull()
                    self.stop_egl_wave()
                    if not had_frame:
                        self.start_web_wave(key)
                else:
                    if self.egl_wave.completed:
                        self.stop_egl_wave()
        if self.effects:
            self.update()
        else:
            self.hide()
            self.timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        now = monotonic()
        for key, effect in self.effects.items():
            painter.save()
            painter.setClipRect(effect.bounds)
            if self.egl_wave and self.egl_wave.key == key:
                if self.egl_wave.cleared:
                    painter.save()
                    self.paint_page(painter, effect, now)
                    painter.restore()
                else:
                    painter.drawPixmap(QRectF(effect.bounds), effect.pixmap, QRectF(effect.source))
                if not self.egl_wave.image.isNull():
                    painter.drawImage(effect.bounds, self.egl_wave.image)
            elif self.web_wave and key in self.web_wave.active:
                # The web view is transparent until the first shader frame is ready.
                painter.drawPixmap(QRectF(effect.bounds), effect.pixmap, QRectF(effect.source))
            else:
                self.paint_page(painter, effect, now)
            painter.restore()

    def paint_page(self, painter, effect, now):
        bounds = QRectF(effect.bounds)
        if effect.qt_wave_started is not None and effect.finished is None:
            phase = (now - effect.qt_wave_started) / QT_WAVE_SECONDS
            if 0 <= phase < 1:
                source = QRectF(effect.source)
                painter.drawPixmap(bounds, effect.pixmap, source)
                paint_qt_wave(painter, bounds, effect.pixmap, source, phase)
                return
        drift_time = (effect.finished if effect.finished is not None else now) - effect.started
        if effect.finished is not None and effect.reveal_started is None:
            # Disk and event-loop delays must not consume the reveal before its first painted frame.
            effect.reveal_started = now
        exit_progress = (smooth((now - effect.reveal_started) / REVEAL_SECONDS)
                         if effect.reveal_started is not None else 0.0)
        strength = 1 - exit_progress
        painter.setOpacity(strength)
        painter.drawPixmap(bounds, effect.blur, QRectF(effect.blur.rect()))
        painter.fillRect(bounds, QColor(13, 15, 21, 130))
        painter.setOpacity(1)
        painter.setPen(Qt.PenStyle.NoPen)
        facing = bounds.intersected(QRectF(self.rect()))
        for x, y, phase, radius in DOTS:
            u = 0.06 + 0.88 * x + 0.026 * sin(drift_time * 1.3 + phase)
            v = 0.04 + 0.92 * y + 0.024 * sin(drift_time * 1.05 + phase * 2)
            if effect.finished is not None:
                if min(u, 1 - u) < min(v, 1 - v):
                    u += ((1.04 if u > 0.5 else -0.04) - u) * exit_progress
                else:
                    v += ((1.04 if v > 0.5 else -0.04) - v) * exit_progress
            alpha = strength * (0.55 + 0.35 * sin(drift_time * 1.9 + phase))
            painter.setBrush(QColor(222, 232, 255, round(40 * alpha)))
            center = QPointF(bounds.left() + u * bounds.width(), bounds.top() + v * bounds.height())
            painter.drawEllipse(center, radius * 2.5, radius * 2.5)
            painter.setBrush(QColor(255, 255, 255, round(235 * alpha)))
            painter.drawEllipse(center, radius, radius)

        badge_opacity = 1 - smooth(exit_progress * 2)
        if badge_opacity:
            painter.setOpacity(badge_opacity)
            text = (f"Working… {effect.progress}%" if effect.progress is not None
                    else "Working" + "." * (int(drift_time * 3) % 4))
            self.badge.paint(painter, facing, drift_time, text,
                             minimum_width=234 if effect.progress is not None else 198,
                             progress=effect.progress, prior=effect.prior_progress,
                             since_change=now - effect.progress_changed, pulse=effect.progress is None)
