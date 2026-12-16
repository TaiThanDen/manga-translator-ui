import asyncio
import base64
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import _bootstrap  # noqa: F401
import cv2
import numpy as np
import pytest
from PIL import Image

from desktop_qt_ui import mangat_native
from desktop_qt_ui.mangat_art_repair import (
    ai_patch, configured_repair_provider, match_and_repair_seam, recover_source_art, redraw_with_transition,
)


def test_art_search_returns_selected_image(tmp_path):
    job = "1"*32
    folder = tmp_path/"art-search"
    folder.mkdir()
    (folder/"active").write_text(job)
    Image.new("RGB", (32, 16)).save(folder/(job+".jpg"))
    with patch.object(mangat_native, "settings_dir", return_value=tmp_path):
        query = mangat_native.handle_request({"kind": "art-query"})
        mangat_native.handle_request(dict(query, kind="art-result"))
        assert (folder/(job+".result")).read_bytes() == base64.b64decode(query["image"])


def test_gemini_receives_mask_and_context():
    from manga_translator.rendering import model_api_renderer
    model = AsyncMock()
    model._request_rendered_image.return_value = Image.new("RGB", (128, 128), "white")
    image = np.zeros((128,128,3), np.uint8)
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[25:45, 25:45] = 255
    with patch.object(model_api_renderer, "get_api_renderer", return_value=model):
        result = asyncio.run(ai_patch(None, "gemini_renderer", image, mask, [255-image]))
    sheet = model._request_rendered_image.await_args.args[0]
    assert sheet.getpixel((512+120,120)) == (255,255,255)
    assert sheet.getpixel((512,0)) == (0,0,0)
    assert result.shape == image.shape



def test_openai_sends_aligned_png_and_alpha_mask():
    from manga_translator.rendering.model_api_renderer import OpenAIRenderer
    from manga_translator.config import Config

    renderer = OpenAIRenderer()
    original = np.full((70, 100, 3), 140, np.uint8)
    mask = np.zeros(original.shape[:2], np.uint8)
    mask[25:45, 35:55] = 255
    output = BytesIO()
    Image.new("RGB", (100, 100), "white").save(output, format="PNG")
    response = Mock(status_code=200)
    response.json.return_value = {"data": [{"b64_json": base64.b64encode(output.getvalue()).decode()}]}
    renderer.client = Mock(session=Mock(post=AsyncMock(return_value=response)))
    renderer.ensure_client = AsyncMock()
    renderer._close_current_client = AsyncMock()
    renderer.api_key = "fixture"
    renderer.base_url = "https://fixture.example/v1"
    renderer.model_name = "image-model"
    request = renderer.client.session.post
    with (patch("curl_cffi.CurlMime") as mime,
          patch("manga_translator.rendering.model_api_renderer.get_api_renderer", return_value=renderer)):
        result = asyncio.run(ai_patch(Config(), "openai_renderer", original, mask, [original]))
    parts = [call.kwargs for call in mime.return_value.addpart.call_args_list]
    assert [part["name"] for part in parts] == ["image[]", "image[]", "mask"]
    assert request.await_args.args == ("https://fixture.example/v1/images/edits",)
    target = Image.open(BytesIO(parts[0]["data"]))
    edit_mask = Image.open(BytesIO(parts[2]["data"]))
    assert target.size == edit_mask.size == (100, 100)
    assert edit_mask.mode == "RGBA"
    alpha = np.array(edit_mask.getchannel("A"))
    assert np.array_equal(alpha[15:85], 255 - mask)
    assert np.all(alpha[:15] == 255)
    assert target.getpixel((35, 40)) == (255, 255, 255)
    assert target.getpixel((10, 40)) == (140, 140, 140)
    assert result.shape == original.shape


def test_reference_repair_limits_lama_to_inside_seam():
    original = np.full((80, 100, 3), 140, np.uint8)
    aligned = np.full_like(original, 80)
    mask = np.zeros(original.shape[:2], np.uint8)
    mask[10:70, 10:90] = 255
    async def paint_seam(composite, seam, config):
        assert np.all(composite[mask > 0] == 80)
        return np.full_like(composite, 220)

    with (patch("desktop_qt_ui.mangat_art_repair.match_reference", return_value=aligned),
          patch("desktop_qt_ui.mangat_art_repair.local_patch", side_effect=paint_seam) as lama):
        result = asyncio.run(match_and_repair_seam(original, original, aligned, mask, None))
    _, seam, _ = lama.await_args.args
    assert np.array_equal(result[mask == 0], original[mask == 0])
    assert np.all(result[(mask > 0) & (seam == 0)] == 80)
    assert np.all(result[seam > 0] > 80)
    assert not np.any(seam[mask == 0])



def test_ai_redraw_blends_transition_and_protects_translated_ink():
    source = np.full((120, 160, 3), 100, np.uint8)
    displayed = source.copy()
    displayed[40, 55] = 0
    mask = np.zeros(source.shape[:2], np.uint8)
    mask[45:75, 50:110] = 255
    generated = np.full_like(source, 240)
    with patch("desktop_qt_ui.mangat_art_repair.ai_patch", new_callable=AsyncMock) as request:
        request.return_value = generated
        result = asyncio.run(redraw_with_transition(None, "openai_renderer", source, displayed, mask, []))
    edit = request.await_args.args[3]
    clear = request.await_args.kwargs["clear_mask"]
    assert edit[30, 55] == 255 and clear[30, 55] == 0
    assert clear[43, 55] == 255
    assert np.all(result[mask > 0] == 240)
    assert 100 < result[30, 55, 0] < result[37, 55, 0] < 240
    assert np.all(result[40, 55] == 0)
    assert np.array_equal(result[edit == 0], displayed[edit == 0])
    with patch("desktop_qt_ui.mangat_art_repair.ai_patch", new_callable=AsyncMock) as request:
        request.return_value = generated
        strict = asyncio.run(redraw_with_transition(None, "openai_renderer", source, displayed, mask, [], feather=False))
    assert np.array_equal(strict[mask == 0], displayed[mask == 0])



def test_auto_repair_preference_and_source_evidence():
    from manga_translator.config import Config, Renderer

    config = Config()
    available = {Renderer.gemini_renderer}
    def renderer(provider):
        return Mock(**{"_read_runtime_config.return_value.api_key": "fixture" if provider in available else None})

    with patch("manga_translator.rendering.model_api_renderer.get_api_renderer", side_effect=renderer):
        assert configured_repair_provider(config) == "gemini_renderer"
        available.add(Renderer.openai_renderer)
        assert configured_repair_provider(config) == "openai_renderer"
        config.render.renderer = Renderer.gemini_renderer
        assert configured_repair_provider(config) == "gemini_renderer"

    original = np.full((80, 80, 3), 240, np.uint8)
    original[28:50, 30:42] = 28
    displayed = np.full_like(original, 240)
    mask = np.zeros(original.shape[:2], np.uint8)
    mask[20:60, 20:60] = 255
    assert recover_source_art(original, original.copy(), mask) is None
    assert np.array_equal(recover_source_art(original, displayed, mask), original)


def test_select_repair_and_save_translation(tmp_path):
    from types import SimpleNamespace
    from PyQt6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from desktop_qt_ui.ui import mangat_art_repair as ui
    from desktop_qt_ui.ui import mangat_lettering_view as view
    import sqlite3

    app = QApplication.instance() or QApplication([])
    original = tmp_path/"page.png"
    current = tmp_path/"translated.png"
    src = np.full((120,100,3), 240, np.uint8)
    base = src.copy()
    base[35:80,30:70] = 12
    Image.fromarray(src).save(original)
    Image.fromarray(base).save(current)
    class Canvas(QWidget):
        def event(self, event):
            if getattr(self, "repair", None) and self.repair.draw_event(event):
                return True
            return super().event(event)

    reader = QWidget()
    reader.index, reader.chapter_id, reader.pages = 0, "chapter", [str(original)]
    reader.version = SimpleNamespace(currentData=lambda: "VIN")
    reader.saved_translation_paths = lambda *_: {0:str(current)}
    reader.fullscreen_escape = Mock()
    reader.fullscreen_state = None
    reader.render_page = Mock()
    reader.reader_panel = QWidget()
    tools = QVBoxLayout(reader)
    reader.art_repair_button = QPushButton("Vẽ lại vùng tranh")
    tools.addWidget(reader.art_repair_button)
    canvas = Canvas()
    canvas.setFixedSize(500, 600)
    tools.addWidget(canvas)
    reader.lettering_artwork = lambda: (canvas, canvas.rect())
    reader.show()
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE translations(chapter,language,page,path)")
        db.execute("INSERT INTO translations VALUES ('chapter','VIN',0,?)",(str(current),))
        with patch.object(ui, "database", return_value=db), patch.object(ui, "settings_dir", return_value=tmp_path):
            repair = reader.art_repair = canvas.repair = ui.Repair(reader, tools)
            repair.overlay.animating = True
            with patch.object(view.EglWave, "available", return_value=False):
                repair.start()
            assert repair.overlay.phase == "fallback_wave"
            app.processEvents()
            assert repair.overlay.parentWidget() is canvas
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(150, 175))
            QTest.mouseMove(canvas, QPoint(345, 395))
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QPoint(345, 395))
            assert np.count_nonzero(repair.mask)==45*40
            assert repair.advanced.isHidden()
            with patch.object(ui, "configured_repair_provider") as provider:
                QTest.mouseClick(repair.auto_button, Qt.MouseButton.LeftButton)
                provider.assert_not_called()
            assert repair.preview is not None
            assert "bản nguồn" in repair.status.text()
            assert repair.actions.parentWidget() is canvas
            assert repair.actions.y() > repair.overlay.target(repair.selection).bottom()
            assert repair.overlay.phase == "dust"
            for _ in range(120):
                if repair.overlay.phase == "review":
                    break
                QTest.qWait(25)
            assert repair.overlay.phase == "review"
            QTest.mouseClick(repair.save_button, Qt.MouseButton.LeftButton)
            assert reader.art_repair is None
            reader.render_page.assert_called_once()
            output = Path(db.execute("SELECT path FROM translations").fetchone()[0])
            assert output != current
            assert np.array_equal(np.array(Image.open(output)), src)



@pytest.mark.parametrize("status", [400, 500, 503])
def test_openai_edits_aligned_reference_after_server_error(status):
    from manga_translator.config import Config
    from manga_translator.utils.openai_image_interface import ImageEditHTTPError

    image = np.full((90, 120, 3), 235, np.uint8)
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[30:50, 40:80] = 255
    reference = np.full_like(image, 95)
    renderer = AsyncMock()
    renderer.logger = Mock()
    primary_error = ImageEditHTTPError(status, "fixture")
    request = AsyncMock(side_effect=[primary_error, Image.new("RGB", (120, 90), (95,)*3)])
    with (patch("manga_translator.rendering.model_api_renderer.get_api_renderer", return_value=renderer),
          patch("desktop_qt_ui.mangat_art_repair.match_reference", return_value=reference) as align,
          patch("desktop_qt_ui.mangat_art_repair._openai_patch", new=request)):
        result = asyncio.run(redraw_with_transition(Config(), "openai_renderer", image, image, mask,
                                                   [reference], feather=False))
    align.assert_called_once()
    first, second = request.await_args_list
    assert first.args[5]
    assert not second.args[5] and second.kwargs["guided"]
    assert second.args[2].getpixel((45, 35)) == (95,)*3
    assert not second.args[4].any()
    assert np.array_equal(result[mask == 0], image[mask == 0])


def test_openai_reports_quota_without_retrying_the_same_endpoint():
    from manga_translator.config import Config
    from manga_translator.utils.openai_image_interface import ImageEditHTTPError

    image = np.full((90, 120, 3), 235, np.uint8)
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[30:50, 40:80] = 255
    renderer = AsyncMock()
    request = AsyncMock(side_effect=ImageEditHTTPError(429, "fixture"))
    with (patch("manga_translator.rendering.model_api_renderer.get_api_renderer", return_value=renderer),
          patch("desktop_qt_ui.mangat_art_repair.match_reference", return_value=image),
          patch("desktop_qt_ui.mangat_art_repair._openai_patch", new=request)):
        with pytest.raises(ValueError, match="giới hạn"):
            asyncio.run(ai_patch(Config(), "openai_renderer", image, mask, [image]))
    request.assert_awaited_once()
