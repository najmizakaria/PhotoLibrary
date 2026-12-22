"""Sidecar CLI entrypoint for launching the PhotoLibrary local engine."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

import uvicorn

from . import __version__
from .api import create_app
from .config import EngineRuntimeConfig, default_app_data_root

READY_PREFIX = "PHOTOLIBRARY_READY "


def _detect_default_web_dist() -> Path | None:
    """Locate compiled React desktop assets (`web/dist`) relative to the repo or cwd."""
    candidates = [
        Path(__file__).resolve().parents[2].parent / "web" / "dist",
        Path.cwd() / "web" / "dist",
        Path.cwd().parent / "web" / "dist",
    ]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="photolibrary-engine",
        description="Run the local loopback PhotoLibrary processing engine.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback bind address (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Port to bind (0 selects a free ephemeral loopback port).",
    )
    parser.add_argument(
        "--app-data-dir",
        type=Path,
        default=None,
        help="Directory for Database, Cache, AI_Data, and Logs.",
    )
    parser.add_argument(
        "--web-dist-dir",
        type=Path,
        default=None,
        help="Compiled web UI bundle directory (defaults to auto-detected web/dist).",
    )
    parser.add_argument(
        "--dev-origin",
        action="append",
        default=[],
        help="Optional local dev server origin for CORS during frontend HMR.",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=5.0,
        help="WebSocket heartbeat interval in seconds.",
    )
    return parser.parse_args(argv)


def _bind_loopback_socket(host: str, port: int) -> tuple[socket.socket, int]:
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError(
            f"Refusing non-loopback bind address '{host}'. "
            "PhotoLibrary engine is strictly local-only."
        )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    bound_port = int(sock.getsockname()[1])
    sock.listen(128)
    return sock, bound_port


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    sock, bound_port = _bind_loopback_socket(args.host, args.port)

    web_dist_dir = (
        args.web_dist_dir.expanduser().resolve()
        if args.web_dist_dir is not None
        else _detect_default_web_dist()
    )

    config = EngineRuntimeConfig(
        host=args.host,
        port=bound_port,
        app_data_root=(
            args.app_data_dir.expanduser().resolve()
            if args.app_data_dir is not None
            else default_app_data_root()
        ),
        web_dist_dir=web_dist_dir,
        dev_cors_origins=args.dev_origin,
        heartbeat_interval_seconds=args.heartbeat_interval,
    )

    server_ref: dict[str, uvicorn.Server] = {}

    def _emit_ready() -> None:
        base_url = f"http://{config.host}:{bound_port}"
        handshake = {
            "host": config.host,
            "port": bound_port,
            "pid": os.getpid(),
            "version": __version__,
            "app_data_root": str(config.app_data_root),
            "web_ui_ready": bool(web_dist_dir and (web_dist_dir / "index.html").is_file()),
            "bootstrap_url": f"{base_url}/auth/bootstrap?code={config.bootstrap_code}",
        }
        sys.stdout.write(f"{READY_PREFIX}{json.dumps(handshake)}\n")
        sys.stdout.flush()

    def _trigger_shutdown() -> None:
        server = server_ref.get("server")
        if server is not None:
            server.should_exit = True

    app = create_app(
        config,
        on_ready=_emit_ready,
        shutdown_callback=_trigger_shutdown,
    )
    uv_config = uvicorn.Config(
        app=app,
        host=config.host,
        port=bound_port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(uv_config)
    server_ref["server"] = server

    try:
        server.run(sockets=[sock])
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
