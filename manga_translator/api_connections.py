"""Desktop translation connections stored with the active API preset."""

import json
import os
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from .api_key_rotation import APIEndpoint, make_endpoint_status_key
from .utils.openai_compat import resolve_openai_compatible_api_key

CONNECTIONS_ENV = "MANGAT_API_CONNECTIONS"
PROVIDERS = {
    "openai": ("OpenAI", "https://api.openai.com/v1", "gpt-4o"),
    "gemini": ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
    "claude": ("Claude", "https://api.anthropic.com/v1", ""),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", ""),
    "deepseek": ("DeepSeek", "https://api.deepseek.com", ""),
    "respan": ("Respan", "https://gateway.respan.ai/v1", ""),
    "kimi": ("Kimi", "https://api.moonshot.ai/v1", ""),
    "qwen": ("Qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", ""),
    "custom": ("Custom", "", ""),
}
LEGACY_PROVIDERS = {
    "OPENAI": "openai", "GEMINI": "gemini", "ANTHROPIC": "claude", "CLAUDE": "claude",
    "OPENROUTER": "openrouter", "DEEPSEEK": "deepseek", "RESPAN": "respan",
    "MOONSHOT": "kimi", "KIMI": "kimi", "DASHSCOPE": "qwen", "QWEN": "qwen",
    "CUSTOM_OPENAI": "custom", "GROQ": "custom", "DEEPL": "deepl", "CAIYUN": "caiyun",
}
LEGACY_KEY = re.compile(r"(?:(OCR|COLOR|RENDER)_)?([A-Z_]+)_(API_KEY|AUTH_KEY|TOKEN)(?:_([1-9][0-9]*))?$")


@dataclass(frozen=True)
class Connection:
    id: str
    provider: str
    name: str
    base_url: str
    models: tuple[str, ...]
    api_key: str = field(default="", repr=False)
    fallback: bool = False
    scope: str = "translation"
    supports_images: bool = False

    @property
    def provider_name(self):
        return PROVIDERS.get(self.provider, (self.provider,))[0]

    def candidates(self):
        if self.scope != "translation" or not self.models or not valid_api_base(self.base_url):
            return ()
        key = resolve_openai_compatible_api_key(self.api_key, self.base_url)
        if not key:
            return ()
        return tuple(
            APIEndpoint(
                "translator", self.provider, 1, key, self.base_url, model,
                make_endpoint_status_key("translator", self.provider, 1, self.base_url, model, key),
                f"{self.provider_name} · {model}",
                supports_images=self.supports_images,
            )
            for model in self.models
        )


def valid_api_base(value):
    try:
        url = urlsplit(value)
        return bool(url.hostname and url.scheme in ("https", "http") and not (
            url.username or url.password or url.query or url.fragment
        ) and url.port != 0)
    except ValueError:
        return False


def parse_models(value):
    return tuple(dict.fromkeys(item.strip() for item in re.split(r"[,\n]", value) if item.strip()))


@dataclass
class ConnectionStore:
    entries: list[Connection] = field(default_factory=list)
    preferred: str = ""
    legacy_fallbacks: set[str] = field(default_factory=set)
    legacy_models: dict[str, tuple[str, ...]] = field(default_factory=dict)
    use_selected_engine: bool = False

    @classmethod
    def read(cls, env):
        try:
            raw = json.loads(env.get(CONNECTIONS_ENV) or "{}")
            entries = []
            for value in raw.get("entries", []):
                if value.get("provider") not in PROVIDERS:
                    continue
                entries.append(Connection(
                    id=str(value["id"]), provider=value["provider"], name=str(value["name"]),
                    base_url=str(value["base_url"]).rstrip("/"), models=tuple(map(str, value["models"])),
                    api_key=str(value.get("api_key") or ""), fallback=value.get("fallback") is True,
                    supports_images=value.get("supports_images") is True,
                ))
            return cls(
                entries, str(raw.get("preferred") or ""), set(raw.get("legacy_fallbacks", [])),
                {key: tuple(models) for key, models in raw.get("legacy_models", {}).items()},
                raw.get("use_selected_engine") is True,
            )
        except (TypeError, ValueError, KeyError, AttributeError):
            return cls()

    def serialize(self):
        return json.dumps({
            "entries": [asdict(entry) for entry in self.entries], "preferred": self.preferred,
            "legacy_fallbacks": sorted(self.legacy_fallbacks),
            "legacy_models": self.legacy_models,
            "use_selected_engine": self.use_selected_engine,
        }, ensure_ascii=False, separators=(",", ":"))

    def remap_legacy_slots(self, mapping):
        self.preferred = mapping.get(self.preferred, self.preferred) or ""
        self.legacy_fallbacks = {
            new_key for key in self.legacy_fallbacks if (new_key := mapping.get(key, key))
        }
        self.legacy_models = {
            new_key: models for key, models in self.legacy_models.items() if (new_key := mapping.get(key, key))
        }

    def all_connections(self, env):
        legacy = []
        for key_name in sorted(env):
            matched = LEGACY_KEY.fullmatch(key_name)
            key_value = str(env[key_name] or "").strip() if matched else ""
            if not key_value:
                continue
            scope, prefix, _, index = matched.groups()
            provider = LEGACY_PROVIDERS.get(prefix)
            if provider is None:
                continue
            env_prefix = f"{scope}_{prefix}" if scope else prefix
            suffix = f"_{index}" if index else ""
            name, default_base, default_model = PROVIDERS.get(provider, (prefix.title(), "", ""))
            if prefix in ("GROQ", "CUSTOM_OPENAI"):
                name = "Groq" if prefix == "GROQ" else "Custom OpenAI"
                default_base = "https://api.groq.com/openai/v1" if prefix == "GROQ" else "https://api.openai.com/v1"
            base = str(env.get(f"{env_prefix}_API_BASE{suffix}") or default_base).rstrip("/")
            if provider == "gemini" and base in ("https://generativelanguage.googleapis.com", "https://generativelanguage.googleapis.com/v1beta"):
                base = default_base
            if provider == "gemini" and base != default_base:
                scope = scope or "NATIVE"
            model = str(env.get(f"{env_prefix}_MODEL{suffix}") or default_model)
            legacy.append(Connection(
                key_name, provider, f"{name} #{index or 1}", base,
                self.legacy_models.get(key_name) or parse_models(model), key_value,
                key_name in self.legacy_fallbacks, scope or "translation",
                supports_images=provider in {"openai", "gemini"},
            ))
        entries = self.entries + legacy
        return sorted(entries, key=lambda entry: entry.id != self.preferred)

    def translation_route(self, env):
        if self.use_selected_engine:
            return ()
        connections = [entry for entry in self.all_connections(env) if entry.candidates()]
        primary = next((entry for entry in connections if entry.id == self.preferred), None)
        if primary is None:
            # Explicitly saved connections take precedence over the engine's legacy environment fields.
            saved_ids = {entry.id for entry in self.entries}
            primary = next((entry for entry in connections if entry.id in saved_ids and not entry.fallback), None)
            if primary is None:
                primary = next((entry for entry in connections if entry.id in saved_ids or entry.fallback), None)
        if primary is None:
            return ()
        return (primary, *(entry for entry in connections if entry.id != primary.id and entry.fallback))

    def candidates(self, env):
        candidates = {}
        for entry in self.translation_route(env):
            for endpoint in entry.candidates():
                signature = (endpoint.api_key, endpoint.base_url, endpoint.model_name)
                candidates.setdefault(signature, endpoint)
        return tuple(candidates.values())


def desktop_translation_candidates(config=None):
    if os.getenv("MANGA_TRANSLATOR_WEB_SERVER", "false").lower() == "true":
        return ()
    if not getattr(config, "_allow_server_api_keys", True) or getattr(config, "_runtime_api_overrides", None):
        return ()
    translator = getattr(config, "translator", config)
    if any(getattr(translator, key, None) for key in ("user_api_key", "user_api_base", "user_api_model", "translator_chain", "selective_translation")):
        return ()
    env = dict(os.environ)
    return ConnectionStore.read(env).candidates(env)


def uses_desktop_connections(config=None):
    return bool(os.getenv(CONNECTIONS_ENV) and desktop_translation_candidates(config))
