from __future__ import annotations

import os
import sys
from concurrent.futures import Future
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "desktop_qt_ui"))

import desktop_qt_ui.app_logic as app_logic_module
from desktop_qt_ui.app_logic import MainAppLogic
from desktop_qt_ui.ui.main_page import runtime as main_view_runtime
from services.i18n_service import I18nManager


class _Signal:
    def __init__(self):
        self.values = []

    def emit(self, *args):
        self.values.append(args)


def _logic():
    return SimpleNamespace(
        state_manager=SimpleNamespace(is_translating=lambda: False),
        source_files=[],
        _source_folders={},
        excluded_subfolders=set(),
        excluded_files=set(),
        file_to_folder_map={},
        files_added=_Signal(),
        file_removed=_Signal(),
        files_cleared=_Signal(),
        file_sources_changed=_Signal(),
        logger=SimpleNamespace(info=lambda *_args: None, warning=lambda *_args: None),
        _ui_log=lambda *_args: None,
        _path_key=MainAppLogic._path_key,
        _path_is_within=MainAppLogic._path_is_within,
    )


def test_file_list_edits_remain_blocked_while_translation_runs(monkeypatch):
    logic = _logic()
    logic.state_manager.is_translating = lambda: True
    monkeypatch.setattr(app_logic_module.os.path, "isdir", lambda _path: False)

    first = r"C:\batch\page1.png"
    second = r"C:\batch\page2.png"
    MainAppLogic.add_files(logic, [first, second])
    assert logic.source_files == []

    MainAppLogic.remove_file(logic, first)
    assert logic.source_files == []

    logic.source_files = [second]
    MainAppLogic.clear_file_list(logic)
    assert logic.source_files == [second]


def test_translation_state_keeps_main_file_controls_enabled(monkeypatch):
    class Widget:
        def __init__(self):
            self.enabled = True

        def setEnabled(self, value):
            self.enabled = bool(value)

    class StartButton(Widget):
        def setText(self, _text):
            pass

    view = SimpleNamespace(
        controller=SimpleNamespace(
            state_manager=SimpleNamespace(is_translating=lambda: True),
        ),
        add_files_button=Widget(),
        add_folder_button=Widget(),
        clear_list_button=Widget(),
        file_list=Widget(),
        env_page=Widget(),
        start_button=StartButton(),
        _t=lambda key: key,
        _enable_stop_button=lambda: None,
    )
    monkeypatch.setattr(main_view_runtime.QTimer, "singleShot", lambda *_args: None)

    main_view_runtime.on_translation_state_changed(view, True)

    assert not view.add_files_button.enabled
    assert not view.add_folder_button.enabled
    assert not view.clear_list_button.enabled
    assert view.file_list.enabled
    assert not view.env_page.enabled
    assert not view.start_button.enabled


def test_batch_single_files_do_not_run_pairwise_containment(monkeypatch):
    logic = _logic()
    containment_calls = 0

    def count_containment(path, folder):
        nonlocal containment_calls
        containment_calls += 1
        return MainAppLogic._path_is_within(path, folder)

    logic._path_is_within = count_containment
    monkeypatch.setattr(app_logic_module.os.path, "isdir", lambda _path: False)
    paths = [rf"C:\batch\page{i}.png" for i in range(2000)]

    MainAppLogic.add_files(logic, paths)

    assert len(logic.source_files) == 2000
    assert containment_calls == 0


def test_parent_source_collapses_children_and_readding_excluded_descendant(monkeypatch):
    logic = _logic()
    parent = os.path.normpath(r"C:\book")
    child = os.path.normpath(r"C:\book\page1.png")
    excluded_folder = os.path.normpath(r"C:\book\chapter")
    descendant = os.path.normpath(r"C:\book\chapter\page2.png")
    directory_keys = {
        MainAppLogic._path_key(parent),
        MainAppLogic._path_key(excluded_folder),
    }
    monkeypatch.setattr(
        app_logic_module.os.path,
        "isdir",
        lambda path: MainAppLogic._path_key(path) in directory_keys,
    )

    MainAppLogic.add_files(logic, [child, parent])
    assert logic.source_files == [parent]
    assert logic._source_folders == {MainAppLogic._path_key(parent): parent}

    logic.excluded_subfolders.add(excluded_folder)
    MainAppLogic.add_files(logic, [descendant])
    assert logic.source_files == [parent]
    assert logic.excluded_subfolders == set()


@pytest.mark.parametrize(("locale", "stopping", "stopped"), [
    ("zh_CN", "停止中...", "任务已停止"),
    ("vi_VN", "Đang dừng...", "Đã dừng tác vụ"),
])
def test_stopping_state_remains_until_worker_and_cleanup_finish(monkeypatch, locale, stopping, stopped):
    class State:
        def __init__(self):
            self.translating = True
            self.status = ""

        def is_translating(self):
            return self.translating

        def set_translating(self, value):
            self.translating = value

        def set_status_message(self, value):
            self.status = value

    class Worker:
        stopped = False

        def stop(self):
            self.stopped = True

    class MainView:
        stopping = False
        reset = False

        def set_stopping_state(self):
            self.stopping = True

        def reset_progress(self):
            self.reset = True

    state = State()
    worker = Worker()
    main_view = MainView()
    scan_future = Future()
    cleanup_future = Future()
    scheduled = []
    logic = SimpleNamespace(
        state_manager=state,
        current_worker=worker,
        main_view=main_view,
        _stop_requested=False,
        _scan_request_id=1,
        current_task_id=1,
        _scan_future=scan_future,
        _translate_future=None,
        _cleanup_future=None,
        _shutdown_started=False,
        _ui_log=lambda *_args: None,
        _t=I18nManager(config_language=locale).translate,
    )

    def start_cleanup():
        logic._cleanup_future = cleanup_future
        return cleanup_future

    logic._cleanup_after_task = start_cleanup
    logic._finish_stop_task = MethodType(MainAppLogic._finish_stop_task, logic)
    logic._cleanup_stopped_task_when_idle = MethodType(
        MainAppLogic._cleanup_stopped_task_when_idle, logic
    )
    monkeypatch.setattr(
        app_logic_module.QTimer,
        "singleShot",
        lambda delay, callback: scheduled.append((delay, callback)),
    )

    assert MainAppLogic.stop_task(logic)
    assert worker.stopped
    assert logic._stop_requested
    assert state.translating
    assert state.status == stopping
    assert main_view.stopping

    delayed_button = SimpleNamespace(
        setEnabled=lambda *_args: (_ for _ in ()).throw(AssertionError("button overwritten"))
    )
    main_view_runtime.enable_stop_button(
        SimpleNamespace(controller=logic, start_button=delayed_button)
    )

    scheduled.pop(0)[1]()
    assert state.translating
    scan_future.set_result(None)
    scheduled.pop(0)[1]()
    assert state.translating
    cleanup_future.set_result(None)
    scheduled.pop(0)[1]()

    assert not logic._stop_requested
    assert not state.translating
    assert state.status == stopped
    assert main_view.reset


def test_shutdown_waits_for_worker_before_qt_teardown():
    calls = []

    class Worker:
        def stop(self):
            calls.append("worker.stop")

    class Executor:
        def shutdown(self, *, wait, cancel_futures):
            calls.append(("executor.shutdown", wait, cancel_futures))
            raise RuntimeError("stop after executor assertion")

    logic = SimpleNamespace(
        _shutdown_started=False,
        _scan_request_id=0,
        current_task_id=0,
        current_worker=Worker(),
        state_manager=SimpleNamespace(set_translating=lambda _value: None),
        _task_executor=Executor(),
        _ui_log=lambda *_args: None,
    )

    MainAppLogic.shutdown(logic)

    assert calls == ["worker.stop", ("executor.shutdown", True, True)]
    assert logic._shutdown_started
    assert logic.current_worker is None


@pytest.mark.parametrize(
    ("mode", "target", "provider", "scene_prompt"),
    [
        ("Normal Translation", "VIN", "openai", False),
        ("Free Translation", "VIN", "gemini_hq", True),
        ("Free Translation", "ENG", "gemini_hq", True),
        ("Free Translation", "VIN", "google", None),
        ("Export Original Text", "VIN", "openai", False),
    ],
)
def test_file_translation_workflow_reaches_task_config(
    tmp_path, monkeypatch, mode, target, provider, scene_prompt
):
    from PyQt6.QtWidgets import QMessageBox

    from core.config_models import AppSettings
    from manga_translator.config import TranslatorConfig

    config = AppSettings(
        app={"last_output_path": str(tmp_path)},
        translator={"target_lang": target, "translator": provider},
        cli={"free_translation": True},
    )
    saved_configs = []
    active_index = [0]
    config_service = SimpleNamespace(
        get_config=lambda: config,
        set_config=lambda _: None,
        save_config_file=lambda: saved_configs.append(config.model_dump_json()),
    )
    def update_target(key, value):
        assert key == "translator.target_lang"
        config.translator.target_lang = value
        config_service.save_config_file()

    view = SimpleNamespace(
        config_service=config_service,
        controller=SimpleNamespace(update_single_config=update_target),
        update_start_button_text=lambda: None,
        workflow_mode_combo=SimpleNamespace(
            currentIndex=lambda: active_index[0],
            blockSignals=lambda _: None,
            setCurrentIndex=lambda index: active_index.__setitem__(0, index),
        ),
    )
    mode_index = next(
        index for index, (_, label) in enumerate(main_view_runtime.WORKFLOW_MODES) if label == mode
    )
    main_view_runtime.on_workflow_mode_changed(view, mode_index)
    config = AppSettings.model_validate_json(saved_configs[0])
    main_view_runtime.sync_workflow_mode_from_config(view)
    assert active_index == [mode_index]
    assert config.cli.template is (mode == "Export Original Text")
    assert config.cli.free_translation is (mode == "Free Translation")

    scans = []
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))
    logic = _logic()
    logic.config_service = config_service
    logic.source_files = [str(tmp_path / "page.png")]
    logic._scan_future = logic._translate_future = logic._cleanup_future = None
    logic._validate_runtime_api_requirements = lambda _: True
    logic._t = lambda key: key
    logic.start_file_scanning = scans.append

    MainAppLogic.start_backend_task(logic)
    if scene_prompt is None:
        assert not scans
        assert warnings[0][1] == "Free Translation"
    else:
        assert not warnings
        translator = TranslatorConfig(**scans[0]["translator"])
        assert translator.mangat_scene_translation is scene_prompt
        assert translator.target_lang == ("VIN" if mode == "Free Translation" else target)


def test_choosing_another_target_switches_file_translation_to_normal():
    from core.config_models import AppSettings

    config = AppSettings(cli={"free_translation": True}, translator={"target_lang": "VIN"})
    config_service = SimpleNamespace(
        get_config=lambda: config, set_config=lambda _: None, save_config_file=lambda: None,
    )
    view = SimpleNamespace(
        config_service=config_service,
        update_start_button_text=lambda: None,
        translation_target_combo=SimpleNamespace(currentData=lambda: "JPN"),
        controller=SimpleNamespace(
            update_single_config=lambda _, value: setattr(config.translator, "target_lang", value)
        ),
    )
    view.workflow_mode_combo = SimpleNamespace(
        setCurrentIndex=lambda index: main_view_runtime.on_workflow_mode_changed(view, index),
    )
    main_view_runtime.on_translation_target_changed(view, 1)
    assert config.translator.target_lang == "JPN"
    assert not config.cli.free_translation
