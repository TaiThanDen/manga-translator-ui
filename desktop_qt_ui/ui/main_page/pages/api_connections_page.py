"""Unified desktop list and editor for configured API credentials."""

from uuid import uuid4

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon, LineEdit, MessageBox, PasswordLineEdit,
    PushButton, SearchLineEdit, StrongBodyLabel, ToolButton, themeColor,
)

from manga_translator.api_connections import (
    CONNECTIONS_ENV, LEGACY_KEY, PROVIDERS, Connection, ConnectionStore, parse_models, valid_api_base,
)
from manga_translator.api_key_rotation import get_api_status, is_endpoint_unavailable
from manga_translator.utils.openai_compat import resolve_openai_compatible_api_key
from ui.widgets.motion_widgets import SwitchButton
from ui.main_page.pages.env_page import ApiActionButton, reveal_api_content
from ui.widgets.wheel_filter import NoWheelComboBox
from ui.widgets.widget_cleanup import clear_layout


class RouteArrow(QWidget):
    def __init__(self, *, fallback=False):
        super().__init__()
        self.fallback = fallback
        self.setFixedWidth(25)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(themeColor(), 1.5)
        center = self.height() // 2
        if self.fallback:
            pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(pen)
        painter.drawLine(1, center, 21, center)
        pen.setStyle(Qt.PenStyle.SolidLine)
        painter.setPen(pen)
        painter.drawLine(17, center - 4, 21, center)
        painter.drawLine(17, center + 4, 21, center)


class ApiConnectionsPage(QWidget):
    def __init__(self, view, parent):
        super().__init__(parent)
        self.view = view
        self.store = ConnectionStore()
        self.snapshot = None
        self.editor = None
        self.return_focus = None
        self.status_labels = []
        self.source_entries = []
        self.translation_route = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        toolbar = QHBoxLayout()
        self.search = SearchLineEdit()
        self.search.textChanged.connect(self.render_rows)
        toolbar.addWidget(self.search, 1)
        self.use_engine = PushButton()
        self.use_engine.clicked.connect(self.toggle_selected_engine)
        toolbar.addWidget(self.use_engine)
        self.add = ApiActionButton("")
        self.add.clicked.connect(lambda: self.open_editor(invoker=self.add))
        toolbar.addWidget(self.add)
        layout.addLayout(toolbar)

        route_panel = QFrame(objectName="apiPanel")
        route_layout = QVBoxLayout(route_panel)
        route_layout.setContentsMargins(12, 12, 12, 12)
        self.route_title = StrongBodyLabel()
        route_layout.addWidget(self.route_title)
        route = QHBoxLayout()
        route.setSpacing(4)
        self.route_source = self.add_route_node(route)
        route.addWidget(RouteArrow())
        self.route_primary = self.add_route_node(route, primary=True)
        self.fallback_arrow = RouteArrow(fallback=True)
        route.addWidget(self.fallback_arrow)
        self.route_fallback = self.add_route_node(route)
        route_layout.addLayout(route)
        self.hint = BodyLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("apiRouteDetail")
        route_layout.addWidget(self.hint)
        layout.addWidget(route_panel)
        self.editor_host = QVBoxLayout()
        layout.addLayout(self.editor_host)
        self.rows_host = QFrame(objectName="apiPanel")
        self.rows = QGridLayout(self.rows_host)
        self.rows.setContentsMargins(12, 9, 12, 9)
        self.rows.setHorizontalSpacing(12)
        self.rows.setVerticalSpacing(7)
        self.rows.setColumnStretch(0, 3)
        self.rows.setColumnStretch(2, 3)
        layout.addWidget(self.rows_host)
        self.timer = QTimer(self, interval=1400)
        self.timer.timeout.connect(self.update_statuses)
        self.refresh_texts()

    def _t(self, key):
        return self.view._t(key)

    @staticmethod
    def add_route_node(route, *, primary=False):
        node = QFrame(objectName="apiRouteNode")
        node.setProperty("primaryRoute", primary)
        layout = QVBoxLayout(node)
        layout.setContentsMargins(9, 7, 9, 7)
        layout.setSpacing(2)
        caption = CaptionLabel()
        caption.setObjectName("apiRouteDetail")
        title = StrongBodyLabel()
        for label in (caption, title):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        route.addWidget(node, 1)
        return node, caption, title

    def update_route(self):
        primary = self.translation_route[0] if self.translation_route else None
        pinned = primary is not None and primary.id == self.store.preferred
        self.route_title.setText(self._t("Translation routing"))
        self.route_source[1].setText(self._t("Translation pipeline"))
        self.route_source[2].setText("MangaT")
        label, title = self.route_primary[1:]
        label.setText(self._t("Preferred API key" if pinned else "Provider"))
        title.setText(primary.name if primary else self._t("Selected translation engine"))
        title.setToolTip(title.text())
        fallbacks = [entry.name for entry in self.translation_route[1:]]
        fallback, label, title = self.route_fallback
        fallback.setVisible(bool(fallbacks))
        self.fallback_arrow.setVisible(bool(fallbacks))
        label.setText(self._t("API fallback"))
        fallback_name = fallbacks[0] if fallbacks else ""
        if len(fallbacks) > 1:
            fallback_name += f" · +{len(fallbacks) - 1}"
        title.setText(fallback_name)
        title.setToolTip("\n".join(fallbacks))
        hint = "Preferred API routing hint" if pinned else "Automatic API routing hint" if primary else "API routing hint"
        self.hint.setText(self._t(hint))

    def refresh_texts(self):
        self.search.setPlaceholderText(self._t("Search API keys"))
        self.search.setAccessibleName(self._t("Search API keys"))
        self.add.setText(self._t("+ Add API connection"))
        self.update_route()
        self.render_rows()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.close_editor(restore_focus=False)
        super().hideEvent(event)

    def refresh(self, env=None):
        if env is None:
            env = self.view.controller.config_service.load_env_vars()
        store = ConnectionStore.read(env)
        entries = store.all_connections(env)
        signature = (store.preferred, entries, self.view.controller.config_service.get_current_preset(),
                     store.use_selected_engine)
        if signature == self.snapshot:
            self.update_statuses()
            return
        if self.editor and self.snapshot and self.snapshot[2] != signature[2]:
            self.close_editor(restore_focus=False)
        self.snapshot = signature
        self.store = store
        self.source_entries = entries
        self.translation_route = store.translation_route(env)
        self.update_route()
        self.render_rows()

    def render_rows(self):
        clear_layout(self.rows)
        self.status_labels.clear()
        self.use_engine.setVisible(bool(self.translation_route or self.store.use_selected_engine))
        self.use_engine.setText(self._t("Use saved connections" if self.store.use_selected_engine else "Use selected engine"))
        for column, label in enumerate(("Provider", "API Key", "Model", "Status")):
            caption = CaptionLabel(self._t(label))
            caption.setObjectName("apiTableCaption")
            self.rows.addWidget(caption, 0, column)
        query = self.search.text().casefold().strip()
        visible = [entry for entry in self.source_entries if query in " ".join(
            (entry.name, entry.provider_name, *entry.models, self.scope_name(entry))
        ).casefold()]
        if not visible:
            self.rows.addWidget(BodyLabel(self._t("No matching API keys" if query else "No API keys saved")), 1, 0, 1, 5)
            return
        for row, entry in enumerate(visible, 1):
            rule = QFrame(objectName="apiTableRule")
            rule.setFixedHeight(1)
            self.rows.addWidget(rule, row * 2 - 1, 0, 1, 5)
            self.add_row(row * 2, entry)
        self.update_statuses()

    def scope_name(self, entry):
        return self._t({"translation": "Translation", "OCR": "OCR", "COLOR": "Colorization",
                        "RENDER": "Render", "NATIVE": "Native Gemini"}.get(entry.scope, entry.scope))

    def add_row(self, row, entry):
        def cell(text):
            label = BodyLabel(text)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            return label

        identity = QVBoxLayout()
        identity.setSpacing(2)
        identity.addWidget(cell(entry.name))
        tags = [self._t(entry.provider_name), self.scope_name(entry)]
        preferred = entry.id == self.store.preferred
        if entry.fallback and not preferred:
            tags.append(self._t("API fallback"))
        description = CaptionLabel(" · ".join(tags))
        description.setWordWrap(True)
        description.setTextFormat(Qt.TextFormat.PlainText)
        identity.addWidget(description)
        self.rows.addLayout(identity, row, 0)
        self.rows.addWidget(BodyLabel("••••••" if entry.api_key else "—"), row, 1)
        models = cell(entry.models[0] if entry.models else "—")
        if len(entry.models) > 1:
            models.setText(f"{entry.models[0]} · +{len(entry.models) - 1}")
        self.rows.addWidget(models, row, 2)

        status = CaptionLabel()
        status.setObjectName("apiStatus")
        status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        status_cell = QHBoxLayout()
        status_cell.setSpacing(6)
        badge = CaptionLabel(self._t("Preferred API key"))
        badge.setObjectName("apiStatus")
        badge_policy = QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        badge_policy.setRetainSizeWhenHidden(True)
        badge.setSizePolicy(badge_policy)
        status_cell.addWidget(badge)
        badge.setVisible(preferred)
        status_cell.addWidget(status)
        status_cell.addStretch()
        self.rows.addLayout(status_cell, row, 3)
        self.status_labels.append((status, entry.candidates()))

        actions = QHBoxLayout()
        actions.setSpacing(4)
        if entry.candidates():
            test = ToolButton(FluentIcon.PLAY)
            test.setToolTip(self._t("Test saved connection"))
            test.setAccessibleName(test.toolTip())
            test.clicked.connect(lambda _checked=False: self.test_connection(entry))
            actions.addWidget(test)
            star = ToolButton(FluentIcon.UNPIN if preferred else FluentIcon.PIN)
            star.setCheckable(True)
            star.setChecked(preferred)
            star.setToolTip(self._t("Preferred API key" if preferred else "Prefer this API key"))
            star.setAccessibleName(star.toolTip())
            star.clicked.connect(lambda checked, item=entry: self.set_preferred(item.id if checked else ""))
            actions.addWidget(star)
        edit = ToolButton(FluentIcon.EDIT)
        edit.setAccessibleName(self._t("Edit API slot"))
        edit.setToolTip(edit.accessibleName())
        edit.clicked.connect(lambda _checked=False: self.open_editor(entry, edit))
        actions.addWidget(edit)
        self.rows.addLayout(actions, row, 4)

    def update_statuses(self):
        for label, endpoints in self.status_labels:
            states = [(get_api_status(item) or {}).get("state") for item in endpoints]
            if any(state == "available" for state in states):
                state, text = "available", "API status connected"
            elif endpoints and all(map(is_endpoint_unavailable, endpoints)):
                state = "cooldown" if "cooldown" in states else "unavailable"
                text = "API slot cooldown marker" if state == "cooldown" else "API slot unavailable marker"
            else:
                state, text = "unchecked", "API status unchecked"
            caption = self._t(text)
            if label.text() != caption or label.property("state") != state:
                was_visible = bool(label.text())
                label.setText(caption)
                label.setProperty("state", state)
                label.style().unpolish(label)
                label.style().polish(label)
                if was_visible:
                    reveal_api_content(label)

    def commit(self, store, updates=None):
        config = self.view.controller.config_service
        values = {CONNECTIONS_ENV: store.serialize()}
        values.update(updates or {})
        if not config.save_env_vars(values):
            MessageBox(self._t("Error"), self._t("Could not save API connection"), self.window()).exec()
            return False
        self.refresh()
        if updates:
            self.view._refresh_env_api_groups(force=True)
        return True

    def set_preferred(self, entry_id):
        env = self.view.controller.config_service.load_env_vars()
        store = ConnectionStore.read(env)
        store.preferred = entry_id
        store.use_selected_engine = False
        if self.commit(store):
            reveal_api_content(self.rows_host)
            self.search.setFocus()

    def toggle_selected_engine(self):
        env = self.view.controller.config_service.load_env_vars()
        store = ConnectionStore.read(env)
        store.use_selected_engine = not store.use_selected_engine
        self.commit(store)

    def close_editor(self, restore_focus=True):
        if self.editor is None:
            return
        clear_layout(self.editor_host)
        self.editor = None
        if restore_focus:
            target = self.return_focus or self.add
            target.setFocus(Qt.FocusReason.OtherFocusReason)
        self.return_focus = None

    def open_editor(self, entry=None, invoker=None):
        self.close_editor(restore_focus=False)
        self.return_focus = invoker
        editor = self.editor = QFrame(objectName="apiPanel")
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), editor)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.close_editor)
        form = QGridLayout(editor)
        form.setContentsMargins(14, 12, 14, 12)
        form.setVerticalSpacing(8)
        form.setColumnStretch(1, 1)
        legacy = bool(entry and LEGACY_KEY.fullmatch(entry.id))
        provider = NoWheelComboBox()
        for code, details in PROVIDERS.items():
            provider.addItem(self._t(details[0]), code)
        name = LineEdit()
        base = LineEdit()
        key = PasswordLineEdit()
        models = LineEdit()
        models.setPlaceholderText(self._t("Model IDs separated by commas"))
        fallback = SwitchButton()
        images = SwitchButton()
        for switch, key_text in ((fallback, "Allow as translation fallback"),
                                 (images, "Send images in high-quality translation")):
            text = self._t(key_text)
            switch.setOnText(text)
            switch.setOffText(text)
        error = BodyLabel()
        error.setWordWrap(True)
        error.hide()

        def apply_provider():
            title, url, model = PROVIDERS[provider.currentData()]
            name.setPlaceholderText(self._t(title))
            base.setText(url)
            images.setChecked(provider.currentData() in {"openai", "gemini"})
            models.setText(model)

        apply_provider()
        if entry:
            if provider.findData(entry.provider) < 0:
                provider.addItem(entry.provider_name, entry.provider)
            provider.setCurrentIndex(provider.findData(entry.provider))
            name.setText(entry.name)
            base.setText(entry.base_url)
            key.setText(entry.api_key)
            models.setText(", ".join(entry.models))
            fallback.setChecked(entry.fallback)
            images.setChecked(entry.supports_images)
        if legacy:
            provider.setEnabled(False)
            name.setReadOnly(True)
            base.setReadOnly(True)
            models.setReadOnly(entry.scope != "translation" or not valid_api_base(entry.base_url))
            fallback.setEnabled(not models.isReadOnly())
            images.hide()
        else:
            provider.currentIndexChanged.connect(apply_provider)

        for row, (label, control) in enumerate((
            ("Provider", provider), ("Connection name", name), ("API URL", base), ("API Key", key), ("Models in order", models),
        )):
            caption = BodyLabel(self._t(label))
            caption.setBuddy(control)
            control.setAccessibleName(caption.text())
            form.addWidget(caption, row, 0)
            form.addWidget(control, row, 1)
        form.addWidget(fallback, 5, 1)
        form.addWidget(images, 6, 1)
        form.addWidget(error, 7, 1)
        actions = QHBoxLayout()
        if entry and not legacy:
            delete = PushButton(self._t("Delete"))
            delete.clicked.connect(lambda: self.delete_entry(entry))
            actions.addWidget(delete)
        actions.addStretch()
        if entry and entry.candidates():
            test = PushButton(self._t("Test saved connection"))
            test.clicked.connect(lambda: self.test_connection(entry))
            actions.addWidget(test)
        cancel = PushButton(self._t("Cancel"))
        cancel.clicked.connect(lambda: self.close_editor())
        actions.addWidget(cancel)
        save = ApiActionButton(self._t("Save"))
        actions.addWidget(save)
        form.addLayout(actions, 8, 0, 1, 2)

        def save_entry():
            code = provider.currentData()
            model_ids = parse_models(models.text())
            url = base.text().strip().rstrip("/")
            secret = key.text().strip()
            if not legacy and (not model_ids or not valid_api_base(url) or not resolve_openai_compatible_api_key(secret, url)):
                error.setText(self._t("Enter API URL, key and model"))
                error.show()
                reveal_api_content(error)
                return
            if legacy and not secret:
                error.setText(self._t("Enter an API key"))
                error.show()
                return
            current = self.view.controller.config_service.load_env_vars()
            store = ConnectionStore.read(current)
            updates = {}
            if legacy:
                updates[entry.id] = secret
                if not models.isReadOnly():
                    store.legacy_models[entry.id] = model_ids
                if fallback.isChecked():
                    store.legacy_fallbacks.add(entry.id)
                else:
                    store.legacy_fallbacks.discard(entry.id)
            else:
                item = Connection(entry.id if entry else uuid4().hex, code, name.text().strip() or self._t(PROVIDERS[code][0]),
                                  url, model_ids, secret, fallback.isChecked(), supports_images=images.isChecked())
                if entry:
                    store.entries = [item if old.id == item.id else old for old in store.entries]
                else:
                    store.entries.append(item)
            if self.commit(store, updates):
                self.close_editor(restore_focus=False)
                self.add.setFocus()
                reveal_api_content(self.rows_host)

        save.clicked.connect(save_entry)
        self.editor_host.addWidget(editor)
        editor.show()
        reveal_api_content(editor)
        (key if entry else provider).setFocus()

    def test_connection(self, entry):
        from ui.main_page.env_management import _run_api_batch_test, _translation_pool_test_items

        _run_api_batch_test(self.view, _translation_pool_test_items(entry.candidates()))

    def delete_entry(self, entry):
        dialog = MessageBox(self._t("Delete API slot"), self._t("Remove this connection from the preset?"), self.window())
        dialog.yesButton.setText(self._t("Delete"))
        dialog.cancelButton.setText(self._t("Cancel"))
        if dialog.exec():
            store = ConnectionStore.read(self.view.controller.config_service.load_env_vars())
            store.entries = [old for old in store.entries if old.id != entry.id]
            if store.preferred == entry.id:
                store.preferred = ""
            self.close_editor(restore_focus=False)
            if self.commit(store):
                self.add.setFocus()
