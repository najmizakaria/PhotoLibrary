"""End-to-end subprocess handshake test for the local sidecar CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx

from photolibrary_engine.__main__ import READY_PREFIX
from photolibrary_engine.db import CURRENT_SCHEMA_VERSION


def test_sidecar_cli_handshake_health_and_graceful_shutdown(tmp_path: Path) -> None:
    token = "e2e-sidecar-handshake-secret-token"
    app_data_dir = tmp_path / "AppData"

    env = os.environ.copy()
    env["PHOTOLIBRARY_SESSION_TOKEN"] = token

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "photolibrary_engine",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--app-data-dir",
            str(app_data_dir),
            "--heartbeat-interval",
            "60",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().strip()
        assert ready_line.startswith(READY_PREFIX), f"Unexpected startup output: {ready_line!r}"
        handshake = json.loads(ready_line[len(READY_PREFIX) :])

        host = handshake["host"]
        port = handshake["port"]
        assert host == "127.0.0.1"
        assert isinstance(port, int) and port > 0

        base_url = f"http://{host}:{port}"
        headers = {"Authorization": f"Bearer {token}"}

        # Unauthenticated request must fail
        unauth = httpx.get(f"{base_url}/api/v1/health", timeout=5.0)
        assert unauth.status_code == 401

        # Authenticated health check succeeds
        health = httpx.get(f"{base_url}/api/v1/health", headers=headers, timeout=5.0)
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Desktop bootstrap URL authenticates a browser client via HttpOnly cookie
        bootstrap_url = handshake["bootstrap_url"]
        assert bootstrap_url.startswith(f"{base_url}/auth/bootstrap?code=")
        with httpx.Client(follow_redirects=True, timeout=5.0) as browser_client:
            landing = browser_client.get(bootstrap_url)
            if handshake.get("web_ui_ready"):
                assert landing.status_code == 200
                assert "PhotoLibrary" in landing.text
            status_resp = browser_client.get(f"{base_url}/api/v1/status")
            assert status_resp.status_code == 200
            assert status_resp.json()["catalog"]["schema_version"] == CURRENT_SCHEMA_VERSION

        # Graceful authenticated shutdown exits cleanly
        shutdown = httpx.post(f"{base_url}/api/v1/system/shutdown", headers=headers, timeout=5.0)
        assert shutdown.status_code == 200
        assert shutdown.json()["status"] == "shutting_down"

        exit_code = proc.wait(timeout=10.0)
        assert exit_code == 0
        assert (app_data_dir / "Database" / "photolibrary.db").is_file()
        assert (app_data_dir / "Logs" / "engine.log").is_file()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
