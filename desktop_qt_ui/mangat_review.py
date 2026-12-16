"""Review a completed Vietnamese Reader chapter using its saved lettering data."""

import asyncio
import base64
from dataclasses import dataclass, replace
import logging
from pathlib import Path
import re

import cv2
import numpy as np

from desktop_qt_ui import mangat_lettering as lettering
from manga_translator.config import Config, Inpainter, TranslatorChain
from manga_translator.inpainting import dispatch as inpaint
from manga_translator.reader_text import ReaderBalloons, dark_dialogue_room
from manga_translator.rendering import _fit_reader_lettering, _paste_premultiplied_rgba
from manga_translator.runtime_paths import get_application_dir
from manga_translator.utils import Context, build_bubble_mask_from_mangalens_result, detect_bubbles_with_mangalens

logger = logging.getLogger(__name__)
LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
LINK = re.compile(r"https?://|\bwww\.|\b[\w-]+\.(?:site|com|net|org)\b", re.I)
BACK_MATTER = re.compile(r"\b(?:all the upcoming chapters|personal message to my readers|support our work|scan to read)\b", re.I)
SPEECH = re.compile(r"\b(?:i|you|we|they|he|she|it|my|our|your|his|her|their|the|a|this|that|"
                    r"was|were|is|are|not|please|lord|sir)\b", re.I)
SHORT_DIALOGUE = {"boring", "finally", "indeed", "later", "meanwhile", "no", "nothing", "understood", "wait", "yes"}


@dataclass
class ReviewResult:
    repaired: int = 0
    unresolved: int = 0
    unreadable: int = 0


def _reason(region):
    if region.get("reader_merged_into") is not None or region.get("target_lang") != "VIN":
        return None
    fallback = region.get("reader_layout_fallback") or {}
    if fallback.get("reason") in {"no_readable_fit", "source_text_remains"} and fallback.get("text"):
        return "balloon"
    source = region.get("text") or " ".join(region.get("texts", ()))
    words = LATIN_WORD.findall(source.casefold())
    short_dialogue = len(words) == 1 and words[0] in SHORT_DIALOGUE
    if LINK.search(source) or (len(words) < 2 and not short_dialogue):
        return None
    plain = region.get("translation_pre_layout") or region.get("translation") or ""
    if (short_dialogue or SPEECH.search(source)) and (
        not plain.strip() or words == LATIN_WORD.findall(plain.casefold())
    ):
        return "untranslated"
    if (fallback.get("reason") == "outside_balloon" and fallback.get("text")
            and region.get("direction") == "h" and region.get("perspective_quad") is None):
        return "artwork"
    return None


def _protected_ink(page, region, bounds):
    left, top, right, bottom = bounds
    protected = np.zeros((bottom - top, right - left), np.uint8)
    for other in page.regions:
        if other.index == region.index:
            continue
        x, y, r, b = lettering._intersection(bounds, other.bounds)
        if x < r and y < b and not other.data.get("reader_layout_fallback"):
            protected[y-top:b-top, x-left:r-left] |= lettering._lettering_ink(other, (x, y, r, b))
        polys = np.rint(other.source_lines).astype(np.int32) - (left, top)
        cv2.fillPoly(protected, polys, 1)
    return cv2.dilate(protected, np.ones((5, 5), np.uint8)) > 0


async def _artwork_preview(page, region, config):
    # Use the installed model and the region's saved detector mask.
    model = Path(get_application_dir()) / "models/inpainting/lama_large_512px.ckpt"
    saved_mask = page.metadata.get("mask_raw")
    if not model.is_file() or not saved_mask:
        return None
    mask = cv2.imdecode(np.frombuffer(base64.b64decode(saved_mask), np.uint8), cv2.IMREAD_GRAYSCALE)
    if mask is None or mask.shape != page.source.shape[:2]:
        return None

    height, width = mask.shape
    lines = np.rint(region.source_lines).astype(np.int32)
    x, y, w, h = cv2.boundingRect(lines.reshape(-1, 2))
    if min(w, h) < 10 or w * h > width * height * .16:
        return None
    left, top = max(0, x - 6), max(0, y - 6)
    right, bottom = min(width, x + w + 6), min(height, y + h + 6)
    bounds = left, top, right, bottom
    sl = np.s_[top:bottom, left:right]
    guide = np.zeros((bottom-top, right-left), np.uint8)
    cv2.fillPoly(guide, lines - (left, top), 1)
    protected = _protected_ink(page, region, bounds)
    # A bad merge can cross two balloons. Leave intersecting rows available
    # in the page text instead of clearing neighboring lettering.
    if np.any(protected & (guide > 0)):
        return None
    core = (cv2.dilate(guide, np.ones((9, 9), np.uint8)) > 0) & (mask[sl] > 0)
    if np.count_nonzero(core) < 25:
        return None
    erase = (cv2.dilate(core.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0) & ~protected
    old, source = page.translated[sl], page.source[sl]
    if not erase.any() or np.mean(np.max(np.abs(old[erase].astype(np.int16) - source[erase]), axis=1) < 18) < .88:
        return None

    block = lettering._text_block(region)
    # A narrow source strip can be tagged horizontal even when its OCR box
    # spans most of the page vertically. Its height is then a bad font estimate.
    line_height = round(float(np.median(np.ptp(lines, axis=1)[:, 1])))
    block.original_font_size = max(10, min(line_height, w, h))
    if config.render.font_family:
        block.font_family = config.render.font_family
    fallback = region.data["reader_layout_fallback"]["text"]
    if block.translation_rich is None:
        block.translation = fallback.lower() if config.render.lowercase else fallback.upper()
    gray = cv2.cvtColor(source, cv2.COLOR_RGB2GRAY)
    style = "black_plain" if np.mean(gray > 225) > .76 else "black_white_outline"
    lettering._style_block(block, style, (20, 20, 20))
    room = ~protected
    room[[0, -1], :] = False
    room[:, [0, -1]] = False
    fit = _fit_reader_lettering(page.clean, block, region.points, config,
                                (block.translation, block.translation_rich), room, left, top,
                                block.original_font_size)
    if fit is None:
        return None

    pad = max(48, min(120, max(w, h)))
    a, b = max(0, left-pad), max(0, top-pad)
    c, d = min(width, right+pad), min(height, bottom+pad)
    selection = np.zeros((d-b, c-a), np.uint8)
    crop = np.s_[top-b:bottom-b, left-a:right-a]
    selection[crop] = erase.astype(np.uint8) * 255
    repaired = await inpaint(Inpainter.lama_large, page.translated[b:d, a:c].copy(),
                             selection, config.inpainter, device="cpu")
    background = old.copy()
    background[erase] = repaired[crop][erase]
    clean = page.clean[sl].copy()
    clean[erase] = background[erase]
    bitmap, x0, y0 = fit
    pixels = _paste_premultiplied_rgba(background.copy(), bitmap, x0-left, y0-top)
    data = dict(region.data, reader_layout_fallback=None, font_size=block.font_size,
                fg_colors=block.fg_colors, bg_colors=block.bg_colors,
                stroke_width=block.default_stroke_width, font_family=block.font_family,
                reader_repair_wrapped=block.translation,
                reader_repair_points=block.dst_points.reshape(4, 2).tolist())
    if block.translation_rich:
        data["translation_rich"] = block.translation_rich
    return lettering.DialoguePreview(bounds, pixels, background, data, clean)


async def _retry_text(records, config, language):
    from manga_translator.translators import dispatch

    originals = [record.get("text") or " ".join(record.get("texts", ())) for record in records]
    chain = TranslatorChain(f"{config.translator.translator.value}:{language}")
    response = await asyncio.wait_for(dispatch(chain, originals, config, args=Context()), timeout=45)
    if len(response) != len(originals):
        return {}
    return {source: text.strip() for source, text in zip(originals, response)
            if text and text.strip() and source.casefold() != text.strip().casefold()
            and any(c.isalpha() and not c.isascii() for c in text)}


def _balloon_preview(page, region, config, *, replacing_rendered_text=False):
    appearance = lettering.inspect_lettering(page, region)
    style = lettering.candidate_styles(page, region, appearance)[0]
    ink = tuple(region.data.get("reader_sample_ink", region.data.get("fg_colors", (20, 20, 20))))
    try:
        return lettering.preview_dialogue(page, region, style, ink, config=config)
    except lettering.DialogueNeedsInput:
        if not replacing_rendered_text:
            return _segmented_balloon_preview(page, region, config, style, ink)
        x, y, r, b = region.bounds
        inset = min(8, max(3, (r - x) // 18))
        left, top, right, bottom = x+inset, max(0, y-8), r-inset, min(page.clean.shape[0], b+8)
        if right <= left:
            raise
        bounds = left, top, right, bottom
        gray = cv2.cvtColor(page.clean[top:bottom, left:right], cv2.COLOR_RGB2GRAY)
        if np.mean(gray >= 217) < .94 or _protected_ink(page, region, bounds).any():
            raise
        return lettering.preview_dialogue(page, region, style, ink, config=config,
                                         target_outline=((left, top), (right-1, top),
                                                         (right-1, bottom-1), (left, bottom-1)))


def _segmented_balloon_preview(page, region, config, style, ink):
    model = Path(get_application_dir()) / "models/detection/mangalens.pt"
    if not model.is_file():
        return None
    detected = detect_bubbles_with_mangalens(page.source, device="cpu", return_annotated=False)
    balloons = ReaderBalloons(build_bubble_mask_from_mangalens_result(detected, page.source.shape[:2]))
    owner = balloons.owner(region.source_lines)
    if not owner or any(other.index != region.index and balloons.owner(other.source_lines) == owner
                        for other in page.regions):
        return None
    (x, y), sl, inside = balloons.crop(owner)
    h, w = inside.shape
    bounds = x, y, x+w, y+h
    safe = cv2.erode(inside.astype(np.uint8), np.ones((7, 7), np.uint8),
                     borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0
    protected = _protected_ink(page, region, bounds)
    guides = np.zeros(inside.shape, np.uint8)
    cv2.fillPoly(guides, np.rint(region.source_lines).astype(np.int32) - (x, y), 1)
    if (protected & inside & (guides > 0)).any():
        return None
    source_ink = (cv2.cvtColor(page.source[sl], cv2.COLOR_RGB2GRAY) < 128) & (guides > 0) & safe
    residual = source_ink & (cv2.cvtColor(page.clean[sl], cv2.COLOR_RGB2GRAY) < 130)
    if np.count_nonzero(residual) > max(18, np.count_nonzero(source_ink) * .10):
        return None

    block = lettering._text_block(region)
    block.original_font_size = max(10, round(float(np.median(np.ptp(region.source_lines, axis=1)[:, 1]))))
    if block.translation_rich is None:
        sentence = region.data["reader_layout_fallback"]["text"]
        block.translation = sentence.lower() if config.render.lowercase else sentence.upper()
    if config.render.font_family:
        block.font_family = config.render.font_family
    lettering._style_block(block, style, ink)
    fit = _fit_reader_lettering(page.clean, block, region.points, config,
                                (block.translation, block.translation_rich), safe & ~protected,
                                x, y, block.original_font_size)
    if fit is None:
        return None
    background = page.translated[sl].copy()
    background[inside & ~protected] = page.clean[sl][inside & ~protected]
    bitmap, px, py = fit
    pixels = _paste_premultiplied_rgba(background.copy(), bitmap, px-x, py-y)
    data = dict(region.data, reader_layout_fallback=None, font_size=block.font_size,
                fg_colors=block.fg_colors, bg_colors=block.bg_colors,
                stroke_width=block.default_stroke_width, font_family=block.font_family,
                reader_repair_wrapped=block.translation,
                reader_repair_points=block.dst_points.reshape(4, 2).tolist())
    if block.translation_rich:
        data["translation_rich"] = block.translation_rich
    return lettering.DialoguePreview(bounds, pixels, background, data)


async def review_chapter(chapter, language, pages, config_values, cancelled, *, on_progress=None):
    """Review indexed pages in order and publish independent, reversible edits."""
    config = Config.model_validate(config_values)
    config.render.font_family = config_values.get("render", {}).get("mangat_reader_font_family") or config.render.font_family
    result = ReviewResult()
    retry_budget = 12
    for completed, (index, source, current) in enumerate(pages):
        if cancelled.is_set():
            break
        if on_progress is not None:
            on_progress(completed, len(pages), result.repaired)
        try:
            records = lettering.load_lettering_metadata(source, current)["regions"]
        except (KeyError, OSError, ValueError):
            result.unreadable += 1
            continue
        text = " ".join(record.get("text") or "" for record in records)
        if BACK_MATTER.search(text) and LINK.search(text):
            continue
        reasons = [_reason(record) for record in records]
        candidates = [record for record, reason in zip(records, reasons) if reason == "untranslated"][:retry_budget]
        retried = {}
        if candidates and not cancelled.is_set():
            retry_budget -= len(candidates)
            try:
                retried = await _retry_text(candidates, config, language)
            except Exception:
                logger.warning("Reader coverage translation retry failed for page %s", index + 1, exc_info=True)
        for region_index, record in enumerate(records):
            reason = reasons[region_index]
            if reason is None or cancelled.is_set():
                continue
            try:
                page = lettering.load_lettering_page(source, current, language)
                region = next((r for r in page.regions if r.index == region_index), None)
                if region is None:
                    result.unresolved += 1
                    continue
                dark_candidate = reason in {"artwork", "balloon"} and min(record.get("fg_colors") or (0,)) >= 165
                if dark_candidate and dark_dialogue_room(page.source, region.source_lines):
                    preview = lettering.preview_dialogue(page, region, "white_plain", (245, 245, 245), config=config)
                elif reason == "artwork":
                    preview = await _artwork_preview(page, region, config)
                elif reason == "untranslated":
                    source_text = record.get("text") or " ".join(record.get("texts", ()))
                    translation = retried.get(source_text)
                    if not translation:
                        result.unresolved += 1
                        continue
                    plain = translation.lower() if config.render.lowercase else translation.upper()
                    data = dict(region.data, translation=plain, translation_pre_layout=translation,
                                translation_rich=None)
                    data.pop("reader_repair_wrapped", None)
                    preview = _balloon_preview(page, replace(region, data=data), config, replacing_rendered_text=True)
                else:
                    preview = _balloon_preview(page, region, config)
                if preview is None or preview.merged or preview.data.get("reader_layout_fallback"):
                    result.unresolved += 1
                    continue
                if cancelled.is_set():
                    break
                current = lettering.publish_lettering(chapter, language, index, current, page, region,
                                                      preview.pixels, preview.data, revision=preview)
                result.repaired += 1
            except lettering.DialogueNeedsInput:
                result.unresolved += 1
            except Exception:
                logger.warning("Reader coverage review could not repair page %s, region %s",
                               index + 1, region_index + 1, exc_info=True)
                result.unresolved += 1
    return result
