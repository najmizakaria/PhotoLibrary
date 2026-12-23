import { ZoomIn, ZoomOut } from "lucide-react";
import type { GridDensityTier, TimelineGroupMode } from "../hooks/useGridZoom";

interface GridZoomControlProps {
  effectiveCols: number;
  sliderValue: number;
  sliderMax: number;
  canZoomIn: boolean;
  canZoomOut: boolean;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onSliderChange: (value: number) => void;
  onReset: () => void;
}

export function GridZoomControl({
  effectiveCols,
  sliderValue,
  sliderMax,
  canZoomIn,
  canZoomOut,
  onZoomIn,
  onZoomOut,
  onSliderChange,
  onReset,
}: GridZoomControlProps) {
  return (
    <div
      className="grid-zoom-control"
      title="Change grid density (Ctrl + Scroll, trackpad pinch, Ctrl + +/-, Ctrl + 0 to reset)"
    >
      <button
        type="button"
        className="grid-zoom-btn"
        onClick={onZoomOut}
        disabled={!canZoomOut}
        aria-label="Zoom out (more photos per row)"
        title="More photos per row (Ctrl + -)"
      >
        <ZoomOut size={14} aria-hidden="true" />
      </button>
      <input
        type="range"
        className="grid-zoom-slider"
        min={0}
        max={sliderMax}
        step={1}
        value={sliderValue}
        onChange={(e) => onSliderChange(Number(e.target.value))}
        aria-label="Photo grid zoom density"
      />
      <button
        type="button"
        className="grid-zoom-btn"
        onClick={onZoomIn}
        disabled={!canZoomIn}
        aria-label="Zoom in (larger photos)"
        title="Larger photos (Ctrl + +)"
      >
        <ZoomIn size={14} aria-hidden="true" />
      </button>
      <button
        type="button"
        className="grid-zoom-count"
        onClick={onReset}
        title="Click or press Ctrl+0 to reset default density"
      >
        {effectiveCols}×
      </button>
    </div>
  );
}

interface GridZoomHudProps {
  visible: boolean;
  effectiveCols: number;
  tierLabel: string;
  densityTier: GridDensityTier;
  groupMode?: TimelineGroupMode;
  sliderValue: number;
  sliderMax: number;
}

function formatGroupLabel(mode?: TimelineGroupMode): string {
  if (!mode) return "";
  switch (mode) {
    case "day":
      return "Daily";
    case "month":
      return "Monthly";
    case "year":
      return "Yearly";
  }
}

export function GridZoomHud({
  visible,
  effectiveCols,
  tierLabel,
  densityTier,
  groupMode,
  sliderValue,
  sliderMax,
}: GridZoomHudProps) {
  const pct = sliderMax > 0 ? Math.round((sliderValue / sliderMax) * 100) : 50;
  const groupText = formatGroupLabel(groupMode);
  return (
    <div
      className={`grid-zoom-hud ${visible ? "visible" : ""}`}
      data-density={densityTier}
      role="status"
      aria-live="polite"
    >
      <div className="grid-zoom-hud-top">
        <strong>{effectiveCols} per row</strong>
        <span className="grid-zoom-hud-sep">•</span>
        <span>
          {tierLabel}
          {groupText ? ` (${groupText})` : ""}
        </span>
      </div>
      <div className="grid-zoom-hud-bar">
        <div className="grid-zoom-hud-fill" style={{ width: `${Math.max(8, pct)}%` }} />
      </div>
      <div className="grid-zoom-hud-hint">Ctrl + Scroll to zoom • Ctrl + 0 to reset</div>
    </div>
  );
}
