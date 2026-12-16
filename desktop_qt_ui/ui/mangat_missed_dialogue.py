"""Select, translate and review one missed dialogue region in Reader."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

import numpy as np
from PIL import Image
from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QProcess, QTimer, Qt
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, PrimaryPushButton, PushButton

from desktop_qt_ui.mangat_lettering import DialoguePreview, publish_lettering
from desktop_qt_ui.mangat_missed_dialogue import (
    SelectionError, load_page, merge_draft, preview_stored_dialogue, stored_dialogue,
)
from desktop_qt_ui.ui.mangat_import_mosaic import REVEAL_MS
from desktop_qt_ui.ui.mangat_lettering_view import (
    DUST_SECONDS, FALLBACK_WAVE_SECONDS, LetteringOverlay, _image, place_region_actions,
)


class MissedDialogue(QObject):
    def __init__(self, reader, language, path, prepare_config, layout):
        super().__init__(reader)
        self.key = reader.chapter_id, language, reader.index, path
        self.page = load_page(reader.pages[reader.index], path)
        self.prepare_config = prepare_config
        self.reader = reader
        self.bounds = self.draft = self.rows = self.workspace = self.anchor = None
        self.closing = self.expired = False
        self.render_future = self.saved_region = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-dialogue-preview")
        viewport, _ = reader.lettering_artwork()
        self.overlay = LetteringOverlay(viewport, self.page)
        self.overlay.choosing_destination = True
        self.panel = QWidget()
        controls = QVBoxLayout(self.panel)
        controls.setContentsMargins(0, 2, 0, 2)
        self.hint = CaptionLabel("Kéo một khung quanh ô thoại ngay trên trang.")
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        controls.addWidget(self.hint)
        self.actions = QWidget(viewport)
        self.actions.hide()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(5)
        cancel = PushButton("Hủy")
        cancel.clicked.connect(self.cancel)
        actions.addWidget(cancel)
        self.confirm = PrimaryPushButton("Xác nhận")
        self.confirm.setEnabled(False)
        self.confirm.clicked.connect(self.save)
        actions.addWidget(self.confirm)
        layout.insertWidget(layout.indexOf(reader.missed_dialogue_button) + 1, self.panel)

        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(Path(__file__).resolve().parents[2]))
        self.process.setStandardOutputFile(QProcess.nullDevice())
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.deadline = QTimer(self, singleShot=True, interval=180_000)
        self.deadline.timeout.connect(self.timed_out)
        self.animation = QTimer(self, interval=16)
        self.animation.timeout.connect(self.animate)

    def start(self):
        self.sync()
        self.panel.show()
        QTimer.singleShot(0, self.show_controls)
        if self.overlay.isVisible():
            self.overlay.begin()
        if self.overlay.animating:
            self.animation.start()

    def show_controls(self):
        if not self.closing and self.panel.isVisible():
            self.reader.reader_tools.ensureWidgetVisible(self.panel, 0, 8)

    def place_actions(self):
        overlay = self.overlay
        if self.bounds is None or not overlay.isVisible() or self.anchor is not None:
            self.actions.hide()
            return
        viewport = overlay.parentWidget()
        available = viewport.rect().adjusted(8, 8, -8, -12)
        panel = self.reader.reader_panel
        if panel.isVisible() and panel.is_open:
            panel_left = viewport.mapFromGlobal(panel.mapToGlobal(QPoint())).x()
            available.setRight(min(available.right(), panel_left - 8))
        place_region_actions(self.actions, viewport, available, overlay.target(self.bounds).toAlignedRect())

    def sync(self):
        viewport, bounds = self.reader.lettering_artwork()
        if bounds.isEmpty() or not bounds.intersects(viewport.rect()):
            self.overlay.hide()
        else:
            self.overlay.place(viewport, bounds)
        self.place_actions()

    def draw_event(self, event):
        kind = event.type()
        press = kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
        release = kind == QEvent.Type.MouseButtonRelease
        moving = kind == QEvent.Type.MouseMove and self.anchor is not None
        if not (moving or ((press or release) and event.button() == Qt.MouseButton.LeftButton)):
            return False
        overlay = self.overlay
        pos = overlay.mapFromGlobal(event.globalPosition().toPoint())
        bounds = overlay.bounds
        if press and (not overlay.isVisible() or not bounds.contains(QPointF(pos))):
            return True
        if press and overlay.phase in {"wave", "fallback_wave"}:
            overlay.close_wave()
            overlay.transition("pick")
        if overlay.phase not in {"pick", "review"} or bounds.isEmpty():
            return True
        point = (max(0, min(overlay.art.width(), round((pos.x()-bounds.x())*overlay.art.width()/bounds.width()))),
                 max(0, min(overlay.art.height(), round((pos.y()-bounds.y())*overlay.art.height()/bounds.height()))))
        if press:
            self.anchor = point
            self.actions.hide()
        elif self.anchor is not None:
            x, y = self.anchor
            right, bottom = point
            if point != self.anchor or overlay.drawing_action:
                overlay.active = None
                overlay.drawing_action = "target"
                overlay.outline = [(x, y), (right, y), (right, bottom), (x, bottom)]
                overlay.update()
                if release:
                    self.anchor = None
                    self.select((min(x, right), min(y, bottom), max(x, right), max(y, bottom)))
            if release:
                self.anchor = None
                self.place_actions()
        return True

    def select(self, bounds):
        self.bounds, self.draft, self.rows, self.saved_region = bounds, None, None, None
        self.confirm.setEnabled(False)
        x, y, right, bottom = bounds
        if min(right - x, bottom - y) < 12:
            self.hint.setText("Hãy kéo một khung bao trọn chữ trong ô thoại.")
            return
        try:
            stored = stored_dialogue(self.page, bounds, self.key[1])
            if stored:
                self.saved_region, regions = stored
                self.begin_preview(bounds, "Đang dàn lại lời dịch đã lưu…")
                render = self.reader.logic.config_service.get_config().render
                font = getattr(render, "mangat_reader_font_family", "") or render.font_family
                self.render_future = self.executor.submit(preview_stored_dialogue, self.page, self.saved_region, regions, font)
                return
            settings = self.prepare_config().model_dump(mode="json")
        except SelectionError as error:
            self.finish_attempt(str(error))
            return
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
            self.finish_attempt("Không chuẩn bị được cấu hình dịch. Hãy kiểm tra Cài đặt.")
            return

        if self.closing:
            return
        self.begin_preview(bounds, "Đang nhận diện, dịch và dàn chữ trong vùng đã chọn…")
        self.expired = False
        source = self.page.source[y:bottom, x:right]
        try:
            self.workspace = TemporaryDirectory(prefix="mangat-dialogue-")
            folder = Path(self.workspace.name)
            Image.fromarray(source).save(folder / "source.png")
            entry = os.environ.get("MANGAT_INSTALLED_ENTRY")
            args = (["-I", "-B", entry, "--missed-dialogue"] if entry
                    else ["-m", "desktop_qt_ui.mangat_missed_dialogue"])
            request = json.dumps({
                "folder": str(folder), "settings": settings,
                "concurrent": bool(self.reader.active_translation),
            }).encode("utf-8")
            self.process.start(sys.executable, args)
            self.process.write(request)
            self.process.closeWriteChannel()
            self.deadline.start()
        except OSError:
            self.finish_attempt("Không tạo được bản xem trước. Hãy thử lại.")

    def begin_preview(self, bounds, message):
        self.hint.setText(message)
        self.overlay.drawing_action = None
        self.overlay.outline = []
        x, y, right, bottom = bounds
        old = self.page.translated[y:bottom, x:right]
        self.overlay.redraw(SimpleNamespace(index=self.key[2], bounds=bounds), old, old)
        self.place_actions()
        self.animation.start()

    def animate(self):
        if self.render_future is not None and self.render_future.done():
            future, self.render_future = self.render_future, None
            try:
                draft = future.result()
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
                self.finish_attempt(str(error))
            else:
                self.present(draft, "Đã dùng lời dịch lưu trên trang. Bấm Xác nhận để lưu.")

        overlay = self.overlay
        elapsed = monotonic() - overlay.started
        if overlay.image_fx and overlay.active and not overlay.image_fx.step(
            overlay.target(overlay.active.bounds).toRect(), overlay.phase in ("loading", "reveal"),
        ):
            overlay.close_image_fx()
        if overlay.phase == "wave":
            overlay.tick_wave(elapsed)
        elif overlay.phase == "fallback_wave" and elapsed >= FALLBACK_WAVE_SECONDS:
            overlay.transition("pick")
        elif overlay.phase == "dust" and elapsed >= DUST_SECONDS:
            overlay.transition("loading")
        elif overlay.phase == "reveal":
            if ((overlay.image_fx and overlay.image_fx.state == "visible")
                    or (overlay.image_fx is None and elapsed * 1000 >= REVEAL_MS)):
                overlay.finish_reveal()
                self.confirm.setEnabled(True)
                self.place_actions()
        if overlay.phase in {"pick", "review"}:
            self.animation.stop()
        overlay.update()

    def finished(self, code, _exit_status):
        if self.closing or self.workspace is None:
            return
        if self.expired:
            self.finish_attempt("Dịch vùng chọn quá thời gian. Hãy thử lại.")
            return
        if code:
            self.finish_attempt("Không chạy được OCR hoặc trình dịch đã cấu hình. Hãy thử lại.")
            return
        try:
            folder = Path(self.workspace.name)
            message = json.loads((folder / "status.json").read_text(encoding="utf-8"))
            if message:
                self.finish_attempt(message)
                return
            with Image.open(folder / "rendered.png") as rendered, Image.open(folder / "clean.png") as clean:
                rows = json.loads((folder / "regions.json").read_text(encoding="utf-8"))
                pixels, background, self.rows = merge_draft(
                    self.page, self.bounds, np.asarray(rendered), np.asarray(clean), rows,
                )
        except SelectionError as error:
            self.finish_attempt(str(error))
            return
        except (OSError, ValueError, TypeError, KeyError):
            self.finish_attempt("Không đọc được bản xem trước. Hãy thử lại.")
            return
        self.finish_attempt()
        draft = DialoguePreview(self.bounds, pixels, background, {}, cleaned=background)
        fallback = [(row.get("reader_layout_fallback") or {}).get("text") for row in self.rows]
        fallback = "\n".join(line for line in fallback if line)
        self.present(draft, "Xem trước bản dịch. Bấm Xác nhận để lưu."
                     if not fallback else f"Phần chữ chưa dàn được lên ảnh sẽ lưu trong Chữ trang này.\n{fallback}")

    def present(self, draft, message):
        self.draft = draft
        self.hint.setText(message)
        overlay = self.overlay
        overlay.active = SimpleNamespace(index=self.key[2], bounds=draft.bounds)
        overlay.cleaned = _image(draft.background)
        overlay.incoming = _image(draft.pixels)
        if overlay.image_fx and overlay.image_fx.state == "loading":
            overlay.image_fx.reveal(overlay.incoming)
        else:
            overlay.close_image_fx()
        if overlay.animating:
            overlay.transition("reveal")
            self.animation.start()
        else:
            overlay.finish_reveal()
            self.confirm.setEnabled(True)
            self.place_actions()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart and not self.closing:
            self.finish_attempt("Không khởi động được tác vụ dịch vùng chọn.")

    def timed_out(self):
        self.expired = True
        self.process.kill()

    def finish_attempt(self, message=""):
        self.deadline.stop()
        if self.workspace is not None:
            self.workspace.cleanup()
            self.workspace = None
        if message:
            self.hint.setText(message)
            self.overlay.close_image_fx()
            self.overlay.active = None
            self.overlay.transition("pick")
            self.place_actions()

    def save(self):
        if self.draft is None:
            return
        try:
            publish_lettering(
                *self.key, self.page, self.saved_region, self.draft.pixels, self.draft.data,
                revision=self.draft, added_regions=self.rows or (),
            )
        except (OSError, sqlite3.Error, ValueError) as error:
            self.hint.setText(str(error))
            return
        self.cancel()
        self.reader.render_page()
        self.reader.status.setText("Đã lưu bản dịch ô thoại.")

    def cancel(self):
        if self.closing:
            return
        self.closing = True
        if self.reader.missed_dialogue is self:
            self.reader.missed_dialogue = None
        self.reader.fullscreen_escape.setEnabled(self.reader.fullscreen_state is not None)
        self.animation.stop()
        self.deadline.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
        self.finish_attempt()
        self.overlay.close_wave()
        self.overlay.close_image_fx()
        self.overlay.hide()
        self.overlay.deleteLater()
        self.actions.hide()
        self.actions.deleteLater()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.panel.hide()
        self.panel.deleteLater()
        self.deleteLater()
