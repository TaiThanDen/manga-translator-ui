import _bootstrap  # noqa: F401

from types import SimpleNamespace

import cv2
import numpy as np
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from editor.document_state import DocumentSnapshot
from editor.editor_controller import EditorController
from editor.editor_model import EditorModel
from editor.editor_logic import EditorLogic
from services import ServiceManager
from services.config_service import ConfigService
from services.history_service import EditorStateManager
from services.render_parameter_service import RenderParameterService
from ui.editor.view import EditorView


class EditorApp(QObject):
    render_setting_changed = pyqtSignal(str, object)


def test_editor_lettering_redraws_and_undoes_an_editable_region_and_clean_layer(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    services = {"history": EditorStateManager(), "config": ConfigService(str(tmp_path))}
    monkeypatch.setattr(ServiceManager, "_container", SimpleNamespace(get_service=services.get))
    services["render_parameter"] = RenderParameterService()
    monkeypatch.setattr("desktop_qt_ui.ui.mangat_lettering_view.EglWave.available", lambda: False)
    model = EditorModel()
    source = np.full((330, 480, 3), 181, dtype=np.uint8)
    cv2.putText(source, "OLD", (38, 235), cv2.FONT_HERSHEY_SIMPLEX, .6, (12, 12, 12), 2)
    data = dict(translation="CHÚ Ý NGAY!", texts=["NOTE"], center=[104, 120], font_size=17,
                lines=[[[50, 105], [158, 105], [158, 135], [50, 135]]],
                render_box_rect_local=[-54, -15, 54, 15], direction="h",
                fg_colors=[25, 25, 25], target_lang="VIN")
    controller = EditorController(model)
    app_logic = EditorApp()
    view = EditorView(app_logic, model, controller, EditorLogic(controller))
    view.resize(1000, 700)
    view.show()
    view.activateWindow()
    model.apply_document_snapshot(DocumentSnapshot(str(tmp_path / "page.png"), source, regions=[data]))
    app.processEvents()
    review = view.lettering
    canvas = view.graphics_view.viewport()

    def wait_for(phase):
        for _ in range(300):
            QTest.qWait(8)
            if review.overlay and review.overlay.phase == phase:
                return
        raise AssertionError(review.hint.text())

    def point(x, y):
        return review.overlay.target((x, y, x, y)).topLeft().toPoint()

    def outline(button, vertices):
        button.click()
        start, *more = [point(*vertex) for vertex in vertices]
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        for vertex in more:
            QTest.mouseMove(canvas, vertex)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=start)
        wait_for("review")
        assert review.confirm.isEnabled(), review.hint.text()

    try:
        QTest.mouseClick(review.toggle, Qt.MouseButton.LeftButton)
        wait_for("fallback_wave")
        wait_for("pick")
        assert review.overlay.parentWidget() is canvas
        before = model.get_region_by_index(0)
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point(104, 120))
        wait_for("dust")
        wait_for("reveal")
        wait_for("review")
        outline(review.choose_target, [(245, 90), (418, 90), (434, 240), (250, 260)])
        outline(review.choose_erase, [(27, 210), (88, 209), (90, 242), (27, 244)])
        assert review.draft["reader_drawn_target"]
        assert review.revision.cleaned is not None
        assert review.undo_shortcut.isEnabled()
        QTest.keyClick(canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        wait_for("review")
        assert not review.erase_outlines
        QTest.keyClick(canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        wait_for("review")
        assert review.revision.cleaned is not None
        assert model.get_paint_overlay_image() is None
        assert model.get_region_by_index(0) == before
        review.confirm.click()
        assert review.overlay is None
        assert view.shortcut_manager.get_shortcut("undo").isEnabled()
        after = model.get_region_by_index(0)
        assert " ".join(after["translation"].split()) == data["translation"]
        assert after["white_frame_rect_local"][0] > 100
        assert model.get_paint_overlay_image()[230, 47, 3] == 255
        controller.undo()
        assert model.get_region_by_index(0) == before
        assert model.get_paint_overlay_image() is None
        controller.redo()
        assert model.get_region_by_index(0) == after
        assert model.get_paint_overlay_image()[230, 47, 3] == 255
    finally:
        view.close()
        app.processEvents()


def test_lettering_wave_allows_full_playback_after_slow_startup():
    from desktop_qt_ui.ui import mangat_lettering_view
    from PyQt6.QtGui import QImage

    app = QApplication.instance() or QApplication([])
    overlay = mangat_lettering_view.LetteringOverlay(None, SimpleNamespace(translated=np.zeros(
        (32, 32, 3), dtype=np.uint8,
    ), regions=[]))
    overlay.transition("wave")
    wave = SimpleNamespace(
        started=103.9, completed=False, image=QImage(),
        tick=lambda now: None, close=lambda: None,
    )
    overlay.wave = wave

    overlay.tick_wave(4.1)
    assert overlay.phase == "wave"
    assert overlay.wave is wave

    wave.completed = True
    overlay.tick_wave(7.6)
    assert overlay.phase == "pick"
    assert overlay.wave is None
    overlay.close()
    app.processEvents()
