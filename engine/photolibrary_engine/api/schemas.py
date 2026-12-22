"""Pydantic v2 request and response schemas for the local loopback API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..config import ResourceProfile, UserSettings


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    pid: int
    uptime_seconds: float
    schema_version: int
    journal_mode: str


class CatalogSummaryResponse(BaseModel):
    schema_version: int
    journal_mode: str
    sources_count: int
    media_count: int
    albums_count: int
    people_count: int


class EngineStatusResponse(BaseModel):
    version: str
    pid: int
    uptime_seconds: float
    app_data_root: str
    database_path: str
    thumbnails_dir: str
    websocket_clients: int
    catalog: CatalogSummaryResponse
    settings: UserSettings


class SettingsPatchRequest(BaseModel):
    default_originals_root: str | None = None
    resource_profile: ResourceProfile | None = None
    max_worker_threads: int | None = Field(default=None, ge=1, le=64)
    pause_on_battery: bool | None = None
    biometrics_enabled: bool | None = None
    safe_delete_mode: Literal["recycle_bin", "quarantine"] | None = None


class SourceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_type: Literal["managed", "external"] = "managed"
    root_path: str = Field(min_length=1)
    volume_guid: str | None = None
    volume_label: str | None = None


class SourceResponse(BaseModel):
    id: str
    name: str
    source_type: Literal["managed", "external"]
    volume_guid: str | None
    volume_label: str | None
    root_path: str
    status: Literal["online", "offline", "scanning"]
    last_scan_started_at: str | None
    last_scan_completed_at: str | None
    created_at: str
    updated_at: str


class ShutdownResponse(BaseModel):
    status: Literal["shutting_down"] = "shutting_down"


class FolderPickResponse(BaseModel):
    path: str | None = None
    cancelled: bool = False
