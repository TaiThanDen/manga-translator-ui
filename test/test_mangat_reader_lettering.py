import asyncio

import cv2
import numpy as np
import pytest

from manga_translator import rendering
from manga_translator.config import Config
from manga_translator.reader_text import (
    ReaderBalloons, accept_padded_ocr, add_dark_dialogue_rooms, flat_dialogue_cleanup, proposed_ocr_lines,
)
from manga_translator.rendering.auto_linebreak import _calc_horizontal_layout, _insert_br_by_pixel_budget
from manga_translator.rendering.rich_text import Paragraph, RichTextDocument, TextRun, TextStyle, ensure_rich_text_document
from manga_translator.textline_merge import dispatch as merge
from manga_translator.utils import Quadrilateral, TextBlock


def quad(x, y, w, h):
    return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]])


def dialogue_region(index, source, placed, text, size=16):
    from desktop_qt_ui import mangat_lettering as lettering

    center = np.asarray(placed)
    return lettering._region(index, dict(
        translation=text, translation_pre_layout=text, texts=["source"],
        lines=[quad(*source).tolist()], center=center.tolist(), angle=0,
        render_box_rect_local=[-52, -17, 52, 17], font_size=size,
        fg_colors=(20, 20, 20), stroke_width=0, target_lang="VIN", direction="h",
    ), 520, 340)


def test_reader_dialogue_repairs_source_residue_and_moves_translation_to_source_balloon():
    from desktop_qt_ui import mangat_lettering as lettering

    paper = np.full((340, 520, 3), 45, np.uint8)
    cv2.ellipse(paper, (142, 173), (106, 94), 0, 0, 360, (248, 248, 248), -1)
    cv2.ellipse(paper, (376, 173), (112, 102), 0, 0, 360, (248, 248, 248), -1)
    clean = paper.copy()
    cv2.putText(clean, "NOTE", (337, 166), cv2.FONT_HERSHEY_SIMPLEX, .7, (12, 12, 12), 2)
    region = dialogue_region(0, (329, 141, 85, 30), (141, 144), "CHÚ Ý NGAY!")
    neighbor = dialogue_region(1, (91, 186, 89, 28), (141, 202), "IM LẶNG", 30)
    translated = clean.copy()
    for block in (region, neighbor):
        rendering.render(translated, lettering._text_block(block), block.points, False, 1, False, Config())
    page = lettering.LetteringPage(clean.copy(), clean, translated, (region, neighbor), {})
    preview = lettering.preview_dialogue(page, region, "black_plain", (20, 20, 20))
    assert preview.data["translation"] == "CHÚ Ý NGAY!"
    assert preview.data["font_size"] > region.data["font_size"]
    assert np.asarray(preview.data["reader_repair_points"]).mean(0)[0] > 300
    assert preview.cleaned is not None
    x, y, right, bottom = preview.bounds
    fixed = clean.copy()
    fixed[y:bottom, x:right] = preview.cleaned
    assert np.all(fixed[141:170, 330:410] >= 240)
    assert np.array_equal(fixed[paper[:, :, 0] == 45], paper[paper[:, :, 0] == 45])
    edited = translated.copy()
    edited[y:bottom, x:right] = preview.pixels
    assert np.array_equal(edited[183:220, :230], translated[183:220, :230])
    assert np.array_equal(edited[130:155, 105:182], paper[130:155, 105:182])


def test_reader_dialogue_groups_adjacent_fragments_and_asks_when_ownership_is_unclear():
    from desktop_qt_ui import mangat_lettering as lettering

    clean = np.full((340, 520, 3), 30, np.uint8)
    cv2.ellipse(clean, (180, 150), (133, 101), 0, 0, 360, (250, 250, 250), -1)
    first = dialogue_region(0, (130, 125, 95, 22), (175, 100), "ĐỪNG ĐI")
    second = dialogue_region(1, (131, 152, 94, 22), (180, 200), "MỘT MÌNH.")
    page = lettering.LetteringPage(clean, clean, clean.copy(), (first, second), {})
    merged = lettering.preview_dialogue(page, second, "black_plain", (20, 20, 20))
    assert merged.merged == (0,)
    assert merged.data["translation"] == "ĐỪNG ĐI MỘT MÌNH."
    separate = dialogue_region(0, (130, 125, 95, 22), (175, 100), "ĐỪNG ĐI.")
    page.regions = (separate, second)
    with pytest.raises(lettering.DialogueNeedsInput) as error:
        lettering.preview_dialogue(page, second, "black_plain", (20, 20, 20))
    assert error.value.action == "target"
    chosen = lettering.preview_dialogue(page, second, "black_plain", (20, 20, 20),
                                       target_outline=[(132, 175), (225, 174), (224, 222), (132, 223)])
    assert not chosen.merged
    assert chosen.data["translation"] == "MỘT MÌNH."


def test_reader_drawn_target_and_erase_use_the_polygon_on_artwork():
    from desktop_qt_ui import mangat_lettering as lettering

    clean = np.full((340, 520, 3), 182, np.uint8)
    region = dialogue_region(0, (65, 110, 95, 22), (115, 120), "CHÚ Ý NGAY!")
    translated = clean.copy()
    rendering.render(translated, lettering._text_block(region), region.points, False, 1, False, Config())
    translated[160:166, 160:178] = 18  # a remnant in the flattened translation alone
    cv2.line(clean, (146, 182), (194, 182), (13, 13, 13), 2)
    translated[180:185] = clean[180:185]
    page = lettering.LetteringPage(clean.copy(), clean, translated, (region,), {})
    target = [(270, 100), (418, 83), (462, 168), (404, 236), (285, 218)]
    erase = [(154, 154), (185, 152), (188, 170), (153, 174)]
    preview = lettering.preview_dialogue(page, region, "black_plain", (20, 20, 20),
                                         target_outline=target, erase_outlines=(erase,))
    x, y, right, bottom = preview.bounds
    drawn = np.zeros_like(clean[:, :, 0], dtype=bool)
    drawn[y:bottom, x:right] = np.any(preview.pixels != preview.background, axis=2)
    (tx, ty, tr, tb), polygon = lettering.drawn_region(target, clean.shape)
    allowed = np.zeros_like(drawn)
    allowed[ty:tb, tx:tr] = polygon
    assert drawn.any() and not (drawn & ~allowed).any()
    patched = translated.copy()
    patched[y:bottom, x:right] = preview.pixels
    assert np.all(patched[160:166, 160:178] >= 175)
    assert np.array_equal(patched[180:185, 140:200], translated[180:185, 140:200])


def test_reader_manual_placement_fills_the_outline_independently_of_saved_size():
    from desktop_qt_ui import mangat_lettering as lettering

    clean = np.full((340, 520, 3), 240, np.uint8)
    region = dialogue_region(0, (50, 100, 90, 18), (100, 110), "ĐỠ!", size=12)
    page = lettering.LetteringPage(clean, clean, clean.copy(), (region,), {})
    sizes = []
    for width, height in [(80, 60), (200, 150)]:
        target = quad(220, 115, width, height)
        preview = lettering.preview_dialogue(page, region, "black_plain", (20, 20, 20),
                                             target_outline=target)
        sizes.append(preview.data["font_size"])
        x, y, _, _ = preview.bounds
        rows, cols = np.where(np.any(preview.pixels != preview.background, axis=2))
        assert x + cols.min() >= 222 and x + cols.max() <= 220 + width - 2
        assert y + rows.min() >= 117 and y + rows.max() <= 115 + height - 2
        assert max((np.ptp(cols)+1)/width, (np.ptp(rows)+1)/height) >= .85
    assert sizes[1] >= 2 * sizes[0] > 2 * region.data["font_size"]


@pytest.mark.parametrize("action", ["restyle", "place", "erase"])
def test_redraw_clears_missed_source_row_under_translation(action):
    from desktop_qt_ui import mangat_lettering as lettering

    blank = np.full((340, 520, 3), 45, np.uint8)
    cv2.ellipse(blank, (168, 157), (107, 92), 0, 0, 360, (248, 248, 248), -1)
    source = blank.copy()
    clean = blank.copy()
    cv2.putText(source, "UP", (139, 143), cv2.FONT_HERSHEY_SIMPLEX, .65, (18,)*3, 2, cv2.LINE_AA)
    for image in [source, clean]:
        cv2.putText(image, "LOST", (132, 168), cv2.FONT_HERSHEY_SIMPLEX, .65, (18,)*3, 2, cv2.LINE_AA)
    region = dialogue_region(0, (135, 124, 65, 21), (160, 162), "ĐỪNG ĐI")
    translated = clean.copy()
    rendering.render(translated, lettering._text_block(region), region.points, False, 1, False, Config())
    residue = np.any(clean != blank, axis=2)
    assert np.any(residue & np.any(translated != clean, axis=2))
    page = lettering.LetteringPage(source, clean, translated, (region,), {})
    kwargs = {"target_outline": quad(300, 115, 145, 80)} if action == "place" else {}
    if action == "erase":
        kwargs["erase_outlines"] = [quad(125, 147, 75, 30)]
    draft = lettering.preview_dialogue(page, region, "black_bold", (20,)*3, **kwargs)
    a, b, c, d = draft.bounds
    assert draft.cleaned is not None
    np.testing.assert_array_equal(draft.cleaned, blank[b:d, a:c])
    np.testing.assert_array_equal(draft.background, blank[b:d, a:c])
    assert np.any(draft.pixels != draft.background)
    assert np.any(page.clean != blank)


def test_drawn_cleanup_preserves_balloon_border_and_removes_antialiased_ink():
    from desktop_qt_ui import mangat_lettering as lettering

    base = np.full((120, 150, 3), (251, 249, 246), np.uint8)
    cv2.ellipse(base, (76, 70), (58, 50), 0, 0, 360, (20, 20, 20), 2, cv2.LINE_AA)
    clean = base.copy()
    cv2.putText(clean, "NO", (45, 68), cv2.FONT_HERSHEY_SIMPLEX, .8, (16, 16, 16), 2, cv2.LINE_AA)
    area = lettering.drawn_region(quad(13, 36, 90, 44), base.shape)
    lettering._erase_drawn(clean, clean.copy(), clean.copy(), np.zeros(base.shape[:2], bool),
                           [area], (0, 0), 24)
    np.testing.assert_array_equal(clean, base)


def test_tight_erase_recovers_one_unrecognized_source_glyph_under_an_overlay():
    from desktop_qt_ui import mangat_lettering as lettering

    blank = np.full((70, 90, 3), 246, np.uint8)
    source = blank.copy()
    cv2.putText(source, "X", (32, 45), cv2.FONT_HERSHEY_SIMPLEX, .65, (18,)*3, 2, cv2.LINE_AA)
    clean = source.copy()
    translated = clean.copy()
    cv2.putText(translated, "T", (32, 44), cv2.FONT_HERSHEY_SIMPLEX, .65, (45,)*3, 2, cv2.LINE_AA)
    area = lettering.drawn_region(quad(26, 24, 28, 28), blank.shape)
    lettering._erase_drawn(clean, source, translated, np.zeros(blank.shape[:2], bool), [area], (0, 0), 20)
    np.testing.assert_array_equal(clean, blank)


def test_drawn_cleanup_restores_flattened_text_over_speed_lines_exactly():
    from desktop_qt_ui import mangat_lettering as lettering

    base = np.full((110, 170, 3), 232, np.uint8)
    for x in range(10, 135, 8):
        cv2.line(base, (x, 20), (x+25, 83), (75, 75, 75), 1, cv2.LINE_AA)
    cv2.circle(base, (58, 55), 3, (25, 25, 25), -1)
    translated = base.copy()
    cv2.putText(translated, "GO!", (40, 68), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 3)
    area = lettering.drawn_region(quad(30, 30, 95, 50), base.shape)
    clean = base.copy()
    restore = lettering._erase_drawn(clean, base, translated, np.zeros(base.shape[:2], bool),
                                     [area], (0, 0), 30)
    translated[restore] = clean[restore]
    np.testing.assert_array_equal(translated, base)
    np.testing.assert_array_equal(clean, base)


@pytest.mark.parametrize(("shear", "stroke", "appearance", "style"), [
    (0., 11, "bold", "black_bold"),
    (.32, 11, "bold_italic", "black_bold_italic"),
    (.32, 5, "plain_italic", "black_italic"),
    (0., 5, "plain_black", "black_plain"),
])
def test_lettering_preserves_weight_and_slant_with_a_remembered_style(shear, stroke, appearance, style):
    from desktop_qt_ui import mangat_lettering as lettering
    from manga_translator.reader_text import reader_lettering_sample

    clean = np.full((130, 360, 3), 248, np.uint8)
    glyphs = np.zeros(clean.shape[:2], np.uint8)
    right = 13 if stroke == 11 else 18
    for x in range(40, 221, 36):
        glyphs[47:81, x:x + stroke] = 255
        glyphs[47:81, x + right:x + right + stroke] = 255
        glyphs[60:60 + min(stroke, 8), x:x + right + stroke] = 255
    moved = cv2.warpAffine(glyphs, np.float32([[1, -shear, shear * 80], [0, 1, 0]]),
                           (glyphs.shape[1], glyphs.shape[0]))
    source = clean.copy()
    source[moved > 160] = 12
    lines = [quad(34, 44, 231, 42)]
    assert reader_lettering_sample(source, clean, lines, (12, 12, 12)) == appearance
    assert reader_lettering_sample(clean, clean, lines, (12, 12, 12)) is None
    assert lettering.candidate_styles(None, None, appearance)[0] == style
    block = TextBlock(lines, ["NOTE"], font_size=24, translation="CHÚ Ý", target_lang="VIN",
                      fg_color=(12, 12, 12), bg_color=(255, 255, 255), default_stroke_width=.07)
    rendering.apply_reader_outline_style(block, source, clean, {appearance: style})
    if appearance == "plain_black":
        assert block.translation == "CHÚ Ý"
        assert block.default_stroke_width == 0
        assert block.fg_colors == (20, 20, 20)
        # A second row without enough ink must not inherit the first row's classification.
        assert reader_lettering_sample(source, clean, [*lines, quad(34, 90, 231, 29)],
                                       (12, 12, 12)) is None
        textured = clean.copy()
        textured[:, 150:200] = 185
        on_art = textured.copy()
        on_art[moved > 160] = 12
        assert reader_lettering_sample(on_art, textured, lines, (12, 12, 12)) is None
        return
    document = ensure_rich_text_document(block.translation_rich)
    assert document.plain_text() == "CHÚ Ý"
    run = document.blocks[0].inlines[0]
    assert bool(run.style.bold) == (stroke == 11)
    assert bool(run.style.italic) == bool(shear)


@pytest.mark.parametrize(
    ("foreground", "background", "edge", "appearance", "style"),
    [
        ((18, 18, 18), 150, (255, 255, 255), "outlined_black", "black_white_outline"),
        ((245, 245, 245), 24, None, "plain_white", "white_plain"),
        ((167, 70, 46), 195, None, "colored_ink", "source_color"),
    ],
)
def test_reader_offers_new_lettering_presets_from_confirmed_source_ink(foreground, background, edge, appearance, style):
    from desktop_qt_ui import mangat_lettering as lettering
    from manga_translator.reader_text import reader_lettering_sample

    clean = np.full((140, 240, 3), background, np.uint8)
    source = clean.copy()
    glyphs = np.zeros(clean.shape[:2], np.uint8)
    cv2.putText(glyphs, "NOTE", (70, 72), cv2.FONT_HERSHEY_SIMPLEX, .85, 255, 2)
    if edge is not None:
        halo = cv2.dilate(glyphs, np.ones((7, 7), np.uint8)) > 0
        source[halo] = edge
    source[glyphs > 0] = foreground
    lines = [quad(65, 45, 87, 35)]
    assert reader_lettering_sample(source, clean, lines, foreground) == appearance
    assert reader_lettering_sample(clean, clean, lines, foreground) is None
    assert lettering.candidate_styles(None, None, appearance)[0] == style

    block = TextBlock(lines, ["NOTE"], font_size=22, translation="CHÚ THÍCH", target_lang="VIN",
                      fg_color=foreground, bg_color=(0, 0, 0), default_stroke_width=.07)
    rendering.apply_reader_outline_style(block, source, clean, {appearance: style})
    if style == "source_color":
        assert block.get_font_colors() == (foreground, (255, 255, 255))
    elif style == "white_plain":
        assert block.stroke_width == 0
    else:
        assert block.get_font_colors() == ((24, 24, 24), (255, 255, 255))


def test_reader_style_edit_preserves_neighbor_ink_with_overlapping_lettering_boxes():
    from desktop_qt_ui import mangat_lettering as lettering

    clean = np.full((160, 260, 3), 240, np.uint8)

    def region(index, text, center, size, font_size):
        x, y = center
        w, h = size
        data = dict(
            center=center, render_box_rect_local=(-w / 2, -h / 2, w / 2, h / 2),
            lines=[quad(x - 40, y - 5, 80, 10)], texts=[text], translation=text,
            font_size=font_size, target_lang="VIN", direction="h", fg_colors=(67, 67, 67),
            bg_colors=(255, 255, 255), stroke_width=.07,
        )
        return lettering._region(index, data, 260, 160)

    selected = region(0, "CHÚ THÍCH", (128, 85), (115, 28), 23)
    neighbor = region(1, "ĐỀ MỤC", (106, 63), (135, 36), 13)
    config = Config()
    neighbor_only = rendering.render(clean.copy(), lettering._text_block(neighbor),
                                     neighbor.points, False, 1, False, config)
    translated = rendering.render(neighbor_only.copy(), lettering._text_block(selected),
                                  selected.points, False, 1, False, config)
    page = lettering.LetteringPage(clean, clean, translated, (selected, neighbor), {})
    draft, data = lettering.preview_lettering(page, selected, "black_plain", (67, 67, 67))

    x0, y0, x1, y1 = selected.bounds
    crop = np.s_[y0:y1, x0:x1]
    neighbor_ink = np.any((neighbor_only != clean)[crop], axis=2)
    assert neighbor_ink.any()
    assert np.array_equal(draft[neighbor_ink], translated[crop][neighbor_ink])
    assert np.any(draft != translated[crop])
    assert data["translation"] == "CHÚ THÍCH"
    assert data["font_size"] == 23


def test_reader_merges_aligned_lines_in_order_and_preserves_distant_lobe():
    mask = np.zeros((280, 220), np.uint8)
    mask[10:170, 45:160] = 255
    mask[140:255, 15:105] = 255
    rows = [
        Quadrilateral(quad(71, 82, 68, 20), 'DO THAT', .9),
        Quadrilateral(quad(64, 42, 80, 20), 'PLEASE', .9),
        Quadrilateral(quad(59, 62, 90, 20), 'DO NOT', .9),
        Quadrilateral(quad(22, 204, 76, 20), 'THANKS.', .9),
    ]
    regions = asyncio.run(merge(rows, 220, 280, Config(), reader_balloons=ReaderBalloons(mask)))
    assert {region.text for region in regions} == {'PLEASE DO NOT DO THAT', 'THANKS.'}


def test_flat_cleanup_keeps_pixels_it_has_not_painted_in_the_repair_mask():
    mask = np.zeros((100, 180), np.uint8)
    mask[6:94, 9:172] = 255
    source = np.full((100, 180, 3), 250, np.uint8)
    cv2.line(source, (9, 0), (9, 99), (0, 0, 0), 3)
    cv2.putText(source, 'HELLO', (46, 56), cv2.FONT_HERSHEY_SIMPLEX, .7, (25, 25, 25), 2)
    original = quad(44, 35, 73, 24)
    repair = np.zeros(mask.shape, np.uint8)
    repair[39:58, 9:124] = 255
    block = TextBlock([original], ['HELLO'])
    clean, remaining, applied = flat_dialogue_cleanup(source, repair, ReaderBalloons(mask), [block])
    assert np.array_equal(clean[:, :13], source[:, :13])
    assert (clean[39:58, 44:120] == 250).all()
    assert np.array_equal(remaining > 0, (repair > 0) & ~applied)
    assert not np.any(applied[:, :13])


def test_dark_balloon_recovers_saved_translation_and_preserves_bright_rim():
    from desktop_qt_ui import mangat_lettering as lettering

    source = np.full((340, 520, 3), 160, np.uint8)
    cv2.ellipse(source, (180, 130), (90, 73), 0, 0, 360, (250, 250, 250), -1)
    cv2.ellipse(source, (180, 130), (86, 69), 0, 0, 360, (12, 12, 12), -1)
    cv2.putText(source, "HELLO", (132, 140), cv2.FONT_HERSHEY_SIMPLEX, .88, (245, 245, 245), 2)
    region = dialogue_region(0, (130, 113, 92, 30), (176, 128), "XIN CHÀO!", size=20)
    region.data.update(fg_colors=(245, 245, 245), reader_layout_fallback={
        "reason": "outside_balloon", "text": "Xin chào!",
    })
    block = lettering._text_block(region)
    bubble_mask = add_dark_dialogue_rooms(source, None, [block])
    glyphs = np.zeros(source.shape[:2], np.uint8)
    cv2.fillPoly(glyphs, [np.rint(region.source_lines[0]).astype(np.int32)], 255)
    clean, _, changed = flat_dialogue_cleanup(source, glyphs, ReaderBalloons(bubble_mask), [block])
    assert changed.any()
    assert np.all(clean[changed] == 12)

    page = lettering.LetteringPage(source, source, source, (region,), {})
    preview = lettering.preview_dialogue(page, region, "white_plain", (245, 245, 245))
    assert not preview.data["reader_layout_fallback"]
    x, y, right, bottom = preview.bounds
    rim = (source[y:bottom, x:right, 0] == 250)
    assert np.array_equal(preview.pixels[rim], source[y:bottom, x:right][rim])
    assert np.any(preview.pixels != preview.background)


def test_reader_moves_a_layer_to_available_space_inside_the_balloon():
    safe = np.zeros((22, 36), dtype=bool)
    safe[5:17, 20:33] = True
    ink = np.ones((7, 9), dtype=bool)
    assert rendering._reader_ink_position(safe, ink, 4, 6) == (20, 6)


def test_reader_rejects_oversized_text_before_allocating_a_layer(monkeypatch):
    from manga_translator.rendering.text_render import _render

    monkeypatch.setattr(_render, "_build_rich_horizontal_layout", lambda *args: [])
    monkeypatch.setattr(_render, "_rich_horizontal_layout_geometry",
                        lambda *args: {"paint_height": 35246, "paint_width": 4578})

    def unexpected_allocation(*args, **kwargs):
        pytest.fail("A text frame that cannot fit must be rejected before rasterization")

    monkeypatch.setattr(_render.np, "zeros", unexpected_allocation)
    assert _render.put_text_horizontal(
        30, "Một lời dẫn dài.", 120, 80, "left", False, (0, 0, 0), None,
        fit_shape=(80, 120),
    ) is None


@pytest.mark.parametrize(
    ('font_limits', 'fits'),
    [({}, True), ({'font_size': 12}, False), ({'font_size_minimum': 12}, False)],
)
def test_reader_retries_compact_dialogue_inside_balloon(monkeypatch, font_limits, fits):
    config = Config()
    for setting, value in font_limits.items():
        setattr(config.render, setting, value)
    source = np.full((240, 220, 3), 255, dtype=np.uint8)
    safe = np.ones((80, 22), dtype=bool)
    points = quad(24, 48, 18, 30)[None]
    text = 'Đợi một chút!'
    region = TextBlock([points[0]], ['WAIT'], font_size=14, translation=text,
                       target_lang='VIN', direction='h')
    region.original_font_size = region.font_size

    def capture(img, region, dst, *args, capture_layer, fit_shape):
        assert fit_shape == safe.shape
        size = region.font_size
        region.dst_points = dst
        capture_layer(np.full((size, 2 * size, 4), 255, dtype=np.uint8), 20, 30)

    monkeypatch.setattr(rendering, 'render', capture)
    result = rendering._fit_reader_lettering(source, region, points, config, (text, None), safe, 20, 30, 14)

    if fits:
        assert result is not None
        assert region.font_size == 11
        assert ' '.join(region.translation.split()) == text
    else:
        assert result is None
        assert region.font_size == 14
        assert region.translation == text
        np.testing.assert_array_equal(region.dst_points, points)


def test_reader_refits_saved_dialogue_without_breaks_from_the_failed_layout():
    from desktop_qt_ui import mangat_lettering as lettering

    region = dialogue_region(0, (65, 110, 95, 22), (115, 120), "ĐỢI[BR]MỘT CHÚT!")
    region.data["reader_layout_fallback"] = {"reason": "no_readable_fit", "text": "Đợi một chút!"}

    assert lettering._one_dialogue_text(region) == "ĐỢI MỘT CHÚT!"


def test_narrow_latin_subject_joins_aligned_horizontal_dialogue():
    from manga_translator.reader_text import group_dialogue_lines

    rows = [Quadrilateral(quad(x, y, w, h), text, .98) for x, y, w, h, text in [
        (223, 590, 14, 18, "I"), (181, 608, 98, 20, "GUARANTEE"),
        (213, 627, 33, 22, "ITS"), (180, 649, 99, 18, "DURABILITY."),
    ]]
    balloons = ReaderBalloons(np.ones((700, 300), np.uint8))
    assert rows[0].direction == "v"
    assert list(group_dialogue_lines(rows, balloons)) == [[0, 1, 2, 3]]


def test_propose_missed_horizontal_row_even_with_no_prior_ocr_box():
    mask = np.zeros((115, 180), np.uint8)
    mask[7:105, 12:167] = 255
    source = np.full((115, 180, 3), 255, np.uint8)
    cv2.putText(source, 'FIRST', (52, 44), cv2.FONT_HERSHEY_SIMPLEX, .62, (0, 0, 0), 2)
    cv2.putText(source, 'SECOND', (47, 78), cv2.FONT_HERSHEY_SIMPLEX, .62, (0, 0, 0), 2)
    detected = Quadrilateral(quad(46, 26, 77, 20), 'FIRST', .98)
    proposals = proposed_ocr_lines(source, ReaderBalloons(mask), [detected])
    assert len(proposals) == 1
    assert proposals[0][1] is None
    assert proposals[0][0].pts[:, 1].mean() > 54


def test_padded_retries_need_agreement_and_the_strongest_crop_is_used():
    original = Quadrilateral(quad(20, 27, 90, 14), '', .12)
    a = Quadrilateral(quad(18, 24, 93, 20), 'SECOND LINE.', .47)
    b = Quadrilateral(quad(16, 23, 98, 22), 'SECOND LINE', .62)
    unrelated = Quadrilateral(quad(12, 21, 105, 25), 'MISSING LINE', .91)
    batches = {0: [a, b, unrelated]}
    assert accept_padded_ocr([original], batches, [unrelated, a], .2) == [original]
    assert accept_padded_ocr([original], batches, [unrelated, b, a], .2) == [b]


def test_vietnamese_wrap_preserves_words_in_narrow_boxes_without_a_balloon():
    phrase = 'DÂN THƯỜNG VÀ THƯƠNG NHÂN'
    lines, _ = _calc_horizontal_layout(26, phrase, 30, 'VIN', hyphenate=True)
    assert ' '.join(lines) == phrase
    balanced = _insert_br_by_pixel_budget(phrase, 9, 26, True, target_lang='VIN')
    assert balanced.replace('[BR]', ' ') == phrase
    assert _insert_br_by_pixel_budget('THƯỜNG', 4, 26, True, target_lang='VIN') == 'THƯỜNG'


@pytest.mark.parametrize('number', ['10.000', '3,14', '1 000', '10\u202f000'])
def test_vietnamese_wrap_keeps_each_number_on_one_line(number):
    phrase = f'HƠN {number} QUÂN'
    lines, _ = _calc_horizontal_layout(26, phrase, 30, 'VIN', hyphenate=True)
    assert lines == ['HƠN', number, 'QUÂN']
    balanced = _insert_br_by_pixel_budget(phrase, 9, 26, True, target_lang='VIN')
    assert balanced.split('[BR]') == lines


@pytest.mark.parametrize(
    ('translation', 'number', 'reader_style', 'bubble', 'english_layout'),
    [
        ('Hơn 10. 000 quân', '10.000', True, True, False),
        ('Hơn 10.[BR]000 quân', '10.000', False, False, False),
        ('Hơn 1. 234. 567 quân', '1.234.567', True, True, False),
        ('Hơn 10.000 quân', '10.000', False, False, True),
        ('Hơn 3, 147 quân', '3, 147', False, False, False),
    ],
)
def test_automatic_vietnamese_lettering_preserves_number(
    translation, number, reader_style, bubble, english_layout,
):
    config = Config()
    config.render.layout_mode = 'balloon_fill' if bubble else 'strict'
    config.render.mangat_reader_dialogue_style = reader_style
    config.render.bubble_layout_english = english_layout
    config.render.remove_linebreak_punctuation = True
    clean = np.full((170, 155, 3), 255, np.uint8)
    mask = np.zeros(clean.shape[:2], np.uint8) if bubble else None
    if mask is not None:
        mask[14:153, 38:117] = 255
    region = TextBlock([quad(47, 44, 59, 61)], ['MANY TROOPS'], font_size=26,
                       translation=translation, translation_pre_layout=translation,
                       target_lang='VIN', direction='h')

    output = asyncio.run(rendering.dispatch(clean.copy(), [region], config, original_img=clean,
                                            bubble_mask=mask))

    assert np.any(output != clean)
    assert region.reader_layout_fallback is None
    rendered_lines = region.translation.replace('[BR]', '\n').splitlines()
    if number == '3, 147':
        assert number in ' '.join(rendered_lines)
    else:
        assert any(number in line for line in rendered_lines)
    assert region.translation_pre_layout == translation


def test_vietnamese_number_repair_preserves_rich_styles_across_an_old_break():
    clean = np.full((160, 180, 3), 255, np.uint8)
    rich = RichTextDocument(blocks=[
        Paragraph(inlines=[TextRun('Hơn '), TextRun('10.', TextStyle(bold=True))]),
        Paragraph(inlines=[TextRun('000', TextStyle(italic=True)), TextRun(' quân')]),
        Paragraph(),
        Paragraph(inlines=[TextRun('Đến rồi.')]),
    ])
    region = TextBlock([quad(30, 25, 120, 110)], ['MANY TROOPS'], font_size=26,
                       translation_rich=rich, translation=rich.plain_text(),
                       target_lang='VIN', direction='h')
    config = Config()
    config.render.mangat_reader_dialogue_style = True

    asyncio.run(rendering.dispatch(clean.copy(), [region], config, original_img=clean))

    document = ensure_rich_text_document(region.translation_rich)
    assert document.plain_text() == 'HƠN 10.000 QUÂN\n\nĐẾN RỒI.'
    styled_runs = [run for block in document.blocks for run in block.inlines if run.style.bold or run.style.italic]
    assert [(run.text, run.style.bold, bool(run.style.italic)) for run in styled_runs] == [
        ('10.', True, False), ('000', False, True),
    ]


@pytest.mark.parametrize(
    ('style', 'expected_width'),
    [('plain', 0.0), ('source_outline', 0.07), ('manual_outline', 0.07), ('mixed_background', 0.07)],
)
def test_reader_only_drops_automatic_dark_outline_for_plain_gray_ink_on_light_paper(style, expected_width):
    config = Config()
    config.render.mangat_reader_dialogue_style = True
    clean = np.full((120, 260, 3), 255, np.uint8)
    if style == 'mixed_background':
        clean[:, 120:] = 170
    source = clean.copy()
    if style == 'source_outline':
        cv2.putText(source, 'THOUGHT', (48, 64), cv2.FONT_HERSHEY_SIMPLEX, .9, (0, 0, 0), 5)
    cv2.putText(source, 'THOUGHT', (48, 64), cv2.FONT_HERSHEY_SIMPLEX, .9, (136, 136, 136), 2)
    region = TextBlock([quad(44, 40, 155, 30)], ['THOUGHT'], font_size=24,
                       translation='Suy nghĩ', target_lang='VIN', direction='h',
                       fg_color=(136, 136, 136), bg_color=(0, 0, 0), default_stroke_width=.07,
                       adjust_bg_color=style != 'manual_outline')

    rendered = asyncio.run(rendering.dispatch(clean.copy(), [region], config, original_img=source))

    assert region.to_dict()['stroke_width'] == expected_width
    assert np.any(rendered != clean)
    assert bool(np.any(rendered < 125)) == (expected_width > 0)


@pytest.mark.parametrize(('manual', 'remembered'), [(False, False), (False, True), (True, True)])
def test_reader_keeps_source_white_outline_over_art(manual, remembered):
    config = Config()
    config.render.mangat_reader_dialogue_style = True
    if remembered:
        config.render.mangat_reader_lettering_samples = {"outlined_gray": "soft_outline"}
    clean = np.full((120, 260, 3), 183, np.uint8)
    clean[:, 120:] = 212
    source = clean.copy()
    glyphs = np.zeros(clean.shape[:2], np.uint8)
    cv2.putText(glyphs, 'CAPTION', (48, 64), cv2.FONT_HERSHEY_SIMPLEX, .9, 255, 2)
    source[cv2.dilate(glyphs, np.ones((7, 7), np.uint8)) > 0] = 255
    source[glyphs > 0] = 128
    region = TextBlock([quad(44, 40, 145, 30)], ['CAPTION'], font_size=24,
                       translation='Một câu bất kỳ', target_lang='VIN', direction='h',
                       fg_color=(128, 128, 128), bg_color=(0, 0, 0),
                       default_stroke_width=.07, adjust_bg_color=not manual)

    output = asyncio.run(rendering.dispatch(clean.copy(), [region], config, original_img=source))

    if manual:
        assert region.get_font_colors() == ((128, 128, 128), (0, 0, 0))
        assert region.default_stroke_width == .07
    elif remembered:
        assert region.get_font_colors() == ((82, 82, 82), (255, 255, 255))
        assert region.default_stroke_width == .10
    else:
        assert region.get_font_colors() == ((67, 67, 67), (255, 255, 255))
        assert region.default_stroke_width == .15
        assert np.any(np.all(output == 255, axis=2))


def test_failed_fit_restores_removed_pixels_and_saves_translation():
    config = Config()
    config.render.mangat_reader_dialogue_style = True
    config.render.font_size = 60
    config.render.layout_mode = 'balloon_fill'
    mask = np.zeros((100, 135), np.uint8)
    mask[25:66, 35:99] = 255
    source = np.full((100, 135, 3), 255, np.uint8)
    cv2.putText(source, 'HI', (54, 51), cv2.FONT_HERSHEY_SIMPLEX, .45, (0, 0, 0), 1)
    clean = np.full_like(source, 255)
    region = TextBlock([quad(51, 36, 31, 17)], ['HI'], font_size=14,
                       translation='Chào bạn!', target_lang='VIN', direction='h')
    output = asyncio.run(rendering.dispatch(clean, [region], config, original_img=source,
                                            bubble_mask=mask))
    assert np.array_equal(output, source)
    assert region.reader_layout_fallback['reason'] == 'no_readable_fit'
    assert region.reader_layout_fallback['text'].casefold() == 'chào bạn!'


def test_lama_cuda_oom_retries_on_cpu_and_keeps_using_cpu(monkeypatch):
    from unittest.mock import AsyncMock

    import torch

    from manga_translator import manga_translator as engine
    from manga_translator.config import Inpainter

    worker = object.__new__(engine.MangaTranslator)
    worker.device = 'cuda'
    worker.verbose = False
    worker._cancel_check_callback = None
    worker._cpu_inpainting_fallback = set()
    worker.set_resource_checkpoint(None)
    config = Config()
    config.inpainter.inpainter = Inpainter.lama_large
    image = np.zeros((32, 32, 3), np.uint8)
    mask = np.full((32, 32), 255, np.uint8)
    dispatch = AsyncMock(side_effect=[torch.OutOfMemoryError('CUDA out of memory'), image, image])
    unload = AsyncMock()
    monkeypatch.setattr(engine, 'dispatch_inpainting', dispatch)
    monkeypatch.setattr(engine, 'unload_inpainting', unload)
    monkeypatch.setattr(torch.cuda, 'empty_cache', lambda: None)

    async def cleanup_pages():
        for _ in range(2):
            assert await worker._inpaint_with_memory_fallback(config, image, mask) is image

    asyncio.run(cleanup_pages())
    assert [call.args[5] for call in dispatch.await_args_list] == ['cuda', 'cpu', 'cpu']
    unload.assert_awaited_once_with(Inpainter.lama_large)
    assert worker.device == 'cuda'


@pytest.mark.parametrize('detect_balloons', [True, False])
def test_reader_preserves_art_and_records_translation_outside_balloons(detect_balloons):
    from manga_translator.manga_translator import MangaTranslator
    from manga_translator.utils import Context

    worker = object.__new__(MangaTranslator)
    worker._cancel_check_callback = None
    worker._model_usage_timestamps = {}
    worker.device = 'cpu'
    worker.load_text = worker.verbose = False
    worker.font_family = ''
    config = Config()
    config.render.mangat_reader_dialogue_style = True
    source = np.full((120, 270, 3), 255, np.uint8)
    cv2.circle(source, (75, 55), 18, (0, 0, 0), 2)
    cv2.putText(source, 'HA   HA', (28, 53), 0, .65, (0, 0, 0), 1)
    cv2.putText(source, 'HI', (187, 59), 0, .7, (0, 0, 0), 2)
    balloon = np.zeros(source.shape[:2], np.uint8)
    balloon[15:106, 139:255] = 255
    repair = np.zeros_like(balloon)
    repair[31:77, 20:130] = 255
    repair[(source[:, :, 0] == 0) & (balloon > 0)] = 255
    regions = [TextBlock([quad(*box)], [src], font_size=20, translation=vi, target_lang='VIN', direction='h')
               for box, src, vi in [((21, 32, 108, 42), 'HA HA', 'Ha ha'),
                                    ((182, 39, 36, 27), 'HI', 'Chào')]]
    ctx = Context(img_rgb=source, mask=repair, text_regions=regions,
                  bubble_mask=balloon if detect_balloons else None)
    ctx.img_inpainted = asyncio.run(worker._run_inpainting(config, ctx))
    assert np.array_equal(ctx.img_inpainted[:, :139], source[:, :139])
    output = asyncio.run(worker._run_text_rendering(config, ctx))
    assert np.array_equal(output[:, :139], source[:, :139])
    assert regions[0].to_dict()['reader_layout_fallback']['text'] == 'Ha ha'
    if detect_balloons:
        assert regions[1].reader_layout_fallback is None
        assert np.any(output[:, 139:] != source[:, 139:])
    else:
        assert regions[1].to_dict()['reader_layout_fallback']['text'] == 'Chào'
        assert np.array_equal(output, source)
