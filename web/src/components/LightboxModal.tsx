import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Film,
  Info,
  WifiOff,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { engineApi, mediaOriginalUrl, mediaThumbUrl } from "../api/client";
import type { MediaDetail, MediaItem } from "../api/types";

interface LightboxModalProps {
  items: MediaItem[];
  index: number;
  onClose: () => void;
  onNavigate: (nextIndex: number) => void;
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
      return "Manual override";
    default:
      return "File modified time (Low)";
  }
}

export function LightboxModal({
  items,
  index,
  onClose,
  onNavigate,
}: LightboxModalProps) {
  const item = items[index];
  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [showInfo, setShowInfo] = useState(true);
  const [zoomed, setZoomed] = useState(false);

  const hasPrev = index > 0;
  const hasNext = index < items.length - 1;
  const isOffline = item.availability === "offline" || item.source_status === "offline";

  useEffect(() => {
    setZoomed(false);
    setDetail(null);
    let cancelled = false;
    void engineApi
      .getMediaDetail(item.id)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch(() => {
        // Keep base item info visible
      });
    return () => {
      cancelled = true;
    };
  }, [item.id]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      } else if (event.key === "ArrowLeft" && hasPrev) {
        onNavigate(index - 1);
      } else if (event.key === "ArrowRight" && hasNext) {
        onNavigate(index + 1);
      } else if (event.key.toLowerCase() === "i") {
        setShowInfo((prev) => !prev);
      } else if (event.key.toLowerCase() === "z" && item.media_type === "photo") {
        setZoomed((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [hasNext, hasPrev, index, item.media_type, onClose, onNavigate]);

  const photoSrc =
    zoomed && !isOffline
      ? mediaOriginalUrl(item.id)
      : item.has_thumb_md
        ? mediaThumbUrl(item.id, "md")
        : !isOffline
          ? mediaOriginalUrl(item.id)
          : mediaThumbUrl(item.id, "sm");

  const capturedDisplay = item.captured_at_utc
    ? new Date(item.captured_at_utc).toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "Unknown date";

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
          {isOffline && (
            <span className="lightbox-offline-pill">
              <WifiOff size={13} aria-hidden="true" />
              Source Offline — Cached Preview
            </span>
          )}
        </div>

        <div className="lightbox-controls">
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
            title="Toggle EXIF & source details (I)"
          >
            <Info size={19} />
          </button>
          <button
            type="button"
            className="lightbox-icon-btn"
            onClick={onClose}
            aria-label="Close viewer"
            title="Close (Esc)"
          >
            <X size={20} />
          </button>
        </div>
      </div>

      <div className="lightbox-body">
        <div className={`lightbox-stage ${zoomed ? "zoomed" : ""}`}>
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
                key={item.id}
                className="lightbox-video"
                src={mediaOriginalUrl(item.id)}
                poster={item.has_thumb_md ? mediaThumbUrl(item.id, "md") : undefined}
                controls
                autoPlay
                playsInline
              />
            )
          ) : (
            <img
              key={`${item.id}-${zoomed ? "full" : "md"}`}
              src={photoSrc}
              alt={item.file_name}
              className={`lightbox-image ${zoomed ? "zoomed" : ""}`}
              onClick={() => {
                if (!isOffline) setZoomed((prev) => !prev);
              }}
            />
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
            <h3>Details</h3>

            <div className="drawer-section">
              <div className="drawer-label">Captured</div>
              <div className="drawer-value">{capturedDisplay}</div>
              <div className="drawer-hint">{formatDateSource(item.date_source)}</div>
            </div>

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
            </div>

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

            {detail && detail.gps_lat !== null && detail.gps_lon !== null && (
              <div className="drawer-section">
                <div className="drawer-label">GPS Coordinates</div>
                <div className="drawer-mono">
                  {detail.gps_lat.toFixed(5)}, {detail.gps_lon.toFixed(5)}
                </div>
              </div>
            )}

            <div className="drawer-section">
              <div className="drawer-label">Shortcuts</div>
              <div className="drawer-hint">
                <code>← / →</code> Navigate • <code>I</code> Info • <code>Z</code> Zoom •{" "}
                <code>Esc</code> Close
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
