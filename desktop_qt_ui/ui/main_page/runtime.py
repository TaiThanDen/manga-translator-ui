from PyQt6.QtCore import QSignalBlocker, QTimer


WORKFLOW_MODES = (
    (None, "Normal Translation"),
    ("free_translation", "Free Translation"),
    ("generate_and_export", "Export Translation"),
    ("template", "Export Original Text"),
    ("translate_json_only", "Translate JSON Only"),
    ("load_text", "Import Translation and Render"),
    ("colorize_only", "Colorize Only"),
    ("upscale_only", "Upscale Only"),
    ("inpaint_only", "Inpaint Only"),
    ("replace_translation", "Replace Translation"),
)


def _set_progress_state(self, state: str):
    return


def _set_start_button_state(self, state: str):
    return


def update_workflow_mode_description(self, index: int | None = None):
    """根据翻译流程模式更新翻译页标题下方的介绍文字。"""
    if not hasattr(self, "translation_page_subtitle"):
        return

    if index is None:
        if hasattr(self, "workflow_mode_combo"):
            index = self.workflow_mode_combo.currentIndex()
        else:
            index = 0

    tip_keys = {
        "Free Translation": "Tip: Translates dialogue scene by scene for Vietnamese with Gemini or OpenAI.",
        "Normal Translation": "Tip: Standard translation pipeline with detection, OCR, translation and rendering",
        "Export Translation": "Tip: After exporting, check manga_translator_work/translations/ for imagename_translated.txt files",
        "Export Original Text": "Tip: After exporting, manually translate imagename_original.txt in manga_translator_work/originals/, then use 'Import Translation and Render' mode",
        "Translate JSON Only": "Tip: Requires existing JSON data. The app reads original text from JSON, translates it, writes results back to JSON, and deletes imagename_original.txt after success",
        "Import Translation and Render": "Tip: Will read TXT files from manga_translator_work/originals/ or translations/ and render (prioritize _original.txt)",
        "Colorize Only": "Tip: Only colorize images, no detection, OCR, translation or rendering",
        "Upscale Only": "Tip: Only upscale images, no detection, OCR, translation or rendering",
        "Inpaint Only": "Tip: Detect text regions and inpaint to output clean images, no translation or rendering",
        "Replace Translation": "Tip: Place translated images in manga_translator_work/translated_images with matching filenames. The app extracts translated text, matches regions on raw images, inpaints originals, and renders translated text.",
    }
    try:
        local_json_export = bool(
            self.config_service.get_config().cli.export_from_local_json
        )
    except Exception:
        local_json_export = False
    if local_json_export:
        tip_keys["Export Translation"] = "Tip: Reads existing local JSON and exports translated text only; no detection, OCR, API translation, or JSON write-back"
        tip_keys["Export Original Text"] = "Tip: Reads existing local JSON and exports original text only; no detection, OCR, API translation, or JSON write-back"
    if not 0 <= index < len(WORKFLOW_MODES):
        index = 0
    _, mode_key = WORKFLOW_MODES[index]
    tip_key = tip_keys[mode_key]
    if hasattr(self, "translation_page_title"):
        self.translation_page_title.setText(self._t(mode_key))
    self.translation_page_subtitle.setText(self._t(tip_key))
    self.translation_page_subtitle.setToolTip(self.translation_page_subtitle.text())







def update_progress(self, current: int, total: int, message: str = ""):
    """更新进度条。"""
    progress_state = (int(current), int(total), str(message or ""))
    if getattr(self, "_last_progress_state", None) == progress_state:
        return
    self._last_progress_state = progress_state

    if total > 0:
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        percentage = int((current / total) * 100) if total > 0 else 0
        self.progress_count_label.setText(f"{current}/{total} ({percentage}%)")
        if hasattr(self, "progress_info_label"):
            self.progress_info_label.setText(
                message or self._t("task_progress_count", current=current, total=total)
            )
            self.progress_info_label.show()

        if not getattr(self, "_progress_active", False):
            self._progress_active = True
            _set_progress_state(self, "active")
    else:
        self._progress_active = False
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_count_label.setText("0/0 (0%)")
        if hasattr(self, "progress_info_label"):
            self.progress_info_label.setText("")
            self.progress_info_label.hide()
        _set_progress_state(self, "idle")


def reset_progress(self):
    """重置进度条为初始状态（灰色）。"""
    self._last_progress_state = None
    self._progress_active = False
    self.progress_bar.setMaximum(100)
    self.progress_bar.setValue(0)
    self.progress_count_label.setText("0/0 (0%)")
    if hasattr(self, "progress_info_label"):
        self.progress_info_label.setText("")
        self.progress_info_label.hide()
    _set_progress_state(self, "idle")


def on_translation_state_changed(self, is_translating: bool):
    """根据翻译状态更新开始/停止按钮。"""
    # 文件列表保持可选择，以便翻译期间仍可从主页进入编辑器；文件增删
    # 控件和业务层修改入口继续锁定，避免改变当前任务的输入。
    for name in (
        "add_files_button",
        "add_folder_button",
        "clear_list_button",
        "env_page",
    ):
        widget = getattr(self, name, None)
        if widget is not None:
            widget.setEnabled(not is_translating)

    file_list = getattr(self, "file_list", None)
    if file_list is not None and hasattr(file_list, "set_remove_enabled"):
        file_list.set_remove_enabled(not is_translating)
    workspace = getattr(self, "file_workspace", None)
    if workspace is not None:
        workspace.tree.set_workspace_running(is_translating)

    if is_translating:
        self.start_button.setEnabled(False)
        self.start_button.setText(self._t("Starting..."))
        QTimer.singleShot(2000, self._enable_stop_button)
    else:
        self.start_button.setEnabled(True)
        _set_start_button_state(self, "ready")

        try:
            self.start_button.clicked.disconnect()
        except TypeError:
            pass
        self.start_button.clicked.connect(self.controller.start_backend_task)
        self.update_start_button_text()


def enable_stop_button(self):
    """启用停止按钮（延迟调用）。"""
    if (
        self.controller.state_manager.is_translating()
        and not getattr(self.controller, "_stop_requested", False)
    ):
        self.start_button.setEnabled(True)
        self.start_button.setText(self._t("Stop Translation"))
        _set_start_button_state(self, "stop")
        try:
            self.start_button.clicked.disconnect()
        except TypeError:
            pass
        self.start_button.clicked.connect(self.controller.stop_task)


def set_stopping_state(self):
    """设置按钮为“停止中...”状态，避免重复点击。"""
    self.start_button.setEnabled(False)
    self.start_button.setText(self._t("Stopping..."))
    _set_start_button_state(self, "stopping")
    try:
        self.start_button.clicked.disconnect()
    except TypeError:
        pass


def sync_workflow_mode_from_config(self):
    """从配置同步下拉框的选择。"""
    try:
        config = self.config_service.get_config()
        self.workflow_mode_combo.blockSignals(True)
        try:
            index = next(
                (
                    index
                    for index in range(len(WORKFLOW_MODES) - 1, 0, -1)
                    if getattr(config.cli, WORKFLOW_MODES[index][0])
                ),
                0,
            )
            self.workflow_mode_combo.setCurrentIndex(index)
        finally:
            self.workflow_mode_combo.blockSignals(False)
        update_workflow_mode_description(self, self.workflow_mode_combo.currentIndex())
    except Exception as e:
        print(f"Error syncing workflow mode: {e}")


def sync_translation_target(self, *_args):
    combo = self.translation_target_combo
    language = self.config_service.get_config().translator.target_lang
    with QSignalBlocker(combo):
        combo.setCurrentIndex(combo.findData(language))


def refresh_translation_target_choices(self):
    combo = self.translation_target_combo
    label = self._t("label_target_lang")
    self.translation_target_label.setText(label)
    combo.setAccessibleName(label)
    with QSignalBlocker(combo):
        combo.clear()
        for code, text in self.controller.get_display_mapping("target_lang").items():
            combo.addItem(text, userData=code)
    sync_translation_target(self)


def on_translation_target_changed(self, _index):
    language = self.translation_target_combo.currentData()
    if not language:
        return
    self.controller.update_single_config("translator.target_lang", language)
    if language != "VIN" and self.config_service.get_config().cli.free_translation:
        self.workflow_mode_combo.setCurrentIndex(0)


def on_workflow_mode_changed(self, index: int):
    """处理翻译流程模式改变并持久化。"""
    if not 0 <= index < len(WORKFLOW_MODES):
        return

    config = self.config_service.get_config()
    for mode_index, (flag, _) in enumerate(WORKFLOW_MODES[1:], start=1):
        setattr(config.cli, flag, mode_index == index)

    self.config_service.set_config(config)
    if config.cli.free_translation and config.translator.target_lang != "VIN":
        self.controller.update_single_config("translator.target_lang", "VIN")
    else:
        self.config_service.save_config_file()
    self.update_start_button_text()
    update_workflow_mode_description(self, index)


def update_start_button_text(self):
    """根据当前模式更新开始按钮文案。"""
    if self.controller.state_manager.is_translating():
        return

    try:
        config = self.config_service.get_config()
        if config.cli.replace_translation:
            self.start_button.setText(self._t("Start Replace Translation"))
        elif config.cli.inpaint_only:
            self.start_button.setText(self._t("Start Inpainting"))
        elif config.cli.upscale_only:
            self.start_button.setText(self._t("Start Upscaling"))
        elif config.cli.colorize_only:
            self.start_button.setText(self._t("Start Colorizing"))
        elif config.cli.translate_json_only:
            self.start_button.setText(self._t("Start JSON Translation"))
        elif config.cli.load_text:
            self.start_button.setText(self._t("Import Translation and Render"))
        elif config.cli.template:
            self.start_button.setText(self._t("Generate Original Text Template"))
        elif config.cli.generate_and_export:
            self.start_button.setText(self._t("Export Translation"))
        else:
            self.start_button.setText(self._t("Start Translation"))
    except Exception as e:
        self.start_button.setText(self._t("Start Translation"))
        print(f"Could not update button text: {e}")
