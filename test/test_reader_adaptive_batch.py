import _bootstrap  # noqa: F401

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from manga_translator.api_key_rotation import APIEndpoint, APIRotationExhaustedError, run_with_api_candidates
from manga_translator.config import Config, Ocr
from manga_translator.manga_translator import MangaTranslator
from manga_translator.translators.common import OpenAIChatHTTPError, _OpenAIResponse, require_openai_translation_text
from manga_translator.utils import Context, Quadrilateral, TextBlock
from manga_translator.utils.reader_checkpoints import ReaderPageCheckpoints, checkpoint_signature


def inputs(tmp_path, count):
    paths = [tmp_path / f'{i:02}.png' for i in range(1, count + 1)]
    for path in paths:
        Image.new('RGB', (32, 32), 'white').save(path)
    return [(str(path), Config()) for path in paths]


def test_reader_parallel_decode_preserves_metadata_order_and_page_errors(tmp_path):
    worker = worker_with_local_stages([])
    items = inputs(tmp_path, 4)
    Image.new('RGBA', (21, 33), (17, 26, 35, 207)).save(items[0][0], dpi=(96, 96))
    Path(items[1][0]).write_bytes(b'invalid image')
    in_memory = Image.new('RGB', (18, 24))
    items.insert(2, (in_memory, Config()))

    sequential, sequential_errors = worker._materialize_batch_inputs(items)
    parallel, parallel_errors = worker._materialize_batch_inputs(items, decode_workers=10)

    assert [getattr(image, 'name', None) for image, _ in parallel] == [
        items[0][0], None, items[3][0], items[4][0],
    ]
    assert parallel[1][0] is in_memory
    for (actual, actual_config), (expected, expected_config) in zip(parallel, sequential, strict=True):
        assert actual_config is expected_config
        assert (actual.size, actual.mode, actual.info, actual.tobytes()) == (
            expected.size, expected.mode, expected.info, expected.tobytes(),
        )
    assert [ctx.image_name for ctx in parallel_errors] == [items[1][0]]
    assert parallel_errors[0].translation_error == sequential_errors[0].translation_error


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


def test_reader_png_pipeline_preserves_bytes_publication_order_and_encode_retry(tmp_path):
    pages = inputs(tmp_path, 5)
    Image.new('RGBA', (32, 32), (14, 28, 49, 200)).save(pages[1][0], dpi=(120, 120))

    async def translate(text, *args, **kwargs):
        return ['dịch ' + page for page in text]

    def run(revision, batch_size, *, fail_once=False):
        worker = worker_with_local_stages([])
        worker._batch_translate_texts = translate
        completed = []
        worker.add_file_completed_hook(lambda ctx: completed.append(Path(ctx.image_name).stem))
        if fail_once:
            encode = worker._encode_reader_png

            def encode_with_failure(image, source):
                if source.mode == 'RGBA':
                    raise OSError('fixture encoder failure')
                return encode(image, source)

            worker._encode_reader_png = encode_with_failure
        results = asyncio.run(worker.translate_batch(pages, batch_size=batch_size,
                                                     save_info=save_info(tmp_path, revision)))
        assert all(ctx.success for ctx in results)
        assert completed == ['01', '02', '03', '04', '05']
        folder = tmp_path / 'translations' / revision
        return [(folder / f'{page}.png').read_bytes() for page in completed]

    assert run('parallel', 5) == run('retry', 5, fail_once=True) == run('serial', 1)


def test_reader_local_ocr_can_recover_a_line_when_detection_returned_nothing(monkeypatch):
    from manga_translator import manga_translator as engine

    worker = worker_with_local_stages([])
    config = Config()
    config.ocr.ocr = Ocr.openai_ocr
    config.render.mangat_reader_dialogue_style = True
    quad = Quadrilateral(np.array([[4, 5], [35, 5], [35, 14], [4, 14]]), "", 0.)
    image = np.full((50, 50, 3), 255, np.uint8)
    ctx = Context(img_rgb=image, textlines=[], bubble_mask=np.ones((50, 50), np.uint8))
    monkeypatch.setattr(worker, "_reader_ocr_review_available", lambda *_: True)
    monkeypatch.setattr(engine, "proposed_ocr_lines", lambda *_: [(quad, None)])

    async def recognize(key, image, proposals, config, device, **kwargs):
        assert key == Ocr.ocr48px and device == "cpu"
        assert proposals == [quad]
        quad.text, quad.prob = "PLEASE WAIT", .98
        return proposals

    monkeypatch.setattr(engine, "dispatch_ocr", recognize)
    result = asyncio.run(worker._run_ocr(config, ctx))
    assert [line.text for line in result] == ["PLEASE WAIT"]
    assert np.any(ctx.mask_raw)


def test_reader_splits_503_by_page_and_saves_first_half_before_retrying_rest(tmp_path):
    events = []
    worker = worker_with_local_stages(events)
    primary = APIEndpoint('translator', 'openai', 1, None, 'https://mock.invalid/v1', 'vision',
                          'reader-timeout-primary', 'Primary')
    fallback = APIEndpoint('translator', 'openai', 2, None, 'https://mock.invalid/v1', 'fallback',
                           'reader-timeout-fallback', 'Fallback')

    async def translate(text, config, ctx, **kwargs):
        events.append(('request', tuple(text)))

        async def complete(endpoint):
            if len(text) > 1 and endpoint == primary:
                raise OpenAIChatHTTPError(SimpleNamespace(status_code=503), 'blocking_operation_timeout', None)
            response = _OpenAIResponse({'choices': [
                {'finish_reason': 'stop'} if endpoint == fallback else {'message': {'content': 'dịch ' + text[0]}}
            ]})
            content, _ = require_openai_translation_text(response)
            return [content]

        try:
            return await run_with_api_candidates(
                endpoints=(primary, fallback), strategy='failover', operation=complete,
                provider_name='OpenAI HQ', operation_name='translation request',
                logger=logging.getLogger(__name__), retry_attempts=config.cli.attempts,
            )
        except APIRotationExhaustedError as exc:
            assert config.cli.attempts == 0
            assert 'Primary: API request failed with status 503' in str(exc)
            assert 'Fallback: OpenAI translation response is missing choices[0].message' in str(exc)
            assert exc.candidate_errors[0].status_code == 503
            raise

    worker._batch_translate_texts = translate
    results = asyncio.run(worker.translate_batch(inputs(tmp_path, 5), batch_size=3,
                                                  save_info=save_info(tmp_path, 'one')))
    assert all(ctx.success for ctx in results)
    assert [event for event in events if event[0] != 'ocr'] == [
        ('request', ('01', '02', '03')),
        ('request', ('01',)), ('render', '01', 'dịch 01'),
        ('request', ('02', '03')), ('request', ('02',)), ('render', '02', 'dịch 02'),
        ('request', ('03',)), ('render', '03', 'dịch 03'),
        ('request', ('04',)), ('render', '04', 'dịch 04'),
        ('request', ('05',)), ('render', '05', 'dịch 05'),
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
