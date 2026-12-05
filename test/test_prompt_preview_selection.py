import _bootstrap  # noqa: F401, I001

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from ui.main_page import layout
from ui.main_page.pages.prompt_page import create_prompt_page


@pytest.fixture
def prompt_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    filenames = ["a.json", "b.json", "c.json"]
    for filename in filenames:
        (tmp_path / filename).write_text(
            json.dumps({"translation_rules": [filename]}), encoding="utf-8"
        )

    config = SimpleNamespace(
        translator=SimpleNamespace(high_quality_prompt_path="dict/a.json")
    )
    saves = []
    opened = []
    view = SimpleNamespace(
        _t=lambda text, **kwargs: text.format(**kwargs),
        controller=SimpleNamespace(
            get_hq_prompt_options=lambda: filenames, open_dict_directory=lambda: None
        ),
        config_service=SimpleNamespace(get_config=lambda: config),
        _open_prompt_editor=opened.append,
    )
    for action in ("create_new", "copy_selected", "rename_selected", "delete_selected"):
        setattr(view, f"_{action}_prompt", lambda: None)

    def save(key, value):
        panel = view.prompt_preview_panel
        saves.append((key, value, Path(panel._current_path).name, panel._title_label.text()))
        config.translator.high_quality_prompt_path = value

    view.setting_changed = SimpleNamespace(emit=save)
    view._refresh_prompt_manager = lambda: layout.refresh_prompt_manager(view)
    view._apply_selected_prompt = lambda: layout.apply_selected_prompt(view)
    view._on_prompt_selection_changed = lambda current, previous: layout.on_prompt_selection_changed(
        view, current, previous
    )
    monkeypatch.setattr(layout, "resource_path", lambda _: str(tmp_path))
    page = create_prompt_page(view)
    view._refresh_prompt_manager()
    assert view.prompt_preview_panel._title_label.text() == "a.json"
    try:
        yield view, saves, opened
    finally:
        page.close()
        page.deleteLater()
        app.processEvents()


def test_rapid_prompt_selection_renders_only_the_last_file(prompt_page, monkeypatch):
    view, saves, _ = prompt_page
    panel = view.prompt_preview_panel
    rendered = []
    original_load = panel.load_file

    def load(path):
        rendered.append(Path(path).name)
        original_load(path)

    monkeypatch.setattr(panel, "load_file", load)
    for index in range(12):
        view.prompt_list_widget.setCurrentRow(1 + index % 2)

    assert panel._title_label.text() == "a.json"
    QTest.qWait(100)
    assert rendered == ["c.json"]
    assert panel._title_label.text() == "c.json"
    assert saves == []

    view.prompt_list_widget.setCurrentRow(1)
    view.prompt_list_widget.setCurrentRow(-1)
    QTest.qWait(100)
    assert rendered == ["c.json"]
    assert panel._current_path is None


def test_apply_and_edit_flush_the_pending_prompt(prompt_page):
    view, saves, opened = prompt_page
    panel = view.prompt_preview_panel
    view.prompt_list_widget.setCurrentRow(1)
    assert panel._title_label.text() == "a.json"

    view.prompt_apply_button.click()
    assert saves == [("translator.high_quality_prompt_path", "dict/b.json", "b.json", "b.json")]

    view.prompt_list_widget.setCurrentRow(2)
    panel._edit_btn.click()
    assert [Path(path).name for path in opened] == ["c.json"]
    assert panel._title_label.text() == "c.json"
    assert len(saves) == 1


def test_apply_keeps_active_prompt_when_pending_file_disappears(prompt_page, tmp_path):
    view, saves, _ = prompt_page
    view.prompt_list_widget.setCurrentRow(1)
    (tmp_path / "b.json").unlink()

    view.prompt_apply_button.click()

    assert saves == []
    assert view.config_service.get_config().translator.high_quality_prompt_path == "dict/a.json"
    assert view.prompt_preview_panel._current_path is None
