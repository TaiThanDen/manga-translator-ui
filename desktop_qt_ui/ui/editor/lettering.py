"""Use the shared lettering review on an editable Editor document."""

import sqlite3

import numpy as np
from PyQt6.QtCore import QEvent, QRect, Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut

from desktop_qt_ui import mangat_lettering as lettering
from desktop_qt_ui.mangat_store import database
from desktop_qt_ui.ui.mangat_lettering_view import LetteringReview
from editor.commands import DeleteRegionCommand, PaintOverlayEditCommand, UpdateRegionCommand
from editor.image_utils import image_like_to_rgb_array
from editor.paste_overlay_state import compose_paste_overlays
from editor.region_render_snapshot import RegionRenderSnapshot
from manga_translator.config import Config
from manga_translator.rendering import _paste_premultiplied_rgba, _premultiply_rgba, render
from services import get_render_parameter_service


def build_lettering_page(source, clean, regions, paint, stamp, pastes):
    if source.shape != clean.shape:
        raise ValueError("Ảnh nguồn và nền Editor khác kích thước.")
    height, width = source.shape[:2]
    clean = clean.copy()
    pasted = compose_paste_overlays(pastes, (width, height)) if pastes else None
    for layer in (paint, stamp, pasted):
        if layer is not None:
            _paste_premultiplied_rgba(clean, _premultiply_rgba(layer), 0, 0)
    translated = clean.copy()
    config = Config()
    editable = []
    for index, data in enumerate(regions):
        if not data.get("translation") or not len(data.get("lines", ())):
            continue
        data = dict(data)
        data.setdefault("center", np.asarray(data["lines"]).reshape(-1, 2).mean(0).tolist())
        data["font_size"] = max(1, int(data.get("font_size") or 24))
        snapshot = RegionRenderSnapshot.from_sources(index, data)
        points = snapshot.white_frame_world
        if points is None:
            lines = np.asarray(data["lines"]).reshape(-1, 2)
            left, top = lines.min(0)
            right, bottom = lines.max(0)
            points = np.array(((left, top), (right, top), (right, bottom), (left, bottom)))
        data["reader_repair_points"] = points.reshape(4, 2).tolist()
        region = lettering._region(index, data, width, height)
        if region is not None:
            editable.append(region)
            if not region.data.get("reader_layout_fallback"):
                block = lettering._text_block(region)
                render(translated, block, region.points, False, block.line_spacing, False, config)
    if not editable:
        raise ValueError("Trang Editor chưa có vùng chứa lời dịch để sửa.")
    protected = np.zeros((height, width), dtype=bool)
    for layer in (stamp, pasted):
        if layer is not None:
            protected |= layer[:, :, 3] > 0
    return lettering.LetteringPage(source, clean, translated, tuple(editable), {"protected_cleanup": protected})


def editor_region_data(old, revision):
    draft = revision.data
    updated = dict(old, fg_colors=draft["fg_colors"], bg_colors=draft["bg_colors"],
                   font_color="#%02x%02x%02x" % tuple(draft["fg_colors"]),
                   font_size=draft["font_size"], stroke_width=draft["stroke_width"],
                   adjust_bg_color=False)
    if "translation_rich" in draft:
        updated["translation_rich"] = draft["translation_rich"]
    if revision.note:
        points = np.asarray(draft["reader_repair_points"])
        center = np.asarray(old.get("center", draft["center"]))
        if old.get("angle"):
            source = np.asarray(draft["lines"])
            updated["lines"] = lettering._rotate(source-center, old["angle"], center).tolist()
        elif revision.merged:
            updated["lines"] = draft["lines"]
        points -= center
        rect = [*points.min(0), *points.max(0)]
        updated.update(angle=0, render_box_rect_local=rect, white_frame_rect_local=rect,
                       white_frame_quad_local=None, render_box_quad_local=None, perspective_quad=None,
                       has_custom_white_frame=True, reader_layout_fallback=None,
                       translation=draft["reader_repair_wrapped"])
        if revision.merged:
            updated.update(texts=draft["texts"], translation_pre_layout=draft["translation_pre_layout"],
                           translation_raw=draft["translation_pre_layout"])
        if "reader_drawn_target" in draft:
            updated["reader_drawn_target"] = draft["reader_drawn_target"]
    return updated


def apply_lettering_revision(model, controller, index, page, revision):
    old = model.get_region_by_index(index)
    if old is None:
        raise ValueError("Vùng chữ đã thay đổi. Hãy mở lại công cụ sửa.")
    updated = editor_region_data(old, revision)
    commands = []
    if revision.cleaned is not None:
        x, y, right, bottom = revision.bounds
        old_paint = model.get_paint_overlay_image()
        new_paint = (np.zeros((*page.clean.shape[:2], 4), dtype=np.uint8)
                     if old_paint is None else old_paint.copy())
        changed = np.any(revision.cleaned != page.clean[y:bottom, x:right], axis=2)
        patch = new_paint[y:bottom, x:right]
        patch[changed, :3] = revision.cleaned[changed]
        patch[changed, 3] = 255
        if changed.any():
            commands.append(PaintOverlayEditCommand(model, old_paint, new_paint))
    commands.append(UpdateRegionCommand(model, index, old, updated))
    for neighbor in sorted(revision.merged, reverse=True):
        commands.append(DeleteRegionCommand(model, neighbor, model.get_region_by_index(neighbor)))
    controller._execute_command_batch(commands, "Sửa kiểu chữ")


class EditorLettering(LetteringReview):
    def __init__(self, editor, tools):
        self.editor = editor
        self.view = editor.graphics_view
        self.applying = False
        self.previous_shortcuts = []
        super().__init__(editor, tools, self.view.viewport())
        self.escape = QShortcut(QKeySequence("Esc"), editor, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.escape.setEnabled(False)
        self.escape.activated.connect(self.cancel)
        self.view.viewport().installEventFilter(self)
        self.view.view_state_changed.connect(self.sync)
        editor.model.regions_changed.connect(self.document_changed)
        editor.model.display_layers_changed.connect(self.background_changed)
        for signal in (editor.model.paint_overlay_changed, editor.model.stamp_overlay_changed,
                       editor.model.paste_overlays_changed):
            signal.connect(self.layers_changed)
        editor.destroyed.connect(lambda *_: self.executor.shutdown(wait=False, cancel_futures=True))
        self.document_changed()

    def sync(self, *_):
        super().sync()

    def document_changed(self, *_):
        if self.applying:
            return
        if self.key is not None:
            self.cancel()
        model = self.editor.model
        self.toggle.setEnabled(bool(model.get_document_identity() and any(
            region.get("translation") and len(region.get("lines", ())) for region in model.get_regions()
        )))

    def background_changed(self, layers):
        if self.key is not None and (layers is None or layers.identity != self.identity
                                    or layers.inpaint_display_image is not self.clean_image):
            self.cancel()

    def layers_changed(self, *_):
        if self.key is not None and not self.applying:
            self.cancel()

    def start_or_cancel(self):
        if self.key is not None:
            self.cancel()
            return
        floating = self.editor.rich_text_editor
        self.restore_floating = floating is not None and floating.isVisible()
        if self.restore_floating:
            floating.hide()
        self.open_document()
        if self.key is not None:
            self.view.setFocus()
            self.escape.setEnabled(True)
            manager = self.editor.shortcut_manager
            self.previous_shortcuts = [(shortcut, shortcut.isEnabled()) for name in ("undo", "redo")
                                       if (shortcut := manager.get_shortcut(name)) is not None]
            for shortcut, _ in self.previous_shortcuts:
                shortcut.setEnabled(False)

    def cancel(self):
        active = self.key is not None
        super().cancel()
        self.escape.setEnabled(False)
        for shortcut, enabled in self.previous_shortcuts:
            shortcut.setEnabled(enabled)
        self.previous_shortcuts.clear()
        if active and self.restore_floating and self.editor.isVisible():
            self.editor._rich_editor_restore_on_show = True
            QTimer.singleShot(0, self.editor._restore_rich_text_editor_after_page_show)

    def open_document(self):
        model = self.editor.model
        self.identity = model.get_document_identity()
        layers = model.get_display_layers()
        if layers is None:
            self.load_failed("Mở một trang có vùng chữ đã dịch để sửa.")
            return
        self.clean_image = layers.inpaint_display_image
        regions = model.get_regions()
        service = get_render_parameter_service()
        for index, data in enumerate(regions):
            if service is None or not data.get("translation"):
                continue
            params = service.get_region_parameters(index, data)
            data.update(font_family=params.font_family, font_size=params.font_size,
                        direction={"horizontal": "h", "vertical": "v"}.get(params.direction, params.direction),
                        fg_colors=params.fg_color, bg_colors=params.bg_color,
                        stroke_width=params.effective_stroke_width, line_spacing=params.line_spacing)
            data.pop("font_color", None)
        self.start(self.identity, build_lettering_page, image_like_to_rgb_array(layers.source_image, copy=True),
                   image_like_to_rgb_array(self.clean_image, copy=True), regions,
                   model.get_paint_overlay_image(), model.get_stamp_overlay_image(), model.get_paste_overlays())

    def artwork(self):
        rect = self.view.get_image_scene_rect()
        bounds = self.view.mapFromScene(rect).boundingRect() if rect is not None else QRect()
        return self.view.viewport(), bounds

    def make_overlay(self, viewport, page):
        overlay = super().make_overlay(viewport, page)
        overlay.draw_base = True
        return overlay

    def can_remember(self):
        return self.region.data.get("target_lang") == "VIN"

    def eventFilter(self, watched, event):
        if self.key is None:
            return super().eventFilter(watched, event)
        kind = event.type()
        if self.draw_event(event):
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            return self.click(event.globalPosition().toPoint())
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                    QEvent.Type.MouseButtonDblClick, QEvent.Type.ContextMenu):
            return True
        return super().eventFilter(watched, event)

    def save(self):
        if not self.has_draft():
            return
        model = self.editor.model
        layers = model.get_display_layers()
        if (model.get_document_identity() != self.identity or layers is None
                or layers.inpaint_display_image is not self.clean_image):
            self.load_failed("Trang đã đổi. Đóng rồi mở lại công cụ sửa.")
            self.confirm.setEnabled(False)
            return
        try:
            if self.appearance and self.remember.isChecked() and self.can_remember():
                with database() as db:
                    lettering.save_global_lettering_sample(db, "VIN", self.appearance, self.style)
            self.applying = True
            try:
                apply_lettering_revision(model, self.editor.controller, self.region.index, self.page, self.revision)
            finally:
                self.applying = False
        except (OSError, ValueError, sqlite3.Error) as error:
            self.hint.setText(str(error))
            return
        self.cancel()
