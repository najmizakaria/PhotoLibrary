"""Automatic local Memories generator (On This Day, Yearly, Trips, Burst Events, People)."""

from __future__ import annotations

import math
import sqlite3
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from ..db.connection import DatabaseManager


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class MemoryGenerationSummary:
    created: int
    updated: int
    skipped_dismissed: int
    total_active: int


@dataclass
class _MediaCandidate:
    id: str
    media_type: str
    captured_date: date
    captured_iso: str
    year: int
    month: int
    day: int
    geo_country: str | None
    geo_state: str | None
    geo_city: str | None
    width: int
    height: int
    blur_score: float
    aesthetic_score: float
    is_favorite: bool
    has_faces: bool
    quality_rank: float


@dataclass
class _GeneratedMemorySpec:
    source_key: str
    memory_type: str  # 'on_this_day' | 'yearly' | 'trip' | 'event' | 'person'
    title: str
    subtitle: str
    start_date: str
    end_date: str
    cover_media_id: str
    items: list[tuple[str, float]]  # [(media_id, rank_score)]


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _compute_quality_rank(
    *,
    media_type: str,
    width: int,
    height: int,
    blur_score: float,
    aesthetic_score: float,
    is_favorite: bool,
    has_faces: bool,
) -> float:
    score = 0.0
    if is_favorite:
        score += 30.0
    if blur_score > 0:
        score += min(25.0, math.log1p(blur_score) * 4.0)
    if aesthetic_score > 0:
        score += aesthetic_score * 10.0
    max_edge = max(width, height)
    if max_edge >= 1200:
        score += 8.0
    elif max_edge >= 600:
        score += 4.0
    if media_type == "photo":
        score += 5.0
    if has_faces:
        score += 4.0
    return round(score, 3)


def _pick_best_cover(items: list[_MediaCandidate]) -> str:
    best = max(
        items,
        key=lambda c: (1 if c.media_type == "photo" else 0, c.quality_rank, c.captured_iso),
    )
    return best.id


def _format_date_label(start: date, end: date) -> str:
    if start == end:
        return start.strftime("%b %d, %Y")
    if start.year == end.year and start.month == end.month:
        return f"{start.strftime('%b %d')} – {end.strftime('%d, %Y')}"
    if start.year == end.year:
        return f"{start.strftime('%b %d')} – {end.strftime('%b %d, %Y')}"
    return f"{start.strftime('%b %Y')} – {end.strftime('%b %Y')}"


def _load_candidates(conn: sqlite3.Connection) -> list[_MediaCandidate]:
    face_media_ids = {
        str(r["media_id"])
        for r in conn.execute(
            """
            SELECT DISTINCT media_id FROM face_detections
            WHERE assignment_source != 'user_ignored';
            """
        ).fetchall()
    }
    rows = conn.execute(
        """
        SELECT id, media_type, captured_at_utc, geo_country, geo_state, geo_city,
               width, height, blur_score, aesthetic_score, is_favorite
        FROM media_items
        WHERE availability IN ('available', 'offline')
          AND is_hidden = 0
          AND is_live_companion = 0
          AND captured_at_utc IS NOT NULL
        ORDER BY captured_at_utc DESC;
        """
    ).fetchall()

    candidates: list[_MediaCandidate] = []
    for row in rows:
        w = int(row["width"] or 0)
        h = int(row["height"] or 0)
        # Skip tiny UI sprites / game texture icons if dimensions are known
        if (w > 0 and h > 0) and min(w, h) < 160:
            continue
        parsed = _parse_iso_date(str(row["captured_at_utc"]))
        if parsed is None:
            continue
        mid = str(row["id"])
        mtype = str(row["media_type"])
        blur = float(row["blur_score"] or 0.0)
        aesth = float(row["aesthetic_score"] or 0.0)
        fav = bool(row["is_favorite"])
        has_faces = mid in face_media_ids
        rank = _compute_quality_rank(
            media_type=mtype,
            width=w,
            height=h,
            blur_score=blur,
            aesthetic_score=aesth,
            is_favorite=fav,
            has_faces=has_faces,
        )
        candidates.append(
            _MediaCandidate(
                id=mid,
                media_type=mtype,
                captured_date=parsed,
                captured_iso=str(row["captured_at_utc"]),
                year=parsed.year,
                month=parsed.month,
                day=parsed.day,
                geo_country=str(row["geo_country"]) if row["geo_country"] else None,
                geo_state=str(row["geo_state"]) if row["geo_state"] else None,
                geo_city=str(row["geo_city"]) if row["geo_city"] else None,
                width=w,
                height=h,
                blur_score=blur,
                aesthetic_score=aesth,
                is_favorite=fav,
                has_faces=has_faces,
                quality_rank=rank,
            )
        )
    return candidates


def _build_on_this_day(
    candidates: list[_MediaCandidate],
    today: date,
) -> list[_GeneratedMemorySpec]:
    exact = [
        c
        for c in candidates
        if c.year < today.year and c.month == today.month and c.day == today.day
    ]
    window_label = f"On This Day • {today.strftime('%b %d')}"
    chosen = exact
    if len(chosen) < 2:
        # Seasonal ±3 day fallback across prior years
        chosen = []
        for c in candidates:
            if c.year >= today.year:
                continue
            try:
                projected = date(today.year, c.month, c.day)
            except ValueError:
                continue
            if abs((projected - today).days) <= 3:
                chosen.append(c)
        if chosen:
            window_label = f"Around This Week • {today.strftime('%b %d')}"

    if len(chosen) < 2:
        return []

    chosen.sort(key=lambda c: c.quality_rank, reverse=True)
    selected = chosen[:24]
    years = sorted({c.year for c in selected})
    subtitle = (
        f"Looking back at {years[0]}"
        if len(years) == 1
        else f"Memories across {years[0]} – {years[-1]}"
    )
    dates = [c.captured_date for c in selected]
    return [
        _GeneratedMemorySpec(
            source_key=f"on_this_day:{today.month:02d}-{today.day:02d}",
            memory_type="on_this_day",
            title=window_label,
            subtitle=subtitle,
            start_date=min(dates).isoformat(),
            end_date=max(dates).isoformat(),
            cover_media_id=_pick_best_cover(selected),
            items=[(c.id, c.quality_rank) for c in selected],
        )
    ]


def _build_yearly_highlights(candidates: list[_MediaCandidate]) -> list[_GeneratedMemorySpec]:
    by_year: dict[int, list[_MediaCandidate]] = defaultdict(list)
    for c in candidates:
        by_year[c.year].append(c)

    specs: list[_GeneratedMemorySpec] = []
    for year in sorted(by_year.keys(), reverse=True)[:6]:
        pool = by_year[year]
        if len(pool) < 6:
            continue
        by_month: dict[int, list[_MediaCandidate]] = defaultdict(list)
        for c in pool:
            by_month[c.month].append(c)

        selected: list[_MediaCandidate] = []
        for month in sorted(by_month.keys()):
            month_items = sorted(by_month[month], key=lambda c: c.quality_rank, reverse=True)
            selected.extend(month_items[:4])

        selected.sort(key=lambda c: c.quality_rank, reverse=True)
        selected = selected[:24]
        dates = [c.captured_date for c in selected]
        specs.append(
            _GeneratedMemorySpec(
                source_key=f"yearly:{year}",
                memory_type="yearly",
                title=f"{year} Highlights",
                subtitle=f"Best moments from {len(by_month)} month(s) • {len(pool)} total items",
                start_date=min(dates).isoformat(),
                end_date=max(dates).isoformat(),
                cover_media_id=_pick_best_cover(selected),
                items=[(c.id, c.quality_rank) for c in selected],
            )
        )
    return specs


def _build_geo_trips(
    candidates: list[_MediaCandidate],
) -> tuple[list[_GeneratedMemorySpec], set[date]]:
    by_place: dict[tuple[str, str], list[_MediaCandidate]] = defaultdict(list)
    for c in candidates:
        place = c.geo_state or c.geo_city
        if not place:
            continue
        by_place[(place, c.geo_country or "")].append(c)

    raw_trips: list[tuple[str, str, list[_MediaCandidate]]] = []
    for (place, country), items in by_place.items():
        ordered = sorted(items, key=lambda c: c.captured_date)
        cluster: list[_MediaCandidate] = [ordered[0]]
        for item in ordered[1:]:
            if (item.captured_date - cluster[-1].captured_date).days <= 3:
                cluster.append(item)
            else:
                if len(cluster) >= 3:
                    raw_trips.append((place, country, cluster))
                cluster = [item]
        if len(cluster) >= 3:
            raw_trips.append((place, country, cluster))

    raw_trips.sort(key=lambda t: (len(t[2]), max(c.captured_date for c in t[2])), reverse=True)

    specs: list[_GeneratedMemorySpec] = []
    covered_dates: set[date] = set()
    for place, country, cluster in raw_trips[:10]:
        start_d = min(c.captured_date for c in cluster)
        end_d = max(c.captured_date for c in cluster)
        cur = start_d
        while cur <= end_d:
            covered_dates.add(cur)
            cur += timedelta(days=1)

        city_counts: dict[str, int] = defaultdict(int)
        for c in cluster:
            if c.geo_city:
                city_counts[c.geo_city] += 1
        top_city = max(city_counts, key=city_counts.__getitem__) if city_counts else None
        display_place = top_city if top_city and top_city.lower() != place.lower() else place

        selected = sorted(cluster, key=lambda c: c.quality_rank, reverse=True)[:30]
        slug = "".join(ch.lower() if ch.isalnum() else "_" for ch in place).strip("_")
        subtitle = _format_date_label(start_d, end_d)
        if country:
            subtitle = f"{subtitle} • {country}"

        specs.append(
            _GeneratedMemorySpec(
                source_key=f"trip:{slug}:{start_d.isoformat()}",
                memory_type="trip",
                title=f"Trip to {display_place}",
                subtitle=subtitle,
                start_date=start_d.isoformat(),
                end_date=end_d.isoformat(),
                cover_media_id=_pick_best_cover(selected),
                items=[(c.id, c.quality_rank) for c in selected],
            )
        )
    return specs, covered_dates


def _build_burst_events(
    candidates: list[_MediaCandidate],
    trip_dates: set[date],
) -> list[_GeneratedMemorySpec]:
    by_day: dict[date, list[_MediaCandidate]] = defaultdict(list)
    for c in candidates:
        if c.captured_date in trip_dates:
            continue
        by_day[c.captured_date].append(c)

    # Group consecutive active days (each with >= 4 items) into burst events (>= 8 total items)
    active_days = sorted(d for d, items in by_day.items() if len(items) >= 4)
    bursts: list[list[_MediaCandidate]] = []
    if active_days:
        cur_days: list[date] = [active_days[0]]
        for d in active_days[1:]:
            if (d - cur_days[-1]).days <= 1:
                cur_days.append(d)
            else:
                merged = [c for day in cur_days for c in by_day[day]]
                if len(merged) >= 8:
                    bursts.append(merged)
                cur_days = [d]
        merged = [c for day in cur_days for c in by_day[day]]
        if len(merged) >= 8:
            bursts.append(merged)

    bursts.sort(key=lambda b: (len(b), max(c.captured_date for c in b)), reverse=True)

    specs: list[_GeneratedMemorySpec] = []
    for cluster in bursts[:10]:
        start_d = min(c.captured_date for c in cluster)
        end_d = max(c.captured_date for c in cluster)
        selected = sorted(cluster, key=lambda c: c.quality_rank, reverse=True)[:30]
        label = _format_date_label(start_d, end_d)
        specs.append(
            _GeneratedMemorySpec(
                source_key=f"event:{start_d.isoformat()}",
                memory_type="event",
                title=f"Highlights • {label}",
                subtitle=f"{len(cluster)} moments captured together",
                start_date=start_d.isoformat(),
                end_date=end_d.isoformat(),
                cover_media_id=_pick_best_cover(selected),
                items=[(c.id, c.quality_rank) for c in selected],
            )
        )
    return specs


def _build_people_spotlights(
    conn: sqlite3.Connection,
    candidates_by_id: dict[str, _MediaCandidate],
) -> list[_GeneratedMemorySpec]:
    people_rows = conn.execute(
        """
        SELECT id, display_name, is_self
        FROM people
        WHERE is_hidden = 0 AND (display_name IS NOT NULL OR is_self = 1)
        ORDER BY is_self DESC, display_name COLLATE NOCASE ASC;
        """
    ).fetchall()

    specs: list[_GeneratedMemorySpec] = []
    for prow in people_rows[:10]:
        pid = str(prow["id"])
        pname = str(prow["display_name"]).strip() if prow["display_name"] else "Me"
        media_rows = conn.execute(
            """
            SELECT DISTINCT media_id FROM face_detections
            WHERE person_id = ? AND assignment_source != 'user_ignored';
            """,
            (pid,),
        ).fetchall()
        matched = [
            candidates_by_id[str(r["media_id"])]
            for r in media_rows
            if str(r["media_id"]) in candidates_by_id
        ]
        if len(matched) < 3:
            continue

        # Spread highlights across distinct dates when possible
        by_day: dict[date, list[_MediaCandidate]] = defaultdict(list)
        for c in matched:
            by_day[c.captured_date].append(c)
        selected: list[_MediaCandidate] = []
        for day_items in by_day.values():
            day_items.sort(key=lambda c: c.quality_rank, reverse=True)
            selected.extend(day_items[:3])
        selected.sort(key=lambda c: c.quality_rank, reverse=True)
        selected = selected[:24]

        dates = [c.captured_date for c in selected]
        specs.append(
            _GeneratedMemorySpec(
                source_key=f"person:{pid}",
                memory_type="person",
                title=f"Spotlight: {pname}",
                subtitle=f"{len(matched)} photo(s) featuring {pname}",
                start_date=min(dates).isoformat(),
                end_date=max(dates).isoformat(),
                cover_media_id=_pick_best_cover(selected),
                items=[(c.id, c.quality_rank) for c in selected],
            )
        )
    return specs


def generate_memories(
    db: DatabaseManager,
    *,
    today: date | None = None,
) -> MemoryGenerationSummary:
    """Generate/refresh all 5 memory types while honoring user edits, removals, and dismissals."""
    ref_today = today or datetime.now(UTC).date()
    with db.connection() as conn:
        candidates = _load_candidates(conn)
        candidates_by_id = {c.id: c for c in candidates}
        trips, trip_dates = _build_geo_trips(candidates)
        specs: list[_GeneratedMemorySpec] = [
            *_build_on_this_day(candidates, ref_today),
            *_build_yearly_highlights(candidates),
            *trips,
            *_build_burst_events(candidates, trip_dates),
            *_build_people_spotlights(conn, candidates_by_id),
        ]

    now = _utc_now()
    created = 0
    updated = 0
    skipped_dismissed = 0

    with db.transaction() as conn:
        for spec in specs:
            existing = conn.execute(
                """
                SELECT id, is_user_edited, is_dismissed
                FROM memories
                WHERE source_key = ?;
                """,
                (spec.source_key,),
            ).fetchone()

            if existing is not None:
                if int(existing["is_dismissed"]) == 1:
                    skipped_dismissed += 1
                    continue

                mem_id = str(existing["id"])
                if int(existing["is_user_edited"]) == 0:
                    conn.execute(
                        """
                        UPDATE memories
                        SET title = ?, subtitle = ?, start_date = ?, end_date = ?,
                            cover_media_id = ?, updated_at = ?
                        WHERE id = ?;
                        """,
                        (
                            spec.title,
                            spec.subtitle,
                            spec.start_date,
                            spec.end_date,
                            spec.cover_media_id,
                            now,
                            mem_id,
                        ),
                    )
                for mid, rank in spec.items:
                    # Never un-remove an item the user explicitly removed (is_removed = 1)
                    conn.execute(
                        """
                        INSERT INTO memory_items (memory_id, media_id, rank_score, is_removed)
                        VALUES (?, ?, ?, 0)
                        ON CONFLICT(memory_id, media_id) DO UPDATE SET
                            rank_score = excluded.rank_score
                        WHERE memory_items.is_removed = 0;
                        """,
                        (mem_id, mid, rank),
                    )
                updated += 1
            else:
                mem_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO memories (
                        id, memory_type, title, subtitle, start_date, end_date,
                        cover_media_id, is_user_edited, is_dismissed, source_key,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?);
                    """,
                    (
                        mem_id,
                        spec.memory_type,
                        spec.title,
                        spec.subtitle,
                        spec.start_date,
                        spec.end_date,
                        spec.cover_media_id,
                        spec.source_key,
                        now,
                        now,
                    ),
                )
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO memory_items (memory_id, media_id, rank_score, is_removed)
                    VALUES (?, ?, ?, 0);
                    """,
                    [(mem_id, mid, rank) for mid, rank in spec.items],
                )
                created += 1

        total_active = int(
            conn.execute("SELECT COUNT(*) FROM memories WHERE is_dismissed = 0;").fetchone()[0]
        )

    return MemoryGenerationSummary(
        created=created,
        updated=updated,
        skipped_dismissed=skipped_dismissed,
        total_active=total_active,
    )
