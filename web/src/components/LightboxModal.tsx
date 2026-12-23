import { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  CircleDot,
  Edit3,
  Eye,
  EyeOff,
  Film,
  FolderPlus,
  Heart,
  Info,
  MapPin,
  Trash2,
  WifiOff,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  engineApi,
  faceCropUrl,
  mediaMotionUrl,
  mediaOriginalUrl,
  mediaThumbUrl,
} from "../api/client";
import type { Album, MediaDetail, MediaItem, SafeDeleteMode } from "../api/types";

export type LightboxMediaChange =
  | { kind: "deleted"; mediaId: string }
  | { kind: "updated"; media: MediaDetail }
  | { kind: "album_changed"; mediaId: string; albumId: string; removed: boolean };

/** Scrolls a tile into view ONLY if it drifted outside the visible scroll viewport. */
export function revealTileIfOffscreen(
  container: HTMLElement | null,
  mediaId: string | undefined,
): void {
  if (!container || !mediaId) return;
  const safeId =
    typeof CSS !== "undefined" && typeof CSS.escape === "function"
      ? CSS.escape(mediaId)
      : mediaId.replace(/["\\]/g, "\\$&");
  const tile = container.querySelector<HTMLElement>(`[data-zoom-anchor-id="${safeId}"]`);
  if (!tile) return;
  const scroller = container.closest(".main-content") as HTMLElement | null;
  const rect = tile.getBoundingClientRect();
  const topBound = scroller ? scroller.getBoundingClientRect().top + 56 : 56;
  const bottomBound = scroller ? scroller.getBoundingClientRect().bottom - 20 : window.innerHeight - 20;
  if (rect.top < topBound || rect.bottom > bottomBound) {
    tile.scrollIntoView({ block: "center" });
  }
}

interface LightboxModalProps {
  items: MediaItem[];
  index: number;
  albums: Album[];
  safeDeleteMode: SafeDeleteMode;
  initialTimestampMs?: number | null;
  onClose: (lastViewedMediaId?: string) => void;
  onNavigate: (nextIndex: number) => void;
  onMediaChanged: (change: LightboxMediaChange) => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatDuration(ms: number | null): string {
  if (ms === null || ms <= 0) return "—";
  const totalSec = Math.floor(ms / 1000);
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

function formatDateSource(source: string): string {
  switch (source) {
    case "exif":
      return "EXIF (High confidence)";
    case "video":
      return "Video metadata (High)";
    case "sidecar":
      return "Sidecar metadata";
    case "filename":
      return "Filename pattern";
    case "user_override":
      return "Manual DB override (Original untouched)";
    default:
      return "File modified time (Low)";
  }
}

function toDatetimeLocalValue(isoUtc: string | null): string {
  if (!isoUtc) return "";
  const d = new Date(isoUtc);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function LightboxModal({
  items,
  index,
  albums,
  safeDeleteMode,
  initialTimestampMs = null,
  onClose,
  onNavigate,
  onMediaChanged,
}: LightboxModalProps) {
  const item = items[index];
  const seekAppliedRef = useRef(false);
  const holdPlayRef = useRef(false);
  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [showInfo, setShowInfo] = useState(true);
  const [zoomed, setZoomed] = useState(false);
  const [playingLive, setPlayingLive] = useState(false);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirmTrash, setConfirmTrash] = useState(false);
  const [saving, setSaving] = useState(false);
  const [drawerMsg, setDrawerMsg] = useState<string | null>(null);
  const [actionToast, setActionToast] = useState<string | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  const showToast = (msg: string) => {
    setActionToast(msg);
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setActionToast(null);
    }, 2400);
  };

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  // Editable non-destructive metadata draft
  const [captionDraft, setCaptionDraft] = useState("");
  const [dateDraft, setDateDraft] = useState("");
  const [cityDraft, setCityDraft] = useState("");
  const [stateDraft, setStateDraft] = useState("");
  const [countryDraft, setCountryDraft] = useState("");

  const hasPrev = index > 0;
  const hasNext = index < items.length - 1;
  const isOffline = item.availability === "offline" || item.source_status === "offline";
  const manualAlbums = albums.filter((a) => a.album_type === "manual");
  const isFavorite = detail ? detail.is_favorite : item.is_favorite;
  const isHidden = detail ? detail.is_hidden : item.is_hidden;
  const effectiveMotionType = detail?.motion_type ?? item.motion_type ?? null;
  const hasMotionVideo = Boolean(detail?.has_motion_video ?? item.has_motion_video);

  const loadDetail = async (mediaId: string) => {
    try {
      const res = await engineApi.getMediaDetail(mediaId);
      setDetail(res);
      setCaptionDraft(res.user_caption ?? "");
      setDateDraft(toDatetimeLocalValue(res.captured_at_utc));
      setCityDraft(res.geo_city ?? "");
      setStateDraft(res.geo_state ?? "");
      setCountryDraft(res.geo_country ?? "");
    } catch {
      // Keep base item info visible
    }
  };

  useEffect(() => {
    setZoomed(false);
    holdPlayRef.current = false;
    setPlayingLive(false);
    setLiveError(null);
    setEditing(false);
    setConfirmTrash(false);
    setDrawerMsg(null);
    setDetail(null);
    seekAppliedRef.current = false;
    void loadDetail(item.id);
  }, [item.id]);

  const handleToggleFavorite = async () => {
    setSaving(true);
    try {
      const next = await engineApi.updateMediaMetadata(item.id, {
        is_favorite: !isFavorite,
      });
      setDetail(next);
      onMediaChanged({ kind: "updated", media: next });
    } finally {
      setSaving(false);
    }
  };

  const handleToggleHidden = async () => {
    setSaving(true);
    try {
      const next = await engineApi.updateMediaMetadata(item.id, {
        is_hidden: !isHidden,
      });
      setDetail(next);
      showToast(next.is_hidden ? "Hidden from timeline" : "Restored to timeline");
      onMediaChanged({ kind: "updated", media: next });
    } finally {
      setSaving(false);
    }
  };

  const handleSaveMetadata = async () => {
    setSaving(true);
    setDrawerMsg(null);
    try {
      const patch: Record<string, string | null> = {
        user_caption: captionDraft,
        geo_city: cityDraft,
        geo_state: stateDraft,
        geo_country: countryDraft,
      };
      if (dateDraft) {
        const parsed = new Date(dateDraft);
        if (!Number.isNaN(parsed.getTime())) {
          patch.captured_at_utc = parsed.toISOString();
        }
      }
      const next = await engineApi.updateMediaMetadata(item.id, patch);
      setDetail(next);
      setEditing(false);
      setDrawerMsg("Saved to local catalog (original file untouched).");
      onMediaChanged({ kind: "updated", media: next });
    } catch (err) {
      setDrawerMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleToggleAlbum = async (albumId: string) => {
    if (!detail) return;
    setSaving(true);
    try {
      const member = detail.album_ids.includes(albumId);
      if (member) {
        await engineApi.removeItemsFromAlbum(albumId, [item.id]);
      } else {
        await engineApi.addItemsToAlbum(albumId, [item.id]);
      }
      await loadDetail(item.id);
      onMediaChanged({ kind: "album_changed", mediaId: item.id, albumId, removed: member });
    } finally {
      setSaving(false);
    }
  };

  const handleSafeDelete = async () => {
    setSaving(true);
    const deletedId = item.id;
    const deletedName = item.file_name;
    try {
      await engineApi.deleteOriginal(deletedId);
      setConfirmTrash(false);
      showToast(
        `Moved "${deletedName}" to ${
          safeDeleteMode === "quarantine" ? "Quarantine" : "Recycle Bin"
        }`,
      );
      onMediaChanged({ kind: "deleted", mediaId: deletedId });
    } catch (err) {
      setDrawerMsg(err instanceof Error ? err.message : String(err));
      setConfirmTrash(false);
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const inInput =
        target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA");
      if (event.key === "Escape") {
        if (editing) {
          setEditing(false);
        } else {
          onClose(item.id);
        }
      } else if (inInput) {
        return;
      } else if (event.key === "ArrowLeft" && hasPrev) {
        onNavigate(index - 1);
      } else if (event.key === "ArrowRight" && hasNext) {
        onNavigate(index + 1);
      } else if (event.key.toLowerCase() === "i") {
        setShowInfo((prev) => !prev);
      } else if (event.key.toLowerCase() === "f") {
        void handleToggleFavorite();
      } else if (event.key.toLowerCase() === "z" && item.media_type === "photo") {
        setZoomed((prev) => !prev);
      } else if (event.key.toLowerCase() === "l" && item.media_type === "photo" && hasMotionVideo) {
        holdPlayRef.current = false;
        setLiveError(null);
        setPlayingLive((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const photoSrc =
    zoomed && !isOffline
      ? mediaOriginalUrl(item.id)
      : item.has_thumb_md
        ? mediaThumbUrl(item.id, "md")
        : !isOffline
          ? mediaOriginalUrl(item.id)
          : mediaThumbUrl(item.id, "sm");

  const effectiveCaptured = detail?.captured_at_utc ?? item.captured_at_utc;
  const effectiveDateSource = detail?.date_source ?? item.date_source;
  const capturedDisplay = effectiveCaptured
    ? new Date(effectiveCaptured).toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "Unknown date";

  const locationLine = [
    detail?.geo_city ?? item.geo_city,
    detail?.geo_state ?? item.geo_state,
    detail?.geo_country ?? item.geo_country,
  ]
    .filter(Boolean)
    .join(", ");

  return (
    <div
      className="lightbox-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`Viewing ${item.file_name}`}
    >
      <div className="lightbox-header">
        <div className="lightbox-title-group">
          <span className="lightbox-filename">{item.file_name}</span>
          <span className="lightbox-meta-pill">{item.source_name}</span>
          {locationLine && (
            <span className="lightbox-meta-pill">
              <MapPin size={12} style={{ marginRight: 4, verticalAlign: "-2px" }} />
              {locationLine}
            </span>
          )}
          {item.media_type === "video" &&
            initialTimestampMs !== null &&
            initialTimestampMs > 0 && (
              <span className="lightbox-meta-pill">
                Jumped to {formatDuration(initialTimestampMs)}
              </span>
            )}
          {isOffline && (
            <span className="lightbox-offline-pill">
              <WifiOff size={13} aria-hidden="true" />
              Source Offline — Cached Preview
            </span>
          )}
        </div>

        <div className="lightbox-controls">
          {item.media_type === "photo" && hasMotionVideo && (
            <button
              type="button"
              className={`lightbox-live-btn ${playingLive ? "active" : ""}`}
              onClick={() => {
                holdPlayRef.current = false;
                setLiveError(null);
                setPlayingLive((prev) => !prev);
              }}
              title="Play/Stop Live Motion with sound (L)"
            >
              <CircleDot size={15} aria-hidden="true" />
              {playingLive ? "Playing LIVE" : "LIVE"}
            </button>
          )}
          <button
            type="button"
            className={`lightbox-icon-btn ${isFavorite ? "fav-active" : ""}`}
            onClick={() => void handleToggleFavorite()}
            disabled={saving}
            aria-label={isFavorite ? "Remove from favorites" : "Add to favorites"}
            title="Favorite (F)"
          >
            <Heart size={19} fill={isFavorite ? "currentColor" : "none"} />
          </button>
          {item.media_type === "photo" && !isOffline && (
            <button
              type="button"
              className="lightbox-icon-btn"
              onClick={() => setZoomed((prev) => !prev)}
              aria-label={zoomed ? "Zoom out" : "Zoom to original resolution"}
              title="Toggle full-resolution zoom (Z)"
            >
              {zoomed ? <ZoomOut size={19} /> : <ZoomIn size={19} />}
            </button>
          )}
          <button
            type="button"
            className={`lightbox-icon-btn ${showInfo ? "active" : ""}`}
            onClick={() => setShowInfo((prev) => !prev)}
            aria-label="Toggle info panel"
            title="Toggle EXIF & details (I)"
          >
            <Info size={19} />
          </button>
          <button
            type="button"
            className="lightbox-icon-btn"
            onClick={() => onClose(item.id)}
            aria-label="Close viewer"
            title="Close (Esc)"
          >
            <X size={20} />
          </button>
        </div>
      </div>

      <div className="lightbox-body">
        <div className={`lightbox-stage ${zoomed ? "zoomed" : ""}`}>
          {actionToast && (
            <div className="lightbox-action-toast" role="status" aria-live="polite">
              {actionToast}
            </div>
          )}
          {hasPrev && (
            <button
              type="button"
              className="lightbox-nav prev"
              onClick={() => onNavigate(index - 1)}
              aria-label="Previous item"
            >
              <ChevronLeft size={28} />
            </button>
          )}

          {item.media_type === "video" ? (
            isOffline ? (
              <div className="lightbox-video-offline">
                {item.has_thumb_md ? (
                  <img
                    src={mediaThumbUrl(item.id, "md")}
                    alt={item.file_name}
                    className="lightbox-image"
                  />
                ) : (
                  <Film size={54} aria-hidden="true" />
                )}
                <p>
                  Reconnect <strong>{item.source_name}</strong> to play this video.
                </p>
              </div>
            ) : (
              <video
                key={`${item.id}-${initialTimestampMs ?? 0}`}
                className="lightbox-video"
                src={mediaOriginalUrl(item.id)}
                poster={item.has_thumb_md ? mediaThumbUrl(item.id, "md") : undefined}
                controls
                autoPlay
                playsInline
                onLoadedMetadata={(e) => {
                  if (
                    !seekAppliedRef.current &&
                    initialTimestampMs !== null &&
                    initialTimestampMs > 0
                  ) {
                    seekAppliedRef.current = true;
                    const targetSec = initialTimestampMs / 1000;
                    if (
                      Number.isFinite(e.currentTarget.duration) &&
                      targetSec < e.currentTarget.duration
                    ) {
                      e.currentTarget.currentTime = targetSec;
                    } else if (!Number.isFinite(e.currentTarget.duration)) {
                      e.currentTarget.currentTime = targetSec;
                    }
                  }
                }}
              />
            )
          ) : (
            <div
              className="lightbox-live-stage-wrap"
              onPointerDown={() => {
                if (hasMotionVideo && !zoomed) {
                  holdPlayRef.current = true;
                  setLiveError(null);
                  setPlayingLive(true);
                }
              }}
              onPointerUp={() => {
                if (holdPlayRef.current) {
                  holdPlayRef.current = false;
                  setPlayingLive(false);
                }
              }}
              onPointerLeave={() => {
                if (holdPlayRef.current) {
                  holdPlayRef.current = false;
                  setPlayingLive(false);
                }
              }}
            >
              <img
                key={`${item.id}-${zoomed ? "full" : "md"}`}
                src={photoSrc}
                alt={item.file_name}
                className={`lightbox-image ${zoomed ? "zoomed" : ""} ${playingLive ? "live-hidden" : ""}`}
                draggable={false}
                onClick={() => {
                  if (!isOffline && !hasMotionVideo) setZoomed((prev) => !prev);
                }}
              />
              {hasMotionVideo && playingLive && (
                <video
                  key={`live-${item.id}`}
                  className="lightbox-video lightbox-live-video-overlay"
                  src={mediaMotionUrl(item.id)}
                  autoPlay
                  playsInline
                  onEnded={() => setPlayingLive(false)}
                  onError={() => {
                    setPlayingLive(false);
                    setLiveError("Unable to play motion clip (source may be offline).");
                  }}
                />
              )}
              {hasMotionVideo && (
                <div className="lightbox-live-hint">
                  {playingLive ? (
                    <span className="lightbox-live-playing-pill">● LIVE</span>
                  ) : liveError ? (
                    <span>{liveError}</span>
                  ) : (
                    <span>
                      {effectiveMotionType === "android_motion" ? "Motion Photo" : "Live Photo"} —
                      Hold image or press <strong>L</strong> to play with sound
                    </span>
                  )}
                </div>
              )}
            </div>
          )}

          {hasNext && (
            <button
              type="button"
              className="lightbox-nav next"
              onClick={() => onNavigate(index + 1)}
              aria-label="Next item"
            >
              <ChevronRight size={28} />
            </button>
          )}
        </div>

        {showInfo && (
          <aside className="lightbox-drawer" aria-label="Media details">
            <div className="drawer-header-row">
              <h3>Details</h3>
              <button
                type="button"
                className="drawer-action-btn"
                onClick={() => setEditing((prev) => !prev)}
              >
                <Edit3 size={13} aria-hidden="true" />
                {editing ? "Cancel" : "Edit Info"}
              </button>
            </div>

            {drawerMsg && <div className="drawer-status-msg">{drawerMsg}</div>}

            {editing ? (
              <div className="drawer-edit-form">
                <label className="drawer-field">
                  <span>Caption</span>
                  <input
                    type="text"
                    value={captionDraft}
                    onChange={(e) => setCaptionDraft(e.target.value)}
                    placeholder="Add searchable caption..."
                  />
                </label>
                <label className="drawer-field">
                  <span>Capture Date & Time (DB Override)</span>
                  <input
                    type="datetime-local"
                    value={dateDraft}
                    onChange={(e) => setDateDraft(e.target.value)}
                  />
                </label>
                <label className="drawer-field">
                  <span>City</span>
                  <input
                    type="text"
                    value={cityDraft}
                    onChange={(e) => setCityDraft(e.target.value)}
                    placeholder="e.g. Kuala Terengganu"
                  />
                </label>
                <label className="drawer-field">
                  <span>State / Region</span>
                  <input
                    type="text"
                    value={stateDraft}
                    onChange={(e) => setStateDraft(e.target.value)}
                    placeholder="e.g. Terengganu"
                  />
                </label>
                <label className="drawer-field">
                  <span>Country</span>
                  <input
                    type="text"
                    value={countryDraft}
                    onChange={(e) => setCountryDraft(e.target.value)}
                    placeholder="e.g. Malaysia"
                  />
                </label>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={saving}
                  onClick={() => void handleSaveMetadata()}
                >
                  {saving ? "Saving..." : "Save to Catalog"}
                </button>
              </div>
            ) : (
              <>
                {detail?.user_caption && (
                  <div className="drawer-section">
                    <div className="drawer-label">Caption</div>
                    <div className="drawer-value">{detail.user_caption}</div>
                  </div>
                )}

                <div className="drawer-section">
                  <div className="drawer-label">Captured</div>
                  <div className="drawer-value">{capturedDisplay}</div>
                  <div className="drawer-hint">{formatDateSource(effectiveDateSource)}</div>
                </div>

                {locationLine && (
                  <div className="drawer-section">
                    <div className="drawer-label">Location (Offline Geo)</div>
                    <div className="drawer-value">{locationLine}</div>
                    {detail && detail.gps_lat !== null && detail.gps_lon !== null && (
                      <div className="drawer-mono">
                        {detail.gps_lat.toFixed(5)}, {detail.gps_lon.toFixed(5)}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}

            <div className="drawer-section">
              <div className="drawer-label">Source & File</div>
              <div className="drawer-value">
                {item.source_name} ({isOffline ? "Offline" : "Online"})
              </div>
              <div className="drawer-mono">{item.relative_path}</div>
              <div className="drawer-hint">
                {formatBytes(item.size_bytes)}
                {item.width && item.height ? ` • ${item.width} × ${item.height}` : ""}
                {item.media_type === "video" && item.duration_ms
                  ? ` • ${formatDuration(item.duration_ms)}`
                  : ""}
              </div>
              {hasMotionVideo && (
                <div className="drawer-hint">
                  {effectiveMotionType === "android_motion"
                    ? "Motion Photo (Android / Samsung embedded video)"
                    : "Live Photo (iPhone still + paired .MOV clip)"}
                </div>
              )}
            </div>

            {detail && detail.faces.length > 0 && (
              <div className="drawer-section">
                <div className="drawer-label">People Detected ({detail.faces.length})</div>
                <div className="drawer-people-list">
                  {detail.faces.map((face) => (
                    <div key={face.id} className="drawer-person-pill">
                      <img src={faceCropUrl(face.id)} alt={face.person_name ?? "Face"} />
                      <span>
                        {face.person_name ?? "Unnamed"}
                        {face.person_is_self ? " (Me)" : ""}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {manualAlbums.length > 0 && (
              <div className="drawer-section">
                <div className="drawer-label">Virtual Albums</div>
                <div className="drawer-albums-list">
                  {manualAlbums.map((alb) => {
                    const included = detail?.album_ids.includes(alb.id) ?? false;
                    return (
                      <button
                        key={alb.id}
                        type="button"
                        className={`drawer-album-chip ${included ? "included" : ""}`}
                        disabled={saving || !detail}
                        onClick={() => void handleToggleAlbum(alb.id)}
                      >
                        {included ? <Check size={12} /> : <FolderPlus size={12} />}
                        {alb.title}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {detail && (detail.camera_make || detail.camera_model || detail.lens_model) && (
              <div className="drawer-section">
                <div className="drawer-label">Camera</div>
                <div className="drawer-value">
                  {[detail.camera_make, detail.camera_model].filter(Boolean).join(" ")}
                </div>
                {detail.lens_model && <div className="drawer-hint">{detail.lens_model}</div>}
                <div className="drawer-hint">
                  {[
                    detail.aperture ? `f/${detail.aperture}` : null,
                    detail.shutter_speed,
                    detail.focal_length ? `${detail.focal_length}mm` : null,
                    detail.iso ? `ISO ${detail.iso}` : null,
                  ]
                    .filter(Boolean)
                    .join(" • ")}
                </div>
              </div>
            )}

            {detail && item.media_type === "video" && (detail.video_codec || detail.fps) && (
              <div className="drawer-section">
                <div className="drawer-label">Video Stream</div>
                <div className="drawer-hint">
                  {[
                    detail.video_codec?.toUpperCase(),
                    detail.audio_codec?.toUpperCase(),
                    detail.fps ? `${detail.fps} fps` : null,
                  ]
                    .filter(Boolean)
                    .join(" • ")}
                </div>
              </div>
            )}

            <div className="drawer-footer-actions">
              <button
                type="button"
                className="drawer-action-btn"
                disabled={saving}
                onClick={() => void handleToggleHidden()}
              >
                {isHidden ? <Eye size={14} /> : <EyeOff size={14} />}
                {isHidden ? "Unhide Photo" : "Hide from Timeline"}
              </button>

              {!isOffline &&
                (confirmTrash ? (
                  <div className="confirm-row">
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      disabled={saving}
                      onClick={() => void handleSafeDelete()}
                    >
                      Confirm{" "}
                      {safeDeleteMode === "quarantine" ? "Quarantine" : "Recycle Bin"}
                      {effectiveMotionType === "apple_live" ? " (Photo + .MOV)" : ""}
                    </button>
                    <button
                      type="button"
                      className="drawer-action-btn"
                      onClick={() => setConfirmTrash(false)}
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    className="drawer-action-btn danger"
                    onClick={() => setConfirmTrash(true)}
                  >
                    <Trash2 size={14} />
                    Move Original to{" "}
                    {safeDeleteMode === "quarantine" ? "Quarantine" : "Recycle Bin"}
                  </button>
                ))}
            </div>

            <div className="drawer-hint">
              <code>←/→</code> Nav • <code>F</code> Fav • <code>I</code> Info • <code>Z</code> Zoom
              {hasMotionVideo ? (
                <>
                  {" "}
                  • <code>L</code> Live
                </>
              ) : null}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
