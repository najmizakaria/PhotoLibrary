"""Pause-safe, stage-aware sliding-window ETA estimator for background jobs."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class EtaSnapshot:
    """Computed timing telemetry safe to serialize into job status payloads."""

    elapsed_seconds: float
    eta_seconds: float | None
    items_per_second: float | None
    estimated_finish_at: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "elapsed_seconds": self.elapsed_seconds,
            "eta_seconds": self.eta_seconds,
            "items_per_second": self.items_per_second,
            "estimated_finish_at": self.estimated_finish_at,
        }


class ProgressEtaEstimator:
    """Smooth, pause-safe ETA estimator with stage-aware sliding window & EWMA damping."""

    def __init__(
        self,
        *,
        window_seconds: float = 25.0,
        warmup_seconds: float = 2.5,
        warmup_items: int = 3,
        slow_warmup_seconds: float = 5.0,
        ewma_alpha: float = 0.35,
        clock: Callable[[], float] | None = None,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._window_seconds = window_seconds
        self._warmup_seconds = warmup_seconds
        self._warmup_items = warmup_items
        self._slow_warmup_seconds = slow_warmup_seconds
        self._ewma_alpha = ewma_alpha
        self._clock = clock or time.monotonic
        self._wall_clock = wall_clock or (lambda: datetime.now(UTC))

        self._active_elapsed: float = 0.0
        self._stage_active_elapsed: float = 0.0
        self._last_tick: float | None = self._clock()
        self._paused: bool = False

        self._stage: str = ""
        self._samples: deque[tuple[float, int]] = deque()
        self._ewma_rate: float | None = None
        self._last_snapshot = EtaSnapshot(
            elapsed_seconds=0.0,
            eta_seconds=None,
            items_per_second=None,
            estimated_finish_at=None,
        )

    def _advance_clock(self) -> None:
        if self._paused or self._last_tick is None:
            return
        now = self._clock()
        dt = max(0.0, now - self._last_tick)
        self._active_elapsed += dt
        self._stage_active_elapsed += dt
        self._last_tick = now

    def pause(self) -> EtaSnapshot:
        """Freeze active elapsed timer while the job is paused or waiting on battery."""
        self._advance_clock()
        self._paused = True
        self._last_tick = None
        self._last_snapshot = EtaSnapshot(
            elapsed_seconds=round(self._active_elapsed, 1),
            eta_seconds=self._last_snapshot.eta_seconds,
            items_per_second=self._last_snapshot.items_per_second,
            estimated_finish_at=None,
        )
        return self._last_snapshot

    def resume(self) -> None:
        """Resume active elapsed timer without counting paused duration."""
        if not self._paused:
            return
        self._paused = False
        self._last_tick = self._clock()

    def set_stage(self, stage: str) -> None:
        """Reset per-stage throughput window when transitioning between distinct stages."""
        self._advance_clock()
        if stage == self._stage:
            return
        self._stage = stage
        self._stage_active_elapsed = 0.0
        self._samples.clear()
        self._ewma_rate = None

    def update(
        self,
        *,
        completed: int,
        total: int,
        stage: str | None = None,
        estimatable: bool = True,
    ) -> EtaSnapshot:
        """Record progress and compute smoothed throughput, remaining seconds & finish clock."""
        self._advance_clock()
        if stage is not None and stage != self._stage:
            self.set_stage(stage)

        elapsed = round(self._active_elapsed, 1)
        if not estimatable or total <= 0:
            self._last_snapshot = EtaSnapshot(
                elapsed_seconds=elapsed,
                eta_seconds=None,
                items_per_second=None,
                estimated_finish_at=None,
            )
            return self._last_snapshot

        clamped_completed = max(0, min(completed, total))
        now_stage = self._stage_active_elapsed

        # Seed baseline anchor sample at start of stage
        if not self._samples:
            self._samples.append((now_stage, clamped_completed))
        else:
            prev_t, prev_c = self._samples[-1]
            if clamped_completed < prev_c:
                # Counter reset inside same stage: restart window cleanly
                self._samples.clear()
                self._ewma_rate = None
                self._stage_active_elapsed = 0.0
                now_stage = 0.0
                self._samples.append((0.0, clamped_completed))
            elif clamped_completed > prev_c or (now_stage - prev_t) >= 0.5:
                self._samples.append((now_stage, clamped_completed))

        # Keep sliding window bounded while retaining at least 2 points when available
        cutoff = now_stage - self._window_seconds
        while len(self._samples) > 2 and self._samples[1][0] <= cutoff:
            self._samples.popleft()

        if clamped_completed >= total:
            rate = self._ewma_rate
            finish_iso = None if self._paused else self._wall_clock().isoformat()
            self._last_snapshot = EtaSnapshot(
                elapsed_seconds=elapsed,
                eta_seconds=0.0,
                items_per_second=round(rate, 2) if rate is not None else None,
                estimated_finish_at=finish_iso,
            )
            return self._last_snapshot

        first_t, first_c = self._samples[0]
        delta_t = now_stage - first_t
        delta_items = clamped_completed - first_c

        ready_fast = delta_items >= self._warmup_items and now_stage >= self._warmup_seconds
        ready_slow = delta_items >= 1 and now_stage >= self._slow_warmup_seconds
        if delta_t <= 0.0 or delta_items <= 0 or not (ready_fast or ready_slow):
            self._last_snapshot = EtaSnapshot(
                elapsed_seconds=elapsed,
                eta_seconds=None,
                items_per_second=None,
                estimated_finish_at=None,
            )
            return self._last_snapshot

        window_rate = delta_items / delta_t
        if self._ewma_rate is None:
            self._ewma_rate = window_rate
        else:
            self._ewma_rate = (
                self._ewma_alpha * window_rate + (1.0 - self._ewma_alpha) * self._ewma_rate
            )

        rate = self._ewma_rate
        if rate <= 1e-6:
            self._last_snapshot = EtaSnapshot(
                elapsed_seconds=elapsed,
                eta_seconds=None,
                items_per_second=None,
                estimated_finish_at=None,
            )
            return self._last_snapshot

        remaining = total - clamped_completed
        eta_sec = round(remaining / rate, 1)
        finish_iso = (
            None
            if self._paused
            else (self._wall_clock() + timedelta(seconds=eta_sec)).isoformat()
        )
        self._last_snapshot = EtaSnapshot(
            elapsed_seconds=elapsed,
            eta_seconds=eta_sec,
            items_per_second=round(rate, 2),
            estimated_finish_at=finish_iso,
        )
        return self._last_snapshot

    def finish(self) -> EtaSnapshot:
        """Finalize elapsed clock when a job completes or stops."""
        self._advance_clock()
        self._paused = True
        self._last_tick = None
        self._last_snapshot = EtaSnapshot(
            elapsed_seconds=round(self._active_elapsed, 1),
            eta_seconds=0.0,
            items_per_second=self._last_snapshot.items_per_second,
            estimated_finish_at=self._wall_clock().isoformat(),
        )
        return self._last_snapshot
