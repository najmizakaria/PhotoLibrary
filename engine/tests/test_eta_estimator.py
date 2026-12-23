"""Unit tests for pause-safe, stage-aware sliding-window job ETA estimation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from photolibrary_engine.jobs.eta import ProgressEtaEstimator


def test_eta_warmup_and_steady_throughput_prediction() -> None:
    now_mono = [100.0]
    base_wall = datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC)

    eta = ProgressEtaEstimator(
        clock=lambda: now_mono[0],
        wall_clock=lambda: base_wall + timedelta(seconds=now_mono[0] - 100.0),
    )

    # First second (< warmup_seconds) stays None so UI shows "Estimating..."
    now_mono[0] += 1.0
    s1 = eta.update(completed=10, total=1000, stage="processing")
    assert s1.elapsed_seconds == 1.0
    assert s1.eta_seconds is None

    # After steady 10 items/sec for 10s (100 of 1000 completed), ~90s remaining
    for step in range(2, 11):
        now_mono[0] = 100.0 + step
        snap = eta.update(completed=step * 10, total=1000, stage="processing")

    assert snap.elapsed_seconds == 10.0
    assert snap.items_per_second is not None and 9.5 <= snap.items_per_second <= 10.5
    assert snap.eta_seconds is not None and 85.0 <= snap.eta_seconds <= 95.0
    assert snap.estimated_finish_at is not None
    finish_dt = datetime.fromisoformat(snap.estimated_finish_at)
    expected_dt = base_wall + timedelta(seconds=100.0)
    assert abs((finish_dt - expected_dt).total_seconds()) <= 5.0


def test_eta_pause_and_resume_freezes_active_clock() -> None:
    now_mono = [0.0]
    base_wall = datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC)

    eta = ProgressEtaEstimator(
        clock=lambda: now_mono[0],
        wall_clock=lambda: base_wall + timedelta(seconds=now_mono[0]),
    )

    # Run at 10 items/sec for 5 seconds
    for sec in range(1, 6):
        now_mono[0] = float(sec)
        eta.update(completed=sec * 10, total=200, stage="ocr")

    paused = eta.pause()
    assert paused.elapsed_seconds == 5.0
    assert paused.estimated_finish_at is None

    # Stay paused for 30 full minutes (1800 seconds)
    now_mono[0] += 1800.0
    eta.resume()

    # Continue running at 10 items/sec for 5 more seconds
    for i in range(1, 6):
        now_mono[0] += 1.0
        snap = eta.update(completed=50 + i * 10, total=200, stage="ocr")

    # Active elapsed must be 10s (NOT 1810s!), and remaining ~10s for 100 remaining items
    assert snap.elapsed_seconds == 10.0
    assert snap.items_per_second is not None and 9.5 <= snap.items_per_second <= 10.5
    assert snap.eta_seconds is not None and 9.0 <= snap.eta_seconds <= 11.0


def test_eta_stage_transition_resets_throughput_window() -> None:
    now_mono = [0.0]
    eta = ProgressEtaEstimator(clock=lambda: now_mono[0])

    # Non-estimatable discovery stage runs for 4s
    now_mono[0] = 4.0
    disc = eta.update(completed=0, total=0, stage="discovering", estimatable=False)
    assert disc.elapsed_seconds == 4.0
    assert disc.eta_seconds is None

    # Processing stage starts at 5 items/sec
    eta.update(completed=0, total=100, stage="processing", estimatable=True)
    for sec in range(1, 5):
        now_mono[0] = 4.0 + sec
        snap = eta.update(completed=sec * 5, total=100, stage="processing", estimatable=True)

    # Total elapsed includes discovery (8s), while rate strictly reflects Stage 2 (5/sec -> ~16s)
    assert snap.elapsed_seconds == 8.0
    assert snap.items_per_second is not None and 4.5 <= snap.items_per_second <= 5.5
    assert snap.eta_seconds is not None and 14.5 <= snap.eta_seconds <= 17.5


def test_eta_slow_video_indexing_estimates_after_first_video() -> None:
    now_mono = [0.0]
    eta = ProgressEtaEstimator(clock=lambda: now_mono[0])

    # Seed stage start at t=0
    eta.update(completed=0, total=10, stage="videos", estimatable=True)
    # 1 slow video finishes after 6 seconds (>= slow_warmup_seconds=5.0)
    now_mono[0] = 6.0
    snap = eta.update(completed=1, total=10, stage="videos", estimatable=True)
    assert snap.items_per_second is not None and 0.15 <= snap.items_per_second <= 0.18
    assert snap.eta_seconds is not None and 50.0 <= snap.eta_seconds <= 58.0
