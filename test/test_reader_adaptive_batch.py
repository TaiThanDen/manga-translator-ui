import _bootstrap  # noqa: F401

import asyncio
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from manga_translator.config import Config
from manga_translator.manga_translator import MangaTranslator
from manga_translator.utils import Context, TextBlock
from manga_translator.utils.reader_checkpoints import ReaderPageCheckpoints, checkpoint_signature


def inputs(tmp_path, count):
    paths = [tmp_path / f'{i:02}.png' for i in range(1, count + 1)]
    for path in paths:
        Image.new('RGB', (32, 32), 'white').save(path)
    return [(str(path), Config()) for path in paths]


def worker_with_local_stages(events):
    worker = MangaTranslator(params={'use_gpu': False, 'save_text': False, 'batch_concurrent': False})

    async def preprocess(image, _):
        page = Path(image.name).stem
        events.append(('ocr', page))
        region = TextBlock([[[2, 2], [20, 2], [20, 10], [2, 10]]], texts=[page])
        return Context(input=image, upscaled=image, text_regions=[region], img_rgb=np.asarray(image))

    async def prompts(_, ctx):
        return ctx

    async def postprocess(ctx, _):
        return ctx.text_regions

    async def render(ctx, _):
        events.append(('render', Path(ctx.image_name).stem, ctx.text_regions[0].translation))
        ctx.result = ctx.input.copy()
        return ctx

    worker._preprocess_with_resource_fallback = preprocess
    worker._load_and_prepare_prompts = prompts
    worker._apply_post_translation_processing = postprocess
    worker._complete_translation_pipeline = render
    return worker


def save_info(tmp_path, revision, **reader):
    return {'output_folder': str(tmp_path / 'translations' / revision), 'format': 'png',
            'overwrite': False, 'reader_resume': reader}


def test_reader_splits_503_by_page_and_saves_first_half_before_retrying_rest(tmp_path):
    events = []
    worker = worker_with_local_stages(events)

    async def translate(text, config, ctx, **kwargs):
        events.append(('request', tuple(text)))
        if len(text) > 1:
            assert config.cli.attempts == 0
            raise RuntimeError('API request failed with status 503')
        return ['dịch ' + page for page in text]

    worker._batch_translate_texts = translate
    results = asyncio.run(worker.translate_batch(inputs(tmp_path, 3), batch_size=3,
                                                  save_info=save_info(tmp_path, 'one')))
    assert all(ctx.success for ctx in results)
    assert [event for event in events if event[0] != 'ocr'] == [
        ('request', ('01', '02', '03')),
        ('request', ('01',)), ('render', '01', 'dịch 01'),
        ('request', ('02', '03')), ('request', ('02',)), ('render', '02', 'dịch 02'),
        ('request', ('03',)), ('render', '03', 'dịch 03'),
    ]


def test_reader_reuses_ocr_and_then_translation_in_new_revision(tmp_path):
    pages = inputs(tmp_path, 1)
    events = []
    first = worker_with_local_stages(events)

    async def fail_translation(*args, **kwargs):
        raise RuntimeError('API request failed with status 503')

    first._batch_translate_texts = fail_translation
    with pytest.raises(RuntimeError, match='status 503'):
        asyncio.run(first.translate_batch(pages, save_info=save_info(tmp_path, 'one')))
    assert events == [('ocr', '01')]

    second = worker_with_local_stages(events)

    async def translate(text, *args, **kwargs):
        events.append(('request', tuple(text)))
        return ['đã dịch']

    async def stop_before_render(*args):
        raise asyncio.CancelledError

    second._batch_translate_texts = translate
    second._complete_translation_pipeline = stop_before_render
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(second.translate_batch(pages, save_info=save_info(tmp_path, 'two')))

    third = worker_with_local_stages(events)
    third._batch_translate_texts = fail_translation
    result = asyncio.run(third.translate_batch(pages, save_info=save_info(tmp_path, 'three')))
    assert result[0].success
    assert events == [('ocr', '01'), ('request', ('01',)), ('render', '01', 'đã dịch')]


def test_reader_adaptive_prioritizes_page_without_using_it_as_earlier_context(tmp_path):
    pages = inputs(tmp_path, 6)
    events = []
    worker = worker_with_local_stages(events)
    history = []

    async def translate(text, *args, **kwargs):
        events.append(('request', tuple(text)))
        history.append((tuple(text), str(worker.all_page_translations)))
        await asyncio.sleep(0.01)
        return ['dịch ' + page for page in text]

    worker._batch_translate_texts = translate
    info = save_info(tmp_path, 'one', priority_page=pages[3][0])
    info['reader_batch_limit'] = lambda maximum: min(2, maximum)
    result = asyncio.run(worker.translate_batch(pages, batch_size=3, save_info=info))
    assert len(result) == 6 and all(ctx.success for ctx in result)
    assert [Path(ctx.image_name).stem for ctx in result] == ['01', '02', '03', '04', '05', '06']
    assert history[0] == (('04',), '[]')
    assert all('dịch 04' not in entries for pages, entries in history if pages[0] < '04')
    assert 'dịch 04' in next(entries for pages, entries in history if pages[0] == '05')
    assert events.index(('request', ('01',))) < events.index(('ocr', '02')) < events.index(('render', '01', 'dịch 01'))


def test_reader_prior_checkpoint_is_context_for_later_pages(tmp_path):
    pages = inputs(tmp_path, 2)
    first = worker_with_local_stages([])

    async def translate(text, *args, **kwargs):
        return ['dịch ' + page for page in text]

    first._batch_translate_texts = translate
    assert asyncio.run(first.translate_batch(pages[:1], save_info=save_info(tmp_path, 'one')))[0].success

    second = worker_with_local_stages([])

    async def inspect_context(text, *args, **kwargs):
        assert text == ['02']
        assert 'dịch 01' in str(second.all_page_translations)
        return await translate(text)

    second._batch_translate_texts = inspect_context
    assert all(ctx.success for ctx in asyncio.run(second.translate_batch(
        pages, batch_size=2, save_info=save_info(tmp_path, 'two'),
    )))


def test_checkpoint_preserves_mask_and_rotated_region_and_invalidates_changed_inputs(tmp_path):
    page, config = inputs(tmp_path, 1)[0]
    signature = checkpoint_signature(config)
    checkpoints = ReaderPageCheckpoints(tmp_path / 'cache', signature)
    key = checkpoints.page_path(page)
    lines = np.array([[[2, 3], [20, 5], [19, 12], [1, 10]]], dtype=np.float64)
    region = TextBlock(lines, texts=['source'], translation='dịch', angle=6,
                       fg_color=tuple(np.array([12, 20, 30], dtype=np.int64)))
    region.text_raw = 'original OCR'
    mask = np.zeros((32, 32), dtype=np.uint8)
    mask[4:7, 2:12] = 255
    checkpoints.save(key, Context(text_regions=[region], mask_raw=mask), translated=True)
    with Image.open(page) as image:
        restored = checkpoints.load(key, image)
        assert ReaderPageCheckpoints(tmp_path / 'cache', signature, reuse=False).load(key, image) is None
    assert restored.reader_checkpoint_translated
    assert restored.text_regions[0].translation == 'dịch'
    assert restored.text_regions[0].text_raw == 'original OCR'
    assert tuple(restored.text_regions[0].fg_colors) == (12, 20, 30)
    np.testing.assert_array_equal(restored.text_regions[0].lines, lines)
    np.testing.assert_array_equal(restored.mask_raw, mask)
    config.detector.detection_size = 1024
    assert checkpoint_signature(config) != signature
    Image.new('RGB', (32, 32), 'black').save(page)
    assert checkpoints.page_path(page) != key
