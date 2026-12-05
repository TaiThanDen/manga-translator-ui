"""Load editable Reader pages, render an isolated text revision and publish it."""

from dataclasses import dataclass
import json
from math import ceil, cos, floor, radians, sin
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image, ImageOps

from desktop_qt_ui.mangat_store import database
from manga_translator.config import Config
from manga_translator.reader_text import (
    READER_LETTERING_STYLES, reader_lettering_sample, set_reader_lettering_style,
)
from manga_translator.rendering import render
from manga_translator.rendering.rich_text import RichTextDocument, RubyRun, StrokeStyle, TcyRun
from manga_translator.utils import TextBlock
from manga_translator.utils.path_manager import find_inpainted_path, find_json_path


@dataclass(frozen=True)
class LetteringRegion:
    index: int
    bounds: tuple[int, int, int, int]
    points: np.ndarray
    source_lines: np.ndarray
    data: dict


@dataclass
class LetteringPage:
    source: np.ndarray
    clean: np.ndarray
    translated: np.ndarray
    regions: tuple[LetteringRegion, ...]
    metadata: dict


def _rotate(points, angle, center):
    angle = radians(angle)
    return np.asarray(points) @ [[cos(angle), sin(angle)], [-sin(angle), cos(angle)]] + center


def _region(index, data, width, height):
    if not data.get("translation") or data.get("reader_layout_fallback"):
        return None
    box = data.get("render_box_rect_local")
    if box is None:
        return None
    x0, y0, x1, y1 = box
    center = np.asarray(data["center"])
    angle = data.get("angle", 0)
    points = _rotate(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), angle, center)
    source_lines = _rotate(np.asarray(data["lines"]) - center, angle, center)
    pad = max(5, ceil(data["font_size"] * .32))
    left, top = np.min(points, axis=0)
    right, bottom = np.max(points, axis=0)
    bounds = max(0, floor(left) - pad), max(0, floor(top) - pad), min(width, ceil(right) + pad), min(height, ceil(bottom) + pad)
    if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
        return None
    return LetteringRegion(index, bounds, points[None], source_lines, data)


def _rgb(path):
    with Image.open(path) as image:
        return np.array(ImageOps.exif_transpose(image).convert("RGB"))


def load_lettering_page(source_path, translated_path, language):
    translated_path = Path(translated_path)
    metadata_path = translated_path.with_suffix(".lettering.json")
    legacy = not metadata_path.is_file()
    if legacy:
        metadata_path = find_json_path(source_path)
    clean_path = find_inpainted_path(source_path)
    if not metadata_path or not clean_path:
        raise ValueError("Trang này thiếu dữ liệu dàn chữ để sửa riêng từng vùng.")
    raw = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Dữ liệu dàn chữ trên trang này không đọc được.")
    metadata = raw if isinstance(raw.get("regions"), list) else next(iter(raw.values()), {})
    if not isinstance(metadata, dict):
        raise ValueError("Dữ liệu dàn chữ trên trang này không đọc được.")
    recorded = metadata.get("last_output_path")
    if legacy and recorded and Path(recorded).resolve() != translated_path.resolve():
        raise ValueError("Dữ liệu dàn chữ đã lưu thuộc một bản dịch khác.")
    source, clean, translated = map(_rgb, (source_path, clean_path, translated_path))
    if source.shape != clean.shape or source.shape != translated.shape:
        raise ValueError("Ảnh nguồn và bản dịch có kích thước khác nhau.")
    height, width = source.shape[:2]
    regions = tuple(region for index, data in enumerate(metadata.get("regions", ()))
                    if data.get("target_lang") == language
                    and (region := _region(index, data, width, height)) is not None)
    if not regions:
        raise ValueError("Trang này chưa có vùng chữ đã dịch để chỉnh sửa.")
    return LetteringPage(source, clean, translated, regions, metadata)


def inspect_lettering(page, region):
    ink = region.data.get("reader_sample_ink", region.data.get("fg_colors", (0, 0, 0)))
    appearance = reader_lettering_sample(page.source, page.clean, region.source_lines, ink)
    if appearance is None and tuple(ink) in {value[0] for value in READER_LETTERING_STYLES.values()}:
        # Older saved renders may already contain the corrected foreground.
        ink = (130, 130, 130)
        appearance = reader_lettering_sample(page.source, page.clean, region.source_lines, ink)
    return appearance, ink


def candidate_styles(page, region, appearance):
    if appearance == "outlined_gray":
        return ("white_outline", "soft_outline", "strong_outline", "white_ink")
    if appearance == "plain_gray":
        return ("gray_plain", "black_plain", "soft_outline")
    if appearance == "outlined_black":
        return ("black_white_outline", "white_outline", "strong_outline", "white_ink")
    if appearance == "plain_white":
        return ("white_plain", "white_ink", "black_white_outline")
    if appearance == "colored_ink":
        return ("source_color", "black_white_outline", "white_ink")
    if appearance == "bold":
        return ("black_bold", "black_plain", "gray_plain", "black_bold_italic")
    if appearance == "bold_italic":
        return ("black_bold_italic", "black_bold", "black_plain")
    if appearance == "plain_italic":
        return ("black_italic", "black_plain", "black_bold_italic")
    x0, y0, x1, y1 = region.bounds
    if float(np.median(page.clean[y0:y1, x0:x1])) < 125:
        return ("white_ink", "strong_outline", "white_outline")
    return ("black_plain", "gray_plain", "soft_outline", "white_outline")


def _intersection(first, second):
    x0, y0, x1, y1 = first
    a0, b0, a1, b1 = second
    return max(x0, a0), max(y0, b0), min(x1, a1), min(y1, b1)


def _text_block(region):
    args = dict(region.data)
    args.update(lines=region.source_lines, fg_color=args.get("fg_colors", (0, 0, 0)),
                bg_color=args.get("bg_colors", (255, 255, 255)), default_stroke_width=args.get("stroke_width", .07))
    return TextBlock(**args)


def _lettering_ink(region, bounds):
    """Measure actual pixels from the saved text and layout in the shared area."""
    left, top, right, bottom = bounds
    offset = np.array([left, top])
    block = _text_block(region)
    if block.perspective_quad is not None:
        block.perspective_quad = block.perspective_quad - offset
    alpha = np.zeros((bottom - top, right - left), np.uint8)
    render(np.zeros((*alpha.shape, 3), np.uint8), block, region.points - offset,
           False, block.line_spacing, False, Config(), render_alpha=alpha)
    return alpha > 0


def lettering_patches(page, region):
    x0, y0, x1, y1 = region.bounds
    old = page.translated[y0:y1, x0:x1]
    clean = page.clean[y0:y1, x0:x1].copy()
    protected = np.zeros(clean.shape[:2], bool)
    for other in page.regions:
        if other is region:
            continue
        ax, ay, bx, by = _intersection(region.bounds, other.bounds)
        if ax < bx and ay < by:
            overlap = np.s_[ay-y0:by-y0, ax-x0:bx-x0]
            protected[overlap] |= (
                _lettering_ink(other, (ax, ay, bx, by))
                & np.any(old[overlap] != clean[overlap], axis=2)
            )
    clean[protected] = old[protected]
    return old, clean, protected


def preview_lettering(page, region, style, ink):
    block = _text_block(region)
    set_reader_lettering_style(block, style, source_ink=ink)
    rich = block.translation_rich
    if isinstance(rich, dict):
        document = RichTextDocument.from_dict(rich)
        for paragraph in document.blocks:
            for inline in paragraph.inlines:
                runs = inline.base + inline.text if isinstance(inline, RubyRun) else (
                    inline.content if isinstance(inline, TcyRun) else [inline]
                )
                for run in runs:
                    run.style.color = "#%02x%02x%02x" % block.fg_colors
                    run.style.stroke = StrokeStyle("#%02x%02x%02x" % block.bg_colors, block.default_stroke_width)
                    run.style.outer_stroke = None
        block.set_translation_rich(document)
    x0, y0, x1, y1 = region.bounds
    _, clean, protected = lettering_patches(page, region)
    patch = np.s_[y0:y1, x0:x1]
    original_size = block.font_size
    sizes = dict.fromkeys(max(min(original_size, 12), round(original_size * factor))
                          for factor in (1, .95, .90, .85))
    config = Config()
    for size in sizes:
        block.font_size = size
        base = page.translated.copy()
        base[patch] = clean
        result = render(base, block, region.points, False, block.line_spacing, False, config)
        changed = np.any(result[patch] != clean, axis=2)
        if (changed.any() and not np.any(changed & protected)
                and np.array_equal(result[:y0], page.translated[:y0])
                and np.array_equal(result[y1:], page.translated[y1:])
                and np.array_equal(result[y0:y1, :x0], page.translated[y0:y1, :x0])
                and np.array_equal(result[y0:y1, x1:], page.translated[y0:y1, x1:])):
            break
    else:
        raise ValueError("Kiểu chữ này không vừa vùng đã chọn. Hãy thử kiểu khác.")
    args = dict(region.data, fg_colors=block.fg_colors, bg_colors=block.bg_colors,
                font_size=block.font_size, stroke_width=block.default_stroke_width,
                reader_sample_ink=tuple(map(int, ink)))
    if block.translation_rich is not None:
        args["translation_rich"] = block.translation_rich
    return result[patch].copy(), args


def publish_lettering(chapter, work, language, index, old_path, page, region, patch, data,
                      *, appearance=None, style=None):
    old_path = Path(old_path)
    path = old_path.with_name(f"{old_path.stem.split('.lettering-')[0]}.lettering-{uuid4().hex}.png")
    metadata_path = path.with_suffix(".lettering.json")
    canvas = page.translated.copy()
    x0, y0, x1, y1 = region.bounds
    canvas[y0:y1, x0:x1] = patch
    metadata = dict(page.metadata, last_output_path=str(path), prior_lettering_output=str(old_path))
    metadata["regions"] = list(page.metadata["regions"])
    metadata["regions"][region.index] = data
    try:
        Image.fromarray(canvas).save(path)
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        with database() as db:
            updated = db.execute(
                "UPDATE translations SET path=? WHERE chapter=? AND language=? AND page=? AND path=?",
                (str(path), chapter, language, index, str(old_path)),
            )
            if updated.rowcount != 1:
                raise ValueError("Bản dịch đã thay đổi. Hãy mở lại trang để sửa.")
            if appearance and style:
                db.execute("""
                    INSERT INTO reader_lettering_samples(work,language,appearance,style,chapter,page,region)
                    VALUES(?,?,?,?,?,?,?) ON CONFLICT(work,language,appearance) DO UPDATE SET
                    style=excluded.style,chapter=excluded.chapter,page=excluded.page,region=excluded.region
                """, (work, language, appearance, style, chapter, index, region.index))
    except BaseException:
        path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise
    return path
