from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWIDGETSIZE_MAX,
)
from qfluentwidgets import (
    CaptionLabel,
    FlowLayout,
    SubtitleLabel,
    TitleLabel,
    CardWidget,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    FluentIcon as FIF,
)
from ui.widgets.wheel_filter import TopLevelComboBox as ComboBox

from ui.main_page.runtime import WORKFLOW_MODES
from ui.widgets.file_workspace import FileWorkspace


class _TranslationWorkspace(QWidget):
    def __init__(self, files, sidebar, task_fields, destination_controls):
        super().__init__()
        self._sidebar = sidebar
        self._task_fields = task_fields
        self._destination_controls = destination_controls
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(12)
        self._layout.addWidget(files, 1)
        self._layout.addWidget(sidebar)
        sidebar.setFixedWidth(330)

    def resizeEvent(self, event):
        stacked = event.size().width() < 860
        direction = QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        if self._layout.direction() != direction:
            self._layout.setDirection(direction)
            field_direction = QBoxLayout.Direction.LeftToRight if stacked else QBoxLayout.Direction.TopToBottom
            self._task_fields.setDirection(field_direction)
            self._destination_controls.setDirection(field_direction)
            self._sidebar.setMinimumWidth(0 if stacked else 330)
            self._sidebar.setMaximumWidth(QWIDGETSIZE_MAX if stacked else 330)
        super().resizeEvent(event)


class _TranslationPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._paste_handler = None

    def set_paste_handler(self, handler) -> None:
        self._paste_handler = handler

    def keyPressEvent(self, event):
        focused = QApplication.focusWidget()
        if (
            self._paste_handler is not None
            and event.matches(QKeySequence.StandardKey.Paste)
            and not isinstance(focused, (QLineEdit, QTextEdit, QPlainTextEdit))
            and self._paste_handler()
        ):
            event.accept()
            return
        super().keyPressEvent(event)


def create_translation_page(self) -> QWidget:
    page = _TranslationPage()
    page_layout = QVBoxLayout(page)
    page_layout.setContentsMargins(18, 16, 18, 14)
    page_layout.setSpacing(12)

    page_header = QWidget()
    page_header_layout = QVBoxLayout(page_header)
    page_header_layout.setContentsMargins(2, 0, 2, 0)
    page_header_layout.setSpacing(4)
    self.translation_page_title = TitleLabel(self._t("Normal Translation"))
    self.translation_page_subtitle = CaptionLabel(
        self._t("Tip: Standard translation pipeline with detection, OCR, translation and rendering")
    )
    self.translation_page_subtitle.setWordWrap(True)
    self.translation_page_subtitle.setToolTip(self.translation_page_subtitle.text())
    page_header_layout.addWidget(self.translation_page_title)
    page_header_layout.addWidget(self.translation_page_subtitle, 1)
    page_layout.addWidget(page_header)

    input_card = CardWidget()
    input_layout = QVBoxLayout(input_card)
    input_layout.setContentsMargins(14, 12, 14, 12)
    input_layout.setSpacing(8)
    self.translation_files_title = SubtitleLabel(self._t("Input Files"))
    input_layout.addWidget(self.translation_files_title)

    file_toolbar = FlowLayout()
    file_toolbar.setContentsMargins(0, 0, 0, 0)
    file_toolbar.setHorizontalSpacing(6)
    file_toolbar.setVerticalSpacing(6)
    self.add_files_button = PushButton(self._t("Add Files"))
    self.add_folder_button = PushButton(self._t("Add Folder"))
    self.clear_list_button = PushButton(self._t("Clear List"))
    self.add_files_button.setIcon(FIF.ADD)
    self.add_folder_button.setIcon(FIF.FOLDER_ADD)
    self.clear_list_button.setIcon(FIF.BROOM)
    file_toolbar.addWidget(self.add_files_button)
    file_toolbar.addWidget(self.add_folder_button)
    file_toolbar.addWidget(self.clear_list_button)
    input_layout.addLayout(file_toolbar)

    self.file_workspace = FileWorkspace(
        data_service=getattr(self.controller, "file_list_data_service", None),
        translate=self._t,
    )
    self.file_list = self.file_workspace
    self.file_workspace.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
    self.file_workspace.setMinimumHeight(82)
    self.file_workspace.tree.set_compact_drop_area()
    page.set_paste_handler(self.file_workspace.paste_paths_from_clipboard)
    input_layout.addWidget(self.file_workspace, 1)

    sidebar = QWidget()
    aside = QVBoxLayout(sidebar)
    aside.setContentsMargins(0, 0, 0, 0)
    aside.setSpacing(10)
    self.translation_sidebar_layout = aside

    task_card = CardWidget()
    task_layout = QVBoxLayout(task_card)
    task_layout.setContentsMargins(14, 12, 14, 12)
    task_layout.setSpacing(8)
    self.translation_task_title = SubtitleLabel(self._t("Translation Task"))
    task_layout.addWidget(self.translation_task_title)
    fields = QWidget(task_card)
    task_fields = QBoxLayout(QBoxLayout.Direction.TopToBottom, fields)
    task_fields.setContentsMargins(0, 0, 0, 0)
    task_fields.setSpacing(8)
    workflow_group = QWidget(fields)
    workflow = QVBoxLayout(workflow_group)
    workflow.setContentsMargins(0, 0, 0, 0)
    workflow.setSpacing(6)
    destination_group = QWidget(fields)
    destination = QVBoxLayout(destination_group)
    destination.setContentsMargins(0, 0, 0, 0)
    destination.setSpacing(6)
    task_fields.addWidget(workflow_group, 1)
    task_fields.addWidget(destination_group, 2)
    task_layout.addWidget(fields)

    self.workflow_mode_label = CaptionLabel(self._t("Translation Workflow Mode:"))
    workflow.addWidget(self.workflow_mode_label)
    self.workflow_mode_combo = ComboBox()
    self.workflow_mode_combo.addItems([self._t(key) for _, key in WORKFLOW_MODES])
    workflow.addWidget(self.workflow_mode_combo)
    self.translation_target_label = CaptionLabel(self._t("label_target_lang"))
    workflow.addWidget(self.translation_target_label)
    self.translation_target_combo = ComboBox()
    workflow.addWidget(self.translation_target_combo)
    workflow.setAlignment(Qt.AlignmentFlag.AlignTop)
    self.output_folder_label = CaptionLabel(self._t("Output Directory:"))
    destination.addWidget(self.output_folder_label)
    self.output_folder_input = LineEdit()
    self.output_folder_input.setPlaceholderText(self._t("Select or drag output folder..."))
    destination_controls = QBoxLayout(QBoxLayout.Direction.TopToBottom)
    destination_controls.setSpacing(6)
    destination_controls.addWidget(self.output_folder_input, 1)
    destination.addLayout(destination_controls)
    self.browse_button = PushButton(self._t("Browse..."), icon=FIF.FOLDER)
    self.open_button = PushButton(self._t("Open"))
    folder_actions = QHBoxLayout()
    folder_actions.addWidget(self.browse_button)
    folder_actions.addWidget(self.open_button)
    destination_controls.addLayout(folder_actions)
    self.start_button = PrimaryPushButton(self._t("Start Translation"))
    task_layout.addWidget(self.start_button)
    aside.addWidget(task_card)
    aside.addStretch()
    self.translation_task_card = task_card
    page_layout.addWidget(_TranslationWorkspace(input_card, sidebar, task_fields, destination_controls), 1)

    self.add_files_button.clicked.connect(self._trigger_add_files)
    self.add_folder_button.clicked.connect(self.controller.add_folder)
    self.clear_list_button.clicked.connect(self.file_workspace.clear_action)
    self.file_workspace.selected_remove_requested.connect(
        lambda paths: [self.controller.remove_file(path) for path in paths]
    )
    self.file_workspace.clear_requested.connect(self.controller.clear_file_list)
    self.file_workspace.selection_count_changed.connect(
        lambda count: self.clear_list_button.setText(
            self._t("Clear Selected") if count else self._t("Clear List")
        )
    )
    self.browse_button.clicked.connect(self.controller.select_output_folder)
    self.open_button.clicked.connect(self.controller.open_output_folder)
    self.start_button.clicked.connect(self.controller.start_backend_task)
    self.workflow_mode_combo.currentIndexChanged.connect(self._on_workflow_mode_changed)
    self.translation_target_combo.currentIndexChanged.connect(self._on_translation_target_changed)
    self._refresh_translation_target_choices()

    return page
