import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image
from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                             QProgressBar, QPushButton, QVBoxLayout, QWidget)

from desktop_qt_ui.mangat_art_repair import (
    configured_repair_provider, context_box, local_patch, match_and_repair_seam, match_reference,
    read_rgb, recover_source_art, redraw_with_transition,
)
from desktop_qt_ui.mangat_store import database, settings_dir


from desktop_qt_ui.ui.mangat_import_mosaic import REVEAL_MS
from desktop_qt_ui.ui.mangat_lettering_view import (
    DUST_SECONDS, FALLBACK_WAVE_SECONDS, LetteringOverlay, _image, place_region_actions,
)


class Repair(QObject):
    def __init__(self, reader, tools):
        super().__init__(reader)
        self.reader = reader
        self.index = reader.index
        self.chapter = reader.chapter_id
        self.language = reader.version.currentData()
        self.old = reader.saved_translation_paths(self.chapter, self.language).get(self.index)
        self.source = read_rgb(reader.pages[self.index])
        self.base = read_rgb(self.old) if self.old else self.source
        if self.base.shape != self.source.shape:
            raise ValueError("Kích thước bản nguồn và bản dịch khác nhau.")
        self.mask = np.zeros(self.base.shape[:2], np.uint8)
        self.preview = self.reference = self.future = None
        self.completion = self.show_patch
        self.job = uuid4().hex
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.anchor = self.last = self.selection = None
        self.pending_reveal = False
        self.closed = False
        viewport, _ = reader.lettering_artwork()
        self.overlay = LetteringOverlay(viewport, SimpleNamespace(translated=self.base, regions=()))
        self.overlay.choosing_destination = True
        self.panel = QWidget()
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(0, 0, 0, 0)
        tools.insertWidget(tools.indexOf(reader.art_repair_button) + 1, self.panel)
        self.status = QLabel("Bấm vào vùng hỏng hoặc kéo để khoanh vùng.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        def row(parent, actions):
            line = QHBoxLayout()
            parent.addLayout(line)
            buttons = []
            for title, action in actions:
                control = QPushButton(title)
                control.clicked.connect(lambda _, fn=action: self.run(fn))
                line.addWidget(control)
                buttons.append(control)
            return buttons

        self.actions = QWidget(viewport)
        actions_layout = QVBoxLayout(self.actions)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        self.auto_button, self.before_button, self.save_button, self.cancel_button = row(actions_layout, [
            ("Sửa tự động", self.repair_automatically),
            ("Ảnh trước khi sửa", self.before), ("Xác nhận", self.save), ("Hủy", self.cancel),
        ])
        self.actions.hide()

        advanced_toggle = QPushButton("Tùy chọn nâng cao")
        advanced_toggle.setCheckable(True)
        layout.addWidget(advanced_toggle)
        self.advanced = QWidget()
        detail = QVBoxLayout(self.advanced)
        detail.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.advanced)
        self.advanced.hide()

        self.mode = QComboBox()
        self.mode.addItems(["Chọn vùng bằng bấm hoặc kéo", "Tô thêm", "Bớt vùng"])
        detail.addWidget(self.mode)
        row(detail, [("Từ bản nguồn", lambda: self.show_patch(self.source)),
                     ("Tìm ảnh qua extension", self.search), ("Mở ảnh đối chiếu", self.pick),
                     ("Ghép ảnh", self.match)])
        row(detail, [("Ghép ảnh và vá mép bằng LaMa", self.match_with_lama), ("Vá bằng LaMa cục bộ", self.local)])
        self.provider = QComboBox()
        self.provider.addItems(["Tự chọn kết nối API ảnh", "OpenAI · API ảnh", "Gemini · API ảnh"])
        detail.addWidget(self.provider)
        self.context = QCheckBox("Gửi thêm hai trang trước và một trang sau nếu có")
        detail.addWidget(self.context)
        self.connect_edges = QCheckBox("Nối nét ở mép vùng chọn")
        self.connect_edges.setChecked(True)
        self.connect_edges.setToolTip("Cho AI sửa thêm một dải hẹp quanh vùng chọn để nối nét và chuyển sắc độ.")
        detail.addWidget(self.connect_edges)
        row(detail, [("Vẽ bằng AI", self.generate)])
        advanced_toggle.toggled.connect(self.toggle_advanced)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(500)
        self.animation = QTimer(self, interval=16)
        self.animation.timeout.connect(self.animate)
        self.refresh_actions()

    @property
    def key(self):
        return self.chapter, self.language, self.index, self.old

    def start(self):
        self.panel.show()
        tools = getattr(self.reader, "reader_tools", None)
        if tools is not None:
            QTimer.singleShot(0, lambda: not self.closed and tools.ensureWidgetVisible(self.status, 0, 8))
        self.sync()
        if self.overlay.isVisible():
            self.overlay.begin()
            self.animation.start()

    def sync(self):
        viewport, bounds = self.reader.lettering_artwork()
        if bounds.isEmpty() or not bounds.intersects(viewport.rect()):
            self.overlay.hide()
        else:
            self.overlay.place(viewport, bounds)
        self.place_actions()

    def place_actions(self):
        overlay = self.overlay
        if self.selection is None or not overlay.isVisible() or self.anchor is not None or self.last is not None:
            self.actions.hide()
            return
        viewport = overlay.parentWidget()
        available = viewport.rect().adjusted(8, 8, -8, -12)
        panel = self.reader.reader_panel
        if panel.isVisible() and panel.is_open:
            available.setRight(min(available.right(), viewport.mapFromGlobal(panel.mapToGlobal(QPoint())).x()-8))
        place_region_actions(self.actions, viewport, available, overlay.target(self.selection).toAlignedRect())

    def draw_event(self, event):
        kind = event.type()
        press = kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
        release = kind == QEvent.Type.MouseButtonRelease
        move = kind == QEvent.Type.MouseMove and (self.anchor is not None or self.last is not None)
        if not (move or ((press or release) and event.button() == Qt.MouseButton.LeftButton)):
            return False
        if self.future or self.overlay.phase in {"dust", "loading", "reveal"}:
            return True
        overlay = self.overlay
        pos = overlay.mapFromGlobal(event.globalPosition().toPoint())
        bounds = overlay.bounds
        if bounds.isEmpty() or (press and not bounds.contains(QPointF(pos))):
            return True
        if press and overlay.phase in {"wave", "fallback_wave"}:
            overlay.close_wave()
            overlay.transition("pick")
        height, width = self.mask.shape
        x = max(0, min(width-1, int((pos.x()-bounds.x())*width/bounds.width())))
        y = max(0, min(height-1, int((pos.y()-bounds.y())*height/bounds.height())))
        point = x, y
        mode = self.mode.currentIndex()
        if press:
            self.preview = None
            self.actions.hide()
            if mode == 0:
                self.anchor = point
                area = np.zeros((height+2, width+2), np.uint8)
                cv2.floodFill(self.base, area, point, 0, (15,)*3, (15,)*3,
                              cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE | (255 << 8))
                self.mask[:] = area[1:-1, 1:-1]
            else:
                self.last = point
                self.stroke(point, mode)
        elif self.anchor is not None and point != self.anchor:
            self.mask.fill(0)
            cv2.rectangle(self.mask, self.anchor, point, 255, cv2.FILLED)
        elif self.last is not None:
            self.stroke(point, mode)
        if release:
            self.anchor = self.last = None
            self.status.setText("Đã chọn vùng. Bấm Sửa tự động để xử lý.")
        self.draw()
        return True

    def stroke(self, point, mode):
        cv2.line(self.mask, self.last, point, 255 if mode == 1 else 0, max(5, min(self.mask.shape)//70))
        self.last = point

    def toggle_advanced(self, expanded):
        self.advanced.setVisible(expanded)
        if not expanded:
            self.mode.setCurrentIndex(0)


    def refresh_actions(self):
        busy = self.future is not None or self.overlay.phase in {"dust", "loading", "reveal"}
        ready = self.preview is not None and not busy
        self.progress.setVisible(busy)
        self.auto_button.setEnabled(not busy and self.selection is not None)
        self.before_button.setVisible(ready)
        self.save_button.setVisible(ready)
        self.advanced.setEnabled(not busy)
        self.place_actions()

    def draw(self):
        x, y, w, h = cv2.boundingRect(self.mask)
        self.selection = (x, y, x+w, y+h) if w else None
        self.overlay.active = None
        self.overlay.drawing_action = "target" if w else None
        self.overlay.outline = [(x, y), (x+w, y), (x+w, y+h), (x, y+h)] if w else []
        self.overlay.transition("pick")
        self.refresh_actions()

    def run(self, action):
        try:
            if action == self.cancel:
                self.cancel()
                return
            if self.future or self.closed:
                return
            context_box(self.mask)
            previous = self.preview
            action()
            if self.future:
                self.preview = None
                self.begin_reveal(previous)
        except Exception as exc:
            self.status.setText(str(exc))
        finally:
            if not self.closed:
                self.refresh_actions()

    def begin_reveal(self, previous=None):
        x, y, r, b = self.selection
        part = self.base[y:b, x:r]
        old = previous[y:b, x:r] if previous is not None else part
        self.overlay.drawing_action = None
        self.overlay.outline = []
        self.overlay.redraw(SimpleNamespace(index=self.index, bounds=self.selection), old, part)
        self.animation.start()

    def animate(self):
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
        elif overlay.phase == "loading" and self.pending_reveal:
            self.reveal_patch()
        elif overlay.phase == "reveal" and (
            (overlay.image_fx and overlay.image_fx.state == "visible")
            or (overlay.image_fx is None and elapsed * 1000 >= REVEAL_MS)
        ):
            overlay.finish_reveal()
            self.refresh_actions()
        if overlay.phase in {"pick", "review"}:
            self.animation.stop()
        overlay.update()

    def before(self):
        active = self.overlay.active
        self.set_comparison(self.base)
        QTimer.singleShot(1200, lambda: self.restore_comparison(active))

    def restore_comparison(self, active):
        if not self.closed and self.overlay.active is active and self.preview is not None:
            self.set_comparison(self.preview)

    def set_comparison(self, image):
        x, y, r, b = self.overlay.active.bounds
        self.overlay.replacement = _image(image[y:b, x:r])
        self.overlay.update()

    def show_patch(self, patch):
        self.show_preview(np.where(self.mask[:,:,None] > 0, patch, self.base))

    def show_preview(self, image, reason=""):
        self.preview = image
        overlay = self.overlay
        if overlay.phase not in {"dust", "loading"}:
            self.begin_reveal()
        x, y, w, h = cv2.boundingRect(np.any(image != self.base, axis=2).astype(np.uint8))
        a, c, r, b = self.selection
        bounds = (min(a, x), min(c, y), max(r, x+w), max(b, y+h)) if w else self.selection
        x, y, r, b = bounds
        overlay.active = SimpleNamespace(index=self.index, bounds=bounds)
        overlay.cleaned = _image(self.base[y:b, x:r])
        overlay.incoming = _image(image[y:b, x:r])
        if overlay.animating:
            self.pending_reveal = True
            self.animation.start()
        else:
            overlay.finish_reveal()
        self.refresh_actions()
        self.status.setText(f"{reason} Chọn Xác nhận để lưu." if reason else "Bản xem trước. Chọn Xác nhận để lưu.")

    def reveal_patch(self):
        self.pending_reveal = False
        overlay = self.overlay
        if overlay.image_fx and overlay.image_fx.state == "loading":
            overlay.image_fx.reveal(overlay.incoming)
        else:
            overlay.close_image_fx()
        overlay.transition("reveal")

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self.reader, "Ảnh đối chiếu", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.reference = read_rgb(path)
            self.status.setText(Path(path).name)

    def match(self):
        if self.reference is None:
            raise ValueError("Hãy chọn ảnh đối chiếu.")
        self.future = self.pool.submit(match_reference, self.source, self.reference, self.mask.copy())

    def match_with_lama(self):
        if self.reference is None:
            raise ValueError("Hãy chọn ảnh đối chiếu.")
        config = self.reader.logic.config_service.get_config()
        self.future = self.pool.submit(
            asyncio.run, match_and_repair_seam(self.source, self.base, self.reference, self.mask.copy(), config),
        )
        self.status.setText("Đang căn ảnh đối chiếu và vá mép bằng LaMa…")

    def local(self):
        config = self.reader.logic.config_service.get_config()
        self.future = self.pool.submit(asyncio.run, local_patch(self.source, self.mask.copy(), config))
        self.status.setText("Đang vá bằng LaMa trên CPU…")

    def repair_automatically(self):
        source_preview = recover_source_art(self.source, self.base, self.mask)
        if source_preview is not None:
            self.show_preview(source_preview, "Đã lấy lại nét từ bản nguồn.")
            return
        self.generate()

    def generate(self):
        refs = [] if self.reference is None else [self.reference]
        if self.context.isChecked():
            refs.extend(read_rgb(self.reader.pages[i]) for i in (self.index-2,self.index-1,self.index+1)
                        if 0 <= i < len(self.reader.pages))
        chosen = [None, "openai_renderer", "gemini_renderer"][self.provider.currentIndex()]
        config = self.reader.logic.config_service.get_config()
        selection = self.mask.copy()
        feather = self.connect_edges.isChecked()

        async def render():
            provider = chosen or configured_repair_provider(config)
            preview = await redraw_with_transition(
                config, provider, self.source, self.base, selection, refs, feather=feather,
            )
            label = "OpenAI" if provider == "openai_renderer" else "Gemini"
            return preview, f"{label} đã tạo bản xem trước."

        self.future = self.pool.submit(asyncio.run, render())
        self.completion = lambda result: self.show_preview(*result)
        self.status.setText("Đang vẽ lại bằng API ảnh đã cấu hình…")

    def search(self):
        x,y,r,b = context_box(self.mask)
        folder = settings_dir()/"art-search"
        folder.mkdir(parents=True, exist_ok=True)
        image = Image.fromarray(self.source[y:b,x:r])
        image.thumbnail((760,760))
        image.save(folder/(self.job+".jpg"), quality=80)
        (folder/"active").write_text(self.job, encoding="ascii")
        self.status.setText("Mở tiện ích MangaT và chọn Tìm ảnh đối chiếu.")

    def poll(self):
        if self.future and self.future.done():
            done, self.future = self.future, None
            show, self.completion = self.completion, self.show_patch
            try:
                show(done.result())
            except Exception as exc:
                self.draw()
                self.status.setText(str(exc))
            self.refresh_actions()
        path = settings_dir()/"art-search"/(self.job+".result")
        if path.is_file():
            try:
                self.reference = read_rgb(path)
                if self.future is None:
                    self.status.setText("Đã nhận ảnh đối chiếu. Bấm Sửa tự động để dùng ảnh làm tham chiếu.")
            except Exception as exc:
                self.status.setText(str(exc))
            finally:
                path.unlink(missing_ok=True)

    def save(self):
        if self.preview is None:
            raise ValueError("Hãy tạo bản xem trước.")
        if not self.old:
            name, _ = QFileDialog.getSaveFileName(self.reader, "Xuất bản vẽ lại", "trang-ve-lai.png", "PNG (*.png)")
            if name:
                if Path(name).resolve() in {Path(p).resolve() for p in self.reader.pages}:
                    raise ValueError("Hãy chọn tệp mới để giữ bản nguồn.")
                Image.fromarray(self.preview).save(name)
                self.applied()
            return
        old = Path(self.old)
        out = old.with_name(f"{old.stem}.repair-{self.job}.png")
        from manga_translator.utils.path_manager import find_json_path
        meta = old.with_suffix(".lettering.json")
        if not meta.exists():
            meta = find_json_path(self.reader.pages[self.index])
        try:
            Image.fromarray(self.preview).save(out)
            if meta:
                raw = json.loads(Path(meta).read_text(encoding="utf-8"))
                data = raw if "regions" in raw else next(iter(raw.values()))
                data.update(last_output_path=str(out), prior_lettering_output=str(old))
                out.with_suffix(".lettering.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with database() as db:
                if db.execute("UPDATE translations SET path=? WHERE chapter=? AND language=? AND page=? AND path=?",
                              (str(out),self.chapter,self.language,self.index,str(old))).rowcount != 1:
                    raise ValueError("Bản dịch đã thay đổi.")
        except Exception:
            out.unlink(missing_ok=True)
            out.with_suffix(".lettering.json").unlink(missing_ok=True)
            raise
        self.applied()

    def applied(self):
        self.cancel()
        self.reader.render_page()

    def cancel(self):
        if self.closed:
            return
        self.closed = True
        self.reader.art_repair = None
        self.reader.fullscreen_escape.setEnabled(self.reader.fullscreen_state is not None)
        self.timer.stop()
        self.animation.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.overlay.close_wave()
        self.overlay.close_image_fx()
        for widget in (self.overlay, self.actions, self.panel):
            widget.hide()
            widget.deleteLater()
        folder = settings_dir()/"art-search"
        for ext in (".jpg", ".result"):
            path = folder / (self.job + ext)
            if path.exists():
                try:
                    path.unlink()
                except OSError:
                    pass
        self.deleteLater()
