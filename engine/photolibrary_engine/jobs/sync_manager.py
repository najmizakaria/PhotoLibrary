"""Async background supervisor for resumable, pauseable multi-source sync jobs."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ..db.connection import DatabaseManager
from ..events import EventHub
from ..scanner.sync import SyncEngine, SyncStats
from .eta import ProgressEtaEstimator

SyncRunState = Literal["idle", "running", "paused", "cancelling", "completed", "failed"]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class SyncStateSnapshot:
    state: SyncRunState
    source_id: str | None
    started_at: str | None
    finished_at: str | None
    last_error: str | None
    stats: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "source_id": self.source_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "last_error": self.last_error,
            "stats": self.stats,
        }


class SyncManager:
    """Coordinates background sync execution and broadcasts WebSocket progress updates."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        thumbnails_dir: Path,
        event_hub: EventHub,
    ) -> None:
        self._db = db
        self._thumbnails_dir = thumbnails_dir
        self._event_hub = event_hub
        self._task: asyncio.Task[None] | None = None
        self._pause_event = threading.Event()
        self._cancel_event = threading.Event()
        self._eta: ProgressEtaEstimator | None = None
        self._snapshot = SyncStateSnapshot(
            state="idle",
            source_id=None,
            started_at=None,
            finished_at=None,
            last_error=None,
            stats=SyncStats().to_dict(),
        )

    @property
    def is_active(self) -> bool:
        return self._task is not None and not self._task.done()

    def get_snapshot(self) -> SyncStateSnapshot:
        return self._snapshot

    async def start(self, source_id: str | None = None) -> SyncStateSnapshot:
        """Launch a non-blocking background sync across all sources or one source."""
        if self.is_active:
            return self._snapshot

        self._pause_event.clear()
        self._cancel_event.clear()
        self._eta = ProgressEtaEstimator()
        self._snapshot = SyncStateSnapshot(
            state="running",
            source_id=source_id,
            started_at=_utc_now(),
            finished_at=None,
            last_error=None,
            stats=SyncStats(stage="discovering").to_dict(),
        )
        await self._event_hub.publish("sync.started", self._snapshot.to_dict())

        loop = asyncio.get_running_loop()

        def _handle_progress(stats: SyncStats) -> None:
            if self._eta is not None:
                is_processing = stats.stage == "processing" and stats.stage_total > 0
                stage_key = f"{stats.current_source or ''}:{stats.stage}"
                snap = self._eta.update(
                    completed=stats.stage_processed if is_processing else 0,
                    total=stats.stage_total if is_processing else 0,
                    stage=stage_key,
                    estimatable=is_processing,
                )
                stats.elapsed_seconds = snap.elapsed_seconds
                stats.eta_seconds = snap.eta_seconds
                stats.items_per_second = snap.items_per_second
                stats.estimated_finish_at = snap.estimated_finish_at

            self._snapshot.stats = stats.to_dict()
            payload = self._snapshot.to_dict()

            def _schedule_publish(data: dict[str, object] = payload) -> None:
                asyncio.create_task(self._event_hub.publish("sync.progress", data))

            loop.call_soon_threadsafe(_schedule_publish)

        async def _runner() -> None:
            engine = SyncEngine(
                db=self._db,
                thumbnails_dir=self._thumbnails_dir,
                pause_event=self._pause_event,
                cancel_event=self._cancel_event,
                on_progress=_handle_progress,
            )
            try:
                final_stats = await asyncio.to_thread(engine.sync_sources, source_id)
                if self._eta is not None:
                    done_snap = self._eta.finish()
                    final_stats.elapsed_seconds = done_snap.elapsed_seconds
                    final_stats.eta_seconds = 0.0
                    final_stats.items_per_second = done_snap.items_per_second
                    final_stats.estimated_finish_at = done_snap.estimated_finish_at
                self._snapshot.stats = final_stats.to_dict()
                self._snapshot.finished_at = _utc_now()
                self._snapshot.state = "idle" if self._cancel_event.is_set() else "completed"
                await self._event_hub.publish("sync.completed", self._snapshot.to_dict())
            except Exception as exc:
                self._snapshot.finished_at = _utc_now()
                self._snapshot.state = "failed"
                self._snapshot.last_error = str(exc)
                await self._event_hub.publish("sync.failed", self._snapshot.to_dict())

        self._task = asyncio.create_task(_runner())
        return self._snapshot

    async def pause(self) -> SyncStateSnapshot:
        if self.is_active and not self._pause_event.is_set():
            self._pause_event.set()
            if self._eta is not None:
                paused_snap = self._eta.pause()
                self._snapshot.stats.update(paused_snap.to_dict())
            self._snapshot.state = "paused"
            await self._event_hub.publish("sync.paused", self._snapshot.to_dict())
        return self._snapshot

    async def resume(self) -> SyncStateSnapshot:
        if self.is_active and self._pause_event.is_set():
            self._pause_event.clear()
            if self._eta is not None:
                self._eta.resume()
            self._snapshot.state = "running"
            await self._event_hub.publish("sync.resumed", self._snapshot.to_dict())
        return self._snapshot

    async def cancel(self) -> SyncStateSnapshot:
        if self.is_active:
            self._cancel_event.set()
            self._pause_event.clear()
            self._snapshot.state = "cancelling"
            await self._event_hub.publish("sync.cancelling", self._snapshot.to_dict())
        return self._snapshot

    async def shutdown(self) -> None:
        if self._task is not None and not self._task.done():
            self._cancel_event.set()
            self._pause_event.clear()
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except TimeoutError:
                self._task.cancel()
