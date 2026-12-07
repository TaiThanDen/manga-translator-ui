import _bootstrap  # noqa: F401

import asyncio
import logging
from types import SimpleNamespace

import pytest

from manga_translator.api_connections import CONNECTIONS_ENV, PROVIDERS, Connection, ConnectionStore
from manga_translator.api_key_rotation import get_api_status, run_with_api_candidates
from manga_translator.runtime_api_resolver import resolve_runtime_api_config
from manga_translator.translators.common import OpenAIChatHTTPError, _raise_openai_payload_error


def test_preferred_connection_rotates_model_then_explicit_fallback(monkeypatch):
    env = {
        "OPENAI_API_KEY": "legacy-openai-fixture", "OPENAI_MODEL": "legacy-primary",
        "OCR_GEMINI_API_KEY": "ocr-only-fixture", "OCR_GEMINI_MODEL": "ocr-fixture",
    }
    primary = Connection("primary", "respan", "My gateway", PROVIDERS["respan"][1],
                         ("first", "second"), "gateway-fixture")
    disabled = Connection("disabled", "claude", "Claude", PROVIDERS["claude"][1],
                          ("unused",), "claude-fixture")
    store = ConnectionStore([primary, disabled], "primary", {"OPENAI_API_KEY", "OCR_GEMINI_API_KEY"})
    env[CONNECTIONS_ENV] = store.serialize()
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MANGA_TRANSLATOR_WEB_SERVER", raising=False)
    options = dict(
        feature="translator", provider="openai", api_key_env="OPENAI_API_KEY",
        api_base_env="OPENAI_API_BASE", model_env="OPENAI_MODEL", fallback_api_key_env=None,
        fallback_api_base_env=None, fallback_model_env=None, default_api_base=PROVIDERS["openai"][1],
        default_model="gpt-4o",
    )
    assert len(ConnectionStore.read(env).all_connections(env)) == 4
    settings = resolve_runtime_api_config(None, **options)
    assert [item.model_name for item in settings.candidates] == ["first", "second", "legacy-primary"]
    requests = []

    async def request(endpoint):
        requests.append((endpoint.provider, endpoint.model_name))
        if endpoint.provider == "respan":
            error = RuntimeError("rate limit")
            error.status_code = 429
            error.response = SimpleNamespace(headers={"Retry-After": "81"})
            raise error
        return "translated"

    result = asyncio.run(run_with_api_candidates(
        endpoints=settings.candidates, strategy=settings.strategy, operation=request,
        provider_name="fixture", operation_name="translate", logger=logging.getLogger(__name__), retry_attempts=-1,
    ))
    assert result == "translated"
    assert requests == [("respan", "first"), ("respan", "second"), ("openai", "legacy-primary")]
    assert get_api_status(settings.candidates[0])["state"] == "cooldown"
    assert get_api_status(settings.candidates[-1])["state"] == "available"
    monkeypatch.setenv("MANGA_TRANSLATOR_WEB_SERVER", "true")
    assert resolve_runtime_api_config(None, **options).model_name == "legacy-primary"


def test_unpinned_saved_connection_routes_both_desktop_translators(monkeypatch):
    from manga_translator.config import Config, Translator
    from manga_translator.translators import OpenAIHighQualityTranslator, get_configured_translator

    saved = Connection("saved", "gemini", "Saved Gemini", PROVIDERS["gemini"][1],
                       ("gemini-fixture",), "fixture-key", fallback=True)
    env = {CONNECTIONS_ENV: ConnectionStore([saved]).serialize()}
    monkeypatch.setenv(CONNECTIONS_ENV, env[CONNECTIONS_ENV])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("MANGA_TRANSLATOR_WEB_SERVER", raising=False)

    config = Config()
    adapter = get_configured_translator(Translator.gemini_hq, config)
    assert isinstance(adapter, OpenAIHighQualityTranslator)
    candidates = ConnectionStore.read(env).candidates(env)
    assert [(item.provider, item.model_name) for item in candidates] == [("gemini", "gemini-fixture")]

    env[CONNECTIONS_ENV] = ConnectionStore([saved], use_selected_engine=True).serialize()
    assert ConnectionStore.read(env).candidates(env) == ()


def test_saved_legacy_preference_moves_with_the_key():
    store = ConnectionStore([], "GEMINI_API_KEY", {"OPENAI_API_KEY"}, {"GEMINI_API_KEY": ("a", "b")})
    store.remap_legacy_slots({"GEMINI_API_KEY": "GEMINI_API_KEY_2", "GEMINI_API_KEY_2": "GEMINI_API_KEY"})
    assert store.preferred == "GEMINI_API_KEY_2"
    assert store.legacy_models == {"GEMINI_API_KEY_2": ("a", "b")}
    store.remap_legacy_slots({"GEMINI_API_KEY_2": None})
    assert not store.preferred and not store.legacy_models


def test_gateway_quota_error_inside_successful_http_response():
    response = SimpleNamespace(status_code=200, headers={"Retry-After": "42"})
    with pytest.raises(OpenAIChatHTTPError) as failure:
        _raise_openai_payload_error(response, {"error": {"code": 429, "message": "limit for fixture-key"}}, "fixture-key")
    assert failure.value.status_code == 429
    assert failure.value.response.headers["Retry-After"] == "42"
    assert "fixture-key" not in str(failure.value)
