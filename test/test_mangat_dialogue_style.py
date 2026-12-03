import asyncio

import _bootstrap  # noqa: F401
import numpy as np

from manga_translator import rendering
from manga_translator.config import Config
from manga_translator.rendering.rich_text import Paragraph, RichTextDocument, TextRun, TextStyle, ensure_rich_text_document
from manga_translator.utils.textblock import TextBlock


def _render(text, *, source='Look out', rich=None, enabled=True):
    image = np.full((140, 220, 3), 255, np.uint8)
    lines = [[[50, 43], [167, 43], [167, 91], [50, 91]]]
    region = TextBlock(lines, texts=[source], translation=text, translation_rich=rich,
                       font_size=36, target_lang='VIN', direction='h')
    config = Config()
    config.render.layout_mode = 'strict'
    config.render.mangat_reader_dialogue_style = enabled
    config.render.disable_auto_wrap = True
    output = asyncio.run(rendering.dispatch(image.copy(), [region], config, original_img=image))
    assert np.any(image != output)
    return region


def _spans(region):
    return ensure_rich_text_document(region.translation_rich).blocks[0].inlines


def test_reader_uppercases_and_keeps_only_the_marked_emphasis():
    region = _render('**đứng lại** <i>ngay</i>!')
    assert ''.join(run.text for run in _spans(region)) == 'ĐỨNG LẠI NGAY!'
    assert [run.text for run in _spans(region) if run.style.bold] == ['ĐỨNG LẠI']
    assert [run.text for run in _spans(region) if run.style.italic] == ['NGAY']
    assert _spans(_render('đứng lại', source='<b>Look out</b>'))[0].style.bold
    assert _render('đứng lại', enabled=False).translation == 'đứng lại'


def test_reader_scales_rich_text_sizes_together_when_shrinking():
    document = RichTextDocument(blocks=[Paragraph(inlines=[
        TextRun('đứng lại ', TextStyle(font_size=24)),
        TextRun('ngay!', TextStyle(font_size=36, bold=True)),
    ])])
    region = _render('đứng lại ngay!', rich=document)
    runs = _spans(region)
    assert region.font_size < 36
    assert all(run.style.font_size is None for run in runs)
    assert runs[1].style.scale / runs[0].style.scale == 1.5
    assert runs[1].style.bold
    assert document.blocks[0].inlines[1].style.font_size == 36
