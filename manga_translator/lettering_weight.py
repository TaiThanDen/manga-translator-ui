"""Measure stroke weight and slant from horizontal, dark lettering on flat paper."""

import cv2
import numpy as np


def dark_lettering_shape(mask, line_height):
    """Return median stroke weight and rightward tilt across separable glyphs."""
    mask = mask.astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    weights, tilts = [], []
    for label, (x, y, width, height, area) in enumerate(stats[1:], 1):
        if not (.38 * line_height <= height <= 1.05 * line_height
                and .16 * height <= width <= 1.02 * height and area >= 16):
            continue
        glyph = (labels[y:y + height, x:x + width] == label).astype(np.uint8)
        distances = cv2.distanceTransform(np.pad(glyph, 1), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)[1:-1, 1:-1]
        weights.append(2 * np.percentile(distances[glyph > 0], 65) / height)
        rows = np.nonzero(glyph.sum(axis=1))[0]
        centers = (glyph[rows] @ np.arange(width)) / glyph[rows].sum(axis=1)
        middle = (rows >= height * .15) & (rows <= height * .85)
        if middle.sum() >= 5:
            row = rows[middle].astype(float)
            row -= row.mean()
            tilts.append(-float(row @ (centers[middle] - centers[middle].mean()) / (row @ row)))
    if len(weights) < 5 or len(tilts) < 5:
        return None
    return float(np.median(weights)), float(np.median(tilts)), float(np.mean(np.array(tilts) >= .12))


def dark_lettering_appearance(mask, line_height):
    metrics = dark_lettering_shape(mask, line_height)
    if metrics is None:
        return None
    weight, slant, agreement = metrics
    if weight < .19:
        if weight >= .10 and slant >= .21 and agreement >= .72:
            # A thick italic word with several narrow punctuation marks can
            # have a deceptively low median component weight.
            _, _, width, height = cv2.boundingRect(mask.astype(np.uint8))
            if np.count_nonzero(mask) <= .36 * width * height:
                return "plain_italic", metrics
        if .10 <= weight <= .18 and abs(slant) <= .075 and agreement <= .25:
            return "plain_black", metrics
        return None
    kind = "bold_italic" if slant >= .16 and agreement >= .60 else "bold"
    return kind, metrics
