"""Native widgets driven by the publicly exported DesignBookmark motion."""

from PyQt6.QtCore import QAbstractAnimation, QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QTransform
from PyQt6.QtWidgets import QCheckBox, QGraphicsEffect, QSizePolicy, QStyle, QStyleOptionButton, QStyleOptionSlider, QWidget
from qfluentwidgets import (
    CheckBox as FluentCheckBox, DoubleSpinBox as FluentDoubleSpinBox, Pivot as FluentPivot,
    SegmentedWidget as FluentSegmentedWidget, Slider as FluentSlider, SpinBox as FluentSpinBox,
    SwitchButton as FluentSwitchButton, isDarkTheme, qconfig, setCustomStyleSheet, themeColor,
)
from qfluentwidgets.common.color import autoFallbackThemeColor

from .jelly_slider import JellyMotion, rail_color, rubber_position
from .motion_curves import motion_enabled, spring_curve


_TAB_PILL_SPRINGS = ((620, 40), (170, 19))
_PILL_DURATION = 380


def _pill_edge_curves(springs, moving_forward):
    if moving_forward:
        springs = springs[::-1]
    return tuple(spring_curve(stiffness, damping, _PILL_DURATION) for stiffness, damping in springs)


class _PillSelection:
    """Translate the active surface while preserving Fluent routing and focus."""

    solid_indicator = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self._edges = [QVariantAnimation(self), QVariantAnimation(self)]
        self._edges_running = False
        for edge in self._edges:
            edge.valueChanged.connect(lambda _: self.update())
            edge.finished.connect(self._finish_edges)
        style = """
            PivotItem, SegmentedItem { background: transparent; border-radius: 7px; }
            PivotItem:focus, SegmentedItem:focus { border: 1px solid palette(highlight); }
        """
        setCustomStyleSheet(self, style, style)

    def _target_rect(self, item):
        return QRectF(item.geometry()).adjusted(2, 2, -2, -2)

    def _selection_rect(self):
        item = self.currentItem()
        rect = self._target_rect(item) if item is not None else QRectF()
        if self._edges_running:
            left, right = (edge.currentValue() for edge in self._edges)
            rect.setLeft(left)
            rect.setRight(max(left + 1, right))
        return rect

    def setCurrentItem(self, routeKey):
        item = self.items.get(routeKey)
        if item is None or item is self.currentItem():
            return
        previous = self._selection_rect()
        self._stop_edges()
        if previous.isValid() and self.isVisible() and motion_enabled(self):
            self._slide_edges(previous, self._target_rect(item))
        super().setCurrentItem(routeKey)
        self.update()

    def _slide_edges(self, previous, target):
        # Tab Pill uses different springs on the leading and trailing edges.
        curves = _pill_edge_curves(self.edge_springs, target.center().x() > previous.center().x())
        self._edges_running = True
        for edge, start, end, curve in zip(
            self._edges, (previous.left(), previous.right()), (target.left(), target.right()), curves,
        ):
            edge.setDuration(_PILL_DURATION)
            edge.setEasingCurve(curve)
            edge.setStartValue(start)
            edge.setEndValue(end)
            edge.start()

    def _finish_edges(self):
        if all(edge.state() == QAbstractAnimation.State.Stopped for edge in self._edges):
            self._edges_running = False
            self.update()

    def _stop_edges(self):
        self._edges_running = False
        for edge in self._edges:
            edge.stop()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._stop_edges()

    def paintEvent(self, event):
        QWidget.paintEvent(self, event)
        selection = self._selection_rect()
        if not selection.isValid():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(autoFallbackThemeColor(self.lightIndicatorColor, self.darkIndicatorColor))
        if not self.solid_indicator:
            color.setAlpha(56 if isDarkTheme() else 37)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(selection, self.corner_radius, self.corner_radius)


class Pivot(_PillSelection, FluentPivot):
    edge_springs = _TAB_PILL_SPRINGS
    corner_radius = 10


class UnderlinePivot(Pivot):
    """Use the same sliding indicator with a thin underline."""

    solid_indicator = True
    corner_radius = 1.5

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def addItem(self, routeKey, text, onClick=None, icon=None):
        item = super().addItem(routeKey, text, onClick, icon)
        if item is not None:
            font = item.font()
            font.setPixelSize(14)
            item.setFont(font)
        return item

    def _target_rect(self, item):
        return QRectF(item.x() + 8, self.height() - 3, item.width() - 16, 3)


class SegmentedWidget(_PillSelection, FluentSegmentedWidget):
    edge_springs = ((300, 20), (300, 20))
    corner_radius = 7


class VerticalTabPill(QWidget):
    """Draw the Tab Pill overlay over sibling controls on a vertical axis."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._target = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hide()
        self.animation = QVariantAnimation(self, duration=_PILL_DURATION)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.valueChanged.connect(self._frame)
        self.animation.finished.connect(self._place)

    def select(self, target: QWidget | None):
        if target is self._target:
            return
        previous = QRectF(self.geometry()) if self.isVisible() and not self.visibleRegion().isEmpty() else QRectF()
        self.animation.stop()
        if self._target is not None:
            self._target.removeEventFilter(self)
        self._target = target
        if target is None:
            self.hide()
            return
        target.installEventFilter(self)
        self._place()
        if previous.isValid() and self.isVisible() and motion_enabled(target):
            self._from = previous
            self._to = QRectF(self.geometry())
            self._curves = _pill_edge_curves(_TAB_PILL_SPRINGS, self._to.center().y() > previous.center().y())
            self._frame(0.0)
            self.animation.start()

    def _frame(self, progress):
        start, end = self._from, self._to
        top_curve, bottom_curve = self._curves
        top = start.top() + (end.top() - start.top()) * top_curve.valueForProgress(progress)
        bottom = start.bottom() + (end.bottom() - start.bottom()) * bottom_curve.valueForProgress(progress)
        self.setGeometry(QRectF(end.x(), top, end.width(), max(2.0, bottom - top)).toAlignedRect())

    def _place(self):
        if self._target is not None:
            self.setGeometry(self._target.geometry().adjusted(1, 1, -1, -1))
            self.raise_()
            self.setVisible(not self._target.isHidden())

    def eventFilter(self, watched, event):
        if watched is self._target:
            if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
                self.animation.stop()
                self._place()
            elif event.type() == QEvent.Type.Hide:
                self.animation.stop()
                self.hide()
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = themeColor()
        color.setAlpha(29 if isDarkTheme() else 22)
        painter.setBrush(color)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 8, 8)
        painter.setBrush(themeColor())
        marker = QRectF(rect.left(), rect.center().y() - 8, 3, 16)
        painter.drawRoundedRect(marker, 1.5, 1.5)


class SwitchButton(FluentSwitchButton):
    """DesignBookmark's two-spring toggle on the native Fluent switch."""

    TRACK_SIZE = QSize(52, 32)
    _TRAVEL = 20.0
    _THUMB = 26.0

    def __init__(self, text: str | QWidget | None = None, parent: QWidget | None = None):
        if isinstance(text, QWidget):
            parent, text = text, None
        super().__init__(parent)
        self.setFixedHeight(self.TRACK_SIZE.height())
        self.indicator.setFixedSize(self.TRACK_SIZE)
        self.indicator.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocusProxy(self.indicator)
        self._keyboard_focus = False
        if text is not None:
            self.setLabel(text)
        self.indicator.slideAni.setDuration(385)
        self.indicator.slideAni.setEasingCurve(spring_curve(320, 18, 385))
        duration = 350
        self._stretch = QVariantAnimation(self, duration=duration)
        self._stretch.setStartValue(0.0)
        self._stretch.setEndValue(1.0)
        self._kicked_spring = spring_curve(300, 20, duration, 60)
        self._resting_spring = spring_curve(300, 20, duration)
        self._stretch.valueChanged.connect(lambda _: self.indicator.update())
        self.indicator.toggled.connect(self._stretch_thumb)
        self.indicator.installEventFilter(self)
        qconfig.themeChanged.connect(self.indicator.update)
        qconfig.themeColorChanged.connect(self.indicator.update)

    def setLabel(self, text):
        self.setOffText(text)
        self.setOnText(text)
        self.setAccessibleName(text)

    def setAccessibleName(self, name):
        super().setAccessibleName(name)
        self.indicator.setAccessibleName(name)

    def _stretch_thumb(self, checked):
        self._stretch.stop()
        if self.signalsBlocked() or not self.isVisible() or not motion_enabled(self):
            self.indicator.slideAni.stop()
            self.indicator.sliderX = 25 if checked else 5
            return
        self._stretch.start()

    def _track_color(self, progress):
        dark = isDarkTheme()
        off = QColor("#454545" if dark else "#a3a9b3")
        accent = QColor("#0088ff")
        color = QColor.fromRgbF(*(
            base + (selected - base) * progress
            for base, selected in zip(off.getRgbF()[:3], accent.getRgbF()[:3])
        ))
        if self.indicator.isPressed:
            color = color.darker(112)
        elif self.indicator.isHover:
            color = color.lighter(108)
        return color

    def _thumb_rect(self):
        position = (self.indicator.sliderX - 5) / self._TRAVEL
        stretch = 0.0
        if self._stretch.state() == QAbstractAnimation.State.Running:
            progress = self._stretch.currentValue()
            # The difference between the two responses isolates the stretch kick.
            kick = self._kicked_spring.valueForProgress(progress) - self._resting_spring.valueForProgress(progress)
            stretch = 10 * min(1.0, max(0.0, kick))
        x = 3 + position * self._TRAVEL
        if self.isChecked():
            x -= stretch * min(1.0, max(0.0, position))
        width = self._THUMB + stretch
        x = max(2.0, min(self.TRACK_SIZE.width() - width - 2, x))
        return QRectF(x, 3, width, self._THUMB)

    def eventFilter(self, obj, event):
        if obj is not self.indicator:
            return super().eventFilter(obj, event)
        event_type = event.type()
        if event_type == QEvent.Type.FocusIn:
            self._keyboard_focus = event.reason() != Qt.FocusReason.MouseFocusReason
            obj.update()
        elif event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
            self._keyboard_focus = event_type == QEvent.Type.KeyPress
            obj.update()
        if event_type == QEvent.Type.Paint:
            painter = QPainter(obj)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if not obj.isEnabled():
                painter.setOpacity(.48)
            progress = min(1.0, max(0.0, (obj.sliderX - 5) / self._TRAVEL))
            focus = QColor("#f5f5f5") if isDarkTheme() else themeColor().darker(175)
            painter.setPen(QPen(focus, 1.5) if obj.hasFocus() and self._keyboard_focus else Qt.PenStyle.NoPen)
            painter.setBrush(self._track_color(progress))
            painter.drawRoundedRect(QRectF(obj.rect()).adjusted(1, 1, -1, -1), 15, 15)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#ffffff"))
            painter.drawRoundedRect(self._thumb_rect(), 13, 13)
            return True
        return super().eventFilter(obj, event)


class CheckBox(FluentCheckBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._check_draw = QVariantAnimation(self)
        self._check_draw.setDuration(390)
        self._check_draw.setEasingCurve(spring_curve(160, 20, 390))
        self._check_draw.valueChanged.connect(lambda _: self.update())
        self.stateChanged.connect(self._animate_check)

    def _animate_check(self, state):
        self._check_draw.stop()
        if state == Qt.CheckState.Checked.value and self.isVisible() and motion_enabled(self):
            self._check_draw.setStartValue(0.0)
            self._check_draw.setEndValue(1.0)
            self._check_draw.start()

    def paintEvent(self, event):
        if self._check_draw.state() != QAbstractAnimation.State.Running or not self.isChecked():
            super().paintEvent(event)
            return
        QCheckBox.paintEvent(self, event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = QRectF(self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self._borderColor())
        painter.setBrush(self._backgroundColor())
        painter.drawRoundedRect(rect, 4.5, 4.5)
        points = [
            QPointF(rect.left() + rect.width() * x, rect.top() + rect.height() * y)
            for x, y in ((.26, .51), (.43, .68), (.75, .33))
        ]
        progress = max(0, min(1, self._check_draw.currentValue()))
        path = QPainterPath(points[0])
        if progress < .33:
            path.lineTo(points[0] + (points[1] - points[0]) * (progress / .33))
        else:
            path.lineTo(points[1])
            path.lineTo(points[1] + (points[2] - points[1]) * ((progress - .33) / .67))
        painter.setPen(QPen(QColor("#101010" if isDarkTheme() else "#ffffff"), 1.7,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)


class _NumberRoll(QGraphicsEffect):
    progress = 1.0
    direction = 1

    def draw(self, painter):
        pixmap, offset = self.sourcePixmap()
        painter.save()
        painter.setClipRect(self.sourceBoundingRect())
        painter.translate(0, self.direction * 12 * (1 - self.progress))
        painter.setOpacity(.35 + .65 * self.progress)
        painter.drawPixmap(offset, pixmap)
        painter.restore()

    def advance(self, progress):
        self.progress = max(0, min(1, progress))
        self.update()


class _NumberStep:
    def stepBy(self, steps):
        previous = self.value()
        super().stepBy(steps)
        if self.value() == previous or not self.isVisible() or not motion_enabled(self):
            return
        # Animate only the editor's visual surface. The native editor owns
        # the caret, validation and value even while the transition runs.
        edit = self.lineEdit()
        if not hasattr(self, "_step_roll"):
            effect = _NumberRoll(edit)
            edit.setGraphicsEffect(effect)
            roll = QVariantAnimation(self)
            roll.setDuration(320)
            roll.setEasingCurve(spring_curve(260, 24, 320))
            roll.valueChanged.connect(effect.advance)
            roll.finished.connect(lambda: effect.setEnabled(False))
            self._step_roll = roll
        self._step_roll.stop()
        effect = edit.graphicsEffect()
        effect.direction = 1 if steps > 0 else -1
        effect.setEnabled(True)
        self._step_roll.setStartValue(0.0)
        self._step_roll.setEndValue(1.0)
        self._step_roll.start()


class SpinBox(_NumberStep, FluentSpinBox):
    pass


class DoubleSpinBox(_NumberStep, FluentDoubleSpinBox):
    pass


class Slider(FluentSlider):
    """A Jelly slider that keeps native Qt values, signals and keyboard controls."""

    def _postInit(self):
        super()._postInit()
        self.handle.hide()
        self.setMouseTracking(True)
        self._keyboard_focus = False
        self._drag_axis = None
        self._motion = JellyMotion(self)

    def setOrientation(self, orientation):
        super().setOrientation(orientation)
        if orientation == Qt.Orientation.Horizontal:
            self.setMinimumHeight(32)
        else:
            self.setMinimumWidth(32)

    def _track(self):
        vertical = self.orientation() == Qt.Orientation.Vertical
        length = self.height() if vertical else self.width()
        return QRectF(12, 0, max(1, length - 24), 6)

    def _value_at(self, event):
        track = self._track()
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), round(self._event_axis(event) - track.left()),
            round(track.width()), self._upside_down(),
        )

    def _event_axis(self, event):
        return event.position().y() if self.orientation() == Qt.Orientation.Vertical else event.position().x()

    def _upside_down(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return option.upsideDown

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self._keyboard_focus = False
        self._drag_axis = self._event_axis(event)
        self.setSliderDown(True)
        self.setSliderPosition(self._value_at(event))
        self.clicked.emit(self.sliderPosition())
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._drag_axis = self._event_axis(event)
            self.setSliderPosition(self._value_at(event))
            self.update()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event):
        if self.isSliderDown() and event.button() == Qt.MouseButton.LeftButton:
            self.setSliderPosition(self._value_at(event))
            self._drag_axis = None
            self.setSliderDown(False)
            self.update()
            event.accept()
        else:
            event.ignore()

    def focusInEvent(self, event):
        self._keyboard_focus = event.reason() != Qt.FocusReason.MouseFocusReason
        super().focusInEvent(event)

    def hideEvent(self, event):
        self._drag_axis = None
        self.setSliderDown(False)
        super().hideEvent(event)

    def keyPressEvent(self, event):
        self._keyboard_focus = True
        super().keyPressEvent(event)
        self.update()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        vertical = self.orientation() == Qt.Orientation.Vertical
        track = self._track()
        cross = (self.width() if vertical else self.height()) / 2 - 3
        value = self.sliderPosition()
        backwards = self._upside_down()
        distance = QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value,
                                                 round(track.width()), backwards)
        active = self.isEnabled() and (self.isSliderDown() or (self.hasFocus() and self._keyboard_focus))
        target = track.left() + distance
        if self._drag_axis is not None and not track.left() <= self._drag_axis <= track.right():
            target = rubber_position(self._drag_axis, track.left(), track.right())
        x = self._motion.position(track, target, active, self.isSliderDown(),
                                  hovered=self.underMouse() and self.isEnabled())
        fill_x = max(track.left(), min(track.right(), x))
        accent = QColor(self.darkGrooveColor if isDarkTheme() else self.lightGrooveColor)
        if not accent.isValid():
            accent = themeColor()
        if not self.isEnabled():
            painter.setOpacity(.52)

        painter.save()
        if vertical:
            painter.setTransform(QTransform(0, 1, 1, 0, 0, 0), True)
        rail = track.translated(0, cross - 3)
        painter.setBrush(rail_color())
        painter.drawRoundedRect(rail, 3, 3)
        low, high = (fill_x, track.right()) if backwards else (track.left(), fill_x)
        painter.setBrush(accent)
        if high > low:
            painter.drawRoundedRect(QRectF(low, rail.top(), high - low, 6), 3, 3)
        if track.width() >= 75:
            for tick in range(21):
                mark = track.left() + track.width() * tick / 20
                reached = mark >= x if backwards else mark <= x
                painter.setBrush(accent if reached else rail_color())
                painter.drawRoundedRect(QRectF(mark - .75, cross + 8, 1.5,
                                               5 if tick % 5 == 0 else 3), .75, .75)
        painter.restore()
        center = QPointF(cross, x) if vertical else QPointF(x, cross)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            ring = QColor(accent)
            ring.setAlpha(110)
            painter.setPen(QPen(ring, 1.5))
            painter.drawEllipse(center, 13, 13)
        self._motion.draw(painter, center, str(value), radius=9, accent=accent, vertical=vertical)
