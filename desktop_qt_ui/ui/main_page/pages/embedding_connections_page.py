"""Configure the connection that produces query vectors for the Reader."""

from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout
from qfluentwidgets import BodyLabel, LineEdit, PasswordLineEdit, PushButton

from manga_translator.mangat_rag import (
    EMBEDDING_ACCOUNT_ENV, EMBEDDING_ENV_KEYS, EMBEDDING_PROVIDER_ENV, EMBEDDING_PROVIDERS, QWEN_MODEL,
    EmbeddingConnection, embedding_endpoint_env_keys,
)
from ui.main_page.pages.env_page import ApiActionButton
from ui.widgets.wheel_filter import NoWheelComboBox


class EmbeddingConnectionsPage(QFrame):
    def __init__(self, view):
        super().__init__(objectName="apiPanel")
        self.view = view
        self.editing_provider = None
        env = view.controller.config_service.load_env_vars()
        self.draft = {key: env[key] for key in EMBEDDING_ENV_KEYS if key in env}
        form = QGridLayout(self)
        form.setContentsMargins(14, 12, 14, 12)
        form.setColumnStretch(1, 1)

        self.provider = NoWheelComboBox()
        for code, spec in EMBEDDING_PROVIDERS.items():
            self.provider.addItem(spec.label, code)
        self.account = LineEdit()
        self.token = PasswordLineEdit()
        self.api_base = LineEdit()
        self.api_key = PasswordLineEdit()
        self.fields = (self.provider, self.account, self.token, self.api_base, self.api_key)
        self.labels = []
        for row, (label, control) in enumerate(zip(
            ("Provider", "Cloudflare Account ID", "API Key", "API URL", "API Key"), self.fields,
        )):
            caption = BodyLabel()
            caption.setBuddy(control)
            form.addWidget(caption, row, 0)
            form.addWidget(control, row, 1)
            self.labels.append((label, caption, control))

        self.hint = BodyLabel()
        self.hint.setWordWrap(True)
        form.addWidget(self.hint, 5, 0, 1, 2)
        self.status = BodyLabel()
        self.status.setWordWrap(True)
        form.addWidget(self.status, 6, 0, 1, 2)
        actions = QHBoxLayout()
        actions.addStretch()
        self.test_button = PushButton()
        self.save_button = ApiActionButton("")
        actions.addWidget(self.test_button)
        actions.addWidget(self.save_button)
        form.addLayout(actions, 7, 0, 1, 2)

        self.save_button.clicked.connect(self.save)
        self.test_button.clicked.connect(self.test)
        self.refresh_texts()
        connection = EmbeddingConnection.from_env(self.draft)
        self.provider.setCurrentIndex(max(0, self.provider.findData(connection.provider)))
        self.update_provider()
        self.provider.currentIndexChanged.connect(self.update_provider)

    def refresh_texts(self):
        tr = self.view._t
        for index, spec in enumerate(EMBEDDING_PROVIDERS.values()):
            self.provider.setItemText(index, tr(spec.label))
        for label, caption, control in self.labels:
            caption.setText(tr(label))
            control.setAccessibleName(caption.text())
        self.hint.setText(tr("Embedding connection help", model=QWEN_MODEL))
        self.test_button.setText(tr("Test embedding connection"))
        self.save_button.setText(tr("Save"))

    def update_provider(self):
        if self.editing_provider is not None:
            self.draft.update(self.values())
        self.editing_provider = self.provider.currentData()
        self.draft[EMBEDDING_PROVIDER_ENV] = self.editing_provider
        connection = EmbeddingConnection.from_env(self.draft)
        spec = EMBEDDING_PROVIDERS[self.editing_provider]
        self.account.setText(connection.account)
        self.token.setText(connection.token)
        self.api_base.setText(connection.api_base)
        self.api_base.setPlaceholderText(spec.default_base or "https://provider.example/v1")
        self.api_key.setText(connection.api_key)
        self.token.setPasswordVisible(False)
        self.api_key.setPasswordVisible(False)
        cloudflare = self.editing_provider == "cloudflare"
        for index, (_, label, widget) in enumerate(self.labels[1:]):
            show = cloudflare == (index < 2)
            label.setVisible(show)
            widget.setVisible(show)
        self.status.clear()

    def values(self):
        provider = self.editing_provider
        values = {EMBEDDING_PROVIDER_ENV: provider}
        if provider == "cloudflare":
            values[EMBEDDING_ACCOUNT_ENV] = self.account.text().strip()
            values["CLOUDFLARE_API_TOKEN"] = self.token.text().strip()
        else:
            base_key, api_key = embedding_endpoint_env_keys(provider)
            values[base_key] = self.api_base.text().strip()
            values[api_key] = self.api_key.text().strip()
        return values

    def save(self):
        values = self.values()
        connection = EmbeddingConnection.from_env(values)
        has_input = (connection.token if connection.provider == "cloudflare"
                     else connection.api_base or connection.api_key)
        if has_input and not connection.is_configured():
            self.status.setText(self.view._t("Check embedding connection settings"))
            return
        saved = self.view.controller.config_service.save_env_vars(values)
        self.status.setText(self.view._t("Embedding connection saved" if saved else "Could not save API connection"))

    def test(self):
        from ui.main_page.env_management import _run_api_batch_test

        connection = EmbeddingConnection.from_env(self.values())
        if not connection.is_configured():
            self.status.setText(self.view._t("Check embedding connection settings"))
            return
        self.status.clear()
        _run_api_batch_test(self.view, [{
            "test_target": "embedding", "label": EMBEDDING_PROVIDERS[connection.provider].label,
            "embedding_connection": connection,
        }])
