"""Per-session bearer & HttpOnly cookie authentication for loopback HTTP and WebSockets."""

from __future__ import annotations

import hmac
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Query, Request, WebSocket, status

SESSION_COOKIE_NAME = "photolibrary_session"


def verify_bearer_token(expected_token: str, candidate_token: str | None) -> bool:
    """Constant-time comparison to guard the local loopback API."""
    if not expected_token or not candidate_token:
        return False
    return hmac.compare_digest(expected_token.encode("utf-8"), candidate_token.encode("utf-8"))


def _extract_http_bearer(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        return None
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


def _is_allowed_loopback_origin(origin: str, request_host: str, dev_origins: list[str]) -> bool:
    if origin in dev_origins:
        return True
    parsed = urlparse(origin)
    if parsed.scheme != "http":
        return False
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        return False
    # Allow matching loopback host:port (same-origin local desktop window)
    if parsed.netloc == request_host:
        return True
    return False


def require_session_auth(request: Request) -> None:
    """Enforce either `Authorization: Bearer <token>` or the HttpOnly loopback session cookie."""
    config = request.app.state.config
    expected: str = config.session_token

    bearer_candidate = _extract_http_bearer(request)
    if verify_bearer_token(expected, bearer_candidate):
        return

    cookie_candidate = request.cookies.get(SESSION_COOKIE_NAME)
    if verify_bearer_token(expected, cookie_candidate):
        # Guard cookie-authenticated requests against cross-site browser requests
        origin = request.headers.get("Origin")
        if origin is not None:
            req_host = request.headers.get("Host", "")
            if not _is_allowed_loopback_origin(origin, req_host, config.dev_cors_origins):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cross-origin loopback request blocked.",
                )
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid local session credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def verify_websocket_auth(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> bool:
    """Validate token from Authorization header, HttpOnly session cookie, or query parameter."""
    config = websocket.app.state.config
    expected: str = config.session_token

    header = websocket.headers.get("authorization")
    header_token: str | None = None
    if header:
        parts = header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            header_token = parts[1].strip()

    if verify_bearer_token(expected, header_token or token):
        return True

    cookie_token = websocket.cookies.get(SESSION_COOKIE_NAME)
    if verify_bearer_token(expected, cookie_token):
        origin = websocket.headers.get("origin")
        if origin is not None:
            ws_host = websocket.headers.get("host", "")
            if not _is_allowed_loopback_origin(origin, ws_host, config.dev_cors_origins):
                return False
        return True

    return False


SessionAuth = Depends(require_session_auth)
