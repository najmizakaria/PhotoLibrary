import { useEffect, useState } from "react";
import { mediaMotionUrl } from "../api/client";
import type { MediaItem } from "../api/types";

interface LivePhotoHoverPreviewProps {
  item: MediaItem;
  active: boolean;
}

/**
 * Muted looping hover preview for iPhone Live Photos and Android/Samsung Motion Photos.
 * Uses a 260ms hover dwell debounce so fast scrolling over large grids never triggers
 * unnecessary video fetches, then smoothly fades in the cached H.264 motion clip.
 */
export function LivePhotoHoverPreview({ item, active }: LivePhotoHoverPreviewProps) {
  const [armed, setArmed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!active || failed) {
      setArmed(false);
      setPlaying(false);
      return;
    }
    const timer = window.setTimeout(() => setArmed(true), 260);
    return () => window.clearTimeout(timer);
  }, [active, failed]);

  if (!armed || failed) {
    return null;
  }

  return (
    <video
      className={`live-hover-video ${playing ? "ready" : ""}`}
      src={mediaMotionUrl(item.id)}
      autoPlay
      muted
      loop
      playsInline
      preload="auto"
      onPlaying={() => setPlaying(true)}
      onError={() => setFailed(true)}
      aria-hidden="true"
    />
  );
}
