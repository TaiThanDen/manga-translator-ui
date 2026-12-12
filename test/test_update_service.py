import _bootstrap  # noqa: F401, I001
import builtins
import hashlib
import importlib.util
import io
import json
from threading import Event
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from desktop_qt_ui.core import git_update_helpers
from services import update_service
from services.update_service import UpdateInfo, compare_versions

ROOT = _bootstrap.ROOT


def _load_maintenance_launcher():
    path = ROOT / "packaging" / "launch.py"
    spec = importlib.util.spec_from_file_location("maintenance_launch_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


maintenance_launch = _load_maintenance_launcher()



def test_compare_versions_handles_v_prefix_and_missing_patch_parts():
    assert compare_versions("v2.2.11", "2.2.10") == 1
    assert compare_versions("2.2", "v2.2.0") == 0
    assert compare_versions("2.1.99", "2.2") == -1


def test_git_commands_use_no_window_creation_flags_and_disable_prompts(monkeypatch, tmp_path):
    captured = {}

    def fake_run(args, **kwargs):
        captured.update(kwargs)
        return git_update_helpers.subprocess.CompletedProcess(args, 0, "ok\n", "")

    monkeypatch.setattr(git_update_helpers.subprocess, "run", fake_run)
    monkeypatch.setattr(git_update_helpers, "_GIT_CREATION_FLAGS", 0x08000000)

    assert git_update_helpers.git_output(tmp_path, ["status"], executable="git") == "ok"
    assert captured["creationflags"] == 0x08000000
    assert captured["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert captured["env"]["GCM_INTERACTIVE"] == "Never"


def test_update_info_reports_only_newer_release_as_available():
    newer = UpdateInfo("2.2.10", "2.2.11", "https://example.test", "")
    same = UpdateInfo("2.2.10", "2.2.10", "https://example.test", "")
    unknown = UpdateInfo("unknown", "unknown", "https://example.test", "")
    assert newer.is_update_available
    assert not same.is_update_available
    assert not unknown.is_update_available


def test_fetch_latest_release_reads_distribution_release(monkeypatch):
    def fake_urlopen(request, *, timeout):
        assert request.full_url == (
            "https://api.github.com/repos/TaiThanDen/MangaT/releases/latest"
        )
        assert timeout == 10
        release = {"tag_name": "v2.2.10", "body": "MangaT release notes"}
        return io.BytesIO(json.dumps(release).encode())

    monkeypatch.setattr(update_service, "urlopen", fake_urlopen)

    info = update_service.fetch_latest_release("2.2.9")

    assert info.is_update_available
    assert info.release_notes == "MangaT release notes"
    assert info.release_url == (
        "https://github.com/TaiThanDen/MangaT/releases/tag/v2.2.10"
    )


@pytest.mark.parametrize("platform,name", list(update_service.INSTALLER_NAMES.items()))
def test_release_installer_requires_expected_asset_and_digest(platform, name):
    url = f"{update_service.REPOSITORY_URL}/releases/download/v3.0.9/{name}"
    asset = dict(name=name, browser_download_url=url, size=20, digest="sha256:" + "a" * 64, state="uploaded")

    assert update_service._release_installer([asset], "v3.0.9", platform) == (
        update_service.ReleaseInstaller(name, url, 20, "a" * 64)
    )
    for invalid in (
        {**asset, "browser_download_url": "https://example.test/installer"},
        {**asset, "digest": None},
        {**asset, "state": "new"},
    ):
        assert update_service._release_installer([invalid], "v3.0.9", platform) is None


@pytest.mark.parametrize("body,expected", [(b"installer", True), (b"different", False), (b"installer-extra", False), (b"short", False)])
def test_download_reports_progress_and_verifies_the_asset(monkeypatch, tmp_path, body, expected):
    data = b"installer"
    asset = update_service.ReleaseInstaller(
        "installer", "https://github.com/example", len(data), hashlib.sha256(data).hexdigest(),
    )
    monkeypatch.setattr(update_service, "build_opener", lambda *_: SimpleNamespace(open=lambda *_, **__: io.BytesIO(body)))
    path = tmp_path / asset.name
    progress = []
    if expected:
        assert update_service.download_installer(asset, path, progress.append, Event())
        assert path.read_bytes() == data
        assert progress[-1] == 100
    else:
        with pytest.raises(OSError, match="SHA-256"):
            update_service.download_installer(asset, path, progress.append, Event())


@pytest.mark.parametrize("accepted", [False, True])
def test_installer_waits_for_the_window_to_accept_shutdown(monkeypatch, tmp_path, accepted):
    events = []
    marker = tmp_path / "ready"
    asset = update_service.ReleaseInstaller("installer", "https://github.com/example", 20, "a" * 64)
    info = UpdateInfo("3.0.8", "3.0.9", "", "", asset)
    process = SimpleNamespace(poll=lambda: None, terminate=lambda: events.append("stopped"), wait=lambda **_: None)
    monkeypatch.setattr(update_service.sys, "platform", "linux")
    monkeypatch.setattr(update_service, "installed_update_command", lambda: (tmp_path / "helper",))
    monkeypatch.setattr(update_service.subprocess, "Popen", lambda *_, **__: process)

    def close():
        assert marker.read_bytes() == b""
        return accepted

    assert update_service.install_after_close(SimpleNamespace(close=close), tmp_path / asset.name, info) is accepted
    assert (marker.read_bytes(), events) == ((b"1", []) if accepted else (b"", ["stopped"]))


@pytest.mark.parametrize("flag", ["draft", "prerelease"])
def test_unpublished_or_prerelease_build_does_not_offer_update(monkeypatch, flag):
    release = {"tag_name": "v99.0", flag: True}
    monkeypatch.setattr(
        update_service, "urlopen",
        lambda *_args, **_kwargs: io.BytesIO(json.dumps(release).encode()),
    )

    assert not update_service.fetch_latest_release("2.2.9").is_update_available


def test_missing_release_does_not_offer_update_but_other_http_errors_surface(monkeypatch):
    status = 404

    def fake_urlopen(request, *, timeout):
        raise HTTPError(request.full_url, status, "HTTP error", {}, None)

    monkeypatch.setattr(update_service, "urlopen", fake_urlopen)

    info = update_service.fetch_latest_release("2.2.9")
    assert info.latest_version == ""
    assert not info.is_update_available

    status = 503
    with pytest.raises(HTTPError):
        update_service.fetch_latest_release("2.2.9")


def test_automatic_full_update_skips_confirmation(monkeypatch):
    dependency_updates = []
    monkeypatch.setattr(
        maintenance_launch,
        "check_all_updates",
        lambda: (False, True, None, None, None, ["example-package"]),
    )
    monkeypatch.setattr(
        maintenance_launch,
        "update_runtime_dependencies",
        lambda args, req_file, missing: dependency_updates.append(missing) or True,
    )
    monkeypatch.setattr(
        builtins,
        "input",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("automatic update prompted for confirmation")
        ),
    )

    args = type("Args", (), {"requirements": "auto"})()
    assert maintenance_launch.run_full_update(args, automatic=True)
    assert dependency_updates == [["example-package"]]


def test_restart_desktop_ui_uses_current_maintenance_interpreter(monkeypatch):
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(maintenance_launch.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(maintenance_launch.sys, "platform", "win32")
    monkeypatch.setattr(maintenance_launch.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(maintenance_launch.subprocess, "DETACHED_PROCESS", 0x8, raising=False)

    assert maintenance_launch.restart_desktop_ui()
    assert captured["args"] == [
        maintenance_launch.sys.executable,
        str(maintenance_launch.PATH_ROOT / "desktop_qt_ui" / "main.py"),
    ]
    assert captured["kwargs"]["cwd"] == maintenance_launch.PATH_ROOT
    assert captured["kwargs"]["creationflags"] & maintenance_launch.subprocess.DETACHED_PROCESS


def test_automatic_maintenance_restarts_after_update(monkeypatch):
    events = []
    monkeypatch.setattr(maintenance_launch, "init_language", lambda: None)
    monkeypatch.setattr(
        maintenance_launch,
        "run_full_update",
        lambda _args, automatic=False: events.append(("update", automatic)) or True,
    )
    monkeypatch.setattr(
        maintenance_launch,
        "restart_desktop_ui",
        lambda: events.append(("restart", True)) or True,
    )

    maintenance_launch.maintenance_menu(automatic=True)

    assert events == [("update", True), ("restart", True)]
