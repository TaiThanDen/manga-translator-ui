import _bootstrap  # noqa: F401

import hashlib
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import pytest

from manga_translator import mangat_embedding_install as install
from manga_translator import mangat_rag as rag


@pytest.fixture
def package(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    db_path = source / install.DATABASE_NAME
    with sqlite3.connect(db_path) as db:
        db.executescript("""
            CREATE TABLE vec_turns_vector_chunks00 (vectors BLOB);
            CREATE TABLE vec_turns_rowids (chunk_id INTEGER, chunk_offset INTEGER);
            CREATE TABLE vec_turn_map (vec_rowid INTEGER, turn_id INTEGER);
            CREATE TABLE dialogue_turns (turn_id INTEGER, text TEXT);
        """)
    archive = source / "database.zip"
    with ZipFile(archive, "w") as zipped:
        zipped.write(db_path, db_path.name)
    monkeypatch.setattr(install.shutil, "disk_usage", lambda _: SimpleNamespace(free=10_000_000_000))
    monkeypatch.setattr(install, "embedding_directory", lambda: tmp_path / "installed")
    monkeypatch.setattr(rag, "embedding_directory", install.embedding_directory)
    monkeypatch.setattr(install, "DATABASE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    return archive


def test_install_publishes_only_verified_files_and_reuses_them(package, monkeypatch, tmp_path):
    downloaded = []

    def download(url, path, report, cancelled, checksum=None):
        downloaded.append(url)
        source = package if url == install.DATABASE_URL else package.parent / path.name
        if not source.exists():
            source.write_bytes(b"mock model file")
        with source.open("rb") as data:
            install._copy(data, path, source.stat().st_size, report, cancelled, checksum)

    monkeypatch.setattr(install, "_download", download)
    monkeypatch.setattr(install, "MODEL_SHA256", hashlib.sha256(b"mock model file").hexdigest())
    monkeypatch.delenv("MANGAT_RAG_DB", raising=False)
    report = lambda phase, percent: None
    install.install_embedding(tmp_path / "missing", True, report, lambda: False)
    assert install.model_ready()
    assert rag.research_path() == install.embedding_directory() / install.DATABASE_NAME
    assert install.database_ready(rag.research_path())
    install.install_embedding(rag.research_path(), True, report, lambda: False)
    assert len(downloaded) == 1 + len(install.MODEL_FILES)


def test_cancel_removes_partial_files(package, monkeypatch, tmp_path):
    def download(url, path, report, cancelled, checksum):
        path.write_bytes(b"partial")
        raise install.InstallCancelled()

    monkeypatch.setattr(install, "_download", download)
    with pytest.raises(install.InstallCancelled):
        install.install_embedding(tmp_path / "missing", True, lambda *_: None, lambda: False)
    assert list(install.embedding_directory().iterdir()) == []


def test_local_retrieval_when_no_embedding_connection(package):
    with (
        patch.object(rag, "research_path", return_value=package.parent / install.DATABASE_NAME),
        patch.object(rag, "model_ready", return_value=True),
        patch.object(rag.EmbeddingConnection, "is_configured", return_value=False),
        patch.object(rag, "_embed_local", return_value=np.ones((1, 512))) as embed,
        patch.object(rag, "_rank_examples", return_value=[{"kind": "external_style_example"}]),
    ):
        assert rag.style_examples("fixture", ["Một câu tiếng Việt dài đủ để thử truy xuất."])
    embed.assert_called_once()


@pytest.fixture(scope="session")
def embedding_qt_application():
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_onboarding_downloads_only_after_consent(monkeypatch, embedding_qt_application):
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QWidget
    from desktop_qt_ui.core.config_models import AppSettings
    from ui.secondary_pages import first_run_setup as setup

    parent = QWidget()
    present = False
    downloads = []

    def install_assets(path, need_model, report, cancelled):
        nonlocal present
        downloads.append(need_model)
        report("database", 100)
        present = True

    monkeypatch.setattr(setup, "database_ready", lambda _: present)
    monkeypatch.setattr(setup, "model_ready", lambda: present)
    monkeypatch.setattr(setup, "install_embedding", install_assets)
    monkeypatch.setattr(rag.EmbeddingConnection, "is_configured", lambda self: False)
    dialog = setup.FirstRunSetup(parent, AppSettings(), lambda text, locale, **values: text.format(**values),
                                 [("en_US", "English")], "en_US", [("VIN", "Vietnamese")])
    dialog.show()
    dialog._show_step(4)
    assert dialog.embedding_card.isVisible()
    assert not downloads
    dialog.next.click()
    for _ in range(100):
        if dialog.embedding_thread is None:
            break
        QTest.qWait(10)
    assert dialog.embedding_thread is None
    assert downloads == [True]
    assert dialog.embedding_present and dialog.next.text() == "Continue"
    dialog.next.click()
    assert dialog.step == 5
    dialog.close()
    embedding_qt_application.processEvents()
