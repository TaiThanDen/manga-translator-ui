"""Translate a Reader selection and merge its local lettering into a page revision."""

import asyncio
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image


class SelectionError(ValueError):
    """A recoverable problem that can be explained to the reader."""


def remember_ocr_styles(db, chapter, index, revision, styles):
    db.executemany(
        """INSERT OR IGNORE INTO reader_ocr_styles(chapter,page,revision,style) VALUES(?,?,?,?)""",
        [(chapter, index, str(revision), json.dumps(style)) for style in styles],
    )


def load_ocr_styles(db, chapter):
    from desktop_qt_ui.mangat_store import order
    from manga_translator.reader_ocr_memory import MAX_STYLES

    current = db.execute("SELECT work,language,number FROM chapters WHERE id=?", (chapter,)).fetchone()
    if current is None:
        return []
    chapter_number = order(current["number"])
    styles = []
    for row in db.execute("""
        SELECT source.id,source.number,sample.style
        FROM reader_ocr_styles AS sample JOIN chapters AS source ON source.id=sample.chapter
        WHERE source.work=? AND (source.id=? OR (source.language<>'' AND source.language=?))
        ORDER BY source.id=? DESC, sample.rowid DESC
    """, (current["work"], chapter, current["language"], chapter)):
        if row["id"] != chapter and not 0 <= order(row["number"]) <= chapter_number:
            continue
        style = tuple(json.loads(row["style"]))
        if style not in styles:
            styles.append(style)
        if len(styles) == MAX_STYLES:
            break
    return styles


def load_page(source_path, translated_path):
    from desktop_qt_ui.mangat_lettering import (
        LetteringPage, _rgb, lettering_metadata_path, load_lettering_metadata,
    )
    from manga_translator.utils.path_manager import find_inpainted_path

    source, translated = map(_rgb, (source_path, translated_path))
    if source.shape != translated.shape:
        raise SelectionError("Kích thước bản nguồn và bản dịch khác nhau.")
    metadata = {"regions": []}
    if lettering_metadata_path(source_path, translated_path):
        try:
            metadata = load_lettering_metadata(source_path, translated_path)
        except ValueError:
            # A legacy source sidecar can belong to a different saved language.
            if Path(translated_path).with_suffix(".lettering.json").is_file():
                raise
    clean_name = metadata.get("reader_clean_background")
    clean_path = (Path(translated_path).with_name(clean_name)
                  if isinstance(clean_name, str) and Path(clean_name).name == clean_name
                  else find_inpainted_path(source_path) if metadata["regions"] else None)
    clean = _rgb(clean_path) if clean_path and Path(clean_path).is_file() else translated
    if clean.shape != source.shape:
        raise SelectionError("Ảnh nền và bản dịch có kích thước khác nhau.")
    return LetteringPage(source, clean, translated, (), metadata)


def stored_dialogue(page, bounds, language):
    from desktop_qt_ui.mangat_lettering import _region

    x, y, right, bottom = bounds
    height, width = page.source.shape[:2]
    regions = tuple(region for i, row in enumerate(page.metadata["regions"])
                    if row.get("target_lang") == language
                    and (region := _region(i, row, width, height)) is not None)
    matched = []
    for region in regions:
        points = region.source_lines.reshape(-1, 2)
        left, top = points.min(axis=0)
        end, base = points.max(axis=0)
        if left < right and end > x and top < bottom and base > y:
            matched.append((region, left, top, end, base))
    if len(matched) == 1:
        region, left, top, end, base = matched[0]
        fallback = region.data.get("reader_layout_fallback") or {}
        if (fallback.get("text") and x <= left and y <= top and end <= right and base <= bottom
                and (right - x) * (bottom - y) <= 5 * (end - left) * (base - top)):
            return region, regions
    return None


def preview_stored_dialogue(page, region, regions, font):
    from dataclasses import replace
    from desktop_qt_ui import mangat_lettering as lettering
    from manga_translator.config import Config
    from manga_translator.reader_text import dark_dialogue_room

    page = replace(page, regions=regions)
    appearance, ink = lettering.inspect_lettering(page, region)
    style = ("white_plain" if dark_dialogue_room(page.source, region.source_lines)
             else lettering.candidate_styles(page, region, appearance)[0])
    config = Config()
    config.render.font_family = font
    draft = lettering.preview_dialogue(page, region, style, ink, config=config)
    if draft.merged:
        raise SelectionError("Ô nằm sát lời thoại khác. Hãy dùng Sửa kiểu chữ để xem vùng dàn lại.")
    return draft


def merge_draft(page, bounds, rendered, cleaned, regions):
    x, y, right, bottom = bounds
    source = page.source[y:bottom, x:right]
    if rendered.shape != source.shape or cleaned.shape != source.shape:
        raise SelectionError("Kết quả không khớp kích thước vùng đã chọn.")

    translated_crop = page.translated[y:bottom, x:right]
    clean_crop = page.clean[y:bottom, x:right]
    render_edit = np.any(rendered != source, axis=2)
    clean_edit = np.any(cleaned != source, axis=2)
    if not regions:
        raise SelectionError("Không đọc được chữ trong vùng đã chọn.")
    if (not all(row.get("reader_layout_fallback") for row in regions)
            and (not render_edit.any() or not np.any(rendered != cleaned))):
        raise SelectionError("Chưa dàn được chữ lên ảnh. Hãy khoanh rộng hơn một chút và thử lại.")
    # Existing text and artwork repairs can share the selection, but cannot
    # share the pixels this pass needs to change.
    changed = np.max(np.abs(translated_crop.astype(np.int16) - source), axis=2) > 24
    if np.any(changed & (render_edit | clean_edit)):
        raise SelectionError("Vùng này đè lên chữ hoặc ảnh đã sửa. Hãy khoanh sát phần chữ bị sót.")

    rows = []
    for item in regions:
        row = dict(item)
        row["lines"] = (np.asarray(row["lines"]) + (x, y)).tolist()
        row["center"] = (np.asarray(row["center"]) + (x, y)).tolist()
        if fallback := row.get("reader_layout_fallback"):
            height, width = page.source.shape[:2]
            row["reader_layout_fallback"] = dict(
                fallback, x=(x + fallback["x"] * (right - x)) / width,
                y=(y + fallback["y"] * (bottom - y)) / height,
            )
        rows.append(row)
    return (np.where(render_edit[..., None], rendered, translated_crop),
            np.where(clean_edit[..., None], cleaned, clean_crop), rows)


def selection_config(config):
    from manga_translator.config import Colorizer, Config, Detector, Inpainter, Renderer

    config = Config.model_validate(config)
    config.colorizer.colorizer = Colorizer.none
    config.upscale.upscale_ratio = None
    config.detector.import_yolo_labels = False
    if config.detector.detector == Detector.none:
        config.detector.detector = Detector.default
    config.detector.box_threshold = min(config.detector.box_threshold, .35)
    config.detector.use_sfx_filter = False
    config.ocr.ignore_bubble = 0
    config.ocr.use_model_bubble_filter = False
    config.render.renderer = Renderer.default
    config.translator.mangat_page_continuity = False
    config.translator.mangat_scene_translation = False
    config.translator.mangat_rag_work = ""
    config.translator.extract_glossary = False
    if config.inpainter.inpainter in {Inpainter.none, Inpainter.original}:
        config.inpainter.inpainter = Inpainter.lama_large
    return config


async def translate_selection(folder, settings, *, concurrent):
    from manga_translator.manga_translator import MangaTranslator
    from manga_translator.reader_text import ReaderBalloons, proposed_ocr_lines
    from manga_translator.detection.imported_yolo import build_mask_from_textlines

    class SelectionTranslator(MangaTranslator):
        def _selection_textlines(self, ctx):
            # The supplied crop bounds the search even when the detector finds
            # no text boxes. The usual OCR still has to recognize each candidate.
            selection = ReaderBalloons(np.ones(ctx.img_rgb.shape[:2], np.uint8))
            ctx.selection_ocr_attempted = True
            return [line for line, _ in proposed_ocr_lines(ctx.img_rgb, selection, (), local_crop=True)]

        async def _run_detection(self, config, ctx):
            lines, raw, mask = await super()._run_detection(config, ctx)
            if not lines and (proposed := self._selection_textlines(ctx)):
                return proposed, build_mask_from_textlines(ctx.img_rgb.shape, proposed), None
            return lines, raw, mask

        async def _run_ocr(self, config, ctx):
            lines = await super()._run_ocr(config, ctx)
            if not lines and not ctx.selection_ocr_attempted and (proposed := self._selection_textlines(ctx)):
                ctx.textlines = proposed
                ctx.mask_raw = build_mask_from_textlines(ctx.img_rgb.shape, proposed)
                ctx.mask = None
                return await super()._run_ocr(config, ctx)
            return lines

        async def _run_text_rendering(self, config, ctx, **kwargs):
            Image.fromarray(ctx.img_inpainted).save(folder / "clean.png")
            return await super()._run_text_rendering(config, ctx, **kwargs)

        async def _complete_translation_pipeline(self, ctx, config):
            if not ctx.text_regions:
                return await super()._complete_translation_pipeline(ctx, config)
            if config.render.mangat_reader_dialogue_style:
                balloons = ReaderBalloons(ctx.bubble_mask) if ctx.bubble_mask is not None else None
                if balloons is None or any(not balloons.owner(row.lines) for row in ctx.text_regions):
                    # The reader explicitly selected this crop. Use ordinary
                    # local lettering if no reliable balloon interior was found.
                    config = config.model_copy(deep=True)
                    config.render.mangat_reader_dialogue_style = False
            completed = await super()._complete_translation_pipeline(ctx, config)
            rows = [region.to_dict() for region in completed.text_regions
                    if region.translation and region.translation.strip()]
            if rows:
                completed.result.convert("RGB").save(folder / "rendered.png")
                (folder / "regions.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            return completed

    config = selection_config(settings)
    attempts = config.cli.attempts
    worker = SelectionTranslator({
        "models_ttl": 60, "attempts": min(attempts, 2) if attempts >= 0 else 2,
        "use_gpu": config.cli.use_gpu and not concurrent,
        "disable_onnx_gpu": config.cli.disable_onnx_gpu or concurrent or not config.cli.use_gpu,
    })
    with Image.open(folder / "source.png") as crop:
        result = await worker.translate(crop.convert("RGB"), config, image_name=str(folder / "source.png"))
    if result.translation_error:
        return "Không dịch hoặc render được vùng đã chọn. Hãy kiểm tra cấu hình và thử lại."
    if not (folder / "regions.json").is_file():
        return "Không đọc được chữ trong vùng đã chọn. Hãy khoanh trọn ô thoại và thử lại."
    return ""


def main():
    from manga_translator.utils.dotenv_utils import load_app_dotenv

    load_app_dotenv(str(Path.cwd() / ".env"), override=True)
    request = json.load(sys.stdin.buffer)
    folder = Path(request["folder"])
    message = asyncio.run(translate_selection(folder, request["settings"], concurrent=request["concurrent"]))
    (folder / "status.json").write_text(json.dumps(message, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
