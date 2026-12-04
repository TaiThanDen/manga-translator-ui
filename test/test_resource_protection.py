import _bootstrap  # noqa: F401

import asyncio
import json
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import torch
from PIL import Image
from pydantic import ValidationError

from desktop_qt_ui import app_logic
from desktop_qt_ui.core.config_models import AppSettings
from desktop_qt_ui.services.i18n_service import I18nManager
from utils import resource_guard


def test_existing_configs_get_protection_and_limits_are_editable():
    settings = AppSettings.model_validate({'cli': {'use_gpu': False}})
    assert settings.cli.resource_protection is True
    assert (settings.cli.resource_cpu_percent, settings.cli.resource_ram_percent,
            settings.cli.resource_vram_percent) == (85, 85, 80)
    settings = AppSettings.model_validate({'cli': {
        'resource_protection': False, 'resource_cpu_percent': 95, 'resource_ram_percent': 75,
    }})
    assert settings.cli.resource_protection is False
    assert settings.cli.resource_cpu_percent == 95
    assert settings.cli.resource_ram_percent == 75
    with pytest.raises(ValidationError):
        AppSettings.model_validate({'cli': {'resource_ram_percent': 100}})

    ui = Path(app_logic.__file__).parent
    layout = json.loads((ui / 'ui/main_page/settings_tab_layout.json').read_text(encoding='utf-8'))
    tab = next(tab for tab in layout['tabs'] if tab['title'] == 'Resource Protection')
    assert all(key.split('.')[1] in settings.cli.model_dump() for key in tab['items'])


def test_worker_waits_and_continues_same_task_in_reader_language(monkeypatch, tmp_path):
    samples = iter([90, 50])
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=next(samples)))
    monkeypatch.setattr(resource_guard.ResourceGuard, 'configure', lambda *args: None)
    sleep = AsyncMock()
    monkeypatch.setattr(resource_guard, 'asyncio', SimpleNamespace(sleep=sleep))
    cleanup = Mock()
    monkeypatch.setattr('desktop_qt_ui.utils.memory_cleanup.full_memory_cleanup', cleanup)
    config = AppSettings.model_validate({'cli': {'resource_ram_percent': 82, 'use_gpu': False}}).model_dump()
    worker = app_logic.TranslationWorker([], config, '', str(tmp_path))
    worker.i18n = I18nManager(config_language='vi_VN')
    errors, statuses, results = [], [], []
    worker.error.connect(errors.append)
    worker.resource_status.connect(statuses.append)
    worker.finished.connect(results.append)
    asyncio.run(worker._do_processing())
    assert not errors
    assert results == [[]]
    assert 'RAM đạt 90% (ngưỡng 82%)' in statuses[0]
    assert 'đang tiếp tục tác vụ' in statuses[1]
    sleep.assert_awaited_once_with(1)
    cleanup.assert_called_once()


def test_worker_keeps_completed_page_and_automatically_renders_next_page(monkeypatch, tmp_path):
    from manga_translator.manga_translator import MangaTranslator

    ram = SimpleNamespace(percent=20)
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: ram)
    monkeypatch.setattr(resource_guard.ResourceGuard, 'configure', lambda *args: None)
    monkeypatch.setattr('desktop_qt_ui.utils.memory_cleanup.release_idle_image_models', Mock())
    sleep = AsyncMock(side_effect=lambda _: setattr(ram, 'percent', 20))
    monkeypatch.setattr(resource_guard, 'asyncio', SimpleNamespace(sleep=sleep))
    monkeypatch.setattr('manga_translator.manga_translator.prepare_ocr', AsyncMock())
    monkeypatch.setattr(MangaTranslator, '_run_detection', AsyncMock(return_value=([], None, None)))

    inputs = []
    for index in (1, 2):
        path = tmp_path / f'page-{index}.png'
        Image.new('RGB', (32, 32), 'white').save(path)
        inputs.append(str(path))
    output = tmp_path / 'output'
    output.mkdir()
    config = AppSettings.model_validate({
        'cli': {'use_gpu': False, 'save_text': False, 'batch_size': 1},
        'detector': {'detector': 'none'},
        'inpainter': {'inpainter': 'none'}, 'translator': {'translator': 'original'},
    }).model_dump()
    worker = app_logic.TranslationWorker(inputs, config, str(output), str(tmp_path))
    completed, finished, errors = [], [], []

    def record_page(result):
        completed.append(result['output_path'])
        if len(completed) == 1:
            ram.percent = 90

    worker.file_completed.connect(record_page)
    worker.finished.connect(finished.append)
    worker.error.connect(errors.append)
    asyncio.run(worker._do_processing())
    assert not errors
    assert len(completed) == len(finished[0]) == 2
    assert all(Path(path).is_file() for path in completed)
    sleep.assert_awaited_once_with(1)


@pytest.mark.parametrize('translator_name', ['original', 'openai_hq'])
def test_worker_retries_oom_page_on_cpu_and_resumes_gpu(monkeypatch, tmp_path, translator_name):
    from desktop_qt_ui.utils import memory_cleanup
    from manga_translator.manga_translator import MangaTranslator

    cuda = Mock()
    cuda.current_device.return_value = 0
    cuda.get_per_process_memory_fraction.return_value = 1.0
    cuda.mem_get_info.return_value = (3000 * resource_guard.MIB, 4000 * resource_guard.MIB)
    cuda.memory_reserved.return_value = 0
    cuda.is_initialized.return_value = False
    monkeypatch.setattr(torch, 'cuda', cuda)
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=20))
    monkeypatch.setattr('manga_translator.manga_translator.prepare_ocr', AsyncMock())
    bubble_detection = Mock(return_value=SimpleNamespace(detections=[]))
    monkeypatch.setattr('manga_translator.manga_translator.detect_bubbles_with_mangalens', bubble_detection)
    failed_buffers = []
    release_idle_image_models = memory_cleanup.release_idle_image_models

    def check_failed_buffer_released():
        release_idle_image_models()
        assert len(failed_buffers) == 1 and failed_buffers[0]() is None

    release = Mock(side_effect=check_failed_buffer_released)
    monkeypatch.setattr(memory_cleanup, 'release_idle_image_models', release)

    attempts = []

    async def detect(translator, config, ctx):
        name = Path(ctx.input.name).name
        attempts.append((name, translator.device))
        translator._prime_bubble_detection_cache(config, ctx)
        if (name, translator.device) == ('page-2.png', 'cuda'):
            buffer = torch.empty(1)
            failed_buffers.append(weakref.ref(buffer))
            raise torch.OutOfMemoryError('CUDA out of memory')
        return [], None, None

    monkeypatch.setattr(MangaTranslator, '_run_detection', detect)
    inputs = []
    for index in (1, 2, 3, 4):
        path = tmp_path / f'page-{index}.png'
        Image.new('RGB', (32, 32), 'white').save(path)
        inputs.append(str(path))
    output = tmp_path / 'output'
    output.mkdir()
    config = AppSettings.model_validate({
        'cli': {'use_gpu': True, 'ignore_errors': True, 'save_text': False, 'batch_size': 1},
        'detector': {'detector': 'none'}, 'inpainter': {'inpainter': 'none'},
        'render': {'center_text_in_bubble': True},
        'translator': {'translator': translator_name},
    }).model_dump()
    worker = app_logic.TranslationWorker(inputs, config, str(output), str(tmp_path))
    worker.i18n = I18nManager(config_language='vi_VN')
    completed, finished, errors, statuses = [], [], [], []
    worker.file_completed.connect(completed.append)
    worker.finished.connect(finished.append)
    worker.error.connect(errors.append)
    worker.resource_status.connect(statuses.append)
    asyncio.run(worker._do_processing())

    assert attempts == [('page-1.png', 'cuda'), ('page-2.png', 'cuda'),
                        ('page-2.png', 'cpu'), ('page-3.png', 'cpu'), ('page-4.png', 'cuda')]
    assert [call.kwargs['device'] for call in bubble_detection.call_args_list] == [
        'cuda', 'cuda', 'cpu', 'cpu', 'cuda',
    ]
    assert not errors
    assert len(completed) == len(finished[0]) == 4
    assert all(result['success'] and Path(result['output_path']).is_file() for result in finished[0])
    assert len(statuses) == 2 and 'CUDA hết bộ nhớ' in statuses[0] and 'bằng GPU' in statuses[1]
    assert release.call_count == 2
    cuda.set_per_process_memory_fraction.assert_called_with(1.0, 0)


@pytest.mark.parametrize(('device', 'protected', 'error_type', 'cancelled', 'attempts', 'expected_error'), [
    ('cuda', True, torch.OutOfMemoryError, False, 2, torch.OutOfMemoryError),
    ('cuda', True, torch.OutOfMemoryError, True, 1, asyncio.CancelledError),
    ('cuda', False, torch.OutOfMemoryError, False, 1, torch.OutOfMemoryError),
    ('cpu', True, torch.OutOfMemoryError, False, 1, torch.OutOfMemoryError),
    ('cuda', True, RuntimeError, False, 1, RuntimeError),
])
def test_preprocessing_retry_is_bounded_to_protected_cuda_oom(
        monkeypatch, device, protected, error_type, cancelled, attempts, expected_error):
    from manga_translator.manga_translator import MangaTranslator

    translator = MangaTranslator()
    translator.device = device
    translator.set_cancel_check_callback(lambda: cancelled)
    checkpoint = AsyncMock()
    switch_to_cpu = Mock(side_effect=lambda: setattr(translator, 'device', 'cpu'))
    if protected:
        translator.set_resource_checkpoint(checkpoint, on_cuda_oom=switch_to_cpu)
    preprocess = AsyncMock(side_effect=[error_type('first failure'), error_type('retry failure')])
    monkeypatch.setattr(translator, '_translate_until_translation', preprocess)

    with pytest.raises(expected_error) as failure:
        asyncio.run(translator._preprocess_with_resource_fallback(Mock(), Mock()))

    assert preprocess.await_count == attempts
    assert switch_to_cpu.call_count == checkpoint.await_count == attempts - 1
    if not cancelled:
        assert str(failure.value) == ('retry failure' if attempts == 2 else 'first failure')


def test_cpu_spikes_do_not_throttle_but_sustained_load_reduces_threads(monkeypatch):
    guard = resource_guard.ResourceGuard({})
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=20))
    for sample in [87, 88, 86, 87, 30]:
        guard._observe_cpu(sample)
        assert guard._read_pressure() is None
    for sample in [85, 87, 87, 88, 89]:
        guard._observe_cpu(sample)

    set_threads = Mock()
    guard._thread_settings = [(lambda: 8, set_threads)]
    sleep = AsyncMock(side_effect=lambda _: guard._observe_cpu(50))
    monkeypatch.setattr(resource_guard, 'asyncio', SimpleNamespace(sleep=sleep))
    notify = Mock()
    asyncio.run(guard.wait_for_capacity(notify))
    set_threads.assert_called_once_with(4)
    assert [call.args for call in notify.call_args_list] == [
        ('waiting', resource_guard.ResourcePressure('CPU', 89, 85)), ('resumed', None),
    ]


def test_ram_pressure_reclaims_idle_models_then_waits_until_usage_falls(monkeypatch):
    guard = resource_guard.ResourceGuard({'resource_ram_percent': 75})
    ram = SimpleNamespace(percent=80)
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: ram)
    reclaim = Mock()
    sleep = AsyncMock(side_effect=lambda _: setattr(ram, 'percent', 70))
    monkeypatch.setattr(resource_guard, 'asyncio', SimpleNamespace(sleep=sleep))
    notify = Mock()
    asyncio.run(guard.wait_for_capacity(notify, reclaim=reclaim))
    reclaim.assert_called_once()
    sleep.assert_awaited_once_with(1)
    assert [call.args for call in notify.call_args_list] == [
        ('waiting', resource_guard.ResourcePressure('RAM', 80, 75)), ('resumed', None),
    ]


def test_user_can_cancel_a_paused_task(monkeypatch):
    guard = resource_guard.ResourceGuard({})
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=90))

    async def cancel_while_waiting():
        task = asyncio.create_task(guard.wait_for_capacity(Mock()))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_while_waiting())


def test_cuda_budget_accounts_for_shared_usage_and_restores_previous_limit(monkeypatch):
    guard = resource_guard.ResourceGuard({'resource_vram_percent': 80})
    cuda = Mock()
    cuda.current_device.return_value = 0
    cuda.get_per_process_memory_fraction.return_value = 0.9
    cuda.mem_get_info.side_effect = ((free * resource_guard.MIB, 4000 * resource_guard.MIB)
                                    for free in [3000, 750, 1100, 1250, 1600])
    cuda.memory_reserved.return_value = 0
    torch = SimpleNamespace(cuda=cuda, backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)))
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=20))
    assert guard._configure_cuda(torch)
    cuda.set_per_process_memory_fraction.assert_called_once_with(0.518, 0)
    use_cpu, notify = Mock(), Mock()
    asyncio.run(guard.wait_for_capacity(notify, use_cpu=use_cpu))
    use_cpu.assert_called_once()
    notify.assert_called_once_with('cpu_fallback', resource_guard.ResourcePressure('VRAM', 81, 80))
    assert guard._read_pressure() is None
    use_gpu = Mock()
    for _ in range(3):  # One CPU page, then samples above the recovery threshold and below headroom.
        guard.resume_cuda_for_next_page(notify, use_gpu)
        use_gpu.assert_not_called()
    guard.resume_cuda_for_next_page(notify, use_gpu)
    use_gpu.assert_called_once()
    notify.assert_called_with('gpu_resumed', resource_guard.ResourcePressure('VRAM', 60, 70))
    guard.restore()
    assert [call.args for call in cuda.set_per_process_memory_fraction.call_args_list] == [
        (0.518, 0), (0.168, 0), (0.9, 0),
    ]


def test_job_started_on_cpu_can_resume_cuda_when_memory_frees(monkeypatch):
    guard = resource_guard.ResourceGuard({})
    cuda = Mock()
    cuda.current_device.return_value = 0
    cuda.get_per_process_memory_fraction.return_value = 1.0
    cuda.mem_get_info.return_value = (950 * resource_guard.MIB, 4000 * resource_guard.MIB)
    cuda.memory_reserved.return_value = 0
    torch = SimpleNamespace(cuda=cuda, backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)))
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=20))
    assert not guard._configure_cuda(torch)
    cuda.set_per_process_memory_fraction.assert_not_called()
    use_gpu, notify = Mock(), Mock()
    cuda.mem_get_info.return_value = (2500 * resource_guard.MIB, 4000 * resource_guard.MIB)
    guard.resume_cuda_for_next_page(notify, use_gpu)
    use_gpu.assert_called_once()
    cuda.set_per_process_memory_fraction.assert_called_once_with(0.393, 0)


def test_repeated_fallbacks_back_off_before_loading_cuda_models_again(monkeypatch):
    guard = resource_guard.ResourceGuard({})
    cuda = Mock()
    cuda.get_per_process_memory_fraction.return_value = 1.0
    cuda.mem_get_info.return_value = (3000 * resource_guard.MIB, 4000 * resource_guard.MIB)
    cuda.memory_reserved.return_value = 0
    torch = SimpleNamespace(cuda=cuda, backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)))
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=20))
    assert guard._configure_cuda(torch)
    notify, use_cpu, use_gpu = Mock(), Mock(), Mock()
    for delay in (1, 2, 4, 8, 8):
        use_gpu.reset_mock()
        guard.fallback_to_cpu(notify, use_cpu)
        for _ in range(delay):
            guard.resume_cuda_for_next_page(notify, use_gpu)
            use_gpu.assert_not_called()
        guard.resume_cuda_for_next_page(notify, use_gpu)
        use_gpu.assert_called_once()


@pytest.mark.parametrize('reclaim_frees_vram', [False, True])
def test_detection_preflight_reclaims_and_rechecks_before_inference(reclaim_frees_vram):
    guard = resource_guard.ResourceGuard({})
    cuda = Mock()
    cuda.get_per_process_memory_fraction.return_value = 1.0
    cuda.mem_get_info.return_value = (2200 * resource_guard.MIB, 4000 * resource_guard.MIB)
    cuda.memory_reserved.return_value = 0
    cuda.memory_allocated.return_value = 0
    cuda.max_memory_allocated.return_value = 1800 * resource_guard.MIB
    torch = SimpleNamespace(cuda=cuda, backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)))
    assert guard._configure_cuda(torch)
    notify, use_cpu = Mock(), Mock()

    def reclaim():
        if reclaim_frees_vram:
            cuda.mem_get_info.return_value = (3000 * resource_guard.MIB, 4000 * resource_guard.MIB)

    with guard.protect_detection((1850, 1300, 3), 2048, cold=True, auxiliary=True,
                                 notify=notify, reclaim=reclaim, use_cpu=use_cpu):
        assert use_cpu.call_count == int(not reclaim_frees_vram)
    if reclaim_frees_vram:
        notify.assert_not_called()
        pixels = guard.detection_work_pixels((1850, 1300, 3), 2048)
        assert guard._detection_peaks[pixels, True, True] == 1800 * resource_guard.MIB
    else:
        notify.assert_called_once_with('cpu_fallback_preflight', None)


def test_reader_batch_shrinks_under_pressure_and_can_grow_again(monkeypatch):
    guard = resource_guard.ResourceGuard({})
    ram = SimpleNamespace(total=8192 * resource_guard.MIB, available=4096 * resource_guard.MIB, percent=50)
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: ram)
    assert guard.reader_batch_limit(10) == 9
    ram.available = 2048 * resource_guard.MIB
    ram.percent = 75
    assert guard.reader_batch_limit(10) == 1
    ram.available = 4096 * resource_guard.MIB
    ram.percent = 50
    assert guard.reader_batch_limit(3) == 3
    for _ in range(5):
        guard._observe_cpu(90)
    assert guard.reader_batch_limit(3) == 1


def test_guard_reduces_parallel_work_and_uses_cpu_when_vram_budget_is_unavailable(monkeypatch):
    import cv2
    import torch

    guard = resource_guard.ResourceGuard({'resource_cpu_percent': 50})
    monkeypatch.setattr(resource_guard.psutil, 'virtual_memory', lambda: SimpleNamespace(percent=20))
    monkeypatch.setattr(resource_guard.psutil, 'Process', lambda: SimpleNamespace(cpu_affinity=lambda: range(8)))
    monkeypatch.setattr(torch, 'get_num_threads', lambda: 8)
    monkeypatch.setattr(cv2, 'getNumThreads', lambda: 6)
    torch_set_threads, cv2_set_threads = Mock(), Mock()
    monkeypatch.setattr(torch, 'set_num_threads', torch_set_threads)
    monkeypatch.setattr(cv2, 'setNumThreads', cv2_set_threads)
    monkeypatch.setattr(guard, '_configure_cuda', lambda _: False)

    params = {'use_gpu': True, 'batch_concurrent': True}
    guard.configure(params)
    assert params == {'use_gpu': False, 'batch_concurrent': False, 'disable_onnx_gpu': True}
    torch_set_threads.assert_called_once_with(4)
    cv2_set_threads.assert_called_once_with(4)
    guard.restore()
    torch_set_threads.assert_called_with(8)
    cv2_set_threads.assert_called_with(6)
