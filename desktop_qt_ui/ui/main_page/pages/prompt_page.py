from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QSplitter, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action,
    BodyLabel,
    DropDownToolButton,
    FluentIcon as FIF,
    HeaderCardWidget,
    ListWidget,
    RoundMenu,
    PushButton,
    TitleLabel,
)

from ui.secondary_pages.prompt_preview import PromptPreviewPanel


class _PromptSplitter(QSplitter):
    def resizeEvent(self, event):
        compact = event.size().width() < 660
        orientation = Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal
        if self.orientation() != orientation or not getattr(self, "_initial_sizes_set", False):
            self._initial_sizes_set = True
            self.setOrientation(orientation)
            self.setSizes([155, 430] if compact else [300, max(300, self.width() - 300)])
        super().resizeEvent(event)


def create_prompt_page(self) -> QWidget:
    page = QWidget()
    page_layout = QVBoxLayout(page)
    page_layout.setContentsMargins(18, 16, 18, 14)
    page_layout.setSpacing(12)

    self.prompt_page_title_label = TitleLabel(self._t("Prompt Management"))
    self.prompt_page_subtitle_label = BodyLabel(
        self._t("Manage and apply prompt files for translation")
    )
    self.prompt_page_subtitle_label.setWordWrap(True)
    page_layout.addWidget(self.prompt_page_title_label)
    page_layout.addWidget(self.prompt_page_subtitle_label)

    prompt_splitter = _PromptSplitter(Qt.Orientation.Horizontal, page)

    self.prompt_card = HeaderCardWidget(self._t("Prompt List"))
    prompt_card_layout = QVBoxLayout()
    prompt_card_layout.setContentsMargins(0, 0, 0, 0)
    prompt_card_layout.setSpacing(10)
    self.prompt_card.viewLayout.addLayout(prompt_card_layout)

    button_row_layout = QHBoxLayout()
    button_row_layout.setSpacing(8)
    self.prompt_new_button = PushButton(self._t("New"))
    self.prompt_new_button.setIcon(FIF.ADD)
    self.prompt_menu_button = DropDownToolButton(FIF.MORE, self.prompt_card)
    self.prompt_menu_button.setAccessibleName(self._t("Prompt Actions"))
    self.prompt_menu_button.setToolTip(self._t("Prompt Actions"))
    menu = RoundMenu(parent=self.prompt_menu_button)
    self.prompt_copy_button = Action(FIF.COPY, self._t("Copy"), menu, triggered=self._copy_selected_prompt)
    self.prompt_rename_button = Action(FIF.EDIT, self._t("Rename"), menu, triggered=self._rename_selected_prompt)
    self.prompt_delete_button = Action(FIF.DELETE, self._t("Delete"), menu, triggered=self._delete_selected_prompt)
    self.prompt_refresh_button = Action(FIF.SYNC, self._t("Refresh"), menu, triggered=self._refresh_prompt_manager)
    self.prompt_open_dir_button = Action(FIF.FOLDER, self._t("Open Directory"), menu, triggered=self.controller.open_dict_directory)
    for action in (self.prompt_copy_button, self.prompt_rename_button, self.prompt_delete_button):
        menu.addAction(action)
    menu.addSeparator()
    menu.addAction(self.prompt_refresh_button)
    menu.addAction(self.prompt_open_dir_button)
    self.prompt_menu_button.setMenu(menu)
    button_row_layout.addWidget(self.prompt_new_button)
    button_row_layout.addStretch()
    button_row_layout.addWidget(self.prompt_menu_button)
    prompt_card_layout.addLayout(button_row_layout)

    self.prompt_list_widget = ListWidget()
    prompt_card_layout.addWidget(self.prompt_list_widget)

    self.prompt_status_label = BodyLabel("")
    self.prompt_status_label.setWordWrap(True)
    prompt_card_layout.addWidget(self.prompt_status_label)

    prompt_splitter.addWidget(self.prompt_card)

    # MainView 是纯逻辑 QObject，不能当控件父级；面板随 addWidget 进布局后自动认领父级
    self.prompt_preview_panel = PromptPreviewPanel(t_func=self._t)
    self.prompt_apply_button = self.prompt_preview_panel.apply_button
    prompt_splitter.addWidget(self.prompt_preview_panel)

    prompt_splitter.setStretchFactor(0, 0)
    prompt_splitter.setStretchFactor(1, 1)
    prompt_splitter.setSizes([300, 600])
    prompt_splitter.setCollapsible(0, False)
    prompt_splitter.setCollapsible(1, False)

    page_layout.addWidget(prompt_splitter, 1)

    self.prompt_new_button.clicked.connect(self._create_new_prompt)
    self.prompt_apply_button.clicked.connect(self._apply_selected_prompt)
    self.prompt_list_widget.itemDoubleClicked.connect(lambda _: self._apply_selected_prompt())
    self.prompt_list_widget.currentItemChanged.connect(self._on_prompt_selection_changed)
    self.prompt_preview_panel.edit_requested.connect(self._open_prompt_editor)
    self._on_prompt_selection_changed(None, None)
    return page
