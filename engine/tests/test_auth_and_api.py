"""Tests for loopback bearer authentication, REST endpoints, and WebSocket events."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from photolibrary_engine.db import CURRENT_SCHEMA_VERSION


def test_http_routes_reject_missing_or_wrong_bearer_token(client: TestClient) -> None:
    assert client.get("/api/v1/health").status_code == 401
    assert (
        client.get("/api/v1/health", headers={"Authorization": "Bearer wrong-token"}).status_code
        == 401
    )
    assert client.get("/api/v1/status").status_code == 401
    assert client.get("/api/v1/settings").status_code == 401


def test_health_and_status_endpoints(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    health_resp = client.get("/api/v1/health", headers=auth_headers)
    assert health_resp.status_code == 200
    health = health_resp.json()
    assert health["status"] == "ok"
    assert health["schema_version"] == CURRENT_SCHEMA_VERSION
    assert health["journal_mode"].lower() == "wal"

    status_resp = client.get("/api/v1/status", headers=auth_headers)
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["catalog"]["sources_count"] == 0
    assert status_data["settings"]["resource_profile"] == "balanced"


def test_settings_patch_persists_and_adjusts_profile_threads(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    patch_resp = client.patch(
        "/api/v1/settings",
        headers=auth_headers,
        json={"resource_profile": "quiet", "pause_on_battery": False},
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["resource_profile"] == "quiet"
    assert updated["pause_on_battery"] is False
    assert updated["max_worker_threads"] <= 2

    get_resp = client.get("/api/v1/settings", headers=auth_headers)
    assert get_resp.status_code == 200
    assert get_resp.json() == updated


def test_sources_registration_and_offline_detection(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    online_dir = tmp_path / "Originals" / "Device1"
    online_dir.mkdir(parents=True)

    # Online managed source
    resp1 = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={
            "name": "Device1",
            "source_type": "managed",
            "root_path": str(online_dir),
        },
    )
    assert resp1.status_code == 201
    source1 = resp1.json()
    assert source1["status"] == "online"

    # Disconnected external source
    offline_dir = tmp_path / "MissingDrive" / "Drive3"
    resp2 = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={
            "name": "Drive3",
            "source_type": "external",
            "root_path": str(offline_dir),
            "volume_guid": r"\\?\Volume{aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee}\\",
        },
    )
    assert resp2.status_code == 201
    assert resp2.json()["status"] == "offline"

    # Duplicate source name rejected cleanly
    dup_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(online_dir)},
    )
    assert dup_resp.status_code == 409

    # Listing returns both sources
    list_resp = client.get("/api/v1/sources", headers=auth_headers)
    assert list_resp.status_code == 200
    assert [s["name"] for s in list_resp.json()] == ["Device1", "Drive3"]

    # Deleting source unregisters without deleting the folder on disk
    del_resp = client.delete(f"/api/v1/sources/{source1['id']}", headers=auth_headers)
    assert del_resp.status_code == 204
    assert online_dir.exists()


def test_duplicate_folder_guard_and_force_unregister_preserves_originals(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    from PIL import Image

    from photolibrary_engine.scanner.sync import SyncEngine

    folder = tmp_path / "Originals" / "uwu"
    folder.mkdir(parents=True)
    photo = folder / "IMG_001.jpg"
    Image.new("RGB", (320, 240), color=(90, 140, 210)).save(photo, format="JPEG")
    original_bytes = photo.read_bytes()

    resp1 = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "uwu", "source_type": "managed", "root_path": str(folder)},
    )
    assert resp1.status_code == 201
    source_id = resp1.json()["id"]

    # Registering the exact same folder under a different name must be blocked cleanly
    dup_path = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Imposter", "source_type": "managed", "root_path": str(folder)},
    )
    assert dup_path.status_code == 409
    assert "uwu" in dup_path.json()["detail"]

    # Sync so the source has indexed media + cached thumbnails
    SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    ).sync_sources(source_id=source_id)
    assert client.get("/api/v1/media", headers=auth_headers).json()["total"] == 1
    assert len(list(client.app.state.config.thumbnails_dir.rglob("*.webp"))) >= 1

    # Unconfirmed DELETE stays blocked with 409
    blocked = client.delete(f"/api/v1/sources/{source_id}", headers=auth_headers)
    assert blocked.status_code == 409

    # Confirmed force=true removes catalog, FTS, and cached thumbs while preserving originals
    forced = client.delete(f"/api/v1/sources/{source_id}?force=true", headers=auth_headers)
    assert forced.status_code == 204
    assert client.get("/api/v1/sources", headers=auth_headers).json() == []
    assert client.get("/api/v1/media", headers=auth_headers).json()["total"] == 0
    assert list(client.app.state.config.thumbnails_dir.rglob("*.webp")) == []
    with client.app.state.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM media_fts;").fetchone()[0] == 0

    # Original file on disk must remain 100% untouched byte-for-byte
    assert photo.is_file()
    assert photo.read_bytes() == original_bytes


def test_websocket_auth_and_ping_pong(
    client: TestClient,
    session_token: str,
) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/events?token=invalid"):
            pass

    with client.websocket_connect(f"/api/v1/events?token={session_token}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "engine.connected"
        assert hello["payload"]["schema_version"] == CURRENT_SCHEMA_VERSION

        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "pong"


def test_desktop_cookie_bootstrap_is_single_use_and_authenticates_api_and_ws(
    tmp_path: Path,
) -> None:
    from photolibrary_engine.api import create_app
    from photolibrary_engine.config import EngineRuntimeConfig

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>PhotoLibrary UI</body></html>", "utf-8")

    cfg = EngineRuntimeConfig(
        app_data_root=tmp_path / "AppData",
        web_dist_dir=dist_dir,
        session_token="cookie-session-secret",
        bootstrap_code="one-time-code-xyz",
        heartbeat_interval_seconds=60.0,
    )
    app = create_app(cfg)

    with TestClient(app) as tc:
        # Wrong bootstrap code rejected
        bad = tc.get("/auth/bootstrap?code=wrong", follow_redirects=False)
        assert bad.status_code == 401

        # Valid one-time bootstrap sets HttpOnly cookie and redirects to /
        ok = tc.get("/auth/bootstrap?code=one-time-code-xyz", follow_redirects=False)
        assert ok.status_code == 303
        assert ok.headers["location"] == "/"
        assert "photolibrary_session" in tc.cookies

        # SPA root renders index.html
        spa = tc.get("/")
        assert spa.status_code == 200
        assert "PhotoLibrary UI" in spa.text

        # Cookie authenticates API and WebSocket without Bearer header
        health = tc.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        with tc.websocket_connect("/api/v1/events") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "engine.connected"

        # Another unauthenticated browser client cannot reuse the consumed bootstrap code
        tc.cookies.clear()
        reused = tc.get("/auth/bootstrap?code=one-time-code-xyz", follow_redirects=False)
        assert reused.status_code == 401
