"""Load editable Reader pages, render an isolated text revision and publish it."""

from dataclasses import dataclass
import json
from math import ceil, cos, floor, radians, sin
from pathlib import Path
import re
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image, ImageOps

from desktop_qt_ui.mangat_store import database
from manga_translator.config import Config
from manga_translator.reader_text import (
    READER_LETTERING_STYLES, ReaderBalloons, dark_dialogue_room, flat_dialogue_cleanup, proposed_ocr_lines,
    reader_lettering_sample, set_reader_lettering_style,
)
from manga_translator.rendering import _fit_reader_lettering, _paste_premultiplied_rgba, render
from manga_translator.rendering.rich_text import (
    RichTextDocument, RubyRun, StrokeStyle, TcyRun,
)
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
    dialogue: ReaderBalloons | None = None


@dataclass
class DialoguePreview:
    bounds: tuple[int, int, int, int]
    pixels: np.ndarray
    background: np.ndarray
    data: dict
    cleaned: np.ndarray | None = None
    merged: tuple[int, ...] = ()
    note: str = ""


class DialogueNeedsInput(ValueError):
    def __init__(self, message, action):
        super().__init__(message)
        self.action = action


def _rotate(points, angle, center):
    angle = radians(angle)
    return np.asarray(points) @ [[cos(angle), sin(angle)], [-sin(angle), cos(angle)]] + center


def _region(index, data, width, height):
    if not data.get("translation") or data.get("reader_merged_into") is not None:
        return None
    box = data.get("render_box_rect_local")
    center = np.asarray(data["center"])
    angle = data.get("angle", 0)
    source_lines = _rotate(np.asarray(data["lines"]) - center, angle, center)
    if not source_lines.size:
        return None
    if data.get("reader_repair_points") is not None:
        points = np.asarray(data["reader_repair_points"], dtype=np.float32).reshape(4, 2)
    elif box is not None and not data.get("reader_layout_fallback"):
        x0, y0, x1, y1 = box
        points = _rotate(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), angle, center)
    elif data.get("reader_layout_fallback"):
        x, y, w, h = cv2.boundingRect(source_lines.reshape(-1, 2).astype(np.float32))
        points = np.array(((x, y), (x+w, y), (x+w, y+h), (x, y+h)), dtype=np.float32)
    else:
        return None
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


def lettering_metadata_path(source_path, translated_path):
    translated_path = Path(translated_path)
    sidecar = translated_path.with_suffix(".lettering.json")
    return sidecar if sidecar.is_file() else find_json_path(source_path)


def load_lettering_metadata(source_path, translated_path):
    translated_path = Path(translated_path)
    metadata_path = lettering_metadata_path(source_path, translated_path)
    if not metadata_path:
        raise ValueError("Trang này thiếu dữ liệu dàn chữ để sửa riêng từng vùng.")
    raw = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Dữ liệu dàn chữ trên trang này không đọc được.")
    metadata = raw if isinstance(raw.get("regions"), list) else next(iter(raw.values()), {})
    if not isinstance(metadata, dict) or not isinstance(metadata.get("regions"), list):
        raise ValueError("Dữ liệu dàn chữ trên trang này không đọc được.")
    recorded = metadata.get("last_output_path")
    if recorded and Path(recorded).resolve() != translated_path.resolve():
        raise ValueError("Dữ liệu dàn chữ đã lưu thuộc một bản dịch khác.")
    return metadata


def load_lettering_page(source_path, translated_path, language):
    translated_path = Path(translated_path)
    metadata = load_lettering_metadata(source_path, translated_path)
    clean_name = metadata.get("reader_clean_background")
    if clean_name and isinstance(clean_name, str) and Path(clean_name).name == clean_name:
        clean_path = translated_path.with_name(clean_name)
    else:
        clean_path = find_inpainted_path(source_path)
    if not clean_path:
        raise ValueError("Trang này thiếu ảnh nền đã làm sạch để sửa riêng từng vùng.")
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
    if appearance == "plain_black":
        return ("black_plain", "black_bold", "gray_plain", "black_italic")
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
    if "reader_repair_wrapped" in args:
        args["translation"] = args["reader_repair_wrapped"]
    return TextBlock(**args)


def _lettering_ink(region, bounds):
    """Measure actual pixels from the saved text and layout in the shared area."""
    left, top, right, bottom = bounds
    # The renderer rounds native layer placement to the nearest even integer
    # at ties. An even crop origin preserves placement from the full page.
    offset = np.array([left & ~1, top & ~1])
    block = _text_block(region)
    if block.perspective_quad is not None:
        block.perspective_quad = block.perspective_quad - offset
    alpha = np.zeros((bottom - offset[1], right - offset[0]), np.uint8)
    render(np.zeros((*alpha.shape, 3), np.uint8), block, region.points - offset,
           False, block.line_spacing, False, Config(), render_alpha=alpha)
    return alpha[top - offset[1]:, left - offset[0]:] > 0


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


def _style_block(block, style, ink):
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


def preview_lettering(page, region, style, ink):
    block = _text_block(region)
    _style_block(block, style, ink)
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


def _source_owner(bubbles, lines):
    # Check every line separately. A region spanning two boxes must not follow
    # whichever box happened to contain the largest OCR rectangle.
    owners = {bubbles.owner(line[None]) for line in lines} - {0}
    return next(iter(owners)) if len(owners) == 1 else 0


def _dialogue_balloon(page, region):
    if page.dialogue is None:
        gray = cv2.cvtColor(page.clean, cv2.COLOR_RGB2GRAY)
        page.dialogue = ReaderBalloons(gray >= 222)
    bubbles = page.dialogue
    owners = {bubbles.owner(line[None]) for line in region.source_lines} - {0}
    if len(owners) > 1:
        raise DialogueNeedsInput("Vùng chữ chạm nhiều ô. Khoanh vùng muốn đặt chữ.", "target")
    owner = next(iter(owners), 0)
    if not owner:
        return None
    (x, y), sl, inside = bubbles.crop(owner)
    h, w = inside.shape
    height, width = bubbles.labels.shape
    if (x < 2 or y < 2 or x+w > width-2 or y+h > height-2
            or min(w, h) < 22 or w*h > .35*width*height or inside.mean() < .33):
        return None
    contours, _ = cv2.findContours(inside.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(inside, dtype=np.uint8)
    cv2.drawContours(filled, contours, -1, 1, cv2.FILLED)
    return owner, (x, y), sl, filled.astype(bool)


def _lobe_boundary(inside, first, second):
    """Find a neck between source-anchored centers in a connected double bubble."""
    axis = int(abs(first[1]-second[1]) > abs(first[0]-second[0]))
    profile = inside.sum(axis=axis)
    start, end = sorted((round(first[axis]), round(second[axis])))
    start, end = max(0, start), min(len(profile)-1, end)
    margin = max(3, round((end-start)*.20))
    if end-start <= 2*margin:
        return None
    mid = start+margin+int(np.argmin(profile[start+margin:end-margin+1]))
    sides = min(np.max(profile[start:mid]), np.max(profile[mid+1:end+1]))
    return (axis, mid) if sides and profile[mid] <= .67*sides else None


def _one_dialogue_text(region):
    text = region.data["translation"]
    saved = region.data.get("reader_layout_fallback") or {}
    if saved.get("reason") == "no_readable_fit" and not region.data.get("translation_rich"):
        # The failed layout may contain its own [BR] markers. Fit the saved
        # sentence again so those breaks do not constrain the repair.
        plain = saved.get("text") or region.data.get("translation_pre_layout")
        if plain:
            text = plain.upper() if text.isupper() else plain
    return " ".join(text.split())


def _continues_dialogue(first, second):
    a, b = first.source_lines.reshape(-1, 2), second.source_lines.reshape(-1, 2)
    h = max(12, float(np.median(np.ptp(first.source_lines, axis=1)[:, 1])))
    text = _one_dialogue_text(first)
    return (text and not re.search(r'[.!?…:][”\"’)]*$', text)
            and -h*.15 <= b[:, 1].min()-a[:, 1].max() <= h*.85
            and min(a[:, 0].max(), b[:, 0].max())-max(a[:, 0].min(), b[:, 0].min()) > 0
            and not first.data.get("translation_rich") and not second.data.get("translation_rich"))


def _editable_balloon(page, region, geometry):
    owner, (x, y), _, inside = geometry
    offset = np.array((x, y))
    anchor = region.source_lines.mean(axis=(0, 1))-offset
    peers = [other for other in page.regions if other is not region
             and _source_owner(page.dialogue, other.source_lines) == owner]
    safe = inside.copy()
    merged = [region]
    for peer in peers:
        center = peer.source_lines.mean(axis=(0, 1))-offset
        neck = _lobe_boundary(inside, anchor, center)
        if neck is None:
            order = sorted((region, peer), key=lambda item: item.source_lines[:, :, 1].mean())
            if _continues_dialogue(*order):
                merged.append(peer)
                continue
            raise DialogueNeedsInput("Hai vùng chữ nằm sát nhau. Khoanh vùng muốn đặt chữ.", "target")
        axis, split = neck
        coordinates = np.arange(inside.shape[1-axis])
        allowed = coordinates < split if anchor[axis] < center[axis] else coordinates > split
        safe &= allowed[:, None] if axis else allowed[None, :]
    return safe, sorted(merged, key=lambda item: item.source_lines[:, :, 1].mean())


def _clear_trailing_marks(paper, source_gray, polygons, room):
    """Recover a detached punctuation line immediately below the last OCR row."""
    x, y, w, h = cv2.boundingRect(max(polygons, key=lambda line: line[:, 1].mean()))
    if min(w, h) < 10:
        return
    lo, hi = max(0, x+w//8), min(paper.shape[1], x+w-w//8)
    top, bottom = max(0, y+h-3), min(paper.shape[0], y+h+round(h*1.2))
    if lo >= hi or top >= bottom:
        return
    gray = cv2.cvtColor(paper, cv2.COLOR_RGB2GRAY)
    _, labels, stats, _ = cv2.connectedComponentsWithStats((gray < 205).astype(np.uint8))
    ids = np.unique(labels[top:bottom, lo:hi])
    marks, stems, dots = [], 0, 0
    for label in ids:
        if label == 0:
            continue
        a, b, width, height, area = stats[label]
        if not (lo <= a and a+width <= hi and top <= b and b+height <= bottom
                and 2 <= width <= h*.47 and 3 <= height <= h*.84 and area >= 7):
            continue
        sl = np.s_[b:b+height, a:a+width]
        mark = labels[sl] == label
        if not room[sl][mark].all() or np.mean(source_gray[sl][mark] < 200) < .55:
            continue
        marks.append(label)
        stems += height >= h*.36 and height >= width*1.45
        dots += height <= h*.28 and width <= h*.28
    if not (stems >= 1 and dots >= 1 or stems >= 2):
        return
    mask = np.isin(labels, marks).astype(np.uint8)
    nearby = cv2.dilate(mask, np.ones((19, 19), np.uint8)) > 0
    for label in ids:
        if label == 0 or label in marks:
            continue
        a, b, width, height, _ = stats[label]
        if lo <= a and a+width <= hi and top <= b and b+height <= bottom and max(width, height) <= h*.42:
            sl = np.s_[b:b+height, a:a+width]
            mark = labels[sl] == label
            if room[sl][mark].all() and nearby[sl][mark].any():
                mask[sl][mark] = 1
    erase = cv2.dilate(mask, np.ones((7, 7), np.uint8)) > 0
    samples = paper[room & (gray >= 230)]
    if len(samples) >= 40:
        paper[room & erase] = np.median(samples, axis=0).astype(np.uint8)


def _clear_balloon_text(page, region, geometry, inside, background):
    owner, (x, y), sl, _ = geometry
    dark = owner == -1
    offset = np.array((x, y))
    polygons = np.rint(region.source_lines-offset).astype(np.int32).reshape(-1, 4, 2)
    paper = background.copy()
    guide = np.zeros(inside.shape, np.uint8)
    if len(polygons):
        cv2.fillPoly(guide, polygons, 1)
    gray = cv2.cvtColor(paper, cv2.COLOR_RGB2GRAY)
    src_gray = cv2.cvtColor(page.source[sl], cv2.COLOR_RGB2GRAY)
    source_ink = (guide > 0) & ((src_gray > 150) if dark else (src_gray < 170)) & inside
    residual = source_ink & ((gray > 115) if dark else (gray < 185))
    if np.count_nonzero(residual) > max(6, np.count_nonzero(source_ink)*.025):
        trusted = cv2.dilate(guide, np.ones((5, 5), np.uint8))
        paper, _, _ = flat_dialogue_cleanup(paper, trusted, ReaderBalloons(inside),
                                            [SimpleNamespace(lines=polygons)])
    if not dark and len(polygons) and re.search(r'[!?…]|\.{2,}', _one_dialogue_text(region)[-5:]):
        _clear_trailing_marks(paper, src_gray, polygons, inside)
    cleaned_gray = cv2.cvtColor(paper, cv2.COLOR_RGB2GRAY)
    remaining = residual & ((cleaned_gray > 115) if dark else (cleaned_gray < 185))
    if np.count_nonzero(remaining) > max(6, np.count_nonzero(source_ink)*.035):
        raise DialogueNeedsInput("Còn vết chữ cũ. Khoanh phần chữ thừa để làm sạch rồi xem lại.", "erase")
    return paper


def drawn_region(points, shape):
    """Rasterize the user's closed outline in page pixels, including concave edges."""
    height, width = shape[:2]
    polygon = np.rint(points).astype(np.int32).reshape(-1, 2)
    polygon = np.clip(polygon, (0, 0), (width-1, height-1))
    x, y, w, h = cv2.boundingRect(polygon)
    mask = np.zeros((h, w), dtype=np.uint8)
    if len(polygon) >= 3:
        cv2.fillPoly(mask, [polygon-(x, y)], 1)
    if min(w, h) < 5 or mask.sum() < 30:
        raise ValueError("Vùng khoanh quá nhỏ. Giữ chuột và vẽ một vòng rộng hơn.")
    return (x, y, x+w, y+h), mask.astype(bool)


def _residual_source_areas(page, region, drawn):
    """Find residual ink on the saved background, even beneath translated lettering."""
    height, width = page.clean.shape[:2]
    lines = np.rint(region.source_lines).astype(np.int32)
    line_height = max(6, round(np.median(np.ptp(lines, axis=1)[:, 1])))
    ax, ay, w, h = cv2.boundingRect(lines.reshape(-1, 2))
    pad = 2 * line_height
    bounds = (max(0, ax-pad), max(0, ay-pad), min(width, ax+w+pad), min(height, ay+h+pad))
    areas = []
    for (x, y, right, bottom), selected in [(bounds, None), *drawn]:
        if x >= right or y >= bottom:
            continue
        paper = page.clean[y:bottom, x:right]
        light = cv2.cvtColor(paper, cv2.COLOR_RGB2GRAY) >= 215
        bubbles = ReaderBalloons(light)
        if selected is None:
            owner = _source_owner(bubbles, lines - (x, y))
        else:
            counts = np.bincount(bubbles.labels[selected])
            owner = counts[1:].argmax()+1 if len(counts) > 1 else 0
        if not owner:
            continue
        # Fill letter-shaped holes in the connected paper, retaining its border.
        contours, _ = cv2.findContours((bubbles.labels == owner).astype(np.uint8),
                                      cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        safe = np.zeros(light.shape, np.uint8)
        cv2.drawContours(safe, contours, -1, 1, cv2.FILLED)
        if selected is not None:
            safe &= selected.astype(np.uint8)
        for peer in page.regions:
            if peer.index != region.index:
                for line in peer.source_lines:
                    cv2.fillPoly(safe, [np.rint(line - (x, y)).astype(np.int32)], 0)
        # The existing row detector rejects page-wide components. Here the
        # input is already restricted to the edited dialogue or erase outline.
        rows = proposed_ocr_lines(paper, ReaderBalloons(safe), (), local_crop=True)
        guides = [row.pts for row, _ in rows]
        if selected is None:
            guides.extend(lines - (x, y))
        for guide in guides:
            gx, gy, gw, gh = cv2.boundingRect(np.rint(guide).astype(np.int32))
            a, b = max(0, gx-4), max(0, gy-4)
            c, d = min(right-x, gx+gw+4), min(bottom-y, gy+gh+4)
            if a >= c or b >= d:
                continue
            mask = np.zeros((d-b, c-a), np.uint8)
            cv2.fillPoly(mask, [np.rint(guide - (a, b)).astype(np.int32)], 1)
            mask = cv2.dilate(mask, np.ones((9, 9), np.uint8)).astype(bool) & (safe[b:d, a:c] > 0)
            if np.any(mask & ~light[b:d, a:c]):
                areas.append(((x+a, y+b, x+c, y+d), mask))
    return areas


def _erase_drawn(clean, source, translated, protected, areas, offset, line_height):
    """Restore flattened lettering from the clean layer and lift isolated residual ink."""
    restore = np.zeros(clean.shape[:2], bool)
    left, top = offset
    kernel = np.ones((3, 3), np.uint8)
    for (x, y, right, bottom), selected in areas:
        # Inspect beyond the outline so a clipped balloon edge or speed line
        # stays connected to the part of the drawing outside the selection.
        x, y, right, bottom = x-left, y-top, right-left, bottom-top
        px, py = max(0, x-4), max(0, y-4)
        patch = np.s_[py:bottom+4, px:right+4]
        paper = clean[patch]
        inside = np.zeros(paper.shape[:2], bool)
        inside[y-py:bottom-py, x-px:right-px] = selected
        inside &= ~protected[patch]
        if not inside.any():
            continue
        # A translated glyph already has its exact backing pixels on disk.
        mixed = False
        if translated is not None:
            difference = np.max(np.abs(paper.astype(np.int16) - translated[patch]), axis=2)
            restore[patch] |= inside & (difference > 0)
            mixed = np.count_nonzero(inside & (difference > 24)) >= 3
        color = np.median(paper[inside], axis=0).round().astype(np.int16)
        distance = np.max(np.abs(paper.astype(np.int16) - color), axis=2)
        if np.mean(distance[inside] <= 8) < .65:
            continue
        if mixed:
            # A tight erase outline with a uniform rim can identify even one
            # missed source glyph under an overlay. On art, just restore the
            # saved layer unless the independent source-row pass found ink.
            rim = inside & ~cv2.erode(inside.astype(np.uint8), kernel, iterations=2,
                                     borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
            if max(selected.shape) > 3*line_height or np.mean(distance[rim] <= 8) < .98:
                continue
        _, labels, stats, _ = cv2.connectedComponentsWithStats((distance > 12).astype(np.uint8))
        # Only consider complete strokes, still present in both source and
        # clean layer. Preserve previously reconstructed texture and borders.
        blocked = ~cv2.erode(inside.astype(np.uint8), kernel, borderType=cv2.BORDER_CONSTANT,
                             borderValue=0).astype(bool)
        blocked |= np.max(np.abs(paper.astype(np.int16) - source[patch]), axis=2) > 16
        candidates = np.setdiff1d(np.unique(labels[inside]), np.unique(labels[blocked]))
        for i in candidates[candidates != 0]:
            cx, cy, w, h, area = stats[i]
            # Antialiased edges can join adjacent letters into a single
            # component even though the row detector saw distinct dark cores.
            span = 4 if translated is None else 1.6
            if h > 1.6*line_height or w > span*line_height or area < 2:
                continue
            sl = np.s_[max(0, cy-3):cy+h+3, max(0, cx-3):cx+w+3]
            stroke = labels[sl] == i
            halo = cv2.dilate(stroke.astype(np.uint8), kernel).astype(bool)
            ring = cv2.dilate(halo.astype(np.uint8), kernel).astype(bool) & ~halo
            samples = paper[sl][ring & inside[sl] & (labels[sl] == 0)]
            fraction = .5 if translated is None else .7
            if len(samples) < max(6, fraction * ring.sum()):
                continue
            fill = np.median(samples, axis=0).round().astype(np.uint8)
            if np.max(np.ptp(samples, axis=0)) > (20 if translated is None else 12):
                continue
            paint = halo & inside[sl] & ~blocked[sl] & ((labels[sl] == 0) | stroke)
            paper[sl][paint] = fill
    return restore


def preview_dialogue(page, region, style, ink, *, target_outline=None, erase_outlines=(), config=None):
    areas = [drawn_region(outline, page.clean.shape) for outline in erase_outlines]
    horizontal = region.data.get("direction", "h") == "h" and region.data.get("perspective_quad") is None
    search = list(areas)
    if target_outline is not None:
        target, inside = drawn_region(target_outline, page.clean.shape)
        search.append((target, inside))
        x, y, right, bottom = target
        geometry = (0, (x, y), np.s_[y:bottom, x:right], inside)
    elif region.data.get("direction", "h") != "h" or region.data.get("perspective_quad") is not None:
        geometry = None
    else:
        try:
            dark_room = dark_dialogue_room(page.source, region.source_lines)
            geometry = (-1, *dark_room) if dark_room else _dialogue_balloon(page, region)
        except DialogueNeedsInput:
            if not erase_outlines:
                raise
            geometry = None
    residual = _residual_source_areas(page, region, search) if horizontal else []
    if geometry is None and (erase_outlines or residual):
        x, y, right, bottom = region.bounds
        geometry = (0, (x, y), np.s_[y:bottom, x:right], np.ones((bottom-y, right-x), bool))
    if geometry is None:
        if region.data.get("reader_layout_fallback"):
            raise DialogueNeedsInput("Chưa tìm được lòng ô để dàn lại. Khoanh vùng đặt chữ trên ảnh.", "target")
        pixels, data = preview_lettering(page, region, style, ink)
        return DialoguePreview(region.bounds, pixels, lettering_patches(page, region)[1], data)

    owner, (x, y), _, inside = geometry
    if owner > 0:
        try:
            room, members = _editable_balloon(page, region, geometry)
        except DialogueNeedsInput:
            if not erase_outlines:
                raise
            x, y, right, bottom = region.bounds
            owner = 0
            inside = np.ones((bottom-y, right-x), bool)
    if owner <= 0:
        room, members = inside.copy(), [region]
    margin = 2 if target_outline is not None else max(3, round(min(inside.shape)*.035))
    room = cv2.erode(room.astype(np.uint8), np.ones((margin*2+1, margin*2+1), np.uint8),
                     borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    h, w = room.shape
    touched = [(x, y, x+w, y+h), *(r.bounds for r in members), *(rect for rect, _ in areas + residual)]
    pad = 5 if areas or residual else 0
    bounds = (max(0, min(r[0] for r in touched)-pad), max(0, min(r[1] for r in touched)-pad),
              min(page.clean.shape[1], max(r[2] for r in touched)+pad),
              min(page.clean.shape[0], max(r[3] for r in touched)+pad))
    left, top, right, bottom = bounds
    patch = np.s_[top:bottom, left:right]
    local_balloon = np.s_[y-top:y-top+h, x-left:x-left+w]
    background = page.translated[patch].copy()
    protected = np.zeros(background.shape[:2], dtype=bool)
    member_ids = {member.index for member in members}
    for other in page.regions:
        if other.index in member_ids:
            continue
        ax, ay, bx, by = _intersection(bounds, other.bounds)
        if ax < bx and ay < by:
            dest = np.s_[ay-top:by-top, ax-left:bx-left]
            protected[dest] |= _lettering_ink(other, (ax, ay, bx, by))

    clean = page.clean[patch].copy()
    protected_cleanup = protected.copy()
    if (extra := page.metadata.get("protected_cleanup")) is not None:
        protected_cleanup |= extra[patch]
    line_height = max(6, np.median(np.ptp(region.source_lines, axis=1)[:, 1]))
    _erase_drawn(clean, page.source[patch], None, protected_cleanup, residual, (left, top), line_height)
    previous_clean = page.clean[patch][local_balloon]
    if owner:
        for member in members:
            try:
                repaired = _clear_balloon_text(page, member, geometry, room, clean[local_balloon])
            except DialogueNeedsInput:
                if not areas:
                    raise
                continue
            fixed = np.any(repaired != previous_clean, axis=2) & ~protected_cleanup[local_balloon]
            clean[local_balloon][fixed] = repaired[fixed]
    erased = _erase_drawn(clean, page.source[patch], page.translated[patch], protected_cleanup,
                          areas, (left, top), line_height)
    cleanup = np.any(clean != page.clean[patch], axis=2)
    restore = cleanup | erased
    interior = np.zeros_like(restore)
    interior[local_balloon] = inside
    for member in members:
        a, b, c, d = member.bounds
        member_slice = np.s_[b-top:d-top, a-left:c-left]
        if owner == -1 and member.data.get("reader_layout_fallback"):
            restore[member_slice] |= interior[member_slice]
        else:
            restore[member_slice] = True
    background[restore & ~protected] = clean[restore & ~protected]

    local = background[local_balloon]
    # Leave margin around any remaining dark art, extra text, or boundary
    # strokes. The renderer also checks every nontransparent glyph pixel.
    obstacle = protected[local_balloon].copy()
    if owner:
        gray = cv2.cvtColor(local, cv2.COLOR_RGB2GRAY)
        obstacle |= gray > 75 if owner == -1 else gray < 205
    blocked = cv2.dilate(obstacle.astype(np.uint8), np.ones((5, 5), np.uint8)) != 0
    room &= ~blocked
    block = _text_block(region)
    if not owner:
        # The user's outline is in page coordinates. A saved perspective
        # quad would bypass the fitting layer and draw into the base image.
        block.perspective_quad = None
    block.original_font_size = int(np.median([r.data['font_size'] for r in page.regions]))
    plain = " ".join(_one_dialogue_text(member) for member in members)
    if not plain:
        raise ValueError("Vùng này chưa có lời dịch để dàn lại.")
    block.translation = plain
    _style_block(block, style, ink)
    rich = block.translation_rich
    if rich is not None and RichTextDocument.from_dict(rich).plain_text() != plain:
        if region.data.get("translation_rich"):
            # Preserve authored paragraph structure and inline styling.
            plain = RichTextDocument.from_dict(rich).plain_text()
        else:
            block.set_translation_rich(None)
            _style_block(block, style, ink)
            rich = block.translation_rich
    typical = max(block.original_font_size, min(w, h)*.15)
    preserve_words = max(2, ceil(len(plain.split())*.50))
    if target_outline is not None:
        preserve_words = None
    preferred = None
    if owner:
        preferred = np.concatenate(
            [member.source_lines for member in members], axis=0,
        ).mean(axis=(0, 1))
    config = config or Config()
    fit = _fit_reader_lettering(page.clean, block, region.points, config, (plain, rich), room, x, y, typical,
                                max_lines=preserve_words, preferred_center=preferred, fill_outline=target_outline is not None)
    if fit is None and target_outline is None:
        fit = _fit_reader_lettering(page.clean, block, region.points, config, (plain, rich), room, x, y, typical,
                                    preferred_center=preferred)
    if fit is None:
        raise DialogueNeedsInput("Chữ chưa vừa vùng đã chọn. Khoanh vùng đặt chữ rộng hơn.", "target")
    bitmap, px, py = fit
    pixels = _paste_premultiplied_rgba(background.copy(), bitmap, px-left, py-top)
    if not np.any(pixels != background):
        raise ValueError("Kiểu chữ này khó thấy trên nền đã chọn. Bấm Tạo lại để thử kiểu khác.")
    data = dict(region.data, fg_colors=block.fg_colors, bg_colors=block.bg_colors,
                font_size=block.font_size, stroke_width=block.default_stroke_width,
                reader_repair_points=block.dst_points.reshape(4, 2).tolist(),
                reader_repair_wrapped=block.translation, reader_layout_fallback=None,
                reader_sample_ink=tuple(map(int, ink)))
    if block.translation_rich is not None:
        data["translation_rich"] = block.translation_rich
    if target_outline is not None:
        data["reader_drawn_target"] = [list(point) for point in target_outline]
    if not owner and region.data.get("perspective_quad") is not None:
        data["perspective_quad"] = None
    if len(members) > 1:
        center = np.asarray(region.data["center"])
        lines = np.concatenate([member.source_lines for member in members])
        data.update(lines=_rotate(lines-center, -region.data.get("angle", 0), center).tolist(),
                    texts=[text for member in members for text in member.data.get("texts", ())],
                    translation=plain, translation_pre_layout=plain)
    # Focus the preview on the affected areas, including both locations when a
    # line moves. Avoid a page-sized highlight just because a balloon is tall.
    (ax, ay), (bx, by) = block.dst_points.reshape(4, 2).min(0), block.dst_points.reshape(4, 2).max(0)
    if (cleanup | erased).any():
        cy, cx = np.nonzero(cleanup | erased)
        ax, ay, bx, by = min(ax, left+cx.min()), min(ay, top+cy.min()), max(bx, left+cx.max()+1), max(by, top+cy.max()+1)
    focus = (max(left, min(floor(ax)-4, *(r.bounds[0] for r in members))),
             max(top, min(floor(ay)-4, *(r.bounds[1] for r in members))),
             min(right, max(ceil(bx)+4, *(r.bounds[2] for r in members))),
             min(bottom, max(ceil(by)+4, *(r.bounds[3] for r in members))))
    a, b, c, d = focus
    keep = np.s_[b-top:d-top, a-left:c-left]
    moved = np.linalg.norm(block.dst_points.reshape(4, 2).mean(0)-region.points.mean(axis=(0, 1)))
    note = "Đã dàn lại theo ô thoại"
    if len(members) > 1:
        note = "Đã gộp và dàn lại"
    elif (cleanup | erased).any():
        note = "Đã xóa chữ sót và dàn lại"
    elif areas:
        note = "Đã giữ nền vì chưa tách được chữ thừa. Có thể khoanh sát chữ hơn."
    elif target_outline is not None or moved > region.data['font_size']*1.6:
        note = "Đã chuyển chữ và dàn lại"
    return DialoguePreview(focus, pixels[keep].copy(), background[keep].copy(), data,
                           clean[keep].copy() if cleanup.any() else None,
                           tuple(sorted(member_ids-{region.index})), note)


def save_global_lettering_sample(db, language, appearance, style):
    db.execute("""
        INSERT INTO reader_global_lettering_samples(language,appearance,style)
        VALUES(?,?,?) ON CONFLICT(language,appearance) DO UPDATE SET style=excluded.style
    """, (language, appearance, style))


def load_lettering_samples(db, work, language):
    samples = dict(db.execute(
        "SELECT appearance,style FROM reader_lettering_samples WHERE work=? AND language=?",
        (work, language),
    ))
    samples.update(db.execute(
        "SELECT appearance,style FROM reader_global_lettering_samples WHERE language=?",
        (language,),
    ))
    return samples


def publish_lettering(chapter, language, index, old_path, page, region, patch, data,
                      *, appearance=None, style=None, revision=None, added_regions=()):
    old_path = Path(old_path)
    path = old_path.with_name(f"{old_path.stem.split('.lettering-')[0]}.lettering-{uuid4().hex}.png")
    metadata_path = path.with_suffix(".lettering.json")
    clean_path = path.with_suffix(".clean.png")
    canvas = page.translated.copy()
    x0, y0, x1, y1 = revision.bounds if revision is not None else region.bounds
    canvas[y0:y1, x0:x1] = patch
    metadata = dict(page.metadata, last_output_path=str(path), prior_lettering_output=str(old_path))
    metadata["regions"] = list(page.metadata["regions"])
    if added_regions:
        metadata["regions"].extend(added_regions)
        from manga_translator.reader_ocr_memory import source_styles
        from .mangat_missed_dialogue import remember_ocr_styles

        ocr_styles = source_styles(page.source, added_regions)
    else:
        ocr_styles = ()
        metadata["regions"][region.index] = data
    try:
        if revision is not None:
            for merged in revision.merged:
                metadata["regions"][merged] = dict(metadata["regions"][merged], reader_merged_into=region.index)
            if revision.cleaned is not None:
                cleaned = page.clean.copy()
                cleaned[y0:y1, x0:x1] = revision.cleaned
                Image.fromarray(cleaned).save(clean_path)
                metadata["reader_clean_background"] = clean_path.name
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
                save_global_lettering_sample(db, language, appearance, style)
            if ocr_styles:
                remember_ocr_styles(db, chapter, index, path, ocr_styles)
    except BaseException:
        path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        clean_path.unlink(missing_ok=True)
        raise
    return path
