import sys

from PyQt6.QtCore import QEvent, Qt


_RESIZE_CURSORS = {
    Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor,
    Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
    Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor,
    Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
    Qt.Edge.TopEdge | Qt.Edge.LeftEdge: Qt.CursorShape.SizeFDiagCursor,
    Qt.Edge.BottomEdge | Qt.Edge.RightEdge: Qt.CursorShape.SizeFDiagCursor,
    Qt.Edge.TopEdge | Qt.Edge.RightEdge: Qt.CursorShape.SizeBDiagCursor,
    Qt.Edge.BottomEdge | Qt.Edge.LeftEdge: Qt.CursorShape.SizeBDiagCursor,
}


class FramelessResizeMixin:
    """Keep Linux resize hit testing and cursor changes local to each window."""

    def __init__(self, *args, **kwargs):
        self._resize_cursor = None
        super().__init__(*args, **kwargs)
        if sys.platform.startswith("linux"):
            self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def eventFilter(self, obj, event):
        if not sys.platform.startswith("linux"):
            return super().eventFilter(obj, event)

        # Replace qframelesswindow's Linux application-wide mouse handling.
        # HoverMove reaches the window even over children without mouse tracking.
        event_type = event.type()
        if obj is self:
            if event_type in (QEvent.Type.HoverEnter, QEvent.Type.HoverMove):
                edges = self._resize_edges(event.position().toPoint())
                self._set_resize_cursor(_RESIZE_CURSORS.get(edges))
            elif event_type in (QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
                self._set_resize_cursor(None)

        if (
            event_type == QEvent.Type.MouseButtonPress
            and obj in (self, self.titleBar)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = event.position().toPoint()
            if obj is self.titleBar:
                pos = obj.mapTo(self, pos)
            edges = self._resize_edges(pos)
            window = self.windowHandle()
            if edges and window is not None and window.startSystemResize(edges):
                return True

        return False

    def _resize_edges(self, pos):
        edges = Qt.Edge(0)
        if (
            not self._isResizeEnabled
            or self.isMaximized()
            or self.isFullScreen()
            or not self.rect().contains(pos)
        ):
            return edges

        if pos.x() < self.BORDER_WIDTH:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - self.BORDER_WIDTH:
            edges |= Qt.Edge.RightEdge
        if pos.y() < self.BORDER_WIDTH:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - self.BORDER_WIDTH:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _set_resize_cursor(self, cursor):
        if cursor == self._resize_cursor:
            return
        self._resize_cursor = cursor
        if cursor is None:
            self.unsetCursor()
        else:
            self.setCursor(cursor)
