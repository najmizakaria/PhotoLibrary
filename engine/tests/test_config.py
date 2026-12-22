"""Tests for runtime config, directory isolation, and loopback safety."""

from __future__ import annotations

from pathlib import Path

import pytest

from photolibrary_engine.__main__ import _bind_loopback_socket
from photolibrary_engine.config import EngineRuntimeConfig, SettingsStore


def test_app_data_directories_created_without_touching_originals(tmp_path: Path) -> None:
    originals = tmp_path / "Originals"
    config = EngineRuntimeConfig(app_data_root=tmp_path / "AppData")
    config.ensure_app_data_directories()

    assert config.database_dir.is_dir()
    assert config.backups_dir.is_dir()
    assert config.thumbnails_dir.is_dir()
    assert config.video_previews_dir.is_dir()
    assert config.models_dir.is_dir()
    assert config.vectors_dir.is_dir()
    assert config.biometrics_dir.is_dir()
    assert config.geo_data_dir.is_dir()
    assert config.logs_dir.is_dir()
    assert not originals.exists()


def test_settings_store_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    initial = store.load()
    assert initial.resource_profile == "balanced"
    assert (tmp_path / "settings.json").is_file()

    updated = initial.model_copy(update={"biometrics_enabled": False, "resource_profile": "turbo"})
    store.save(updated)
    reloaded = store.load()
    assert reloaded.biometrics_enabled is False
    assert reloaded.resource_profile == "turbo"


def test_bind_loopback_rejects_non_loopback_host() -> None:
    with pytest.raises(ValueError, match="Refusing non-loopback"):
        _bind_loopback_socket("0.0.0.0", 0)

    sock, port = _bind_loopback_socket("127.0.0.1", 0)
    try:
        assert port > 0
    finally:
        sock.close()
