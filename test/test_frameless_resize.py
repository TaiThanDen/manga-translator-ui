import _bootstrap  # noqa: F401

import sys
import unittest

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from qfluentwidgets import FluentWindow

from desktop_qt_ui.ui.frameless_resize import FramelessResizeMixin


class ResizeWindow(FramelessResizeMixin, FluentWindow):
    pass


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux frameless window")
class FramelessResizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_edge_cursor_clears_over_content_without_mouse_tracking(self):
        window = ResizeWindow()
        self.addCleanup(self.close_window, window)
        window.resize(500, 400)
        content = QWidget(window)
        content.setGeometry(50, 65, 300, 300)
        window.show()
        self.app.processEvents()

        QTest.mouseMove(window.windowHandle(), QPoint(100, window.height() - 2))
        self.assertEqual(window.cursor().shape(), Qt.CursorShape.SizeVerCursor)

        QTest.mouseMove(window.windowHandle(), QPoint(230, 230))
        self.assertEqual(content.cursor().shape(), Qt.CursorShape.ArrowCursor)

        QTest.mouseMove(window.windowHandle(), QPoint(1, 150))
        self.assertEqual(window.cursor().shape(), Qt.CursorShape.SizeHorCursor)
        window.showFullScreen()
        self.assertEqual(window.cursor().shape(), Qt.CursorShape.ArrowCursor)

    @staticmethod
    def close_window(window):
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
