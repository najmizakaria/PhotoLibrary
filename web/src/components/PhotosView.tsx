import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Film,
  FolderPlus,
  Image as ImageIcon,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  WifiOff,
  X,
} from "lucide-react";
import { engineApi, mediaThumbUrl } from "../api/client";
import type {
  MediaItem,
  MediaSource,
  MediaType,
  SyncStatus,
  TimelineBucket,
} from "../api/types";
import { LightboxModal } from "./LightboxModal";
import { SyncBar } from "./SyncBar";

interface PhotosViewProps {
  sources: MediaSource[];
  sync: SyncStatus;
  refreshSignal: number;
  onStartSync: (sourceId?: string) => void;
  onPauseSync: () => void;
  onResumeSync: () => void;
  onCancelSync: () => void;
  onGoToSources: () => void;
}

const PAGE_SIZE = 120;

function formatDayHeading(isoUtc: string | null): string {
  if (!isoUtc) return "Undated";
  const d = new Date(isoUtc);
  if (Number.isNaN(d.getTime())) return "Undated";
  return d.toLocaleDateString(undefined, {
    weekday: "short",
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}

function formatMonthLabel(yearMonth: string): string {
  const [y, m] = yearMonth.split("-");
  const date = new Date(Number(y), Number(m) - 1, 1);
  if (Number.isNaN(date.getTime())) return yearMonth;
  return date.toLocaleDateString(undefined, { month: "short", year: "numeric" });
}

function formatDurationShort(ms: number | null): string {
  if (!ms || ms <= 0) return "";
  const totalSec = Math.floor(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function PhotosView({
  sources,
  sync,
  refreshSignal,
  onStartSync,
  onPauseSync,
  onResumeSync,
  onCancelSync,
  onGoToSources,
}: PhotosViewProps) {
  const [items, setItems] = useState<MediaItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [buckets, setBuckets] = useState<TimelineBucket[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [sourceFilter, setSourceFilter] = useState<string>("");
  const [typeFilter, setTypeFilter] = useState<MediaType | "">("");
  const [monthFilter, setMonthFilter] = useState<string>("");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);

  const loadMoreRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchInput), 220);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const loadFirstPage = useCallback(async () => {
    setLoading(true);
    try {
      const [page, nextBuckets] = await Promise.all([
        engineApi.listMedia({
          limit: PAGE_SIZE,
          offset: 0,
          source_id: sourceFilter || null,
          media_type: typeFilter || null,
          year_month: monthFilter || null,
          search: debouncedSearch || null,
        }),
        engineApi.listMediaBuckets({
          source_id: sourceFilter || null,
          media_type: typeFilter || null,
        }),
      ]);
      setItems(page.items);
      setTotal(page.total);
      setHasMore(page.has_more);
      setBuckets(nextBuckets);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [debouncedSearch, monthFilter, sourceFilter, typeFilter]);

  useEffect(() => {
    void loadFirstPage();
  }, [loadFirstPage, refreshSignal]);

  const loadMore = useCallback(async () => {
    if (!hasMore || loadingMore) return;
    setLoadingMore(true);
    try {
      const page = await engineApi.listMedia({
        limit: PAGE_SIZE,
        offset: items.length,
        source_id: sourceFilter || null,
        media_type: typeFilter || null,
        year_month: monthFilter || null,
        search: debouncedSearch || null,
      });
      setItems((prev) => [...prev, ...page.items]);
      setTotal(page.total);
      setHasMore(page.has_more);
    } finally {
      setLoadingMore(false);
    }
  }, [debouncedSearch, hasMore, items.length, loadingMore, monthFilter, sourceFilter, typeFilter]);

  // Infinite scroll trigger when reaching bottom sentinel
  useEffect(() => {
    const node = loadMoreRef.current;
    if (!node || !hasMore) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          void loadMore();
        }
      },
      { rootMargin: "320px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasMore, loadMore]);

  // Group chronologically ordered items into date sections while keeping flat index for Lightbox
  const groupedSections = useMemo(() => {
    const groups: Array<{
      dateKey: string;
      label: string;
      entries: Array<{ item: MediaItem; flatIndex: number }>;
    }> = [];
    const byKey = new Map<string, number>();

    items.forEach((item, flatIndex) => {
      const dateKey = item.captured_at_utc ? item.captured_at_utc.slice(0, 10) : "undated";
      const existingIdx = byKey.get(dateKey);
      if (existingIdx !== undefined) {
        groups[existingIdx].entries.push({ item, flatIndex });
      } else {
        byKey.set(dateKey, groups.length);
        groups.push({
          dateKey,
          label: formatDayHeading(item.captured_at_utc),
          entries: [{ item, flatIndex }],
        });
      }
    });
    return groups;
  }, [items]);

  const isSyncActive =
    sync.state === "running" || sync.state === "paused" || sync.state === "cancelling";

  return (
    <div className="gallery-layout">
      <div className="gallery-main">
        <header className="gallery-toolbar">
          <div className="gallery-search-wrap">
            <Search size={16} className="gallery-search-icon" aria-hidden="true" />
            <input
              type="search"
              className="input gallery-search-input"
              placeholder="Filter by filename (e.g. IMG_2025, beach)..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              aria-label="Filter photos and videos by filename"
            />
            {searchInput && (
              <button
                type="button"
                className="gallery-search-clear"
                onClick={() => setSearchInput("")}
                aria-label="Clear search"
              >
                <X size={14} />
              </button>
            )}
          </div>

          <select
            className="select gallery-source-select"
            value={sourceFilter}
            onChange={(e) => {
              setSourceFilter(e.target.value);
              setMonthFilter("");
            }}
            aria-label="Filter by source"
          >
            <option value="">All Sources ({sources.length})</option>
            {sources.map((src) => (
              <option key={src.id} value={src.id}>
                {src.name} ({src.media_count}) {src.status === "offline" ? "[Offline]" : ""}
              </option>
            ))}
          </select>

          <div className="filter-pills" role="group" aria-label="Filter by media type">
            {(
              [
                ["", "All"],
                ["photo", "Photos"],
                ["video", "Videos"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={label}
                type="button"
                className={`filter-pill ${typeFilter === val ? "active" : ""}`}
                onClick={() => setTypeFilter(val)}
              >
                {label}
              </button>
            ))}
          </div>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onStartSync(sourceFilter || undefined)}
            disabled={isSyncActive || sources.length === 0}
          >
            <RefreshCw size={15} className={isSyncActive ? "spin" : ""} aria-hidden="true" />
            {isSyncActive ? "Syncing..." : "Sync Now"}
          </button>
        </header>

        <SyncBar
          sync={sync}
          onPause={onPauseSync}
          onResume={onResumeSync}
          onCancel={onCancelSync}
        />

        {(monthFilter || sourceFilter || typeFilter || debouncedSearch) && (
          <div className="active-filters">
            <span className="active-filters-count">{total.toLocaleString()} item(s)</span>
            {monthFilter && (
              <button
                type="button"
                className="chip"
                onClick={() => setMonthFilter("")}
              >
                Date: {formatMonthLabel(monthFilter)} <X size={13} />
              </button>
            )}
            {sourceFilter && (
              <button
                type="button"
                className="chip"
                onClick={() => setSourceFilter("")}
              >
                Source: {sources.find((s) => s.id === sourceFilter)?.name ?? "Selected"}{" "}
                <X size={13} />
              </button>
            )}
            {typeFilter && (
              <button
                type="button"
                className="chip"
                onClick={() => setTypeFilter("")}
              >
                Type: {typeFilter} <X size={13} />
              </button>
            )}
          </div>
        )}

        {error && (
          <div className="banner banner-error" role="alert">
            {error}
          </div>
        )}

        {loading ? (
          <div className="card empty-state">Loading your unified gallery...</div>
        ) : sources.length === 0 ? (
          <div className="card empty-state">
            <ImageIcon size={36} aria-hidden="true" />
            <h2 className="card-title" style={{ margin: 0 }}>
              Welcome to Your Local PhotoLibrary
            </h2>
            <p className="card-subtitle" style={{ maxWidth: 480 }}>
              Register your first source folder (such as <code>Device1</code>,{" "}
              <code>Device2</code>, or <code>Drive3</code>). Your original files stay read-only and
              untouched.
            </p>
            <button type="button" className="btn btn-primary" onClick={onGoToSources}>
              <FolderPlus size={16} aria-hidden="true" />
              Register First Source Folder
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="card empty-state">
            <Sparkles size={34} aria-hidden="true" />
            <h2 className="card-title" style={{ margin: 0 }}>
              {debouncedSearch || monthFilter || sourceFilter || typeFilter
                ? "No matching photos or videos"
                : "Ready to Sync Your Sources"}
            </h2>
            <p className="card-subtitle" style={{ maxWidth: 460 }}>
              {debouncedSearch || monthFilter || sourceFilter || typeFilter
                ? "Try clearing one of your filters above."
                : `You have ${sources.length} registered source(s). Click Sync Now to index photos and videos into your unified timeline.`}
            </p>
            {!(debouncedSearch || monthFilter || sourceFilter || typeFilter) && (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => onStartSync()}
                disabled={isSyncActive}
              >
                <RefreshCw size={15} aria-hidden="true" />
                Sync All Sources Now
              </button>
            )}
          </div>
        ) : (
          <div className="timeline-sections">
            {groupedSections.map((section) => (
              <section key={section.dateKey} className="timeline-section">
                <div className="timeline-date-header">
                  <h2>{section.label}</h2>
                  <span>{section.entries.length}</span>
                </div>
                <div className="photo-grid">
                  {section.entries.map(({ item, flatIndex }) => {
                    const isOffline =
                      item.availability === "offline" || item.source_status === "offline";
                    return (
                      <button
                        key={item.id}
                        type="button"
                        className="photo-tile"
                        onClick={() => setLightboxIndex(flatIndex)}
                        style={
                          item.thumbhash
                            ? {
                                backgroundImage: `url(${item.thumbhash})`,
                                backgroundSize: "cover",
                                backgroundPosition: "center",
                              }
                            : undefined
                        }
                        aria-label={`${item.file_name} from ${item.source_name}`}
                      >
                        {item.has_thumb_sm ? (
                          <img
                            src={mediaThumbUrl(item.id, "sm")}
                            alt={item.file_name}
                            loading="lazy"
                            decoding="async"
                          />
                        ) : (
                          <div className="photo-tile-fallback">
                            {item.media_type === "video" ? (
                              <Film size={28} aria-hidden="true" />
                            ) : (
                              <ImageIcon size={28} aria-hidden="true" />
                            )}
                            <span>{item.file_name}</span>
                          </div>
                        )}

                        {item.media_type === "video" && (
                          <span className="tile-video-badge">
                            <Play size={11} fill="currentColor" aria-hidden="true" />
                            {formatDurationShort(item.duration_ms) || "VIDEO"}
                          </span>
                        )}

                        {item.live_photo_group_id && item.media_type === "photo" && (
                          <span className="tile-live-badge">LIVE</span>
                        )}

                        {isOffline && (
                          <span className="tile-offline-badge" title="Source drive offline">
                            <WifiOff size={12} aria-hidden="true" />
                          </span>
                        )}

                        <span className="tile-source-tag">{item.source_name}</span>
                      </button>
                    );
                  })}
                </div>
              </section>
            ))}

            <div ref={loadMoreRef} className="load-more-wrap">
              {hasMore ? (
                <button
                  type="button"
                  className="btn"
                  onClick={() => void loadMore()}
                  disabled={loadingMore}
                >
                  {loadingMore
                    ? "Loading more..."
                    : `Load More (${items.length.toLocaleString()} of ${total.toLocaleString()})`}
                </button>
              ) : (
                <span className="timeline-end-label">
                  Showing all {total.toLocaleString()} item(s)
                </span>
              )}
            </div>
          </div>
        )}
      </div>

      {buckets.length > 0 && (
        <aside className="timeline-rail" aria-label="Jump to month">
          <div className="timeline-rail-title">Timeline</div>
          <button
            type="button"
            className={`timeline-rail-item ${monthFilter === "" ? "active" : ""}`}
            onClick={() => setMonthFilter("")}
          >
            <span>All</span>
            <span>{buckets.reduce((acc, b) => acc + b.count, 0)}</span>
          </button>
          {buckets.map((bucket) => (
            <button
              key={bucket.year_month}
              type="button"
              className={`timeline-rail-item ${monthFilter === bucket.year_month ? "active" : ""}`}
              onClick={() => setMonthFilter(bucket.year_month)}
            >
              <span>{formatMonthLabel(bucket.year_month)}</span>
              <span>{bucket.count}</span>
            </button>
          ))}
        </aside>
      )}

      {lightboxIndex !== null && items[lightboxIndex] && (
        <LightboxModal
          items={items}
          index={lightboxIndex}
          onClose={() => setLightboxIndex(null)}
          onNavigate={(nextIdx) => setLightboxIndex(nextIdx)}
        />
      )}
    </div>
  );
}
