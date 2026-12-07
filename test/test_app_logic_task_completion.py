import _bootstrap  # noqa: I001

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import desktop_qt_ui.app_logic as app_logic_module
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QWidget

from desktop_qt_ui.app_logic import MainAppLogic
from desktop_qt_ui.utils.translation_source import changed_translation_source, translation_source_snapshot
from services.i18n_service import I18nManager
from ui.main_window import MainWindow

_QT_APP = QApplication.instance() or QApplication([])
LOCALE_DIR = _bootstrap.ROOT / "desktop_qt_ui" / "locales"


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
def test_worker_requests_restart_before_loading_updated_translator(tmp_path, monkeypatch, change):
    registry = tmp_path / "manga_translator" / "translators" / "__init__.py"
    registry.parent.mkdir(parents=True)
    if change != "add":
        registry.touch()
    baseline = translation_source_snapshot(tmp_path)
    assert changed_translation_source(tmp_path, baseline=baseline) is None

    if change == "remove":
        registry.unlink()
    else:
        registry.write_text("# Updated translator registry")
    monkeypatch.setattr(app_logic_module, "changed_translation_source",
                        lambda: changed_translation_source(tmp_path, baseline=baseline))

    logic = SimpleNamespace(
        _ui_log=Mock(), _t=lambda key: key, _cleanup_after_task=Mock(),
        state_manager=_StateManager(), translation_restart_requested=_Signal(),
    )
    assert MainAppLogic._start_translation_worker(logic, [], {}) is False
    assert logic.translation_restart_requested.values == [()]
    assert not logic.state_manager.translating
    logic._cleanup_after_task.assert_called_once()

    i18n = I18nManager(locale_dir=str(LOCALE_DIR), fallback_locale="zh_CN", config_language="vi_VN")
    worker = SimpleNamespace(_t=i18n.translate, _log_warning=_Signal().emit, error=_Signal())
    worker._translation_source_is_current = lambda: app_logic_module.TranslationWorker._translation_source_is_current(worker)
    asyncio.run(app_logic_module.TranslationWorker._do_processing(worker))

    assert len(worker.error.values) == 1
    assert "đóng hẳn MangaT" in worker.error.values[0][0]
    assert changed_translation_source(tmp_path, baseline=translation_source_snapshot(tmp_path)) is None


class _Signal:
    def __init__(self):
        self.values = []

    def emit(self, *args):
        self.values.append(args)


class _StateManager:
    def __init__(self):
        self.translating = True
        self.status_message = None

    def set_translating(self, value):
        self.translating = bool(value)

    def set_status_message(self, message):
        self.status_message = message


def test_translation_worker_formats_vietnamese_progress():
    worker = app_logic_module.TranslationWorker([], {}, "", "")
    worker.i18n = I18nManager(config_language="vi_VN")

    initial = worker._build_eta_progress_message(0, 5, 0)
    progress = worker._build_eta_progress_message(2, 3, 60, skipped_count=1, failed_count=1)

    assert "Đang chờ xử lý xong ảnh đầu tiên" in initial
    assert "Trung bình 30.0 giây/ảnh" in progress
    assert "Dự kiến còn 1 phút 30 giây" in progress
    assert "Đã bỏ qua 1 ảnh" in progress
    assert "Lỗi 1 ảnh" in progress


@pytest.mark.parametrize(
    ("locale", "expected_fragment"),
    [
        ("zh_CN", "所有 2 个文件"),
        ("zh_TW", "所有 2 個檔案"),
        ("en_US", "All 2 files"),
        ("ja_JP", "2 個のファイル"),
        ("ko_KR", "2개 파일"),
        ("es_ES", "los 2 archivos"),
    ],
)
def test_all_existing_outputs_use_dedicated_overwrite_disabled_message(
    monkeypatch,
    locale,
    expected_fragment,
):
    warning_signal = _Signal()
    completed_signal = _Signal()
    state_manager = _StateManager()
    i18n = I18nManager(
        locale_dir=str(LOCALE_DIR),
        fallback_locale="zh_CN",
        config_language=locale,
    )

    logic = SimpleNamespace(
        current_task_id=7,
        current_worker=object(),
        saved_files_count=0,
        completed_output_sources={},
        _task_failures=[],
        _path_key=MainAppLogic._path_key,
        _record_task_failure_from_result=lambda _result: None,
        _record_task_failure=lambda *_args: None,
        _ui_log=lambda *_args: None,
        _t=i18n.translate,
        state_manager=state_manager,
        warning_dialog_requested=warning_signal,
        error_dialog_requested=_Signal(),
        task_completed=completed_signal,
        _cleanup_after_task=lambda: None,
    )
    monkeypatch.setattr(app_logic_module.QTimer, "singleShot", lambda *_args: None)
    results = [
        {
            "skipped": True,
            "original_path": rf"C:\batch\{name}.png",
            "skip_message": f"output exists: {name}.png",
        }
        for name in ("01", "02")
    ]

    MainAppLogic.on_task_finished(logic, results, 7)

    message = warning_signal.values[0][0]
    assert expected_fragment in message
    assert "{count}" not in message
    assert "all_existing_outputs_skipped_dialog" not in message
    assert "2" in state_manager.status_message
    assert "all_existing_outputs_skipped_status" not in state_manager.status_message
    assert "01.png" not in message
    assert not state_manager.translating
    assert completed_signal.values == [([], "")]


@pytest.mark.parametrize("failed", [False, True])
def test_background_reader_chapter_suppresses_only_success_notifications(monkeypatch, failed):
    logic = SimpleNamespace(
        current_task_id=7,
        current_worker=object(),
        saved_files_count=0,
        completed_output_sources={},
        _task_failures=["failed page"] if failed else [],
        _build_task_failure_dialog_message=lambda: "failed page",
        _ui_log=Mock(),
        _t=lambda key, **values: key,
        state_manager=_StateManager(),
        task_completed=_Signal(),
        _cleanup_after_task=Mock(),
    )
    monkeypatch.setattr(app_logic_module.QTimer, "singleShot", lambda *_args: None)
    results = [{"success": True, "output_path": "page-01.png"}]

    MainAppLogic.on_task_finished(logic, results, 7, notify_success=False)

    assert not logic.state_manager.translating
    assert logic.saved_files_count == 1
    assert logic.task_completed.values == ([(["page-01.png"], "failed page")] if failed else [])


@pytest.mark.parametrize("open_editor", [True, False])
def test_partial_completion_uses_one_dialog_with_working_buttons(open_editor):
    window = QWidget()
    window.show()
    clicked_dialogs = []
    opened_files = []
    window._request_main_file_snapshot = lambda: None
    window._should_prompt_open_results_in_editor = lambda: True
    window._t = lambda key, **kwargs: key.format(**kwargs)
    window._resolve_log_folder_from_message = lambda details: "/logs"
    window._open_log_folder = lambda folder: None
    window.enter_editor_mode = lambda *, files_to_load: opened_files.extend(files_to_load)
    window.logger = app_logic_module.logging.getLogger(__name__)

    def answer_dialog():
        dialog = QApplication.activeModalWidget()
        if dialog is not None:
            clicked_dialogs.append((dialog.titleLabel.text(), dialog.contentLabel.text()))
            button = dialog.yesButton if open_editor else dialog.cancelButton
            button.click()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(answer_dialog)
    timer.start(0)
    try:
        MainWindow.on_task_completed(window, ["page-01.png"], "CUDA out of memory")
    finally:
        timer.stop()
        window.close()

    assert len(clicked_dialogs) == 1
    title, content = clicked_dialogs[0]
    assert title == "Translation Error"
    assert "1 files saved" in content
    assert "CUDA out of memory" in content
    assert opened_files == (["page-01.png"] if open_editor else [])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

