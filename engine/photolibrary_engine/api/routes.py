"""Loopback REST and WebSocket endpoints for PhotoLibrary (M0 + M1 + M2)."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import sqlite3
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, JSONResponse

from .. import __version__
from ..ai.face_clustering import cluster_faces
from ..auth import SessionAuth, verify_websocket_auth
from ..config import UserSettings, recommended_threads_for_profile
from ..db.repository import (
    AlbumRecord,
    DuplicateGroupRecord,
    FaceDetectionRecord,
    MediaDetailRecord,
    MediaGridItem,
    MemoryRecord,
    PersonRecord,
    SourceRecord,
)
from ..maintenance import (
    cleanup_orphan_cache,
    create_online_backup,
    export_curation_json,
    import_curation_json,
    list_backups,
    optimize_database,
    purge_missing_catalog_entries,
    reset_vector_indexes,
    restore_backup,
    run_health_report,
)
from ..media import detect_optional_media_tools, generate_thumbnails
from ..media.memories import generate_memories
from ..media.motion_photo import build_playable_motion_clip
from ..media.video_intel import generate_video_sprite
from ..scanner import resolve_source_location
from ..scanner.duplicates import scan_duplicates
from ..scanner.importer import execute_import, preview_import
from ..scanner.safe_delete import safe_delete_original
from .schemas import (
    AiIndexStartRequest,
    AiJobStatusResponse,
    AiOverviewResponse,
    AlbumCreateRequest,
    AlbumItemsMutationResponse,
    AlbumItemsRequest,
    AlbumPatchRequest,
    AlbumResponse,
    BackupCreateRequest,
    BackupRestoreRequest,
    BackupRestoreResponse,
    BackupSnapshotResponse,
    CacheCleanupResponse,
    CatalogSummaryResponse,
    ClearPersonNamesRequest,
    ClearPersonNamesResponse,
    CurationImportResponse,
    DeleteOriginalRequest,
    DeleteOriginalResponse,
    DetachFacesRequest,
    DuplicateGroupResponse,
    DuplicateMemberResponse,
    DuplicateScanRequest,
    DuplicateScanResponse,
    EngineStatusResponse,
    FaceDetectionResponse,
    FacetCountResponse,
    FolderPickResponse,
    HealthReportResponse,
    HealthResponse,
    HybridSearchHitResponse,
    HybridSearchRequest,
    HybridSearchResponse,
    IgnoreFacesRequest,
    IgnoreFacesResponse,
    ImportExecuteRequest,
    ImportExecuteResponse,
    ImportPreviewRequest,
    ImportPreviewResponse,
    LibraryFacetsResponse,
    MediaBatchRequest,
    MediaBatchResponse,
    MediaDetailResponse,
    MediaItemResponse,
    MediaListResponse,
    MediaPatchRequest,
    MemoryDetailResponse,
    MemoryGenerateResponse,
    MemoryPatchRequest,
    MemoryResponse,
    MemoryTypeLiteral,
    OptimizeDbResponse,
    ParsedChipResponse,
    PeopleMergeRequest,
    PersonPatchRequest,
    PersonResponse,
    PurgeBiometricsRequest,
    PurgeBiometricsResponse,
    PurgeMissingResponse,
    ReclusterRequest,
    ReclusterResponse,
    ResetVectorsRequest,
    ResetVectorsResponse,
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
        geo_country=item.geo_country,
        geo_state=item.geo_state,
        geo_city=item.geo_city,
        thumbhash=item.thumbhash,
        has_thumb_sm=item.has_thumb_sm,
        has_thumb_md=item.has_thumb_md,
        has_video_sprite=item.has_video_sprite,
        video_sprite_frames=item.video_sprite_frames,
        is_favorite=item.is_favorite,
        is_hidden=item.is_hidden,
        availability=item.availability,  # type: ignore[arg-type]
        live_photo_group_id=item.live_photo_group_id,
        motion_type=item.motion_type,  # type: ignore[arg-type]
        has_motion_video=item.has_motion_video,
    )


def _to_face_response(face: FaceDetectionRecord) -> FaceDetectionResponse:
    return FaceDetectionResponse(
        id=face.id,
        media_id=face.media_id,
        person_id=face.person_id,
        person_name=face.person_name,
        person_is_self=face.person_is_self,
        bbox_x=face.bbox_x,
        bbox_y=face.bbox_y,
        bbox_w=face.bbox_w,
        bbox_h=face.bbox_h,
        det_confidence=face.det_confidence,
        quality_score=face.quality_score,
        assignment_source=face.assignment_source,
        file_name=face.file_name,
        captured_at_utc=face.captured_at_utc,
    )


def _to_person_response(person: PersonRecord) -> PersonResponse:
    return PersonResponse(
        id=person.id,
        display_name=person.display_name,
        is_self=person.is_self,
        is_hidden=person.is_hidden,
        cover_face_id=person.cover_face_id,
        face_count=person.face_count,
        photo_count=person.photo_count,
        created_at=person.created_at,
        updated_at=person.updated_at,
    )


def _to_memory_response(mem: MemoryRecord) -> MemoryResponse:
    return MemoryResponse(
        id=mem.id,
        memory_type=mem.memory_type,  # type: ignore[arg-type]
        title=mem.title,
        subtitle=mem.subtitle,
        start_date=mem.start_date,
        end_date=mem.end_date,
        cover_media_id=mem.cover_media_id,
        is_user_edited=mem.is_user_edited,
        is_dismissed=mem.is_dismissed,
        item_count=mem.item_count,
        created_at=mem.created_at,
        updated_at=mem.updated_at,
    )


def _to_media_detail_response(detail: MediaDetailRecord) -> MediaDetailResponse:
    base = _to_media_item_response(detail.item)
    return MediaDetailResponse(
        **base.model_dump(),
        captured_tz_offset=detail.captured_tz_offset,
        orientation=detail.orientation,
        gps_lat=detail.gps_lat,
        gps_lon=detail.gps_lon,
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
        album_ids=detail.album_ids,
        faces=[_to_face_response(f) for f in detail.faces],
    )


def _to_album_response(record: AlbumRecord) -> AlbumResponse:
    return AlbumResponse(
        id=record.id,
        title=record.title,
        description=record.description,
        album_type=record.album_type,  # type: ignore[arg-type]
        smart_filter=record.smart_filter,
        cover_media_id=record.cover_media_id,
        item_count=record.item_count,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _to_duplicate_group_response(group: DuplicateGroupRecord) -> DuplicateGroupResponse:
    return DuplicateGroupResponse(
        id=group.id,
        match_type=group.match_type,  # type: ignore[arg-type]
        status=group.status,  # type: ignore[arg-type]
        created_at=group.created_at,
        updated_at=group.updated_at,
        items=[
            DuplicateMemberResponse(
                media=_to_media_item_response(m.media),
                similarity_score=m.similarity_score,
                is_recommended_keep=m.is_recommended_keep,
                blur_score=m.blur_score,
            )
            for m in group.items
        ],
    )


# --- Health, Status & Settings ---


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


# --- Source Registry ---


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

    existing_same_path = request.app.state.repository.find_source_by_path(final_path)
    if existing_same_path is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"This folder is already registered under source '{existing_same_path.name}'."
            ),
        )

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
async def delete_source(
    source_id: str,
    request: Request,
    force: bool = Query(default=False),
) -> None:
    if force:
        sync_state = request.app.state.sync_manager.get_snapshot().state
        ai_state = request.app.state.ai_manager.get_snapshot().state
        active_states = {"running", "downloading", "paused", "paused_battery", "cancelling"}
        if sync_state in active_states or ai_state in active_states:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Wait for or cancel the active Sync/AI job before unregistering a source.",
            )

        cleanup = request.app.state.repository.unregister_source_with_media(source_id)
        if cleanup is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Source '{source_id}' not found.",
            )

        def _cleanup_derived_artifacts() -> None:
            request.app.state.vector_store.remove_keys(cleanup.photo_vector_keys)
            request.app.state.video_vector_store.remove_keys(cleanup.video_vector_keys)
            if cleanup.face_embedding_refs:
                request.app.state.biometric_store.remove_many(cleanup.face_embedding_refs)

            cfg = request.app.state.config
            thumbs_root = cfg.thumbnails_dir.resolve()
            previews_root = cfg.video_previews_dir.resolve()
            crops_root = cfg.face_crops_dir.resolve()

            for rel in cleanup.thumb_relpaths:
                cand = (thumbs_root / rel).resolve()
                if cand.is_relative_to(thumbs_root):
                    cand.unlink(missing_ok=True)
            for rel in cleanup.preview_relpaths:
                cand = (previews_root / rel).resolve()
                if cand.is_relative_to(previews_root):
                    cand.unlink(missing_ok=True)
            for fid in cleanup.face_ids:
                cand = (crops_root / f"{fid}.webp").resolve()
                if cand.is_relative_to(crops_root):
                    cand.unlink(missing_ok=True)

        await asyncio.to_thread(_cleanup_derived_artifacts)
        await request.app.state.event_hub.publish(
            "source.unregistered",
            {"id": source_id, "removed_media_count": len(cleanup.media_ids)},
        )
        return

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


# --- Sync Controls ---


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


# --- Unified Chronological Gallery, Metadata Overrides & Safe Deletion ---


@router.get("/media", response_model=MediaListResponse, dependencies=[SessionAuth])
def list_media(
    request: Request,
    limit: int = Query(default=120, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    source_id: str | None = Query(default=None),
    media_type: Literal["photo", "video"] | None = Query(default=None),
    year_month: str | None = Query(default=None),
    search: str | None = Query(default=None),
    favorites_only: bool = Query(default=False),
    show_hidden: bool = Query(default=False),
    album_id: str | None = Query(default=None),
    person_id: str | None = Query(default=None),
    geo_country: str | None = Query(default=None),
    geo_state: str | None = Query(default=None),
    geo_city: str | None = Query(default=None),
    camera: str | None = Query(default=None),
) -> MediaListResponse:
    items, total = request.app.state.repository.list_media(
        limit=limit,
        offset=offset,
        source_id=source_id,
        media_type=media_type,
        year_month=year_month,
        search=search,
        favorites_only=favorites_only,
        show_hidden=show_hidden,
        album_id=album_id,
        person_id=person_id,
        geo_country=geo_country,
        geo_state=geo_state,
        geo_city=geo_city,
        camera=camera,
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
    favorites_only: bool = Query(default=False),
    geo_state: str | None = Query(default=None),
) -> list[TimelineBucketResponse]:
    buckets = request.app.state.repository.list_media_buckets(
        source_id=source_id,
        media_type=media_type,
        favorites_only=favorites_only,
        geo_state=geo_state,
    )
    return [TimelineBucketResponse(year_month=b.year_month, count=b.count) for b in buckets]


@router.get(
    "/media/facets",
    response_model=LibraryFacetsResponse,
    dependencies=[SessionAuth],
)
def get_media_facets(request: Request) -> LibraryFacetsResponse:
    facets = request.app.state.repository.get_facets()
    return LibraryFacetsResponse(
        states=[FacetCountResponse(**f.__dict__) for f in facets.states],
        countries=[FacetCountResponse(**f.__dict__) for f in facets.countries],
        cameras=[FacetCountResponse(**f.__dict__) for f in facets.cameras],
        favorites_count=facets.favorites_count,
        hidden_count=facets.hidden_count,
        open_duplicates_count=facets.open_duplicates_count,
    )


@router.post("/media/batch", response_model=MediaBatchResponse, dependencies=[SessionAuth])
def batch_update_media(
    payload: MediaBatchRequest,
    request: Request,
) -> MediaBatchResponse:
    count = request.app.state.repository.batch_update_media(
        payload.media_ids,
        is_favorite=payload.is_favorite,
        is_hidden=payload.is_hidden,
    )
    return MediaBatchResponse(updated_count=count)


@router.get("/media/{media_id}", response_model=MediaDetailResponse, dependencies=[SessionAuth])
def get_media_detail(media_id: str, request: Request) -> MediaDetailResponse:
    detail = request.app.state.repository.get_media_detail(media_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media item '{media_id}' not found.",
        )
    return _to_media_detail_response(detail)


@router.patch("/media/{media_id}", response_model=MediaDetailResponse, dependencies=[SessionAuth])
async def patch_media_metadata(
    media_id: str,
    payload: MediaPatchRequest,
    request: Request,
) -> MediaDetailResponse:
    updates = payload.model_dump(exclude_unset=True)
    detail = request.app.state.repository.update_media_metadata(media_id, updates)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media item '{media_id}' not found.",
        )
    response = _to_media_detail_response(detail)
    await request.app.state.event_hub.publish("media.updated", {"id": media_id})
    return response


@router.post(
    "/media/{media_id}/delete-original",
    response_model=DeleteOriginalResponse,
    dependencies=[SessionAuth],
)
async def delete_original_file(
    media_id: str,
    payload: DeleteOriginalRequest,
    request: Request,
) -> DeleteOriginalResponse:
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to delete an original file.",
        )

    settings: UserSettings = request.app.state.settings
    try:
        result = await asyncio.to_thread(
            safe_delete_original,
            db=request.app.state.db,
            repository=request.app.state.repository,
            media_id=media_id,
            mode=settings.safe_delete_mode,
            quarantine_dir=request.app.state.config.quarantine_dir,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Safe deletion failed: {exc}",
        ) from exc

    request.app.state.vector_store.remove_media(media_id)
    await request.app.state.event_hub.publish(
        "media.trashed",
        {"id": media_id, "mode": result.mode},
    )
    return DeleteOriginalResponse(
        media_id=result.media_id,
        mode=result.mode,
        original_path=result.original_path,
        quarantine_path=result.quarantine_path,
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
        phash=result.phash,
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


@router.get("/media/{media_id}/sprite", dependencies=[SessionAuth])
async def get_media_video_sprite(media_id: str, request: Request) -> FileResponse:
    """Serve cached video hover-scrub storyboard WebP sprite (generating on-the-fly if online)."""
    repo = request.app.state.repository
    ref = repo.get_media_file_ref(media_id)
    if ref is None or ref.media_type != "video":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video item not found.")

    previews_dir: Path = request.app.state.config.video_previews_dir
    if ref.video_sprite_relpath:
        cached = (previews_dir / ref.video_sprite_relpath).resolve()
        if cached.is_file():
            frames = ref.video_sprite_frames or 10
            return FileResponse(
                cached,
                media_type="image/webp",
                headers={
                    "Cache-Control": "private, max-age=31536000, immutable",
                    "X-Sprite-Frames": str(frames),
                    "Access-Control-Expose-Headers": "X-Sprite-Frames",
                },
            )

    original_path = repo.resolve_original_path(ref)
    if original_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video sprite unavailable and original drive is offline.",
        )

    sprite = await asyncio.to_thread(
        generate_video_sprite,
        media_id=media_id,
        video_path=original_path,
        duration_ms=ref.duration_ms,
        video_previews_dir=previews_dir,
    )
    if sprite is None or not (previews_dir / sprite.relpath).is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Unable to generate video storyboard sprite.",
        )

    repo.update_video_sprite(media_id, sprite.relpath, sprite.frame_count)
    return FileResponse(
        previews_dir / sprite.relpath,
        media_type="image/webp",
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Sprite-Frames": str(sprite.frame_count),
            "Access-Control-Expose-Headers": "X-Sprite-Frames",
        },
    )


@router.get("/media/{media_id}/motion", dependencies=[SessionAuth])
async def get_media_motion_video(media_id: str, request: Request) -> FileResponse:
    """Stream browser-playable H.264 MP4 clip for an Apple Live Photo or Android Motion Photo."""
    repo = request.app.state.repository
    ref = repo.get_media_file_ref(media_id)
    if ref is None or ref.motion_type not in ("apple_live", "android_motion"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This media item does not have a Live or Motion Photo video clip.",
        )

    previews_dir: Path = request.app.state.config.video_previews_dir
    if ref.motion_video_relpath:
        cached = (previews_dir / ref.motion_video_relpath).resolve()
        if cached.is_file() and cached.stat().st_size > 0:
            return FileResponse(
                cached,
                media_type="video/mp4",
                headers={"Cache-Control": "private, max-age=31536000, immutable"},
            )

    original_path = repo.resolve_original_path(ref)
    companion_path = (
        repo.resolve_companion_video_path(ref) if ref.motion_type == "apple_live" else None
    )
    if ref.motion_type == "android_motion" and (
        original_path is None or not original_path.is_file()
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Motion Photo original is currently offline.",
        )
    if ref.motion_type == "apple_live" and (companion_path is None or not companion_path.is_file()):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Paired Live Photo .MOV clip is currently offline.",
        )

    relpath = await asyncio.to_thread(
        build_playable_motion_clip,
        media_id=media_id,
        motion_type=ref.motion_type,
        original_path=original_path or Path(),
        video_previews_dir=previews_dir,
        offset_bytes=ref.motion_offset_bytes,
        length_bytes=ref.motion_length_bytes,
        companion_video_path=companion_path,
    )
    if not relpath or not (previews_dir / relpath).is_file():
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to prepare playable Live/Motion Photo clip (check FFmpeg).",
        )

    repo.update_motion_video_relpath(media_id, relpath)
    return FileResponse(
        previews_dir / relpath,
        media_type="video/mp4",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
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


# --- Virtual Manual & Smart Albums ---


@router.get("/albums", response_model=list[AlbumResponse], dependencies=[SessionAuth])
def list_albums(request: Request) -> list[AlbumResponse]:
    return [_to_album_response(a) for a in request.app.state.repository.list_albums()]


@router.post(
    "/albums",
    response_model=AlbumResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[SessionAuth],
)
async def create_album(payload: AlbumCreateRequest, request: Request) -> AlbumResponse:
    record = request.app.state.repository.create_album(
        title=payload.title,
        description=payload.description,
        album_type=payload.album_type,
        smart_filter=payload.smart_filter,
    )
    resp = _to_album_response(record)
    await request.app.state.event_hub.publish("album.created", resp.model_dump(mode="json"))
    return resp


@router.patch("/albums/{album_id}", response_model=AlbumResponse, dependencies=[SessionAuth])
async def patch_album(
    album_id: str,
    payload: AlbumPatchRequest,
    request: Request,
) -> AlbumResponse:
    updates = payload.model_dump(exclude_unset=True)
    record = request.app.state.repository.update_album(album_id, updates)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Album '{album_id}' not found.",
        )
    resp = _to_album_response(record)
    await request.app.state.event_hub.publish("album.updated", resp.model_dump(mode="json"))
    return resp


@router.delete(
    "/albums/{album_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[SessionAuth],
)
async def delete_album(album_id: str, request: Request) -> None:
    if not request.app.state.repository.delete_album(album_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Album '{album_id}' not found.",
        )
    await request.app.state.event_hub.publish("album.deleted", {"id": album_id})


@router.post(
    "/albums/{album_id}/items",
    response_model=AlbumItemsMutationResponse,
    dependencies=[SessionAuth],
)
def add_album_items(
    album_id: str,
    payload: AlbumItemsRequest,
    request: Request,
) -> AlbumItemsMutationResponse:
    try:
        count = request.app.state.repository.add_items_to_album(album_id, payload.media_ids)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return AlbumItemsMutationResponse(affected_count=count)


@router.delete(
    "/albums/{album_id}/items",
    response_model=AlbumItemsMutationResponse,
    dependencies=[SessionAuth],
)
def remove_album_items(
    album_id: str,
    payload: AlbumItemsRequest,
    request: Request,
) -> AlbumItemsMutationResponse:
    count = request.app.state.repository.remove_items_from_album(album_id, payload.media_ids)
    return AlbumItemsMutationResponse(affected_count=count)


# --- Duplicate Detection & Review ---


@router.post(
    "/duplicates/scan",
    response_model=DuplicateScanResponse,
    dependencies=[SessionAuth],
)
async def run_duplicate_scan(
    request: Request,
    payload: DuplicateScanRequest | None = None,
) -> DuplicateScanResponse:
    max_hamming = payload.max_hamming if payload is not None else 8
    summary = await asyncio.to_thread(
        scan_duplicates,
        request.app.state.db,
        request.app.state.config.thumbnails_dir,
        max_hamming=max_hamming,
    )
    resp = DuplicateScanResponse(
        exact_groups=summary.exact_groups,
        near_groups=summary.near_groups,
        total_open_groups=summary.total_open_groups,
        dismissed_preserved=summary.dismissed_preserved,
        phashes_backfilled=summary.phashes_backfilled,
    )
    await request.app.state.event_hub.publish("duplicates.scanned", resp.model_dump(mode="json"))
    return resp


@router.get(
    "/duplicates",
    response_model=list[DuplicateGroupResponse],
    dependencies=[SessionAuth],
)
def list_duplicates(
    request: Request,
    match_type: Literal["exact", "near"] | None = Query(default=None),
    group_status: Literal["open", "dismissed", "resolved"] = Query(default="open", alias="status"),
) -> list[DuplicateGroupResponse]:
    groups = request.app.state.repository.list_duplicate_groups(
        match_type=match_type,
        status=group_status,
    )
    return [_to_duplicate_group_response(g) for g in groups]


@router.post(
    "/duplicates/{group_id}/dismiss",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[SessionAuth],
)
def dismiss_duplicate_group(group_id: str, request: Request) -> None:
    if not request.app.state.repository.dismiss_duplicate_group(group_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Duplicate group '{group_id}' not found.",
        )


# --- Optional Non-Destructive Copy-In Import Wizard ---


@router.post(
    "/import/preview",
    response_model=ImportPreviewResponse,
    dependencies=[SessionAuth],
)
async def import_preview(
    payload: ImportPreviewRequest,
    request: Request,
) -> ImportPreviewResponse:
    try:
        result = await asyncio.to_thread(
            preview_import,
            request.app.state.db,
            Path(payload.import_dir).expanduser(),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return ImportPreviewResponse(
        import_dir=result.import_dir,
        total_found=result.total_found,
        new_count=result.new_count,
        duplicate_skipped_count=result.duplicate_skipped_count,
        total_new_bytes=result.total_new_bytes,
        sample_new_files=result.sample_new_files,
    )


@router.post(
    "/import/execute",
    response_model=ImportExecuteResponse,
    dependencies=[SessionAuth],
)
async def import_execute(
    payload: ImportExecuteRequest,
    request: Request,
) -> ImportExecuteResponse:
    try:
        result = await asyncio.to_thread(
            execute_import,
            request.app.state.db,
            Path(payload.import_dir).expanduser(),
            payload.target_source_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if payload.auto_sync and result.copied_count > 0:
        await request.app.state.sync_manager.start(source_id=payload.target_source_id)

    resp = ImportExecuteResponse(
        target_source_id=result.target_source_id,
        target_source_name=result.target_source_name,
        copied_count=result.copied_count,
        skipped_duplicates=result.skipped_duplicates,
        failed_count=result.failed_count,
        errors=result.errors,
    )
    await request.app.state.event_hub.publish("import.completed", resp.model_dump(mode="json"))
    return resp


# --- Milestone 3: Local AI Indexing & Hybrid Search ---


@router.get("/ai/status", response_model=AiOverviewResponse, dependencies=[SessionAuth])
def get_ai_status(request: Request) -> AiOverviewResponse:
    overview = request.app.state.ai_manager.get_overview()
    return AiOverviewResponse.model_validate(overview)


@router.post("/ai/index", response_model=AiJobStatusResponse, dependencies=[SessionAuth])
async def start_ai_indexing(
    request: Request,
    payload: AiIndexStartRequest | None = None,
) -> AiJobStatusResponse:
    mode = payload.mode if payload is not None else "embeddings"
    try:
        snapshot = await request.app.state.ai_manager.start(mode=mode)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return AiJobStatusResponse.model_validate(snapshot.to_dict())


@router.post("/ai/pause", response_model=AiJobStatusResponse, dependencies=[SessionAuth])
async def pause_ai_indexing(request: Request) -> AiJobStatusResponse:
    snapshot = await request.app.state.ai_manager.pause()
    return AiJobStatusResponse.model_validate(snapshot.to_dict())


@router.post("/ai/resume", response_model=AiJobStatusResponse, dependencies=[SessionAuth])
async def resume_ai_indexing(request: Request) -> AiJobStatusResponse:
    snapshot = await request.app.state.ai_manager.resume()
    return AiJobStatusResponse.model_validate(snapshot.to_dict())


@router.post("/ai/cancel", response_model=AiJobStatusResponse, dependencies=[SessionAuth])
async def cancel_ai_indexing(request: Request) -> AiJobStatusResponse:
    snapshot = await request.app.state.ai_manager.cancel()
    return AiJobStatusResponse.model_validate(snapshot.to_dict())


@router.post(
    "/search/hybrid",
    response_model=HybridSearchResponse,
    dependencies=[SessionAuth],
)
async def hybrid_search(
    payload: HybridSearchRequest,
    request: Request,
) -> HybridSearchResponse:
    result = await asyncio.to_thread(
        request.app.state.hybrid_search.search,
        payload.query,
        limit=payload.limit,
        disabled_kinds=set(payload.disabled_kinds),
    )
    return HybridSearchResponse(
        raw_query=result.parsed.raw_query,
        visual_query=result.parsed.visual_query,
        chips=[
            ParsedChipResponse(kind=c.kind, label=c.label, value=c.value)
            for c in result.parsed.chips
        ],
        hits=[
            HybridSearchHitResponse(
                media=_to_media_item_response(h.media),
                score=h.score,
                vector_similarity=h.vector_similarity,
                fts_matched=h.fts_matched,
                match_reasons=h.match_reasons,
                matched_timestamp_ms=h.matched_timestamp_ms,
            )
            for h in result.hits
        ],
        total=result.total,
        used_vector_search=result.used_vector_search,
        used_fts_search=result.used_fts_search,
        model_ready=result.model_ready,
        indexed_vectors=result.indexed_vectors,
        latency_ms=result.latency_ms,
    )


# --- Milestone 4: People, Face Organization & Biometric Privacy ---


@router.get("/people", response_model=list[PersonResponse], dependencies=[SessionAuth])
def list_people(
    request: Request,
    include_hidden: bool = Query(default=False),
) -> list[PersonResponse]:
    people = request.app.state.repository.list_people(include_hidden=include_hidden)
    return [_to_person_response(p) for p in people]


@router.patch("/people/{person_id}", response_model=PersonResponse, dependencies=[SessionAuth])
async def patch_person(
    person_id: str,
    payload: PersonPatchRequest,
    request: Request,
) -> PersonResponse:
    updates = payload.model_dump(exclude_unset=True)
    person = request.app.state.repository.update_person(person_id, updates)
    if person is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Person '{person_id}' not found.",
        )
    resp = _to_person_response(person)
    await request.app.state.event_hub.publish("person.updated", resp.model_dump(mode="json"))
    return resp


@router.get(
    "/people/{person_id}/faces",
    response_model=list[FaceDetectionResponse],
    dependencies=[SessionAuth],
)
def list_person_faces(person_id: str, request: Request) -> list[FaceDetectionResponse]:
    faces = request.app.state.repository.list_person_faces(person_id)
    return [_to_face_response(f) for f in faces]


@router.post("/people/merge", response_model=PersonResponse, dependencies=[SessionAuth])
async def merge_people(
    payload: PeopleMergeRequest,
    request: Request,
) -> PersonResponse:
    try:
        merged = request.app.state.repository.merge_people(
            target_person_id=payload.target_person_id,
            source_person_ids=payload.source_person_ids,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    resp = _to_person_response(merged)
    await request.app.state.event_hub.publish("people.merged", resp.model_dump(mode="json"))
    return resp


@router.post(
    "/people/{person_id}/detach-faces",
    response_model=PersonResponse,
    dependencies=[SessionAuth],
)
async def detach_faces(
    person_id: str,
    payload: DetachFacesRequest,
    request: Request,
) -> PersonResponse:
    try:
        dest = request.app.state.repository.detach_faces(
            person_id=person_id,
            face_ids=payload.face_ids,
            target_person_id=payload.target_person_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    resp = _to_person_response(dest)
    await request.app.state.event_hub.publish("people.split", resp.model_dump(mode="json"))
    return resp


@router.post("/faces/ignore", response_model=IgnoreFacesResponse, dependencies=[SessionAuth])
def ignore_faces(payload: IgnoreFacesRequest, request: Request) -> IgnoreFacesResponse:
    count = request.app.state.repository.ignore_faces(payload.face_ids)
    return IgnoreFacesResponse(ignored_count=count)


@router.get("/faces/{face_id}/crop", dependencies=[SessionAuth])
def get_face_crop(face_id: str, request: Request) -> FileResponse:
    # Restrict face_id strictly to safe filename characters (UUID)
    if "/" in face_id or "\\" in face_id or ".." in face_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid face ID.")
    crop_path = request.app.state.config.face_crops_dir / f"{face_id}.webp"
    if not crop_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Face crop not found.")
    return FileResponse(
        crop_path,
        media_type="image/webp",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.post("/people/recluster", response_model=ReclusterResponse, dependencies=[SessionAuth])
async def recluster_people(
    request: Request,
    payload: ReclusterRequest | None = None,
) -> ReclusterResponse:
    rebuild_auto = payload.rebuild_auto if payload is not None else False
    sim_threshold = payload.sim_threshold if payload is not None else 0.58
    summary = await asyncio.to_thread(
        cluster_faces,
        request.app.state.db,
        request.app.state.biometric_store,
        sim_threshold=sim_threshold,
        rebuild_auto=rebuild_auto,
    )
    return ReclusterResponse(
        faces_considered=summary.faces_considered,
        assigned_to_existing=summary.assigned_to_existing,
        new_people_created=summary.new_people_created,
        total_people=summary.total_people,
    )


@router.post(
    "/people/purge-biometrics",
    response_model=PurgeBiometricsResponse,
    dependencies=[SessionAuth],
)
async def purge_biometrics(
    payload: PurgeBiometricsRequest,
    request: Request,
) -> PurgeBiometricsResponse:
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to purge biometric data.",
        )
    if request.app.state.ai_manager.is_active:
        await request.app.state.ai_manager.cancel()

    counts = await asyncio.to_thread(
        request.app.state.repository.purge_all_biometrics,
        biometric_store=request.app.state.biometric_store,
        face_crops_dir=request.app.state.config.face_crops_dir,
    )
    await request.app.state.event_hub.publish("biometrics.purged", counts)
    return PurgeBiometricsResponse(**counts)


@router.post(
    "/people/clear-names",
    response_model=ClearPersonNamesResponse,
    dependencies=[SessionAuth],
)
async def clear_all_person_names(
    payload: ClearPersonNamesRequest,
    request: Request,
) -> ClearPersonNamesResponse:
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to clear all names.",
        )
    result = request.app.state.repository.clear_all_person_names()
    await request.app.state.event_hub.publish("people.names_cleared", result)
    return ClearPersonNamesResponse(**result)


@router.delete(
    "/people/{person_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[SessionAuth],
)
async def delete_empty_person(person_id: str, request: Request) -> None:
    try:
        removed = request.app.state.repository.delete_empty_person(person_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Person '{person_id}' not found.",
        )
    await request.app.state.event_hub.publish("person.deleted", {"id": person_id})


# --- Milestone 5: Memories & Auto-Collections ---


@router.get("/memories", response_model=list[MemoryResponse], dependencies=[SessionAuth])
def list_memories(
    request: Request,
    include_dismissed: bool = False,
    memory_type: MemoryTypeLiteral | None = None,
) -> list[MemoryResponse]:
    items = request.app.state.repository.list_memories(
        include_dismissed=include_dismissed,
        memory_type=memory_type,
    )
    return [_to_memory_response(m) for m in items]


@router.post(
    "/memories/generate",
    response_model=MemoryGenerateResponse,
    dependencies=[SessionAuth],
)
async def generate_memories_route(request: Request) -> MemoryGenerateResponse:
    summary = await asyncio.to_thread(generate_memories, request.app.state.db)
    resp = MemoryGenerateResponse(
        created=summary.created,
        updated=summary.updated,
        skipped_dismissed=summary.skipped_dismissed,
        total_active=summary.total_active,
    )
    await request.app.state.event_hub.publish("memories.generated", resp.model_dump(mode="json"))
    return resp


@router.get(
    "/memories/{memory_id}",
    response_model=MemoryDetailResponse,
    dependencies=[SessionAuth],
)
def get_memory_detail(memory_id: str, request: Request) -> MemoryDetailResponse:
    detail = request.app.state.repository.get_memory_detail(memory_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Memory '{memory_id}' not found.",
        )
    return MemoryDetailResponse(
        memory=_to_memory_response(detail.memory),
        items=[_to_media_item_response(item) for item in detail.items],
    )


@router.patch(
    "/memories/{memory_id}",
    response_model=MemoryResponse,
    dependencies=[SessionAuth],
)
async def patch_memory(
    memory_id: str,
    payload: MemoryPatchRequest,
    request: Request,
) -> MemoryResponse:
    updates = payload.model_dump(exclude_unset=True)
    updated = request.app.state.repository.update_memory(memory_id, updates)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Memory '{memory_id}' not found.",
        )
    resp = _to_memory_response(updated)
    await request.app.state.event_hub.publish("memory.updated", resp.model_dump(mode="json"))
    return resp


@router.delete(
    "/memories/{memory_id}/items/{media_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[SessionAuth],
)
async def remove_memory_item(memory_id: str, media_id: str, request: Request) -> None:
    if not request.app.state.repository.remove_item_from_memory(memory_id, media_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Memory item not found.",
        )
    await request.app.state.event_hub.publish(
        "memory.item_removed", {"memory_id": memory_id, "media_id": media_id}
    )


# --- Milestone 6: Automated Backups, Portable Export & Maintenance Center ---


@router.get(
    "/maintenance/health-report",
    response_model=HealthReportResponse,
    dependencies=[SessionAuth],
)
async def get_maintenance_health_report(request: Request) -> HealthReportResponse:
    report = await asyncio.to_thread(
        run_health_report,
        request.app.state.db,
        request.app.state.config,
    )
    return HealthReportResponse.model_validate(report)


@router.get(
    "/maintenance/backups",
    response_model=list[BackupSnapshotResponse],
    dependencies=[SessionAuth],
)
def get_backups_list(request: Request) -> list[BackupSnapshotResponse]:
    snaps = list_backups(request.app.state.config.backups_dir)
    return [
        BackupSnapshotResponse(
            filename=s.filename,
            path=s.path,
            size_bytes=s.size_bytes,
            sha256=s.sha256,
            created_at=s.created_at,
            reason=s.reason,
            media_count=s.media_count,
            albums_count=s.albums_count,
            people_count=s.people_count,
        )
        for s in snaps
    ]


@router.post(
    "/maintenance/backups",
    response_model=BackupSnapshotResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[SessionAuth],
)
async def create_backup_snapshot(
    request: Request,
    payload: BackupCreateRequest | None = None,
) -> BackupSnapshotResponse:
    reason = payload.reason if payload is not None else "manual"
    snap = await asyncio.to_thread(
        create_online_backup,
        request.app.state.db,
        request.app.state.config.backups_dir,
        reason=reason,
    )
    resp = BackupSnapshotResponse(
        filename=snap.filename,
        path=snap.path,
        size_bytes=snap.size_bytes,
        sha256=snap.sha256,
        created_at=snap.created_at,
        reason=snap.reason,
        media_count=snap.media_count,
        albums_count=snap.albums_count,
        people_count=snap.people_count,
    )
    await request.app.state.event_hub.publish("backup.created", resp.model_dump(mode="json"))
    return resp


@router.post(
    "/maintenance/backups/restore",
    response_model=BackupRestoreResponse,
    dependencies=[SessionAuth],
)
async def restore_backup_snapshot(
    payload: BackupRestoreRequest,
    request: Request,
) -> BackupRestoreResponse:
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to restore a backup.",
        )
    if request.app.state.ai_manager.is_active:
        await request.app.state.ai_manager.cancel()
    if request.app.state.sync_manager.is_active:
        await request.app.state.sync_manager.cancel()

    try:
        result = await asyncio.to_thread(
            restore_backup,
            request.app.state.db,
            request.app.state.config.backups_dir,
            payload.filename,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await request.app.state.event_hub.publish("backup.restored", result)
    return BackupRestoreResponse.model_validate(result)


@router.get("/maintenance/export-curation", dependencies=[SessionAuth])
async def export_curation_route(request: Request) -> JSONResponse:
    data = await asyncio.to_thread(
        export_curation_json,
        request.app.state.db,
        request.app.state.settings,
    )
    stamp = time.strftime("%Y%m%d")
    return JSONResponse(
        content=data,
        headers={
            "Content-Disposition": f'attachment; filename="photolibrary-curation-{stamp}.json"'
        },
    )


@router.post(
    "/maintenance/import-curation",
    response_model=CurationImportResponse,
    dependencies=[SessionAuth],
)
async def import_curation_route(request: Request) -> CurationImportResponse:
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Curation payload must be a JSON object.")
        counts = await asyncio.to_thread(import_curation_json, request.app.state.db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await request.app.state.event_hub.publish("curation.imported", counts)
    return CurationImportResponse(**counts)


@router.post(
    "/maintenance/cleanup-cache",
    response_model=CacheCleanupResponse,
    dependencies=[SessionAuth],
)
async def cleanup_cache_route(request: Request) -> CacheCleanupResponse:
    counts = await asyncio.to_thread(
        cleanup_orphan_cache,
        request.app.state.db,
        request.app.state.config,
    )
    return CacheCleanupResponse(**counts)


@router.post(
    "/maintenance/purge-missing",
    response_model=PurgeMissingResponse,
    dependencies=[SessionAuth],
)
async def purge_missing_route(request: Request) -> PurgeMissingResponse:
    counts = await asyncio.to_thread(
        purge_missing_catalog_entries,
        request.app.state.db,
        request.app.state.vector_store,
        request.app.state.video_vector_store,
    )
    return PurgeMissingResponse(**counts)


@router.post(
    "/maintenance/rebuild-vectors",
    response_model=ResetVectorsResponse,
    dependencies=[SessionAuth],
)
async def reset_vectors_route(
    payload: ResetVectorsRequest,
    request: Request,
) -> ResetVectorsResponse:
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to reset vector indexes.",
        )
    if request.app.state.ai_manager.is_active:
        await request.app.state.ai_manager.cancel()
    counts = await asyncio.to_thread(
        reset_vector_indexes,
        request.app.state.db,
        request.app.state.vector_store,
        request.app.state.video_vector_store,
    )
    return ResetVectorsResponse(**counts)


@router.post(
    "/maintenance/optimize-db",
    response_model=OptimizeDbResponse,
    dependencies=[SessionAuth],
)
async def optimize_db_route(request: Request) -> OptimizeDbResponse:
    counts = await asyncio.to_thread(optimize_database, request.app.state.db)
    return OptimizeDbResponse(**counts)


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
