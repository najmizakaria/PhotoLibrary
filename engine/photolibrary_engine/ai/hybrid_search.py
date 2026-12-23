"""Structured natural-language query parser + Hybrid SQL/USearch/FTS5 RRF search engine."""

from __future__ import annotations

import calendar
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from ..db.connection import DatabaseManager
from ..db.repository import MediaGridItem, _row_to_grid_item, _sanitize_fts_query
from .siglip2 import TextEmbedderProtocol
from .vector_store import VectorStore
from .video_vector_store import VideoKeyframeVectorStore

_logger = logging.getLogger("photolibrary_engine.search")


def _calibrate_visual_confidence_pct(cosine_sim: float) -> int:
    """Convert raw SigLIP 2 cosine similarity (typically 0.05..0.16) into an intuitive % score."""
    if cosine_sim >= 0.35:
        return max(1, min(99, round(cosine_sim * 100)))
    # Sigmoid centered around SigLIP 2 decision boundary (~0.075)
    prob = 1.0 / (1.0 + math.exp(-55.0 * (cosine_sim - 0.072)))
    return max(1, min(99, round(prob * 100)))

# English + Bahasa Melayu month names -> month integer (1..12)
_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "januari": 1,
    "feb": 2,
    "february": 2,
    "februari": 2,
    "mar": 3,
    "march": 3,
    "mac": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "mei": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "julai": 7,
    "aug": 8,
    "august": 8,
    "ogos": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "oktober": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "disember": 12,
}

_STOP_FILLER_WORDS: frozenset[str] = frozenset(
    {
        "in",
        "from",
        "at",
        "on",
        "of",
        "the",
        "my",
        "show",
        "find",
        "with",
        "and",
        "di",
        "dari",
        "pada",
        "dengan",
        "bersama",
        "dan",
    }
)


@dataclass(frozen=True)
class ParsedChip:
    kind: str  # 'date' | 'location' | 'source' | 'media_type' | 'favorites' | 'visual'
    label: str
    value: str


@dataclass
class ParsedQuery:
    raw_query: str
    visual_query: str = ""
    media_type: str | None = None
    favorites_only: bool = False
    source_id: str | None = None
    source_name: str | None = None
    location_term: str | None = None
    person_ids: list[str] = field(default_factory=list)
    person_labels: list[str] = field(default_factory=list)
    date_from: str | None = None
    date_to: str | None = None
    date_label: str | None = None
    chips: list[ParsedChip] = field(default_factory=list)


def _format_timestamp_ms(ms: int) -> str:
    total_sec = max(0, int(ms // 1000))
    mins, secs = divmod(total_sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


@dataclass(frozen=True)
class HybridSearchHit:
    media: MediaGridItem
    score: float
    vector_similarity: float | None
    fts_matched: bool
    match_reasons: list[str]
    matched_timestamp_ms: int | None = None


@dataclass(frozen=True)
class HybridSearchResult:
    parsed: ParsedQuery
    hits: list[HybridSearchHit]
    total: int
    used_vector_search: bool
    used_fts_search: bool
    model_ready: bool
    indexed_vectors: int
    latency_ms: float


def _month_range(year: int, month: int) -> tuple[str, str, str]:
    last_day = calendar.monthrange(year, month)[1]
    label = f"{calendar.month_abbr[month]} {year}"
    return (
        f"{year:04d}-{month:02d}-01T00:00:00",
        f"{year:04d}-{month:02d}-{last_day:02d}T23:59:59",
        label,
    )


def parse_natural_query(
    raw_query: str,
    *,
    known_sources: list[tuple[str, str]],  # [(id, name)]
    known_locations: list[str],  # Distinct geo_city / geo_state / geo_country strings
    known_people: list[tuple[str, str, bool]] | None = None,  # [(id, display_name, is_self)]
    today: date | None = None,
) -> ParsedQuery:
    """Parse natural-language dates, locations, sources, media types, and visual residual."""
    ref_today = today or datetime.now(UTC).date()
    parsed = ParsedQuery(raw_query=raw_query)
    working = raw_query.strip()

    # 1. Media type keywords
    vid_re = re.compile(r"\b(videos?|clips?|movies?)\b", re.IGNORECASE)
    photo_re = re.compile(r"\b(photos?|pictures?|images?|pics?|gambar|foto)\b", re.IGNORECASE)
    if vid_re.search(working):
        parsed.media_type = "video"
        working = vid_re.sub(" ", working)
    elif photo_re.search(working):
        parsed.media_type = "photo"
        working = photo_re.sub(" ", working)

    # 2. Favorites keywords
    fav_re = re.compile(r"\b(favorites?|favourites?|starred|liked)\b", re.IGNORECASE)
    if fav_re.search(working):
        parsed.favorites_only = True
        working = fav_re.sub(" ", working)

    # 3. Date expressions (Month + Year, YYYY-MM, relative dates, standalone Year)
    month_names_pattern = "|".join(sorted(_MONTH_MAP.keys(), key=len, reverse=True))
    m_y_re = re.compile(
        rf"\b(?:in\s+|from\s+|on\s+|pada\s+)?(?P<mon>{month_names_pattern})\s+(?P<yr>(?:19|20)\d{{2}})\b",
        re.IGNORECASE,
    )
    ym_re = re.compile(r"\b(?P<yr>(?:19|20)\d{2})-(?P<mon>0[1-9]|1[0-2])\b")
    rel_re = re.compile(
        r"\b(?P<rel>today|yesterday|this\s+month|last\s+month|this\s+year|last\s+year)\b",
        re.IGNORECASE,
    )
    year_re = re.compile(r"\b(?:in\s+|from\s+|tahun\s+)?(?P<yr>(?:19|20)\d{2})\b", re.IGNORECASE)

    if match := m_y_re.search(working):
        mon = _MONTH_MAP[match.group("mon").lower()]
        yr = int(match.group("yr"))
        parsed.date_from, parsed.date_to, parsed.date_label = _month_range(yr, mon)
        working = working[: match.start()] + " " + working[match.end() :]
    elif match := ym_re.search(working):
        yr = int(match.group("yr"))
        mon = int(match.group("mon"))
        parsed.date_from, parsed.date_to, parsed.date_label = _month_range(yr, mon)
        working = working[: match.start()] + " " + working[match.end() :]
    elif match := rel_re.search(working):
        rel = re.sub(r"\s+", " ", match.group("rel").lower())
        if rel == "today":
            iso = ref_today.isoformat()
            parsed.date_from, parsed.date_to, parsed.date_label = (
                f"{iso}T00:00:00",
                f"{iso}T23:59:59",
                "Today",
            )
        elif rel == "yesterday":
            yday = (ref_today - timedelta(days=1)).isoformat()
            parsed.date_from, parsed.date_to, parsed.date_label = (
                f"{yday}T00:00:00",
                f"{yday}T23:59:59",
                "Yesterday",
            )
        elif rel == "this month":
            parsed.date_from, parsed.date_to, parsed.date_label = _month_range(
                ref_today.year, ref_today.month
            )
        elif rel == "last month":
            prev_month = ref_today.month - 1 or 12
            prev_year = ref_today.year - (1 if ref_today.month == 1 else 0)
            parsed.date_from, parsed.date_to, parsed.date_label = _month_range(
                prev_year, prev_month
            )
        elif rel == "this year":
            parsed.date_from = f"{ref_today.year:04d}-01-01T00:00:00"
            parsed.date_to = f"{ref_today.year:04d}-12-31T23:59:59"
            parsed.date_label = str(ref_today.year)
        elif rel == "last year":
            ly = ref_today.year - 1
            parsed.date_from = f"{ly:04d}-01-01T00:00:00"
            parsed.date_to = f"{ly:04d}-12-31T23:59:59"
            parsed.date_label = str(ly)
        working = working[: match.start()] + " " + working[match.end() :]
    elif match := year_re.search(working):
        yr = int(match.group("yr"))
        parsed.date_from = f"{yr:04d}-01-01T00:00:00"
        parsed.date_to = f"{yr:04d}-12-31T23:59:59"
        parsed.date_label = str(yr)
        working = working[: match.start()] + " " + working[match.end() :]

    # 4. Registered source names (longest first)
    for src_id, src_name in sorted(known_sources, key=lambda pair: len(pair[1]), reverse=True):
        if not src_name.strip():
            continue
        src_re = re.compile(
            rf"\b(?:from\s+|in\s+|on\s+|dari\s+)?{re.escape(src_name.strip())}\b",
            re.IGNORECASE,
        )
        if match := src_re.search(working):
            parsed.source_id = src_id
            parsed.source_name = src_name
            working = working[: match.start()] + " " + working[match.end() :]
            break

    # 5. Known indexed locations (cities, states, countries — longest first)
    unique_locs = sorted(
        {loc.strip() for loc in known_locations if loc and loc.strip()},
        key=len,
        reverse=True,
    )
    for loc in unique_locs:
        loc_re = re.compile(
            rf"\b(?:in\s+|from\s+|at\s+|di\s+|dari\s+)?{re.escape(loc)}\b",
            re.IGNORECASE,
        )
        if match := loc_re.search(working):
            parsed.location_term = loc
            working = working[: match.start()] + " " + working[match.end() :]
            break

    # 6. Known named people & self-profile ("me", "my", "saya", "aku")
    people_list = known_people or []
    self_person = next((p for p in people_list if p[2]), None)
    if self_person is not None:
        self_re = re.compile(
            r"\b(?:with\s+|and\s+|dengan\s+)?(me|myself|saya|aku)\b",
            re.IGNORECASE,
        )
        if match := self_re.search(working):
            pid, pname, _ = self_person
            if pid not in parsed.person_ids:
                parsed.person_ids.append(pid)
                parsed.person_labels.append(f"{pname} (Me)" if pname and pname != "Me" else "Me")
            working = working[: match.start()] + " " + working[match.end() :]

    named_people = sorted(
        [(pid, pname.strip()) for pid, pname, _ in people_list if pname and pname.strip()],
        key=lambda pair: len(pair[1]),
        reverse=True,
    )
    for pid, pname in named_people:
        if pid in parsed.person_ids:
            continue
        p_re = re.compile(
            rf"\b(?:with\s+|and\s+|of\s+|dengan\s+|bersama\s+)?{re.escape(pname)}\b",
            re.IGNORECASE,
        )
        if match := p_re.search(working):
            parsed.person_ids.append(pid)
            parsed.person_labels.append(pname)
            working = working[: match.start()] + " " + working[match.end() :]

    # 7. Clean dangling leading/trailing prepositions to obtain crisp visual residual
    tokens = [tok for tok in re.split(r"\s+", working.strip()) if tok]
    while tokens and tokens[0].lower() in _STOP_FILLER_WORDS:
        tokens.pop(0)
    while tokens and tokens[-1].lower() in _STOP_FILLER_WORDS:
        tokens.pop()
    parsed.visual_query = " ".join(tokens)

    # Assemble UI filter chips
    for plabel in parsed.person_labels:
        parsed.chips.append(ParsedChip("person", f"Person: {plabel}", plabel))
    if parsed.media_type:
        parsed.chips.append(
            ParsedChip("media_type", f"Type: {parsed.media_type.title()}", parsed.media_type)
        )
    if parsed.favorites_only:
        parsed.chips.append(ParsedChip("favorites", "Favorites Only", "true"))
    if parsed.source_name:
        parsed.chips.append(
            ParsedChip("source", f"Source: {parsed.source_name}", parsed.source_name)
        )
    if parsed.location_term:
        parsed.chips.append(
            ParsedChip("location", f"Place: {parsed.location_term}", parsed.location_term)
        )
    if parsed.date_label:
        parsed.chips.append(ParsedChip("date", f"Date: {parsed.date_label}", parsed.date_label))
    if parsed.visual_query:
        parsed.chips.append(
            ParsedChip("visual", f'Visual / Text: "{parsed.visual_query}"', parsed.visual_query)
        )

    return parsed


class HybridSearchEngine:
    """Combines SQL pre-filtering, USearch SigLIP 2 vectors, and SQLite FTS5 via RRF."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        vector_store: VectorStore,
        video_vector_store: VideoKeyframeVectorStore | None = None,
        embedder: TextEmbedderProtocol | None = None,
    ) -> None:
        self._db = db
        self._vector_store = vector_store
        self._video_vector_store = video_vector_store
        self._embedder = embedder

    def _load_parser_vocab(
        self,
    ) -> tuple[list[tuple[str, str]], list[str], list[tuple[str, str, bool]]]:
        with self._db.connection() as conn:
            sources = [
                (str(r["id"]), str(r["name"]))
                for r in conn.execute("SELECT id, name FROM sources;").fetchall()
            ]
            loc_rows = conn.execute(
                """
                SELECT DISTINCT geo_country, geo_state, geo_city, geo_locality
                FROM media_items
                WHERE availability IN ('available', 'offline') AND is_hidden = 0;
                """
            ).fetchall()
            people_rows = conn.execute(
                """
                SELECT id, COALESCE(display_name, '') AS display_name, is_self
                FROM people
                WHERE is_hidden = 0 AND (display_name IS NOT NULL OR is_self = 1);
                """
            ).fetchall()
        locations: list[str] = []
        for row in loc_rows:
            for col in ("geo_city", "geo_state", "geo_country", "geo_locality"):
                if row[col]:
                    locations.append(str(row[col]))
        people = [
            (str(r["id"]), str(r["display_name"]), bool(r["is_self"])) for r in people_rows
        ]
        return sources, locations, people

    def search(
        self,
        query: str,
        *,
        limit: int = 60,
        disabled_kinds: set[str] | None = None,
        min_vector_similarity: float = 0.055,
    ) -> HybridSearchResult:
        import time

        t0 = time.perf_counter()
        disabled = disabled_kinds or set()
        sources, locations, people = self._load_parser_vocab()
        parsed = parse_natural_query(
            query,
            known_sources=sources,
            known_locations=locations,
            known_people=people,
        )

        # Apply user chip dismissals
        if "person" in disabled:
            parsed.person_ids = []
            parsed.person_labels = []
        if "media_type" in disabled:
            parsed.media_type = None
        if "favorites" in disabled:
            parsed.favorites_only = False
        if "source" in disabled:
            parsed.source_id = None
            parsed.source_name = None
        if "location" in disabled:
            parsed.location_term = None
        if "date" in disabled:
            parsed.date_from = None
            parsed.date_to = None
            parsed.date_label = None
        if disabled:
            parsed.chips = [c for c in parsed.chips if c.kind not in disabled]

        # 1. SQL Pre-Filter Candidate Set
        where_clauses = [
            "m.is_hidden = 0",
            "m.is_live_companion = 0",
            "m.availability IN ('available', 'offline')",
        ]
        params: list[object] = []

        if parsed.media_type in ("photo", "video"):
            where_clauses.append("m.media_type = ?")
            params.append(parsed.media_type)
        if parsed.favorites_only:
            where_clauses.append("m.is_favorite = 1")
        if parsed.source_id:
            where_clauses.append("m.source_id = ?")
            params.append(parsed.source_id)
        if parsed.location_term:
            where_clauses.append(
                "(LOWER(COALESCE(m.geo_city, '')) = LOWER(?) "
                "OR LOWER(COALESCE(m.geo_state, '')) = LOWER(?) "
                "OR LOWER(COALESCE(m.geo_country, '')) = LOWER(?) "
                "OR LOWER(COALESCE(m.geo_locality, '')) = LOWER(?))"
            )
            params.extend([parsed.location_term] * 4)
        if parsed.date_from and parsed.date_to:
            where_clauses.append("m.captured_at_utc >= ? AND m.captured_at_utc <= ?")
            params.extend([parsed.date_from, parsed.date_to])
        for pid in parsed.person_ids:
            where_clauses.append(
                "EXISTS (SELECT 1 FROM face_detections fd "
                "WHERE fd.media_id = m.id AND fd.person_id = ? "
                "AND fd.assignment_source != 'user_ignored')"
            )
            params.append(pid)

        where_sql = " AND ".join(where_clauses)
        with self._db.connection() as conn:
            candidate_rows = conn.execute(
                f"""
                SELECT m.id, m.source_id, s.name AS source_name, s.status AS source_status,
                       m.relative_path, m.file_name, m.extension, m.media_type,
                       m.size_bytes, m.width, m.height, m.duration_ms,
                       m.captured_at_utc, m.date_source,
                       m.geo_country, m.geo_state, m.geo_city, m.thumbhash,
                       (m.thumb_sm_relpath IS NOT NULL) AS has_thumb_sm,
                       (m.thumb_md_relpath IS NOT NULL) AS has_thumb_md,
                       (m.video_sprite_relpath IS NOT NULL) AS has_video_sprite,
                       m.video_sprite_frames,
                       m.is_favorite, m.is_hidden, m.availability,
                       m.live_photo_group_id, m.motion_type
                FROM media_items m
                JOIN sources s ON s.id = m.source_id
                WHERE {where_sql}
                ORDER BY m.captured_at_utc DESC, m.id DESC;
                """,
                params,
            ).fetchall()

        candidates_by_id: dict[str, MediaGridItem] = {
            str(r["id"]): _row_to_grid_item(r) for r in candidate_rows
        }
        candidate_ids = set(candidates_by_id.keys())

        indexed_vectors = self._vector_store.count() + (
            self._video_vector_store.count() if self._video_vector_store is not None else 0
        )
        model_ready = bool(
            self._embedder is not None
            and (
                not hasattr(self._embedder, "is_downloaded")
                or self._embedder.is_downloaded()
            )
        )

        struct_reasons: list[str] = []
        for plabel in parsed.person_labels:
            struct_reasons.append(f"Person: {plabel}")
        if parsed.location_term:
            struct_reasons.append(f"Place: {parsed.location_term}")
        if parsed.date_label:
            struct_reasons.append(f"Date: {parsed.date_label}")
        if parsed.source_name:
            struct_reasons.append(f"Source: {parsed.source_name}")
        if parsed.favorites_only:
            struct_reasons.append("Favorite")

        # Pure structured query (no visual/text residual): return chronological SQL matches
        if not parsed.visual_query:
            hits = [
                HybridSearchHit(
                    media=item,
                    score=1.0,
                    vector_similarity=None,
                    fts_matched=False,
                    match_reasons=list(struct_reasons) or ["Library Match"],
                )
                for item in list(candidates_by_id.values())[:limit]
            ]
            return HybridSearchResult(
                parsed=parsed,
                hits=hits,
                total=len(candidates_by_id),
                used_vector_search=False,
                used_fts_search=False,
                model_ready=model_ready,
                indexed_vectors=indexed_vectors,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        if not candidate_ids:
            return HybridSearchResult(
                parsed=parsed,
                hits=[],
                total=0,
                used_vector_search=False,
                used_fts_search=False,
                model_ready=model_ready,
                indexed_vectors=indexed_vectors,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        # 2. Channel A: Vector Semantic Similarity (Photos + Timestamped Video Keyframes)
        vector_ranks: dict[str, tuple[int, float]] = {}
        matched_timestamps: dict[str, int] = {}
        used_vector = False
        if self._embedder is not None and model_ready and indexed_vectors > 0:
            try:
                q_vec = self._embedder.embed_text(parsed.visual_query)
                combined_vec_scores: dict[str, float] = {}
                photo_matches = self._vector_store.search(
                    q_vec,
                    top_k=max(limit * 2, 120),
                    candidate_media_ids=candidate_ids,
                )
                for mid, sim in photo_matches:
                    combined_vec_scores[mid] = sim

                if self._video_vector_store is not None and self._video_vector_store.count() > 0:
                    vid_matches = self._video_vector_store.search(
                        q_vec,
                        top_k=max(limit, 80),
                        candidate_media_ids=candidate_ids,
                    )
                    for mid, ts_ms, sim in vid_matches:
                        prev = combined_vec_scores.get(mid)
                        if prev is None or sim > prev:
                            combined_vec_scores[mid] = sim
                            matched_timestamps[mid] = ts_ms

                vec_matches = sorted(
                    combined_vec_scores.items(),
                    key=lambda pair: pair[1],
                    reverse=True,
                )
                used_vector = True
                if vec_matches:
                    top_sim = vec_matches[0][1]
                    # Adaptive relative cutoff prevents unrelated noise from flooding results
                    adaptive_floor = max(min_vector_similarity, top_sim * 0.62)
                    for rank_idx, (mid, sim) in enumerate(vec_matches, start=1):
                        if sim >= adaptive_floor:
                            vector_ranks[mid] = (rank_idx, sim)
            except Exception:
                _logger.exception("Vector search failed for query %r", parsed.visual_query)
                used_vector = False

        # 3. Channel B: SQLite FTS5 Keyword & OCR Search
        fts_ranks: dict[str, int] = {}
        used_fts = False
        fts_expr = _sanitize_fts_query(parsed.visual_query)
        if fts_expr:
            with self._db.connection() as conn:
                fts_rows = conn.execute(
                    """
                    SELECT media_id, bm25(media_fts) AS rank_score
                    FROM media_fts
                    WHERE media_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT 250;
                    """,
                    (fts_expr,),
                ).fetchall()
            used_fts = True
            rank_counter = 1
            for row in fts_rows:
                mid = str(row["media_id"])
                if mid in candidate_ids:
                    fts_ranks[mid] = rank_counter
                    rank_counter += 1

        # 4. Reciprocal Rank Fusion (RRF) across Vector + FTS5
        matched_ids = set(vector_ranks.keys()) | set(fts_ranks.keys())
        rrf_k = 20.0
        scored: list[HybridSearchHit] = []

        for mid in matched_ids:
            rrf_score = 0.0
            vec_sim: float | None = None
            reasons = list(struct_reasons)

            ts_ms = matched_timestamps.get(mid)
            if mid in vector_ranks:
                v_rank, v_sim = vector_ranks[mid]
                vec_sim = v_sim
                rrf_score += 1.25 / (rrf_k + v_rank)
                if ts_ms is not None:
                    reasons.append(f"Scene @ {_format_timestamp_ms(ts_ms)}")
                reasons.append(f"Visual {_calibrate_visual_confidence_pct(v_sim)}%")

            fts_hit = mid in fts_ranks
            if fts_hit:
                rrf_score += 1.0 / (rrf_k + fts_ranks[mid])
                reasons.append("Text / OCR")

            scored.append(
                HybridSearchHit(
                    media=candidates_by_id[mid],
                    score=round(rrf_score, 5),
                    vector_similarity=vec_sim,
                    fts_matched=fts_hit,
                    match_reasons=reasons,
                    matched_timestamp_ms=ts_ms,
                )
            )

        scored.sort(
            key=lambda h: (h.score, h.vector_similarity or 0.0, h.media.captured_at_utc or ""),
            reverse=True,
        )

        return HybridSearchResult(
            parsed=parsed,
            hits=scored[:limit],
            total=len(scored),
            used_vector_search=used_vector,
            used_fts_search=used_fts,
            model_ready=model_ready,
            indexed_vectors=indexed_vectors,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )
