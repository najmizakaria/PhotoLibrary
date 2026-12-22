"""Loopback REST and WebSocket endpoints for PhotoLibrary Milestone 0."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status

from .. import __version__
from ..auth import SessionAuth, verify_websocket_auth
from ..config import UserSettings, recommended_threads_for_profile
from .schemas import (
    CatalogSummaryResponse,
    EngineStatusResponse,
    FolderPickResponse,
    HealthResponse,
    SettingsPatchRequest,
    ShutdownResponse,
    SourceCreateRequest,
    SourceResponse,
)

router = APIRouter(prefix="/api/v1")


@router.get("/health", response_model=HealthResponse, dependencies=[SessionAuth])
def get_health(request: Request) -> HealthResponse:
    stats = request.app.state.repository.get_stats()
    uptime = max(0.0, time.monotonic() - request.app.state.started_at)
    return HealthResponse(
        version=__version__,
        pid=os.getpid(),
        uptime_seconds=round(uptime, 3),
        schema_version=stats.schema_version,
        journal_mode=stats.journal_mode,
    )


@router.get("/status", response_model=EngineStatusResponse, dependencies=[SessionAuth])
def get_status(request: Request) -> EngineStatusResponse:
    config = request.app.state.config
    stats = request.app.state.repository.get_stats()
    settings: UserSettings = request.app.state.settings
    uptime = max(0.0, time.monotonic() - request.app.state.started_at)
    return EngineStatusResponse(
        version=__version__,
        pid=os.getpid(),
        uptime_seconds=round(uptime, 3),
        app_data_root=str(config.app_data_root),
        database_path=str(config.database_path),
        thumbnails_dir=str(config.thumbnails_dir),
        websocket_clients=request.app.state.event_hub.client_count,
        catalog=CatalogSummaryResponse(
            schema_version=stats.schema_version,
            journal_mode=stats.journal_mode,
            sources_count=stats.sources_count,
            media_count=stats.media_count,
            albums_count=stats.albums_count,
            people_count=stats.people_count,
        ),
        settings=settings,
    )


@router.get("/settings", response_model=UserSettings, dependencies=[SessionAuth])
def get_settings(request: Request) -> UserSettings:
    return request.app.state.settings


@router.patch("/settings", response_model=UserSettings, dependencies=[SessionAuth])
async def patch_settings(
    payload: SettingsPatchRequest,
    request: Request,
) -> UserSettings:
    current: UserSettings = request.app.state.settings
    updates = payload.model_dump(exclude_unset=True)

    # Auto-adjust worker threads when profile changes unless explicitly specified
    if "resource_profile" in updates and "max_worker_threads" not in updates:
        updates["max_worker_threads"] = recommended_threads_for_profile(
            updates["resource_profile"]
        )

    merged = current.model_copy(update=updates)
    saved = request.app.state.settings_store.save(merged)
    request.app.state.settings = saved

    await request.app.state.event_hub.publish(
        "settings.updated",
        saved.model_dump(mode="json"),
    )
    return saved


@router.get("/sources", response_model=list[SourceResponse], dependencies=[SessionAuth])
def list_sources(request: Request) -> list[SourceResponse]:
    records = request.app.state.repository.list_sources()
    return [
        SourceResponse(
            id=r.id,
            name=r.name,
            source_type=r.source_type,  # type: ignore[arg-type]
            volume_guid=r.volume_guid,
            volume_label=r.volume_label,
            root_path=r.root_path,
            status=r.status,  # type: ignore[arg-type]
            last_scan_started_at=r.last_scan_started_at,
            last_scan_completed_at=r.last_scan_completed_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
        for r in records
    ]


@router.post(
    "/sources",
    response_model=SourceResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[SessionAuth],
)
async def create_source(
    payload: SourceCreateRequest,
    request: Request,
) -> SourceResponse:
    root_path = str(Path(payload.root_path).expanduser())
    source_status = "online" if Path(root_path).exists() else "offline"
    try:
        record = request.app.state.repository.create_source(
            name=payload.name,
            source_type=payload.source_type,
            root_path=root_path,
            volume_guid=payload.volume_guid,
            volume_label=payload.volume_label,
            status=source_status,
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A source named '{payload.name.strip()}' already exists.",
        ) from exc

    response = SourceResponse(
        id=record.id,
        name=record.name,
        source_type=record.source_type,  # type: ignore[arg-type]
        volume_guid=record.volume_guid,
        volume_label=record.volume_label,
        root_path=record.root_path,
        status=record.status,  # type: ignore[arg-type]
        last_scan_started_at=record.last_scan_started_at,
        last_scan_completed_at=record.last_scan_completed_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
    await request.app.state.event_hub.publish(
        "source.registered",
        response.model_dump(mode="json"),
    )
    return response


@router.delete(
    "/sources/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[SessionAuth],
)
async def delete_source(source_id: str, request: Request) -> None:
    try:
        removed = request.app.state.repository.delete_source(source_id)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot unregister a source that still has indexed media records.",
        ) from exc

    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source '{source_id}' not found.",
        )
    await request.app.state.event_hub.publish("source.unregistered", {"id": source_id})


def _pick_folder_native(initial_dir: str | None = None) -> str | None:
    """Open a native OS folder selection dialog on a hidden topmost Tk root."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        kwargs: dict[str, str] = {"title": "Select Photo or Video Source Folder"}
        if initial_dir and Path(initial_dir).exists():
            kwargs["initialdir"] = initial_dir
        selected = filedialog.askdirectory(**kwargs)
        return selected if selected else None
    finally:
        root.destroy()


@router.post("/system/pick-folder", response_model=FolderPickResponse, dependencies=[SessionAuth])
async def pick_folder(request: Request) -> FolderPickResponse:
    initial_dir = request.app.state.settings.default_originals_root
    try:
        selected = await asyncio.to_thread(_pick_folder_native, initial_dir)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Native folder picker unavailable: {exc}",
        ) from exc

    if not selected:
        return FolderPickResponse(path=None, cancelled=True)
    return FolderPickResponse(path=str(Path(selected)), cancelled=False)


@router.post("/system/shutdown", response_model=ShutdownResponse, dependencies=[SessionAuth])
async def request_shutdown(request: Request) -> ShutdownResponse:
    callback = getattr(request.app.state, "shutdown_callback", None)
    await request.app.state.event_hub.publish("engine.shutting_down", {"pid": os.getpid()})
    if callback is not None:
        loop = asyncio.get_running_loop()
        loop.call_later(0.05, callback)
    return ShutdownResponse()


@router.websocket("/events")
async def events_websocket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    if not verify_websocket_auth(websocket, token=token):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    hub = websocket.app.state.event_hub
    await hub.connect(websocket)
    try:
        stats = websocket.app.state.repository.get_stats()
        await websocket.send_json(
            {
                "type": "engine.connected",
                "payload": {
                    "version": __version__,
                    "pid": os.getpid(),
                    "schema_version": stats.schema_version,
                    "sources_count": stats.sources_count,
                    "media_count": stats.media_count,
                },
            }
        )
        while True:
            message = await websocket.receive_text()
            if message.strip().lower() == "ping":
                await websocket.send_json({"type": "pong", "payload": {}})
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(websocket)
