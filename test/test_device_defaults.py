import _bootstrap  # noqa: F401

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from desktop_qt_ui.core.config_models import AppSettings
from PyQt6.QtWidgets import QApplication
from services import config_service
from services.i18n_service import I18nManager
from ui import main_window
from utils.device_defaults import GIB, DeviceCapacity, apply_device_defaults


@pytest.mark.parametrize(("capacity", "gpu", "detect", "batch", "tile", "color"), [
    (DeviceCapacity(2, 8 * GIB, 0), False, 1536, 1, 256, 1280),
    (DeviceCapacity(8, 16 * GIB, 4 * GIB), True, 1536, 1, 256, 1280),
    (DeviceCapacity(12, 24 * GIB, 8 * GIB), True, 2048, 3, 400, 2048),
])
def test_device_defaults(capacity, gpu, detect, batch, tile, color):
    settings = AppSettings()
    apply_device_defaults(settings, capacity)
    assert (settings.cli.use_gpu, settings.detector.detection_size, settings.cli.batch_size,
            settings.upscale.tile_size, settings.colorizer.colorization_size) == (gpu, detect, batch, tile, color)
    assert settings.inpainter.inpainting_size == 1280
    assert settings.cli.resource_protection and not settings.cli.batch_concurrent


def test_new_config_saves_device_defaults_once(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    template = tmp_path / "config-example.json"
    user_path = tmp_path / "config.json"
    template.write_text(AppSettings().model_dump_json(), encoding="utf-8")
    original_template = template.read_bytes()
    monkeypatch.setenv(config_service.APP_DOTENV_PATH_ENV, str(tmp_path / '.env'))
    monkeypatch.setattr(config_service.ConfigService, 'get_default_config_path', lambda _: str(template))
    monkeypatch.setattr(config_service.ConfigService, 'get_user_config_path', lambda _: str(user_path))
    for name in ('ensure_custom_api_params_file', 'ensure_ai_ocr_prompt_file',
                 'ensure_ai_renderer_prompt_file', 'ensure_ai_colorizer_prompt_file'):
        monkeypatch.setattr(config_service, name, lambda *a, **kw: None)
    monkeypatch.setattr('utils.device_defaults.detect_device_capacity', lambda: DeviceCapacity(4, 8 * GIB, 0))

    service = config_service.ConfigService(str(tmp_path))
    assert service.first_run_settings_applied
    assert service.get_config().detector.detection_size == 1536
    assert service.shutdown()
    stored = json.loads(user_path.read_text(encoding='utf-8'))
    assert stored['detector']['detection_size'] == 1536
    assert stored['cli']['use_gpu'] is False
    assert template.read_bytes() == original_template

    stored['detector']['detection_size'] = 2048
    user_path.write_text(json.dumps(stored), encoding='utf-8')

    def unexpected_probe():
        pytest.fail('Existing configs must not trigger a hardware probe')

    monkeypatch.setattr('utils.device_defaults.detect_device_capacity', unexpected_probe)
    service = config_service.ConfigService(str(tmp_path))
    assert not service.first_run_settings_applied
    assert service.get_config().detector.detection_size == 2048
    assert service.shutdown()


def test_first_run_notice_shows_effective_settings_and_opens_settings(monkeypatch):
    i18n = I18nManager(locale_dir=str(Path(main_window.__file__).parents[1] / 'locales'), config_language='vi_VN')
    opens, messages = [], []

    def message_box(title, body, parent):
        messages.append((title, body))
        button = SimpleNamespace(setText=lambda _: None)
        return SimpleNamespace(
            yesButton=button, cancelButton=button, exec=lambda: True, deleteLater=lambda: None,
        )

    monkeypatch.setattr(main_window, 'MessageBox', message_box)
    monkeypatch.setattr(main_window, 'QTimer', SimpleNamespace(singleShot=lambda _, callback: callback()))
    service = SimpleNamespace(first_run_settings_applied=True, get_config=AppSettings)
    window = SimpleNamespace(config_service=service, _t=i18n.translate, _switch_main_page=opens.append)
    main_window.MainWindow.show_first_run_device_settings(window)
    main_window.MainWindow.show_first_run_device_settings(window)
    assert len(messages) == 1 and '2048 px' in messages[0][1] and '1280 px' in messages[0][1]
    assert opens == ['settings']
