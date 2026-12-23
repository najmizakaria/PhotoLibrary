import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  ArrowLeft,
  Calendar,
  CircleDot,
  Edit3,
  Eye,
  EyeOff,
  Film,
  Image as ImageIcon,
  MapPin,
  Play,
  RefreshCw,
  Sparkles,
  Star,
  Users,
  X,
} from "lucide-react";
import { engineApi, mediaThumbUrl } from "../api/client";
import type {
  Album,
  MemoryDetail,
  MemoryItem,
  MemoryType,
  SafeDeleteMode,
} from "../api/types";
import { GridZoomControl, GridZoomHud } from "./GridZoomControl";
import {
  LightboxModal,
  revealTileIfOffscreen,
  type LightboxMediaChange,
} from "./LightboxModal";
import { LivePhotoHoverPreview } from "./LivePhotoHoverPreview";
import { VideoHoverPreview, computeHoverRatio } from "./VideoHoverPreview";
import { PHOTO_ZOOM_STOPS, useGridZoom } from "../hooks/useGridZoom";
import { useElapsedSeconds } from "../hooks/useElapsedSeconds";
import { formatElapsed } from "../utils/formatEta";

interface MemoriesViewProps {
  albums: Album[];
  safeDeleteMode: SafeDeleteMode;
  onLibraryChanged: () => void;
}

const TYPE_META: Record<MemoryType, { label: string; icon: typeof Sparkles }> = {
  on_this_day: { label: "On This Day", icon: Calendar },
  trip: { label: "Trip", icon: MapPin },
  person: { label: "People Spotlight", icon: Users },
  event: { label: "Burst Event", icon: Sparkles },
  yearly: { label: "Yearly Highlights", icon: Star },
};

function formatDateSpan(start: string | null, end: string | null): string {
  if (!start && !end) return "";
  if (start && (!end || start === end)) return start;
  return `${start ?? ""} → ${end ?? ""}`;
}

export function MemoriesView({ albums, safeDeleteMode, onLibraryChanged }: MemoriesViewProps) {
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [typeFilter, setTypeFilter] = useState<MemoryType | "">("");
  const [includeDismissed, setIncludeDismissed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const busyElapsed = useElapsedSeconds(busy);
  const [feedback, setFeedback] = useState<{ kind: "success" | "error"; text: string } | null>(
    null,
  );

  // Story Detail + Inline Editor state
  const [activeDetail, setActiveDetail] = useState<MemoryDetail | null>(null);
  const [editing, setEditing] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");
  const [subtitleDraft, setSubtitleDraft] = useState("");
  const [startDateDraft, setStartDateDraft] = useState("");
  const [endDateDraft, setEndDateDraft] = useState("");
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);
  const [hoveredVideoId, setHoveredVideoId] = useState<string | null>(null);
  const [hoveredLiveId, setHoveredLiveId] = useState<string | null>(null);
  const [hoverRatio, setHoverRatio] = useState(0);
  const detailContainerRef = useRef<HTMLDivElement | null>(null);
  const zoom = useGridZoom({
    storageKey: "photolibrary.gridZoom.photos",
    stops: PHOTO_ZOOM_STOPS,
    defaultCols: 6,
    minTilePx: 48,
    enabled: activeDetail !== null && lightboxIndex === null,
    containerRef: detailContainerRef,
  });

  useEffect(() => {
    if (zoom.densityTier === "dense") {
      setHoveredVideoId(null);
      setHoveredLiveId(null);
    }
  }, [zoom.densityTier]);

  const loadMemories = useCallback(async () => {
    setLoading(true);
    try {
      const list = await engineApi.listMemories(includeDismissed, typeFilter || null);
      setMemories(list);
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLoading(false);
    }
  }, [includeDismissed, typeFilter]);

  useEffect(() => {
    void loadMemories();
  }, [loadMemories]);

  const openMemory = async (memoryId: string) => {
    setBusy(true);
    setFeedback(null);
    setEditing(false);
    try {
      const detail = await engineApi.getMemoryDetail(memoryId);
      setActiveDetail(detail);
      setTitleDraft(detail.memory.title);
      setSubtitleDraft(detail.memory.subtitle ?? "");
      setStartDateDraft(detail.memory.start_date ?? "");
      setEndDateDraft(detail.memory.end_date ?? "");
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleGenerate = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await engineApi.generateMemories();
      await loadMemories();
      onLibraryChanged();
      setFeedback({
        kind: "success",
        text: `Memories refreshed: ${res.created} new, ${res.updated} updated (${res.total_active} active; ${res.skipped_dismissed} dismissed preserved).`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (!activeDetail || !titleDraft.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.updateMemory(activeDetail.memory.id, {
        title: titleDraft.trim(),
        subtitle: subtitleDraft.trim() || null,
        start_date: startDateDraft.trim() || null,
        end_date: endDateDraft.trim() || null,
      });
      await openMemory(activeDetail.memory.id);
      await loadMemories();
      setEditing(false);
      setFeedback({
        kind: "success",
        text: "Saved memory changes locally (original files untouched).",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleDismiss = async (memory: MemoryItem) => {
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.updateMemory(memory.id, { is_dismissed: !memory.is_dismissed });
      if (activeDetail?.memory.id === memory.id) {
        setActiveDetail(null);
      }
      await loadMemories();
      setFeedback({
        kind: "success",
        text: memory.is_dismissed
          ? `Restored "${memory.title}".`
          : `Dismissed "${memory.title}" (won't reappear on refresh; originals untouched).`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSetCover = async (mediaId: string) => {
    if (!activeDetail) return;
    setBusy(true);
    try {
      await engineApi.updateMemory(activeDetail.memory.id, { cover_media_id: mediaId });
      await openMemory(activeDetail.memory.id);
      await loadMemories();
      setFeedback({ kind: "success", text: "Updated memory cover photo." });
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveItem = async (mediaId: string) => {
    if (!activeDetail) return;
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.removeMemoryItem(activeDetail.memory.id, mediaId);
      const refreshed = await engineApi.getMemoryDetail(activeDetail.memory.id);
      setActiveDetail(refreshed);
      await loadMemories();
      setFeedback({
        kind: "success",
        text: "Removed item from this memory (original photo stays safely in your library).",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  // --- Story Detail View ---
  if (activeDetail) {
    const { memory, items } = activeDetail;
    const meta = TYPE_META[memory.memory_type];
    return (
      <div className="page-container" ref={detailContainerRef}>
        <div className="album-context-banner">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setActiveDetail(null);
              setEditing(false);
              setFeedback(null);
            }}
          >
            <ArrowLeft size={14} aria-hidden="true" />
            All Memories
          </button>

          <div style={{ flex: 1, minWidth: 200 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <strong style={{ fontSize: 18 }}>{memory.title}</strong>
              <span className="nav-pill">{meta.label}</span>
              {memory.is_user_edited && <span className="pill pill-online">Edited</span>}
              {memory.is_dismissed && <span className="pill pill-offline">Dismissed</span>}
            </div>
            <div className="card-subtitle">
              {memory.subtitle ? `${memory.subtitle} • ` : ""}
              {formatDateSpan(memory.start_date, memory.end_date)} • {items.length} item(s)
            </div>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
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
            {items.length > 0 && (
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={() => setLightboxIndex(0)}
              >
                <Play size={14} fill="currentColor" aria-hidden="true" />
                Play Story
              </button>
            )}
            <button
              type="button"
              className={`btn btn-sm ${editing ? "btn-primary" : ""}`}
              onClick={() => setEditing((prev) => !prev)}
            >
              <Edit3 size={14} aria-hidden="true" />
              {editing ? "Cancel Edit" : "Edit Memory"}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-danger-ghost"
              disabled={busy}
              onClick={() => void handleToggleDismiss(memory)}
            >
              {memory.is_dismissed ? <Eye size={14} /> : <EyeOff size={14} />}
              {memory.is_dismissed ? "Restore" : "Dismiss"}
            </button>
          </div>
        </div>

        {editing && (
          <section className="card">
            <h2 className="card-title">Edit Memory Details (Non-Destructive)</h2>
            <p className="card-subtitle" style={{ marginBottom: 14 }}>
              Renaming or adjusting dates only updates your local catalog — original files are never
              touched.
            </p>
            <form className="memory-edit-form" onSubmit={handleSaveEdit}>
              <div className="field">
                <label htmlFor="mem-title">Title</label>
                <input
                  id="mem-title"
                  className="input"
                  value={titleDraft}
                  onChange={(e) => setTitleDraft(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="mem-subtitle">Subtitle</label>
                <input
                  id="mem-subtitle"
                  className="input"
                  value={subtitleDraft}
                  onChange={(e) => setSubtitleDraft(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mem-start">Start Date</label>
                <input
                  id="mem-start"
                  type="date"
                  className="input"
                  value={startDateDraft.slice(0, 10)}
                  onChange={(e) => setStartDateDraft(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="mem-end">End Date</label>
                <input
                  id="mem-end"
                  type="date"
                  className="input"
                  value={endDateDraft.slice(0, 10)}
                  onChange={(e) => setEndDateDraft(e.target.value)}
                />
              </div>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                Save Changes
              </button>
            </form>
          </section>
        )}

        {feedback && (
          <div
            className={`banner ${feedback.kind === "success" ? "banner-success" : "banner-error"}`}
            role="status"
          >
            {feedback.text}
          </div>
        )}

        <div
          className="photo-grid photo-grid-zoomable"
          data-density={zoom.densityTier}
          style={zoom.gridStyle}
        >
          {items.map((item, idx) => {
            const isCover = memory.cover_media_id === item.id;
            const isVideo = item.media_type === "video";
            const isLive = item.media_type === "photo" && Boolean(item.has_motion_video);
            const allowHoverPlayback = zoom.densityTier !== "dense";
            return (
              <div
                key={item.id}
                data-zoom-anchor-id={item.id}
                className="memory-media-card"
                onMouseEnter={() => {
                  if (!allowHoverPlayback) return;
                  if (isVideo) setHoveredVideoId(item.id);
                  if (isLive) setHoveredLiveId(item.id);
                }}
                onMouseMove={(e) => {
                  if (isVideo && allowHoverPlayback) setHoverRatio(computeHoverRatio(e));
                }}
                onMouseLeave={() => {
                  if (hoveredVideoId === item.id) setHoveredVideoId(null);
                  if (hoveredLiveId === item.id) setHoveredLiveId(null);
                }}
              >
                <button
                  type="button"
                  className="photo-tile memory-media-tile"
                  onClick={() => setLightboxIndex(idx)}
                  style={
                    item.thumbhash
                      ? {
                          backgroundImage: `url(${item.thumbhash})`,
                          backgroundSize: "cover",
                          backgroundPosition: "center",
                        }
                      : undefined
                  }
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
                      {isVideo ? <Film size={26} /> : <ImageIcon size={26} />}
                      <span>{item.file_name}</span>
                    </div>
                  )}
                  {isVideo && allowHoverPlayback && (
                    <VideoHoverPreview
                      item={item}
                      active={hoveredVideoId === item.id}
                      hoverRatio={hoverRatio}
                    />
                  )}
                  {isLive && (
                    <>
                      {allowHoverPlayback && (
                        <LivePhotoHoverPreview
                          item={item}
                          active={hoveredLiveId === item.id}
                        />
                      )}
                      <span
                        className={`tile-live-badge ${hoveredLiveId === item.id ? "playing" : ""}`}
                        title={
                          item.motion_type === "android_motion"
                            ? "Motion Photo — hover to preview"
                            : "Live Photo — hover to preview"
                        }
                      >
                        <CircleDot size={11} aria-hidden="true" />
                        LIVE
                      </span>
                    </>
                  )}
                </button>
                <div className="memory-item-actions">
                  <button
                    type="button"
                    className={`btn btn-sm ${isCover ? "btn-primary" : ""}`}
                    disabled={busy || isCover}
                    onClick={() => void handleSetCover(item.id)}
                    title={isCover ? "Current memory cover" : "Use as memory cover"}
                  >
                    <Star size={12} fill={isCover ? "currentColor" : "none"} />
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => void handleRemoveItem(item.id)}
                    title="Remove from this memory (keeps original photo)"
                  >
                    <X size={12} />
                  </button>
                </div>
              </div>
            );
          })}
        </div>

        {lightboxIndex !== null && items[lightboxIndex] && (
          <LightboxModal
            items={items}
            index={lightboxIndex}
            albums={albums}
            safeDeleteMode={safeDeleteMode}
            onClose={(lastViewedId) => {
              setLightboxIndex(null);
              window.requestAnimationFrame(() =>
                revealTileIfOffscreen(detailContainerRef.current, lastViewedId),
              );
            }}
            onNavigate={(nextIdx) => setLightboxIndex(nextIdx)}
            onMediaChanged={(change: LightboxMediaChange) => {
              onLibraryChanged();
              if (change.kind === "deleted") {
                const nextItems = items.filter((it) => it.id !== change.mediaId);
                setActiveDetail({
                  memory: { ...memory, item_count: nextItems.length },
                  items: nextItems,
                });
                setLightboxIndex((cur) =>
                  cur === null || nextItems.length === 0
                    ? null
                    : Math.min(cur, nextItems.length - 1),
                );
                return;
              }
              if (change.kind === "updated") {
                const u = change.media;
                if (u.is_hidden) {
                  const nextItems = items.filter((it) => it.id !== u.id);
                  setActiveDetail({
                    memory: { ...memory, item_count: nextItems.length },
                    items: nextItems,
                  });
                  setLightboxIndex((cur) =>
                    cur === null || nextItems.length === 0
                      ? null
                      : Math.min(cur, nextItems.length - 1),
                  );
                  return;
                }
                setActiveDetail({
                  memory,
                  items: items.map((it) =>
                    it.id === u.id
                      ? {
                          ...it,
                          is_favorite: u.is_favorite,
                          is_hidden: u.is_hidden,
                          captured_at_utc: u.captured_at_utc,
                          date_source: u.date_source,
                          geo_city: u.geo_city,
                          geo_state: u.geo_state,
                          geo_country: u.geo_country,
                        }
                      : it,
                  ),
                });
              }
            }}
          />
        )}
        <GridZoomHud
          visible={zoom.hudVisible}
          effectiveCols={zoom.effectiveCols}
          tierLabel={zoom.tierLabel}
          densityTier={zoom.densityTier}
          sliderValue={zoom.sliderValue}
          sliderMax={zoom.sliderMax}
        />
      </div>
    );
  }

  // --- Main Memories Gallery ---
  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Memories &amp; Auto-Collections</h1>
          <p className="page-subtitle">
            Rediscover On This Day, Yearly Highlights, Geo-Clustered Trips, Burst Events, and
            People Spotlights — generated 100% locally and fully editable.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className={`btn btn-sm ${includeDismissed ? "btn-primary" : ""}`}
            onClick={() => setIncludeDismissed((prev) => !prev)}
          >
            <EyeOff size={14} aria-hidden="true" />
            {includeDismissed ? "Showing Dismissed" : "Show Dismissed"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void handleGenerate()}
          >
            <RefreshCw size={15} className={busy ? "spin" : ""} aria-hidden="true" />
            {busy
              ? busyElapsed >= 1
                ? `Generating... (${formatElapsed(busyElapsed)})`
                : "Generating..."
              : "Generate / Refresh Memories"}
          </button>
        </div>
      </header>

      <div className="filter-pills" role="group" aria-label="Filter memories by type">
        {(
          [
            ["", "All"],
            ["on_this_day", "On This Day"],
            ["trip", "Trips"],
            ["person", "People"],
            ["event", "Events"],
            ["yearly", "Yearly"],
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

      {feedback && (
        <div
          className={`banner ${feedback.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
        >
          {feedback.text}
        </div>
      )}

      {loading ? (
        <div className="card empty-state">Loading your local memories...</div>
      ) : memories.length === 0 ? (
        <div className="card empty-state">
          <Sparkles size={34} aria-hidden="true" />
          <strong>No memories generated yet.</strong>
          <span>
            Click <strong>Generate / Refresh Memories</strong> above to automatically build On This
            Day, Trips, Yearly Highlights, Burst Events, and People Spotlights from your catalog.
          </span>
        </div>
      ) : (
        <section className="memories-grid" aria-label="Memories collection">
          {memories.map((mem) => {
            const meta = TYPE_META[mem.memory_type];
            const Icon = meta.icon;
            return (
              <article
                key={mem.id}
                className={`memory-hero-card ${mem.is_dismissed ? "dismissed" : ""}`}
              >
                <button
                  type="button"
                  className="memory-hero-click"
                  onClick={() => void openMemory(mem.id)}
                >
                  {mem.cover_media_id ? (
                    <img
                      src={mediaThumbUrl(mem.cover_media_id, "md")}
                      alt={mem.title}
                      loading="lazy"
                    />
                  ) : (
                    <div className="memory-hero-fallback">
                      <Sparkles size={36} />
                    </div>
                  )}
                  <div className="memory-hero-gradient" />
                  <span className="memory-type-badge">
                    <Icon size={12} aria-hidden="true" />
                    {meta.label}
                  </span>
                  <div className="memory-hero-info">
                    <h2 className="memory-hero-title">{mem.title}</h2>
                    <p className="memory-hero-sub">
                      {mem.subtitle || formatDateSpan(mem.start_date, mem.end_date)} •{" "}
                      {mem.item_count} item(s)
                    </p>
                  </div>
                </button>
                <button
                  type="button"
                  className="memory-quick-dismiss"
                  title={mem.is_dismissed ? "Restore memory" : "Dismiss memory"}
                  onClick={(e) => {
                    e.stopPropagation();
                    void handleToggleDismiss(mem);
                  }}
                >
                  {mem.is_dismissed ? <Eye size={14} /> : <X size={14} />}
                </button>
              </article>
            );
          })}
        </section>
      )}
    </div>
  );
}
