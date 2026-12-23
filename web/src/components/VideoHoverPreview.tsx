import { useEffect, useState, type MouseEvent } from "react";
import { mediaSpriteUrl } from "../api/client";
import type { MediaItem } from "../api/types";

interface VideoHoverPreviewProps {
  item: MediaItem;
  active: boolean;
  hoverRatio: number;
}

function formatSec(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

/**
 * Smooth CSS-sprite storyboard hover scrubber for video tiles.
 * Loads `/api/v1/media/{id}/sprite` lazily on first hover (generating & caching server-side
 * if needed) and scrubs cleanly across all horizontal sprite frames with zero `<video>` decode.
 */
export function VideoHoverPreview({ item, active, hoverRatio }: VideoHoverPreviewProps) {
  const [spriteLoaded, setSpriteLoaded] = useState(false);
  const [spriteFailed, setSpriteFailed] = useState(false);
  const [detectedFrames, setDetectedFrames] = useState<number>(item.video_sprite_frames ?? 0);

  const spriteUrl = mediaSpriteUrl(item.id);

  useEffect(() => {
    if (!active || spriteLoaded || spriteFailed) return;
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      const inferred = Math.max(1, Math.round(img.naturalWidth / 240));
      setDetectedFrames(item.video_sprite_frames ?? inferred);
      setSpriteLoaded(true);
    };
    img.onerror = () => {
      if (!cancelled) setSpriteFailed(true);
    };
    img.src = spriteUrl;
    return () => {
      cancelled = true;
    };
  }, [active, item.video_sprite_frames, spriteFailed, spriteLoaded, spriteUrl]);

  if (!active || !spriteLoaded || detectedFrames <= 0) {
    return null;
  }

  const clamped = Math.max(0, Math.min(0.9999, hoverRatio));
  const frameIdx = Math.min(detectedFrames - 1, Math.floor(clamped * detectedFrames));
  const posPct = detectedFrames > 1 ? (frameIdx / (detectedFrames - 1)) * 100 : 0;
  const durSec = (item.duration_ms ?? 0) / 1000;
  const scrubSec = durSec * clamped;

  return (
    <div className="video-scrub-overlay" aria-hidden="true">
      <div
        className="video-scrub-frame"
        style={{
          backgroundImage: `url(${spriteUrl})`,
          backgroundSize: `${detectedFrames * 100}% 100%`,
          backgroundPosition: `${posPct}% 0%`,
        }}
      />
      {durSec > 0 && (
        <span className="video-scrub-time">
          {formatSec(scrubSec)} / {formatSec(durSec)}
        </span>
      )}
      <div className="video-scrub-track">
        <div className="video-scrub-fill" style={{ width: `${Math.round(clamped * 100)}%` }} />
      </div>
    </div>
  );
}

export function computeHoverRatio(event: MouseEvent<HTMLElement>): number {
  const rect = event.currentTarget.getBoundingClientRect();
  if (rect.width <= 0) return 0;
  return Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
}
