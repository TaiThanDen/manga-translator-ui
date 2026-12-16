"""Visual hints from confirmed Reader recoveries, used to propose local OCR crops."""

from math import ceil, floor

import cv2
import numpy as np

from .utils import Quadrilateral


MAX_STYLES = 8
MAX_CROPS = 24
REFERENCE_WIDTH = 1024


def _ink_response(gray, size, bright):
    edge = max(5, round(size * .85) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge))
    method = cv2.MORPH_TOPHAT if bright else cv2.MORPH_BLACKHAT
    return cv2.morphologyEx(gray, method, kernel)


def _appearance(ink, height):
    fill = float(ink.mean())
    if not .045 <= fill <= .72 or np.count_nonzero(ink) < 12:
        return None
    distance = cv2.distanceTransform(ink.astype(np.uint8), cv2.DIST_L2, 3)
    stroke = float(np.percentile(distance[ink], 67) / height)
    return fill, stroke


def source_styles(source, regions):
    """Keep numeric characteristics of source ink; neither pixels nor words are stored."""
    gray = cv2.cvtColor(source, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape
    styles = set()
    for row in regions:
        if not row.get("text"):
            continue
        center = np.asarray(row["center"])
        theta = np.deg2rad(row.get("angle", 0))
        cosine, sine = np.cos(theta), np.sin(theta)
        lines = (np.asarray(row["lines"]) - center) @ [[cosine, sine], [-sine, cosine]] + center
        for line in lines:
            x, y = np.maximum(np.floor(line.min(axis=0)).astype(int), 0)
            right, bottom = np.minimum(np.ceil(line.max(axis=0)).astype(int) + 1, (width, height))
            w, h = right - x, bottom - y
            size = min(w, h)
            if size < 4 or max(w, h) < size * 1.35:
                continue
            pad = max(2, round(size * .28))
            left, top = max(0, x - pad), max(0, y - pad)
            crop = gray[top:bottom + pad, left:right + pad]
            within = np.s_[y - top:bottom - top, x - left:right - left]
            margin = np.ones(crop.shape, dtype=bool)
            margin[within] = False
            background = np.median(crop[margin]) if margin.any() else np.median(crop)
            dark, light = np.percentile(crop[within], (12, 88))
            bright = bool(light - background > background - dark)
            response = _ink_response(crop, size, bright)[within]
            threshold, _ = cv2.threshold(response, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
            ink = response > max(18, threshold)
            ys, xs = np.nonzero(ink)
            if not len(xs):
                continue
            ink = ink[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            ink_height = max(1, ink.shape[1] if h > w else ink.shape[0])
            normalized = round(ink_height * REFERENCE_WIDTH / width)
            appearance = _appearance(ink, ink_height)
            if appearance is not None and 6 <= normalized <= 120:
                fill, stroke = appearance
                styles.add((bright, bool(h > w), round(normalized / 2) * 2, round(fill, 1), round(stroke, 2)))
    return sorted(styles)[:MAX_STYLES]


def _bounds(points):
    x, y = points.min(axis=0)
    right, bottom = points.max(axis=0)
    return x, y, right, bottom


def _overlap(a, b):
    x, y, r, d = a
    xx, yy, rr, dd = b
    common = max(0, min(r, rr) - max(x, xx)) * max(0, min(d, dd) - max(y, yy))
    smaller = min((r - x) * (d - y), (rr - xx) * (dd - yy))
    return smaller > 0 and common >= .45 * smaller


def _matching_rows(gray, size, bright, fill_ref, stroke_ref):
    response = _ink_response(gray, size, bright)
    ink = (response > 23).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    w, h, area = stats[:, 2:].T
    keep = ((h >= size * .30) & (h <= size * 1.45) & (w >= max(2, size * .08))
            & (w <= size * 3.8) & (area >= max(5, size * .10)))
    keep[0] = False
    if count == 1 or not keep.any():
        return
    glyphs = keep[labels].astype(np.uint8)
    joined = cv2.dilate(glyphs, np.ones((1, max(3, round(size * .86))), np.uint8))
    _, rows, stats, _ = cv2.connectedComponentsWithStats(joined)
    for label, (x, y, w, h, _) in enumerate(stats[1:], 1):
        if not size * .51 <= h <= size * 1.55 or w < h * 1.35 or w > size * 24:
            continue
        region = (rows[y:y+h, x:x+w] == label) & (glyphs[y:y+h, x:x+w] > 0)
        ys, xs = np.nonzero(region)
        if not len(xs):
            continue
        left, right = xs.min(), xs.max() + 1
        top, bottom = ys.min(), ys.max() + 1
        appearance = _appearance(region[top:bottom, left:right], h)
        if appearance is None:
            continue
        fill, stroke = appearance
        if abs(fill - fill_ref) > .23 or abs(stroke - stroke_ref) > .085:
            continue
        pad = max(2, round(size * .12))
        box = (max(0, x + left - pad), max(0, y + top - pad),
               min(gray.shape[1] - 1, x + right + pad), min(gray.shape[0] - 1, y + bottom + pad))
        distance = abs(h / size - .87) + abs(fill - fill_ref) + 3 * abs(stroke - stroke_ref)
        yield distance, box


def learned_crops(image, styles, recognized, threshold):
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape
    scale = min(1, REFERENCE_WIDTH / width, 4096 / height)
    if scale < 1:
        gray = cv2.resize(gray, (max(1, round(width * scale)), max(1, round(height * scale))),
                          interpolation=cv2.INTER_AREA)
    known = [_bounds(line.pts) for line in recognized if line.text and line.prob >= threshold]
    candidates = []
    for bright, vertical, normalized, fill, stroke in styles[:MAX_STYLES]:
        size = normalized * width * scale / REFERENCE_WIDTH
        if size < 5:
            continue
        scan = np.ascontiguousarray(gray.T) if vertical else gray
        for distance, (x, y, right, bottom) in _matching_rows(scan, size, bright, fill, stroke):
            if vertical:
                x, y, right, bottom = y, x, bottom, right
            box = (floor(x / scale), floor(y / scale),
                   min(width - 1, ceil(right / scale)), min(height - 1, ceil(bottom / scale)))
            if not any(_overlap(box, prior) for prior in known):
                candidates.append((distance, box, vertical))
    proposals = []
    for _, box, vertical in sorted(candidates):
        if any(_overlap(box, prior) for prior in known):
            continue
        x, y, right, bottom = box
        quad = Quadrilateral(np.array([[x, y], [right, y], [right, bottom], [x, bottom]]), "", 0.)
        quad.direction = "v" if vertical else "h"
        proposals.append(quad)
        known.append(box)
        if len(proposals) == MAX_CROPS:
            break
    return proposals


def accepted_crops(proposals, retries, threshold):
    crops = set(map(id, proposals))
    return [line for line in retries if id(line) in crops and line.prob >= max(.85, threshold)
            and sum(c.isalnum() for c in line.text.strip()) >= 2]
