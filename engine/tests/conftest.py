"""Shared pytest fixtures for PhotoLibrary engine tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photolibrary_engine.api import create_app
from photolibrary_engine.config import EngineRuntimeConfig


@pytest.fixture()
def session_token() -> str:
    return "test-session-token-32-bytes-secret"


@pytest.fixture()
def runtime_config(tmp_path: Path, session_token: str) -> EngineRuntimeConfig:
    return EngineRuntimeConfig(
        host="127.0.0.1",
        port=0,
        app_data_root=tmp_path / "AppData",
        session_token=session_token,
        heartbeat_interval_seconds=60.0,
    )


@pytest.fixture()
def auth_headers(session_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {session_token}"}


@pytest.fixture()
def client(runtime_config: EngineRuntimeConfig) -> Iterator[TestClient]:
    app = create_app(runtime_config)
    with TestClient(app) as test_client:
        yield test_client
