"""Speech-balloon geometry shared by the Reader's OCR, cleanup and lettering."""

from difflib import SequenceMatcher

import cv2
import numpy as np

from .lettering_weight import dark_lettering_appearance
from .utils import Quadrilateral


class ReaderBalloons:
    def __init__(self, mask):
        _, self.labels, self.stats, _ = cv2.connectedComponentsWithStats(
            (mask > 0).astype(np.uint8)
        )

    def owner(self, polygons):
        points = np.rint(polygons).astype(np.int32).reshape(-1, 4, 2)
        x, y, w, h = cv2.boundingRect(points.reshape(-1, 2))
        left, top = max(0, x), max(0, y)
        right = min(self.labels.shape[1], x + w)
        bottom = min(self.labels.shape[0], y + h)
        if left >= right or top >= bottom:
            return 0
        covered = np.zeros((bottom - top, right - left), np.uint8)
        cv2.fillPoly(covered, points - (left, top), 1)
        ids = self.labels[top:bottom, left:right][covered > 0]
        counts = np.bincount(ids)
        if counts.size < 2:
            return 0
        counts[0] = 0
        label = int(counts.argmax())
        return label if counts[label] >= len(ids) * .72 else 0

    def crop(self, label):
        x, y, w, h, _ = self.stats[label]
        sl = np.s_[y:y + h, x:x + w]
        return (x, y), sl, self.labels[sl] == label


READER_ART_LETTERING_COLOR = (67, 67, 67)
READER_ART_OUTLINE_COLOR = (255, 255, 255)
READER_ART_OUTLINE_WIDTH = .15

READER_LETTERING_STYLES = {
    "white_outline": (READER_ART_LETTERING_COLOR, READER_ART_OUTLINE_COLOR, READER_ART_OUTLINE_WIDTH),
    "soft_outline": ((82, 82, 82), (255, 255, 255), .10),
    "strong_outline": ((37, 37, 37), (255, 255, 255), .19),
    "gray_plain": ((105, 105, 105), (255, 255, 255), 0.),
    "black_plain": ((20, 20, 20), (255, 255, 255), 0.),
    "white_ink": ((252, 252, 252), (19, 19, 19), .13),
    "black_white_outline": ((24, 24, 24), (255, 255, 255), .14),
    "white_plain": ((252, 252, 252), (19, 19, 19), 0.),
    "source_color": (None, (255, 255, 255), .12),
    "black_bold": ((20, 20, 20), (255, 255, 255), 0.),
    "black_bold_italic": ((20, 20, 20), (255, 255, 255), 0.),
    "black_italic": ((20, 20, 20), (255, 255, 255), 0.),
}


def gray_lettering_has_white_outline(source, cleaned, lines, foreground):
    """Find bright source pixels removed next to gray ink during cleanup."""
    darkest, lightest = min(foreground), max(foreground)
    if not 95 <= darkest <= lightest <= 170 or lightest - darkest >= 10 or not len(lines):
        return False

    polygons = np.rint(lines).astype(np.int32).reshape(-1, 4, 2)
    x, y, w, h = cv2.boundingRect(polygons.reshape(-1, 2))
    left, top = max(0, x - 6), max(0, y - 6)
    patch = np.s_[top:y + h + 6, left:x + w + 6]
    original = source[patch]
    background = cleaned[patch]
    if not original.size:
        return False

    mask = np.zeros(original.shape[:2], np.uint8)
    cv2.fillPoly(mask, polygons - (left, top), 1)
    near_lines = cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0
    original_gray = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY).astype(np.int16)
    background_gray = cv2.cvtColor(background, cv2.COLOR_RGB2GRAY).astype(np.int16)
    ink = (
        near_lines & (abs(original_gray - np.mean(foreground)) < 32)
        & (background_gray - original_gray > 25)
    )
    ink_count = np.count_nonzero(ink)
    if ink_count < 24:
        return False
    near_ink = cv2.dilate(ink.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    outline = near_lines & near_ink & (original_gray >= 237) & (original_gray - background_gray >= 19)
    return np.count_nonzero(outline) >= max(24, .35 * ink_count)


def gray_lettering_needs_no_outline(source, cleaned, lines, foreground):
    """Confirm mid-gray source ink on light paper before dropping a dark halo."""
    darkest, lightest = min(foreground), max(foreground)
    if darkest < 115 or lightest > 155 or lightest - darkest >= 10 or not len(lines):
        return False

    polygons = np.rint(lines).astype(np.int32).reshape(-1, 4, 2)
    x, y, w, h = cv2.boundingRect(polygons.reshape(-1, 2))
    left, top = max(0, x - 2), max(0, y - 2)
    right, bottom = min(source.shape[1], x + w + 2), min(source.shape[0], y + h + 2)
    if left >= right or top >= bottom:
        return False

    patch = np.s_[top:bottom, left:right]
    mask = np.zeros((bottom - top, right - left), np.uint8)
    cv2.fillPoly(mask, polygons - (left, top), 1)
    if np.count_nonzero(mask) < 50:
        return False

    line_pixels = source[patch][mask > 0].min(axis=1)
    nearby = cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0
    source_pixels = source[patch][nearby].min(axis=1)
    paper_pixels = cleaned[patch][nearby].min(axis=1)
    low, high = np.percentile(paper_pixels, (5, 95))
    ink = source_pixels[source_pixels <= lightest + 20]
    return (
        low >= lightest + 90 and high - low <= 12
        and np.percentile(line_pixels, 5) <= lightest + 20
        and np.count_nonzero(ink < darkest - 12) < .025 * len(ink)
    )


def _extended_lettering_sample(source, cleaned, lines, foreground):
    """Confirm strong source ink and its edge against the actual cleaned area."""
    darkest, lightest = min(foreground), max(foreground)
    colored = lightest - darkest >= 28
    dark = lightest <= 80
    light = darkest >= 185
    if not (colored or dark or light) or not len(lines):
        return None

    polygons = np.rint(lines).astype(np.int32).reshape(-1, 4, 2)
    x, y, w, h = cv2.boundingRect(polygons.reshape(-1, 2))
    left, top = max(0, x - 6), max(0, y - 6)
    patch = np.s_[top:y + h + 6, left:x + w + 6]
    original, background = source[patch], cleaned[patch]
    if not original.size:
        return None
    mask = np.zeros(original.shape[:2], np.uint8)
    cv2.fillPoly(mask, polygons - (left, top), 1)
    inside = mask > 0
    area = np.count_nonzero(inside)
    if area < 50:
        return None
    if colored:
        rgb = original.astype(np.int16)
        ink = (np.ptp(rgb, axis=2) >= 28) & (abs(rgb - foreground).max(axis=2) <= 34)
        removed = (abs(rgb - background).max(axis=2) >= 42) & inside
        return "colored_ink" if np.count_nonzero(ink & removed) >= max(30, .055 * area) else None

    original_gray = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY).astype(np.int16)
    background_gray = cv2.cvtColor(background, cv2.COLOR_RGB2GRAY).astype(np.int16)
    change = original_gray - background_gray
    if light:
        ink = inside & (original_gray >= 232) & (change >= 38)
        opposite_edge = (original_gray <= 112) & (change <= -20)
    else:
        ink = inside & (original_gray <= 80) & (change <= -32)
        opposite_edge = (original_gray >= 235) & (change >= 20)
    count = np.count_nonzero(ink)
    if count < max(32, .055 * area):
        return None
    edge_near_ink = cv2.dilate(ink.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    edge_count = np.count_nonzero(opposite_edge & edge_near_ink)
    background_values = background_gray[inside]
    if light and edge_count < max(16, .08 * count) and np.percentile(background_values, 90) <= 155:
        return "plain_white"
    if dark and edge_count >= max(28, .70 * count) and np.median(background_values) <= 230:
        return "outlined_black"
    if dark and np.percentile(background_values, 10) >= 225:
        styles = []
        for polygon in polygons:
            x, y, w, h = cv2.boundingRect(polygon - (left, top))
            if x < 0 or y < 0 or h < 12 or w < 2.8 * h:
                continue
            result = dark_lettering_appearance(ink[y:y + h, x:x + w], h)
            if result:
                styles.append(result[0])
        if styles and len(styles) >= len(polygons) / 2:
            if styles.count("bold_italic") >= len(styles) * .75:
                return "bold_italic"
            if styles.count("plain_italic") >= len(styles) * .75:
                return "plain_italic"
            if styles.count("plain_black") == len(polygons) and edge_count < max(16, .08 * count):
                # Every source row must look like ordinary upright lettering.
                # Missing or mixed rows are too ambiguous for this broad rule.
                return "plain_black"
            if styles.count("bold") + styles.count("bold_italic") >= len(polygons) / 2:
                return "bold"
    return None


def reader_lettering_sample(source, cleaned, lines, foreground, *, extended=True):
    """Classify visible source lettering with enough evidence to reuse a correction."""
    if gray_lettering_needs_no_outline(source, cleaned, lines, foreground):
        return "plain_gray"
    if gray_lettering_has_white_outline(source, cleaned, lines, foreground):
        return "outlined_gray"
    return _extended_lettering_sample(source, cleaned, lines, foreground) if extended else None


def set_reader_lettering_style(region, style, *, source_ink=None):
    foreground, outline, width = READER_LETTERING_STYLES[style]
    if foreground is None:
        foreground = tuple(map(int, region.fg_colors if source_ink is None else source_ink))
        luminance = sum(channel * weight for channel, weight in zip(foreground, (.299, .587, .114)))
        outline = (19, 19, 19) if luminance >= 155 else (255, 255, 255)
    region.fg_colors, region.bg_colors, region.default_stroke_width = foreground, outline, width
    region.adjust_bg_color = False
    if style in ("black_bold", "black_bold_italic", "black_italic"):
        _set_lettering_emphasis(region, bold=style != "black_italic", italic=style != "black_bold")


def _set_lettering_emphasis(region, *, bold, italic):
    from .rendering.rich_text import (
        RubyRun, TcyRun, ensure_rich_text_document, legacy_line_breaks_to_document,
    )

    document = (ensure_rich_text_document(region.translation_rich) if region.translation_rich
                else legacy_line_breaks_to_document(region.translation))
    for paragraph in document.blocks:
        for run in paragraph.inlines:
            text_runs = run.base if isinstance(run, RubyRun) else (
                run.content if isinstance(run, TcyRun) else [run]
            )
            for text_run in text_runs:
                text_run.style.bold = bold
                if italic and not text_run.style.italic:
                    text_run.style.italic = 12
    region.set_translation_rich(document)


def group_dialogue_lines(lines, balloons):
    """Group adjacent aligned rows, leaving distinct lobes and columns separate."""
    groups = {}
    for index, line in enumerate(lines):
        # A single Latin glyph (e.g. English "I") can be taller than wide.
        # Its box alone cannot establish the direction of the dialogue.
        word = line.text.strip()
        single_letter = len(word) == 1 and word.isascii() and word.isalpha()
        if (line.direction != 'h' and not single_letter) or not any('A' <= c <= 'Z' for c in word.upper()):
            continue
        points = np.asarray(line.pts)
        owner = balloons.owner(points)
        if owner:
            x, y = points.mean(axis=0)
            width, height = np.ptp(points, axis=0)
            groups.setdefault(owner, []).append((y, x, width, height, index))
    for rows in groups.values():
        rows.sort()
        tracks = []
        for row in rows:
            y, x, width, height, _ = row
            matches = []
            for track in tracks:
                prev_y, prev_x, prev_width, prev_height, _ = track[-1]
                line_height = (height + prev_height) / 2
                offset = abs(x - prev_x)
                center_tolerance = max(.60 * line_height, .18 * min(width, prev_width))
                # A nearly coaxial row may follow one unreadable line. A shift
                # to a different column or lobe still breaks the track.
                max_gap = 2.22 if offset <= .25 * line_height else 1.65
                if (.40 * line_height <= y - prev_y <= max_gap * line_height
                        and offset <= center_tolerance
                        and min(height, prev_height) >= .48 * max(height, prev_height)):
                    matches.append((offset, len(track), track))
            if matches:
                min(matches, key=lambda item: (item[0], -item[1]))[2].append(row)
            else:
                tracks.append([row])
        for track in tracks:
            if len(track) > 1 and any(lines[row[4]].direction == 'h' for row in track):
                yield [row[4] for row in track]


def proposed_ocr_lines(image, bubbles, recognized, *, local_crop=False):
    """Look for missed horizontal rows of glyphs on light balloon interiors."""
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    known = []
    for line in recognized:
        if line.text and line.text.strip():
            low, high = line.pts.min(axis=0), line.pts.max(axis=0)
            known.append((line, low, high))
    proposals = []
    for label, (_, _, width, height, _) in enumerate(bubbles.stats[1:], 1):
        if width < 17 or height < 15 or (not local_crop and width > image.shape[1] * .92):
            continue
        (x, y), sl, inside = bubbles.crop(label)
        safe = cv2.erode(
            inside.astype(np.uint8), np.ones((5, 5), np.uint8),
            borderType=cv2.BORDER_CONSTANT, borderValue=0,
        ).astype(bool)
        values = gray[sl]
        if not np.any(safe) or (values[safe] > 210).mean() < .62:
            continue
        _, glyphs, stats, _ = cv2.connectedComponentsWithStats((values < 147).astype(np.uint8))
        border_ids = set(np.unique(glyphs[~safe]))
        rows = []
        for idx in sorted(range(1, len(stats)), key=lambda i: stats[i, 1] + stats[i, 3]):
            gx, gy, gw, gh, area = stats[idx]
            if (idx in border_ids or not (5 <= gh <= min(64, height * .64))
                    or not (2 <= gw <= gh * 1.6) or area < 9):
                continue
            baseline = gy + gh
            if rows and baseline - rows[-1][0] <= max(2, gh * .25):
                rows[-1][1].append((gx, gy, gw, gh))
            else:
                rows.append((baseline, [(gx, gy, gw, gh)]))
        for _, row in rows:
            # A connected two-letter interjection can be the only lettering
            # in a small balloon. The recognition gate still checks its text.
            if len(row) < 2 and not (width <= 70 and height <= 100 and row[0][2] >= row[0][3]):
                continue
            row.sort()
            height_ref = np.median([glyph[3] for glyph in row])
            # Ignore rows of unrelated scattered ink.
            if any(g2[0] - (g1[0] + g1[2]) > height_ref * 1.30 for g1, g2 in zip(row, row[1:])):
                continue
            left = max(x, x + row[0][0] - 3)
            right = min(x + width - 1, x + max(a + c for a, _, c, _ in row) + 3)
            top = max(y, y + min(b for _, b, _, _ in row) - 3)
            bottom = min(y + height - 1, y + max(b + d for _, b, _, d in row) + 3)
            if right - left < .85 * (bottom - top):
                continue
            match = None
            for line, lo, hi in known:
                overlap_w = min(right, hi[0]) - max(left, lo[0])
                overlap_h = min(bottom, hi[1]) - max(top, lo[1])
                if overlap_w >= (right - left) * .55 and overlap_h >= (bottom - top) * .55:
                    match = line
                    break
            if match is not None and match.prob >= .72:
                continue
            quad = Quadrilateral(np.array([[left, top], [right, top], [right, bottom], [left, bottom]]), '', 0.)
            quad.direction = 'h'
            proposals.append((quad, match))
    return proposals[:32]


def accept_ocr_retries(lines, retries, proposals, threshold):
    accepted = list(lines)
    by_id = {id(line): i for i, line in enumerate(accepted)}
    original_by_proposal = {id(quad): previous for quad, previous in proposals}
    for line in retries:
        if id(line) not in original_by_proposal:
            continue
        existing = original_by_proposal[id(line)]
        word = line.text.strip()
        latin = sum(c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' for c in word.upper())
        if latin < 2 or latin < .8 * sum(c.isalpha() for c in word) or line.prob < max(.83, threshold):
            continue
        if existing is None:
            accepted.append(line)
        elif (line.prob >= existing.prob + .10
              and SequenceMatcher(None, word.upper(), existing.text.upper()).ratio() >= .65):
            accepted[by_id[id(existing)]] = line
    return accepted


def padded_ocr_trials(image, lines, threshold):
    """Re-read weak detector boxes with enough room for cut-off glyph edges."""
    height, width = image.shape[:2]
    batches = {}
    for index, line in enumerate(lines):
        if line.text and line.prob >= max(.35, threshold):
            continue
        points = np.rint(line.pts).astype(int)
        (x, y), (right, bottom) = points.min(axis=0), points.max(axis=0)
        line_height = bottom - y
        if line_height < 8 or right - x < 1.35 * line_height:
            continue
        patch = image[max(y, 0):min(bottom, height), max(x, 0):min(right, width)]
        if not patch.size or np.mean(np.min(patch, axis=2) > 205) < .48:
            continue
        trials = []
        for x_pad, y_pad in ((.17, .17), (.34, .24), (.89, .28)):
            dx, dy = max(2, round(line_height * x_pad)), max(2, round(line_height * y_pad))
            l, t, r, b = max(0, x - dx), max(0, y - dy), min(width - 1, right + dx), min(height - 1, bottom + dy)
            trials.append(Quadrilateral(np.array([[l, t], [r, t], [r, b], [l, b]]), '', 0.))
        batches[index] = trials
        if len(batches) >= 16:
            break
    return batches


def accept_padded_ocr(lines, batches, results, threshold):
    seen = {id(result) for result in results}
    updated = list(lines)
    for index, trials in batches.items():
        votes = {}
        for trial in trials:
            if id(trial) not in seen:
                continue
            key = ''.join(c for c in trial.text.upper() if c.isascii() and c.isalnum())
            if len(key) >= 3:
                votes.setdefault(key, []).append(trial)
        majority = max(votes.values(), key=len, default=[])
        if len(majority) >= 2:
            best = max(majority, key=lambda trial: trial.prob)
            if best.prob >= max(.46, threshold, lines[index].prob + .06):
                updated[index] = best
    return updated


def dark_dialogue_room(image, lines):
    """Find a bounded, flat dark interior around confirmed light lettering."""
    points = np.rint(lines).astype(np.int32).reshape(-1, 4, 2)
    if not points.size:
        return None
    x, y, w, h = cv2.boundingRect(points.reshape(-1, 2))
    height, width = image.shape[:2]
    row_height = float(np.median(np.ptp(points, axis=1)[:, 1]))
    if min(w, h) < 12 or max(w / width, h / height) > .55:
        return None
    pad = max(10, min(48, round(row_height * 1.5)))
    left, top = max(0, x-pad), max(0, y-pad)
    right, bottom = min(width, x+w+pad), min(height, y+h+pad)
    sl = np.s_[top:bottom, left:right]
    gray = cv2.cvtColor(image[sl], cv2.COLOR_RGB2GRAY)
    guide = np.zeros(gray.shape, np.uint8)
    local = points - (left, top)
    cv2.fillPoly(guide, local, 1)
    values = gray[guide > 0]
    if len(values) < 100 or (values < 65).mean() < .60 or (values > 170).mean() < .035:
        return None
    edge = max(5, min(27, round(row_height * .85) | 1))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge))
    closed = cv2.morphologyEx((gray < 65).astype(np.uint8), cv2.MORPH_CLOSE, kernel)
    bubbles = ReaderBalloons(closed)
    owner = bubbles.owner(local)
    if not owner:
        return None
    inside = bubbles.labels == owner
    if (gray[inside] < 65).mean() < .79 or np.count_nonzero(inside) < np.count_nonzero(guide):
        return None
    return (left, top), sl, inside


def add_dark_dialogue_rooms(image, mask, regions):
    combined = np.zeros(image.shape[:2], np.uint8) if mask is None else (mask > 0).astype(np.uint8) * 255
    for region in regions:
        if (region.perspective_quad is None and min(region.fg_colors) >= 165
                and (room := dark_dialogue_room(image, region.lines))):
            _, sl, inside = room
            # Include locally verified interiors missed by the balloon detector.
            combined[sl] |= inside.astype(np.uint8) * 255
    return combined


def flat_dialogue_cleanup(image, mask, bubbles, regions):
    """Remove isolated glyphs on flat paper without sampling the panel border."""
    gray = cv2.cvtColor(image[:, :, :3], cv2.COLOR_RGB2GRAY)
    base = image.copy()
    remaining = np.zeros_like(mask)
    changed = np.zeros(mask.shape, dtype=bool)
    assigned = {}
    protected = np.zeros_like(mask)
    for region in regions:
        owner = bubbles.owner(region.lines) if bubbles is not None and len(region.lines) else 0
        if owner:
            assigned.setdefault(owner, []).extend(region.lines)
        else:
            cx, cy = region.center
            region.reader_layout_fallback = {
                'reason': 'outside_balloon', 'x': float(cx / image.shape[1]),
                'y': float(cy / image.shape[0]),
                'text': region.translation_pre_layout or region.translation,
            }
            if len(region.lines):
                cv2.fillPoly(protected, np.rint(region.lines).astype(np.int32), 1)
    for owner, polygons in assigned.items():
        (x, y), sl, inside = bubbles.crop(owner)
        inside = inside & (protected[sl] == 0)
        remaining[sl][inside] = mask[sl][inside]
        padded = cv2.erode(
            inside.astype(np.uint8), np.ones((7, 7), np.uint8),
            borderType=cv2.BORDER_CONSTANT, borderValue=0,
        ).astype(bool)
        guide = np.zeros(inside.shape, np.uint8)
        cv2.fillPoly(guide, np.rint(polygons).astype(np.int32) - (x, y), 1)
        support = padded & (cv2.dilate(guide, np.ones((19, 19), np.uint8)) > 0)
        values = gray[sl]
        samples = image[sl][:, :, :3][support & (guide == 0)]
        if len(samples) < 50:
            continue
        dark = np.median(values[padded]) < 70
        paper = np.rint(np.percentile(samples, 35 if dark else 65, axis=0)).astype(np.uint8)
        if ((paper.max() > 70 if dark else paper.min() < 205)
                or np.mean(np.max(np.abs(samples.astype(int) - paper), axis=1) <= 10) < .68):
            continue

        # Check connected strokes against the un-eroded image so clipped frame
        # rules cannot become eligible glyph fragments.
        ink = (values > int(paper.max()) + 22 if dark else values < int(paper.min()) - 22).astype(np.uint8)
        _, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
        seeded = np.unique(labels[(guide > 0) & padded & (ink > 0)])
        border = set(np.unique(labels[~inside]))
        line_height = np.median(np.ptp(np.asarray(polygons), axis=1)[:, 1])
        trusted = (mask[sl] > 0) & padded & (cv2.dilate(guide, np.ones((5, 5), np.uint8)) > 0)
        trusted_area = np.bincount(labels[trusted], minlength=len(stats))
        eligible = [
            i for i in seeded
            if i not in border
            and stats[i, cv2.CC_STAT_AREA] <= max(30, int(guide.sum() * .46))
            and (stats[i, cv2.CC_STAT_HEIGHT] <= line_height * 1.28
                 or trusted_area[i] >= .94 * stats[i, cv2.CC_STAT_AREA])
        ]
        if not eligible:
            continue
        strokes = np.isin(labels, eligible).astype(np.uint8)
        erase = inside & (cv2.dilate(strokes, np.ones((5, 5), np.uint8)) > 0)
        # Remove only the pixels actually painted. Any protected or rejected
        # strokes in the refined mask retain the configured inpainting pass.
        remaining[sl][erase] = 0
        base[sl][:, :, :3][erase] = paper
        changed[sl][erase] = True
    return base, remaining, changed
