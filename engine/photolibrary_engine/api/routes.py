"""Loopback REST and WebSocket endpoints for PhotoLibrary (M0 + M1)."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import sqlite3
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse

from .. import __version__
from ..auth import SessionAuth, verify_websocket_auth
from ..config import UserSettings, recommended_threads_for_profile
from ..db.repository import MediaGridItem, SourceRecord
from ..media import detect_optional_media_tools, generate_thumbnails
from ..scanner import resolve_source_location
from .schemas import (
    CatalogSummaryResponse,
    EngineStatusResponse,
    FolderPickResponse,
    HealthResponse,
    MediaDetailResponse,
    MediaItemResponse,
    MediaListResponse,
    SettingsPatchRequest,
    ShutdownResponse,
    SourceCreateRequest,
    SourceResponse,
    SyncStartRequest,
    SyncStatusResponse,
    TimelineBucketResponse,
)

router = APIRouter(prefix="/api/v1")


def _to_source_response(record: SourceRecord) -> SourceResponse:
    return SourceResponse(
        id=record.id,
        name=record.name,
        source_type=record.source_type,  # type: ignore[arg-type]
        volume_guid=record.volume_guid,
        volume_label=record.volume_label,
        root_path=record.root_path,
        status=record.status,  # type: ignore[arg-type]
        media_count=record.media_count,
        last_scan_started_at=record.last_scan_started_at,
        last_scan_completed_at=record.last_scan_completed_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _to_media_item_response(item: MediaGridItem) -> MediaItemResponse:
    return MediaItemResponse(
        id=item.id,
        source_id=item.source_id,
        source_name=item.source_name,
        source_status=item.source_status,  # type: ignore[arg-type]
        relative_path=item.relative_path,
        file_name=item.file_name,
        extension=item.extension,
        media_type=item.media_type,  # type: ignore[arg-type]
        size_bytes=item.size_bytes,
        width=item.width,
        height=item.height,
        duration_ms=item.duration_ms,
        captured_at_utc=item.captured_at_utc,
        date_source=item.date_source,
        thumbhash=item.thumbhash,
        has_thumb_sm=item.has_thumb_sm,
        has_thumb_md=item.has_thumb_md,
        is_favorite=item.is_favorite,
        availability=item.availability,  # type: ignore[arg-type]
        live_photo_group_id=item.live_photo_group_id,
    )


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
    sync_snapshot = request.app.state.sync_manager.get_snapshot()
    uptime = max(0.0, time.monotonic() - request.app.state.started_at)
    return EngineStatusResponse(
        version=__version__,
        pid=os.getpid(),
        uptime_seconds=round(uptime, 3),
        app_data_root=str(config.app_data_root),
        database_path=str(config.database_path),
        thumbnails_dir=str(config.thumbnails_dir),
        websocket_clients=request.app.state.event_hub.client_count,
        tools=detect_optional_media_tools(),
        sync=SyncStatusResponse.model_validate(sync_snapshot.to_dict()),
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
    return [_to_source_response(r) for r in records]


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
    resolved_path, source_status, detected_guid, detected_label = resolve_source_location(
        root_path, payload.volume_guid
    )
    final_path = str(resolved_path) if resolved_path is not None else root_path

    try:
        record = request.app.state.repository.create_source(
            name=payload.name,
            source_type=payload.source_type,
            root_path=final_path,
            volume_guid=payload.volume_guid or detected_guid,
            volume_label=payload.volume_label or detected_label,
            status=source_status,
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A source named '{payload.name.strip()}' already exists.",
        ) from exc

    response = _to_source_response(record)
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


# --- Milestone 1: Sync Job Controls ---


@router.get("/sync/status", response_model=SyncStatusResponse, dependencies=[SessionAuth])
def get_sync_status(request: Request) -> SyncStatusResponse:
    snapshot = request.app.state.sync_manager.get_snapshot()
    return SyncStatusResponse.model_validate(snapshot.to_dict())


@router.post("/sync", response_model=SyncStatusResponse, dependencies=[SessionAuth])
async def start_sync(
    request: Request,
    payload: SyncStartRequest | None = None,
) -> SyncStatusResponse:
    source_id = payload.source_id if payload is not None else None
    snapshot = await request.app.state.sync_manager.start(source_id=source_id)
    return SyncStatusResponse.model_validate(snapshot.to_dict())


@router.post("/sync/pause", response_model=SyncStatusResponse, dependencies=[SessionAuth])
async def pause_sync(request: Request) -> SyncStatusResponse:
    snapshot = await request.app.state.sync_manager.pause()
    return SyncStatusResponse.model_validate(snapshot.to_dict())


@router.post("/sync/resume", response_model=SyncStatusResponse, dependencies=[SessionAuth])
async def resume_sync(request: Request) -> SyncStatusResponse:
    snapshot = await request.app.state.sync_manager.resume()
    return SyncStatusResponse.model_validate(snapshot.to_dict())


@router.post("/sync/cancel", response_model=SyncStatusResponse, dependencies=[SessionAuth])
async def cancel_sync(request: Request) -> SyncStatusResponse:
    snapshot = await request.app.state.sync_manager.cancel()
    return SyncStatusResponse.model_validate(snapshot.to_dict())


# --- Milestone 1: Unified Chronological Gallery & Media Streaming ---


@router.get("/media", response_model=MediaListResponse, dependencies=[SessionAuth])
def list_media(
    request: Request,
    limit: int = Query(default=120, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    source_id: str | None = Query(default=None),
    media_type: Literal["photo", "video"] | None = Query(default=None),
    year_month: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> MediaListResponse:
    items, total = request.app.state.repository.list_media(
        limit=limit,
        offset=offset,
        source_id=source_id,
        media_type=media_type,
        year_month=year_month,
        search=search,
    )
    return MediaListResponse(
        items=[_to_media_item_response(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


@router.get(
    "/media/buckets",
    response_model=list[TimelineBucketResponse],
    dependencies=[SessionAuth],
)
def list_media_buckets(
    request: Request,
    source_id: str | None = Query(default=None),
    media_type: Literal["photo", "video"] | None = Query(default=None),
) -> list[TimelineBucketResponse]:
    buckets = request.app.state.repository.list_media_buckets(
        source_id=source_id,
        media_type=media_type,
    )
    return [TimelineBucketResponse(year_month=b.year_month, count=b.count) for b in buckets]


@router.get("/media/{media_id}", response_model=MediaDetailResponse, dependencies=[SessionAuth])
def get_media_detail(media_id: str, request: Request) -> MediaDetailResponse:
    detail = request.app.state.repository.get_media_detail(media_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media item '{media_id}' not found.",
        )
    base = _to_media_item_response(detail.item)
    return MediaDetailResponse(
        **base.model_dump(),
        captured_tz_offset=detail.captured_tz_offset,
        orientation=detail.orientation,
        gps_lat=detail.gps_lat,
        gps_lon=detail.gps_lon,
        geo_country=detail.geo_country,
        geo_state=detail.geo_state,
        geo_city=detail.geo_city,
        geo_locality=detail.geo_locality,
        user_caption=detail.user_caption,
        blur_score=detail.blur_score,
        camera_make=detail.camera_make,
        camera_model=detail.camera_model,
        lens_model=detail.lens_model,
        iso=detail.iso,
        aperture=detail.aperture,
        shutter_speed=detail.shutter_speed,
        focal_length=detail.focal_length,
        video_codec=detail.video_codec,
        audio_codec=detail.audio_codec,
        fps=detail.fps,
        thumb_state=detail.thumb_state,
        last_error=detail.last_error,
    )


@router.get("/media/{media_id}/thumb/{size}", dependencies=[SessionAuth])
async def get_media_thumbnail(
    media_id: str,
    size: Literal["sm", "md"],
    request: Request,
) -> FileResponse:
    repo = request.app.state.repository
    ref = repo.get_media_file_ref(media_id)
    if ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found.")

    thumbs_dir: Path = request.app.state.config.thumbnails_dir
    relpath = ref.thumb_sm_relpath if size == "sm" else ref.thumb_md_relpath
    thumb_path = (thumbs_dir / relpath).resolve() if relpath else None

    if thumb_path is not None and thumb_path.is_file():
        return FileResponse(
            thumb_path,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )

    # P0 on-demand thumbnail generation fallback if source is currently online
    original_path = repo.resolve_original_path(ref)
    if original_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thumbnail unavailable and source file is currently offline.",
        )

    result = await asyncio.to_thread(
        generate_thumbnails,
        media_id=media_id,
        file_path=original_path,
        media_type=ref.media_type,
        thumbnails_dir=thumbs_dir,
    )
    repo.update_thumbnail_paths(
        media_id=media_id,
        sm_relpath=result.sm_relpath,
        md_relpath=result.md_relpath,
        thumbhash=result.placeholder_data_uri,
        blur_score=result.blur_score,
        status=result.status,
        error=result.error,
    )
    next_rel = result.sm_relpath if size == "sm" else result.md_relpath
    if next_rel and (thumbs_dir / next_rel).is_file():
        return FileResponse(
            thumbs_dir / next_rel,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=result.error or "Unable to generate thumbnail for this media item.",
    )


@router.get("/media/{media_id}/original", dependencies=[SessionAuth])
def get_media_original(media_id: str, request: Request) -> FileResponse:
    """Stream the original read-only photo or video (supports HTTP Range for video seeking)."""
    repo = request.app.state.repository
    ref = repo.get_media_file_ref(media_id)
    if ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found.")

    original_path = repo.resolve_original_path(ref)
    if original_path is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Original file is currently unavailable (source drive may be offline).",
        )

    guessed_type, _ = mimetypes.guess_type(ref.file_name)
    return FileResponse(
        original_path,
        media_type=guessed_type or "application/octet-stream",
        headers={"Cache-Control": "private, max-age=3600"},
    )


# --- System Helpers ---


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
