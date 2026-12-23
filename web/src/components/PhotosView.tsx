import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  Check,
  CheckSquare,
  EyeOff,
  Film,
  FolderMinus,
  FolderPlus,
  Heart,
  Image as ImageIcon,
  MapPin,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  WifiOff,
  X,
} from "lucide-react";
import { engineApi, mediaThumbUrl } from "../api/client";
import type {
  Album,
  LibraryFacets,
  MediaItem,
  MediaSource,
  MediaType,
  Person,
  SafeDeleteMode,
  SyncStatus,
  TimelineBucket,
} from "../api/types";
import { GridZoomControl, GridZoomHud } from "./GridZoomControl";
import {
  LightboxModal,
  revealTileIfOffscreen,
  type LightboxMediaChange,
} from "./LightboxModal";
import { LivePhotoHoverPreview } from "./LivePhotoHoverPreview";
import { SyncBar } from "./SyncBar";
import { VideoHoverPreview, computeHoverRatio } from "./VideoHoverPreview";
import { PHOTO_ZOOM_STOPS, useGridZoom } from "../hooks/useGridZoom";

interface PhotosViewProps {
  sources: MediaSource[];
  albums: Album[];
  facets: LibraryFacets | null;
  activeAlbum: Album | null;
  activePerson: Person | null;
  safeDeleteMode: SafeDeleteMode;
  sync: SyncStatus;
  refreshSignal: number;
  onStartSync: (sourceId?: string) => void;
  onPauseSync: () => void;
  onResumeSync: () => void;
  onCancelSync: () => void;
  onGoToSources: () => void;
  onExitAlbum: () => void;
  onExitPerson: () => void;
  onLibraryChanged: () => void;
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

function formatMonthHeading(isoUtc: string | null): string {
  if (!isoUtc) return "Undated";
  const d = new Date(isoUtc);
  if (Number.isNaN(d.getTime())) return "Undated";
  return d.toLocaleDateString(undefined, {
    year: "numeric",
    month: "long",
  });
}

function formatYearHeading(isoUtc: string | null): string {
  if (!isoUtc || isoUtc.length < 4) return "Undated";
  return isoUtc.slice(0, 4);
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
  albums,
  facets,
  activeAlbum,
  activePerson,
  safeDeleteMode,
  sync,
  refreshSignal,
  onStartSync,
  onPauseSync,
  onResumeSync,
  onCancelSync,
  onGoToSources,
  onExitAlbum,
  onExitPerson,
  onLibraryChanged,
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
  const [stateFilter, setStateFilter] = useState<string>("");
  const [cameraFilter, setCameraFilter] = useState<string>("");
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [showHidden, setShowHidden] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);
  const [hoveredVideoId, setHoveredVideoId] = useState<string | null>(null);
  const [hoveredLiveId, setHoveredLiveId] = useState<string | null>(null);
  const [hoverRatio, setHoverRatio] = useState(0);

  // Multi-select curation state
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [targetAlbumId, setTargetAlbumId] = useState<string>("");
  const [batchMessage, setBatchMessage] = useState<string | null>(null);

  const galleryMainRef = useRef<HTMLDivElement | null>(null);
  const loadMoreRef = useRef<HTMLDivElement | null>(null);
  const zoom = useGridZoom({
    storageKey: "photolibrary.gridZoom.photos",
    stops: PHOTO_ZOOM_STOPS,
    defaultCols: 6,
    minTilePx: 48,
    enabled: lightboxIndex === null,
    containerRef: galleryMainRef,
  });
  const targetBatchSize =
    zoom.densityTier === "dense" ? 360 : zoom.densityTier === "compact" ? 240 : PAGE_SIZE;
  const targetBatchSizeRef = useRef(targetBatchSize);
  targetBatchSizeRef.current = targetBatchSize;

  const manualAlbums = useMemo(
    () => albums.filter((a) => a.album_type === "manual"),
    [albums],
  );

  useEffect(() => {
    if (!targetAlbumId && manualAlbums.length > 0) {
      setTargetAlbumId(manualAlbums[0].id);
    }
  }, [manualAlbums, targetAlbumId]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchInput), 220);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    // Reset selection when changing active album or person context
    setSelectMode(false);
    setSelectedIds(new Set());
    setBatchMessage(null);
  }, [activeAlbum?.id, activePerson?.id]);

  const loadFirstPage = useCallback(async () => {
    setLoading(true);
    try {
      const [page, nextBuckets] = await Promise.all([
        engineApi.listMedia({
          limit: targetBatchSizeRef.current,
          offset: 0,
          source_id: sourceFilter || null,
          media_type: typeFilter || null,
          year_month: monthFilter || null,
          search: debouncedSearch || null,
          favorites_only: favoritesOnly,
          show_hidden: showHidden,
          album_id: activeAlbum?.id ?? null,
          person_id: activePerson?.id ?? null,
          geo_state: stateFilter || null,
          camera: cameraFilter || null,
        }),
        engineApi.listMediaBuckets({
          source_id: sourceFilter || null,
          media_type: typeFilter || null,
          favorites_only: favoritesOnly,
          geo_state: stateFilter || null,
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
  }, [
    activeAlbum?.id,
    activePerson?.id,
    cameraFilter,
    debouncedSearch,
    favoritesOnly,
    monthFilter,
    showHidden,
    sourceFilter,
    stateFilter,
    typeFilter,
  ]);

  useEffect(() => {
    void loadFirstPage();
  }, [loadFirstPage, refreshSignal]);

  const loadMore = useCallback(async () => {
    if (!hasMore || loadingMore) return;
    setLoadingMore(true);
    try {
      const page = await engineApi.listMedia({
        limit: targetBatchSizeRef.current,
        offset: items.length,
        source_id: sourceFilter || null,
        media_type: typeFilter || null,
        year_month: monthFilter || null,
        search: debouncedSearch || null,
        favorites_only: favoritesOnly,
        show_hidden: showHidden,
        album_id: activeAlbum?.id ?? null,
        person_id: activePerson?.id ?? null,
        geo_state: stateFilter || null,
        camera: cameraFilter || null,
      });
      setItems((prev) => [...prev, ...page.items]);
      setTotal(page.total);
      setHasMore(page.has_more);
    } finally {
      setLoadingMore(false);
    }
  }, [
    activeAlbum?.id,
    activePerson?.id,
    cameraFilter,
    debouncedSearch,
    favoritesOnly,
    hasMore,
    items.length,
    loadingMore,
    monthFilter,
    showHidden,
    sourceFilter,
    stateFilter,
    typeFilter,
  ]);

  useEffect(() => {
    const node = loadMoreRef.current;
    if (!node || !hasMore) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          void loadMore();
        }
      },
      { rootMargin: "520px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasMore, loadMore]);

  // Top up the viewport smoothly when zooming out into Compact/Ultra-Dense density
  useEffect(() => {
    if (!loading && !loadingMore && hasMore && items.length < targetBatchSize) {
      void loadMore();
    }
  }, [hasMore, items.length, loadMore, loading, loadingMore, targetBatchSize]);

  // Clear active hover previews immediately when entering Ultra-Dense mosaic
  useEffect(() => {
    if (zoom.densityTier === "dense") {
      setHoveredVideoId(null);
      setHoveredLiveId(null);
    }
  }, [zoom.densityTier]);

  // Prefetch next page quietly while navigating/deleting near the end inside the Lightbox
  useEffect(() => {
    if (
      lightboxIndex !== null &&
      hasMore &&
      !loadingMore &&
      items.length - lightboxIndex <= 12
    ) {
      void loadMore();
    }
  }, [hasMore, items.length, lightboxIndex, loadMore, loadingMore]);

  const refreshBucketsQuietly = useCallback(async () => {
    try {
      const nextBuckets = await engineApi.listMediaBuckets({
        source_id: sourceFilter || null,
        media_type: typeFilter || null,
        favorites_only: favoritesOnly,
        geo_state: stateFilter || null,
      });
      setBuckets(nextBuckets);
    } catch {
      // Ignore transient bucket refresh error
    }
  }, [favoritesOnly, sourceFilter, stateFilter, typeFilter]);

  const itemsRef = useRef(items);
  itemsRef.current = items;

  const removeMediaInPlace = useCallback((removeIds: Set<string>) => {
    const prev = itemsRef.current;
    const next = prev.filter((it) => !removeIds.has(it.id));
    const removedCount = prev.length - next.length;
    setItems(next);
    if (removedCount > 0) {
      setTotal((t) => Math.max(0, t - removedCount));
    }
    setLightboxIndex((curIdx) => {
      if (curIdx === null) return null;
      if (next.length === 0) return null;
      return Math.min(curIdx, next.length - 1);
    });
  }, []);

  const handleLightboxMediaChanged = useCallback(
    (change: LightboxMediaChange) => {
      if (change.kind === "deleted") {
        removeMediaInPlace(new Set([change.mediaId]));
        void refreshBucketsQuietly();
        onLibraryChanged();
        return;
      }

      if (change.kind === "album_changed") {
        if (activeAlbum && activeAlbum.id === change.albumId && change.removed) {
          removeMediaInPlace(new Set([change.mediaId]));
        }
        onLibraryChanged();
        return;
      }

      const updated = change.media;
      const shouldDrop =
        updated.is_hidden !== showHidden || (favoritesOnly && !updated.is_favorite);
      if (shouldDrop) {
        removeMediaInPlace(new Set([updated.id]));
      } else {
        setItems((prev) =>
          prev.map((it) =>
            it.id === updated.id
              ? {
                  ...it,
                  is_favorite: updated.is_favorite,
                  is_hidden: updated.is_hidden,
                  captured_at_utc: updated.captured_at_utc,
                  date_source: updated.date_source,
                  geo_city: updated.geo_city,
                  geo_state: updated.geo_state,
                  geo_country: updated.geo_country,
                }
              : it,
          ),
        );
      }
      void refreshBucketsQuietly();
      onLibraryChanged();
    },
    [
      activeAlbum,
      favoritesOnly,
      onLibraryChanged,
      refreshBucketsQuietly,
      removeMediaInPlace,
      showHidden,
    ],
  );

  const toggleSelect = (mediaId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(mediaId)) next.delete(mediaId);
      else next.add(mediaId);
      return next;
    });
  };

  const handleBatchAddToAlbum = async () => {
    if (!targetAlbumId || selectedIds.size === 0) return;
    const res = await engineApi.addItemsToAlbum(targetAlbumId, Array.from(selectedIds));
    const albTitle = manualAlbums.find((a) => a.id === targetAlbumId)?.title ?? "album";
    setBatchMessage(`Added ${res.affected_count} item(s) to "${albTitle}" (no files duplicated).`);
    setSelectedIds(new Set());
    setSelectMode(false);
    onLibraryChanged();
  };

  const handleBatchRemoveFromAlbum = async () => {
    if (!activeAlbum || activeAlbum.album_type !== "manual" || selectedIds.size === 0) return;
    const ids = new Set(selectedIds);
    await engineApi.removeItemsFromAlbum(activeAlbum.id, Array.from(ids));
    setBatchMessage(`Removed ${ids.size} item(s) from "${activeAlbum.title}".`);
    setSelectedIds(new Set());
    setSelectMode(false);
    removeMediaInPlace(ids);
    onLibraryChanged();
  };

  const handleBatchFavorite = async (fav: boolean) => {
    if (selectedIds.size === 0) return;
    const ids = new Set(selectedIds);
    await engineApi.batchUpdateMedia({
      media_ids: Array.from(ids),
      is_favorite: fav,
    });
    setSelectedIds(new Set());
    setSelectMode(false);
    if (favoritesOnly && !fav) {
      removeMediaInPlace(ids);
    } else {
      setItems((prev) => prev.map((it) => (ids.has(it.id) ? { ...it, is_favorite: fav } : it)));
    }
    void refreshBucketsQuietly();
    onLibraryChanged();
  };

  const handleBatchHide = async (hidden: boolean) => {
    if (selectedIds.size === 0) return;
    const ids = new Set(selectedIds);
    await engineApi.batchUpdateMedia({
      media_ids: Array.from(ids),
      is_hidden: hidden,
    });
    setSelectedIds(new Set());
    setSelectMode(false);
    if (hidden !== showHidden) {
      removeMediaInPlace(ids);
    }
    void refreshBucketsQuietly();
    onLibraryChanged();
  };

  const groupedSections = useMemo(() => {
    const groups: Array<{
      dateKey: string;
      label: string;
      entries: Array<{ item: MediaItem; flatIndex: number }>;
    }> = [];
    const byKey = new Map<string, number>();

    items.forEach((item, flatIndex) => {
      let dateKey = "undated";
      let label = "Undated";
      if (item.captured_at_utc) {
        if (zoom.groupMode === "year") {
          dateKey = item.captured_at_utc.slice(0, 4);
          label = formatYearHeading(item.captured_at_utc);
        } else if (zoom.groupMode === "month") {
          dateKey = item.captured_at_utc.slice(0, 7);
          label = formatMonthHeading(item.captured_at_utc);
        } else {
          dateKey = item.captured_at_utc.slice(0, 10);
          label = formatDayHeading(item.captured_at_utc);
        }
      }
      const existingIdx = byKey.get(dateKey);
      if (existingIdx !== undefined) {
        groups[existingIdx].entries.push({ item, flatIndex });
      } else {
        byKey.set(dateKey, groups.length);
        groups.push({
          dateKey,
          label,
          entries: [{ item, flatIndex }],
        });
      }
    });
    return groups;
  }, [items, zoom.groupMode]);

  const isSyncActive =
    sync.state === "running" || sync.state === "paused" || sync.state === "cancelling";
  const hasAnyFilter = Boolean(
    monthFilter ||
      sourceFilter ||
      typeFilter ||
      stateFilter ||
      cameraFilter ||
      favoritesOnly ||
      showHidden ||
      debouncedSearch,
  );

  return (
    <div className="gallery-layout">
      <div className="gallery-main" ref={galleryMainRef}>
        {activePerson && (
          <div className="album-context-banner">
            <button type="button" className="btn btn-sm" onClick={onExitPerson}>
              <ArrowLeft size={14} aria-hidden="true" />
              All People
            </button>
            <div>
              <strong>{activePerson.display_name || "Unnamed Person"}</strong>{" "}
              {activePerson.is_self && <span className="nav-pill">ME</span>}
              <span className="card-subtitle" style={{ marginLeft: 10 }}>
                {total.toLocaleString()} photo(s)
              </span>
            </div>
          </div>
        )}

        {activeAlbum && (
          <div className="album-context-banner">
            <button type="button" className="btn btn-sm" onClick={onExitAlbum}>
              <ArrowLeft size={14} aria-hidden="true" />
              All Albums
            </button>
            <div>
              <strong>{activeAlbum.title}</strong>{" "}
              <span className="nav-pill">
                {activeAlbum.album_type === "smart" ? "Smart Album" : "Manual Album"}
              </span>
              {activeAlbum.description && (
                <span className="card-subtitle" style={{ marginLeft: 10 }}>
                  {activeAlbum.description}
                </span>
              )}
            </div>
          </div>
        )}

        <header className="gallery-toolbar">
          <div className="gallery-search-wrap">
            <Search size={16} className="gallery-search-icon" aria-hidden="true" />
            <input
              type="search"
              className="input gallery-search-input"
              placeholder="Search filename, caption, city/state (e.g. Terengganu)..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              aria-label="Search library"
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

          {facets && facets.states.length > 0 && (
            <select
              className="select gallery-facet-select"
              value={stateFilter}
              onChange={(e) => setStateFilter(e.target.value)}
              aria-label="Filter by location"
            >
              <option value="">All Locations</option>
              {facets.states.map((st) => (
                <option key={st.value} value={st.value}>
                  {st.label} ({st.count})
                </option>
              ))}
            </select>
          )}

          {facets && facets.cameras.length > 0 && (
            <select
              className="select gallery-facet-select"
              value={cameraFilter}
              onChange={(e) => setCameraFilter(e.target.value)}
              aria-label="Filter by camera"
            >
              <option value="">All Cameras</option>
              {facets.cameras.map((cam) => (
                <option key={cam.value} value={cam.value}>
                  {cam.label} ({cam.count})
                </option>
              ))}
            </select>
          )}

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
            className={`btn btn-sm ${favoritesOnly ? "btn-primary" : ""}`}
            onClick={() => setFavoritesOnly((prev) => !prev)}
            title="Show favorite items only"
          >
            <Heart size={14} fill={favoritesOnly ? "currentColor" : "none"} aria-hidden="true" />
            Favorites
          </button>

          <button
            type="button"
            className={`btn btn-sm ${selectMode ? "btn-primary" : ""}`}
            onClick={() => {
              setSelectMode((prev) => !prev);
              setSelectedIds(new Set());
              setBatchMessage(null);
            }}
            disabled={items.length === 0}
          >
            <CheckSquare size={14} aria-hidden="true" />
            {selectMode ? "Done" : "Select"}
          </button>

          <GridZoomControl
            effectiveCols={zoom.effectiveCols}
            sliderValue={zoom.sliderValue}
            sliderMax={zoom.sliderMax}
            canZoomIn={zoom.canZoomIn}
            canZoomOut={zoom.canZoomOut}
            onZoomIn={() => zoom.zoomIn()}
            onZoomOut={() => zoom.zoomOut()}
            onSliderChange={zoom.setFromSlider}
            onReset={zoom.resetZoom}
          />

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onStartSync(sourceFilter || undefined)}
            disabled={isSyncActive || sources.length === 0}
          >
            <RefreshCw size={15} className={isSyncActive ? "spin" : ""} aria-hidden="true" />
            {isSyncActive ? "Syncing..." : "Sync"}
          </button>
        </header>

        {selectMode && (
          <div className="selection-bar" role="region" aria-label="Selection actions">
            <strong>{selectedIds.size} selected</strong>

            {manualAlbums.length > 0 && (
              <div className="selection-album-picker">
                <select
                  className="select"
                  value={targetAlbumId}
                  onChange={(e) => setTargetAlbumId(e.target.value)}
                  aria-label="Target album"
                >
                  {manualAlbums.map((alb) => (
                    <option key={alb.id} value={alb.id}>
                      {alb.title}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={selectedIds.size === 0}
                  onClick={() => void handleBatchAddToAlbum()}
                >
                  <FolderPlus size={14} aria-hidden="true" />
                  Add to Album
                </button>
              </div>
            )}

            {activeAlbum && activeAlbum.album_type === "manual" && (
              <button
                type="button"
                className="btn btn-sm"
                disabled={selectedIds.size === 0}
                onClick={() => void handleBatchRemoveFromAlbum()}
              >
                <FolderMinus size={14} aria-hidden="true" />
                Remove from Album
              </button>
            )}

            <button
              type="button"
              className="btn btn-sm"
              disabled={selectedIds.size === 0}
              onClick={() => void handleBatchFavorite(true)}
            >
              <Heart size={14} aria-hidden="true" />
              Favorite
            </button>

            <button
              type="button"
              className="btn btn-sm"
              disabled={selectedIds.size === 0}
              onClick={() => void handleBatchHide(!showHidden)}
            >
              <EyeOff size={14} aria-hidden="true" />
              {showHidden ? "Unhide" : "Hide"}
            </button>
          </div>
        )}

        {batchMessage && <div className="banner banner-success">{batchMessage}</div>}

        <SyncBar
          sync={sync}
          onPause={onPauseSync}
          onResume={onResumeSync}
          onCancel={onCancelSync}
        />

        {(hasAnyFilter || (facets && facets.hidden_count > 0)) && (
          <div className="active-filters">
            <span className="active-filters-count">{total.toLocaleString()} item(s)</span>
            {monthFilter && (
              <button type="button" className="chip" onClick={() => setMonthFilter("")}>
                Date: {formatMonthLabel(monthFilter)} <X size={13} />
              </button>
            )}
            {stateFilter && (
              <button type="button" className="chip" onClick={() => setStateFilter("")}>
                <MapPin size={12} /> {stateFilter} <X size={13} />
              </button>
            )}
            {cameraFilter && (
              <button type="button" className="chip" onClick={() => setCameraFilter("")}>
                Camera: {cameraFilter} <X size={13} />
              </button>
            )}
            {facets && facets.hidden_count > 0 && (
              <button
                type="button"
                className={`chip ${showHidden ? "chip-active" : ""}`}
                onClick={() => setShowHidden((prev) => !prev)}
              >
                <EyeOff size={12} />
                {showHidden ? "Viewing Hidden" : `Hidden (${facets.hidden_count})`}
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
              {hasAnyFilter || activeAlbum || activePerson
                ? "No matching photos or videos"
                : "Ready to Sync Your Sources"}
            </h2>
            <p className="card-subtitle" style={{ maxWidth: 460 }}>
              {hasAnyFilter || activeAlbum || activePerson
                ? "Try adjusting your filters or reviewing this album or person."
                : `You have ${sources.length} registered source(s). Click Sync to index photos and videos into your unified timeline.`}
            </p>
            {!hasAnyFilter && !activeAlbum && !activePerson && (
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
          <div className="timeline-sections" data-density={zoom.densityTier}>
            {groupedSections.map((section) => (
              <section key={section.dateKey} className="timeline-section">
                <div className="timeline-date-header">
                  <h2>{section.label}</h2>
                  <span>{section.entries.length}</span>
                </div>
                <div
                  className="photo-grid photo-grid-zoomable"
                  data-density={zoom.densityTier}
                  style={zoom.gridStyle}
                >
                  {section.entries.map(({ item, flatIndex }) => {
                    const isOffline =
                      item.availability === "offline" || item.source_status === "offline";
                    const isSelected = selectedIds.has(item.id);
                    const allowHoverPlayback = !selectMode && zoom.densityTier !== "dense";
                    return (
                      <button
                        key={item.id}
                        type="button"
                        data-zoom-anchor-id={item.id}
                        className={`photo-tile ${isSelected ? "selected" : ""}`}
                        onMouseEnter={() => {
                          if (!allowHoverPlayback) return;
                          if (item.media_type === "video") {
                            setHoveredVideoId(item.id);
                          } else if (item.has_motion_video) {
                            setHoveredLiveId(item.id);
                          }
                        }}
                        onMouseMove={(e) => {
                          if (item.media_type === "video" && allowHoverPlayback) {
                            setHoverRatio(computeHoverRatio(e));
                          }
                        }}
                        onMouseLeave={() => {
                          if (hoveredVideoId === item.id) setHoveredVideoId(null);
                          if (hoveredLiveId === item.id) setHoveredLiveId(null);
                        }}
                        onClick={() => {
                          if (selectMode) {
                            toggleSelect(item.id);
                          } else {
                            setLightboxIndex(flatIndex);
                          }
                        }}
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

                        {item.media_type === "video" && allowHoverPlayback && (
                          <VideoHoverPreview
                            item={item}
                            active={hoveredVideoId === item.id}
                            hoverRatio={hoverRatio}
                          />
                        )}

                        {item.media_type === "photo" &&
                          item.has_motion_video &&
                          allowHoverPlayback && (
                            <LivePhotoHoverPreview
                              item={item}
                              active={hoveredLiveId === item.id}
                            />
                          )}

                        {selectMode && (
                          <span className={`tile-select-check ${isSelected ? "checked" : ""}`}>
                            {isSelected && <Check size={13} strokeWidth={3} />}
                          </span>
                        )}

                        {item.is_favorite && (
                          <span className="tile-fav-badge" title="Favorite">
                            <Heart size={12} fill="currentColor" aria-hidden="true" />
                          </span>
                        )}

                        {item.media_type === "video" && (
                          <span className="tile-video-badge">
                            <Play size={11} fill="currentColor" aria-hidden="true" />
                            <span className="tile-video-duration">
                              {formatDurationShort(item.duration_ms) || "VIDEO"}
                            </span>
                          </span>
                        )}

                        {(item.has_motion_video || item.live_photo_group_id) &&
                          item.media_type === "photo" &&
                          !selectMode && (
                            <span
                              className={`tile-live-badge ${hoveredLiveId === item.id ? "playing" : ""}`}
                              title={
                                item.motion_type === "android_motion"
                                  ? "Motion Photo — hover to preview"
                                  : "Live Photo — hover to preview"
                              }
                            >
                              LIVE
                            </span>
                          )}

                        {isOffline && (
                          <span className="tile-offline-badge" title="Source drive offline">
                            <WifiOff size={12} aria-hidden="true" />
                          </span>
                        )}

                        <span className="tile-source-tag">
                          {item.geo_state ? `${item.geo_state} • ${item.source_name}` : item.source_name}
                        </span>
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

      {buckets.length > 0 && !activeAlbum && !activePerson && (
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
          albums={albums}
          safeDeleteMode={safeDeleteMode}
          onClose={(lastViewedId) => {
            setLightboxIndex(null);
            window.requestAnimationFrame(() =>
              revealTileIfOffscreen(galleryMainRef.current, lastViewedId),
            );
          }}
          onNavigate={(nextIdx) => setLightboxIndex(nextIdx)}
          onMediaChanged={handleLightboxMediaChanged}
        />
      )}

      <GridZoomHud
        visible={zoom.hudVisible}
        effectiveCols={zoom.effectiveCols}
        tierLabel={zoom.tierLabel}
        densityTier={zoom.densityTier}
        groupMode={zoom.groupMode}
        sliderValue={zoom.sliderValue}
        sliderMax={zoom.sliderMax}
      />
    </div>
  );
}
