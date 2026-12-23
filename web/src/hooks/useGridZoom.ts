import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";

export type GridDensityTier = "large" | "comfortable" | "compact" | "dense";
export type TimelineGroupMode = "day" | "month" | "year";

export interface UseGridZoomOptions {
  storageKey: string;
  stops?: readonly number[];
  defaultCols?: number;
  minTilePx?: number;
  enabled: boolean;
  containerRef: RefObject<HTMLElement | null>;
}

export const PHOTO_ZOOM_STOPS = [3, 4, 5, 6, 7, 8, 10, 12, 14, 16] as const;
export const FACE_ZOOM_STOPS = [4, 5, 6, 7, 8, 10, 12, 14] as const;

function readSavedCols(storageKey: string, stops: readonly number[], fallback: number): number {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) return fallback;
    const parsed = Number(raw);
    if (stops.includes(parsed)) return parsed;
  } catch {
    // Ignore storage failures in restricted contexts
  }
  return fallback;
}

function getDensityTier(cols: number): GridDensityTier {
  if (cols <= 4) return "large";
  if (cols <= 7) return "comfortable";
  if (cols <= 10) return "compact";
  return "dense";
}

function getTierLabel(tier: GridDensityTier): string {
  switch (tier) {
    case "large":
      return "Large";
    case "comfortable":
      return "Comfortable";
    case "compact":
      return "Compact";
    case "dense":
      return "Ultra-Dense";
  }
}

function getGroupMode(tier: GridDensityTier): TimelineGroupMode {
  if (tier === "dense") return "year";
  if (tier === "compact") return "month";
  return "day";
}

function findScrollContainer(el: HTMLElement | null): HTMLElement {
  if (!el) return document.documentElement;
  const main = el.closest(".main-content") as HTMLElement | null;
  if (main) return main;
  return document.documentElement;
}

export function useGridZoom({
  storageKey,
  stops = PHOTO_ZOOM_STOPS,
  defaultCols = 6,
  minTilePx = 48,
  enabled,
  containerRef,
}: UseGridZoomOptions) {
  const defaultIndex = Math.max(0, stops.indexOf(defaultCols));
  const [zoomIndex, setZoomIndex] = useState<number>(() => {
    const saved = readSavedCols(storageKey, stops, defaultCols);
    const idx = stops.indexOf(saved);
    return idx >= 0 ? idx : defaultIndex;
  });
  const [containerWidth, setContainerWidth] = useState<number>(1100);
  const [hudVisible, setHudVisible] = useState(false);

  const hudTimerRef = useRef<number | null>(null);
  const wheelAccumRef = useRef<number>(0);
  const wheelIdleTimerRef = useRef<number | null>(null);
  const anchorRef = useRef<{ id: string; top: number } | null>(null);

  const targetCols = stops[Math.min(stops.length - 1, Math.max(0, zoomIndex))] ?? defaultCols;

  // Measure gallery width so narrow windows never crush tiles below minTilePx
  useEffect(() => {
    const node = containerRef.current;
    if (!node) return;
    const updateWidth = () => {
      const w = node.clientWidth;
      if (w > 0) setContainerWidth(w);
    };
    updateWidth();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(updateWidth);
    ro.observe(node);
    return () => ro.disconnect();
  }, [containerRef, enabled]);

  const maxSafeCols = Math.max(2, Math.floor(containerWidth / minTilePx));
  const effectiveCols = Math.max(2, Math.min(targetCols, maxSafeCols));
  const densityTier = getDensityTier(effectiveCols);
  const tierLabel = getTierLabel(densityTier);
  const groupMode = getGroupMode(densityTier);

  // Persist user preference
  useEffect(() => {
    try {
      window.localStorage.setItem(storageKey, String(targetCols));
    } catch {
      // Ignore storage write errors
    }
  }, [storageKey, targetCols]);

  const showHud = useCallback(() => {
    setHudVisible(true);
    if (hudTimerRef.current !== null) {
      window.clearTimeout(hudTimerRef.current);
    }
    hudTimerRef.current = window.setTimeout(() => {
      setHudVisible(false);
    }, 1350);
  }, []);

  useEffect(() => {
    return () => {
      if (hudTimerRef.current !== null) window.clearTimeout(hudTimerRef.current);
      if (wheelIdleTimerRef.current !== null) window.clearTimeout(wheelIdleTimerRef.current);
    };
  }, []);

  const captureAnchor = useCallback(
    (clientX?: number, clientY?: number) => {
      const root = containerRef.current;
      if (!root) return;

      // 1. Prefer the exact tile directly under the user's cursor during Ctrl+Wheel
      if (clientX !== undefined && clientY !== undefined) {
        const hit = document.elementFromPoint(clientX, clientY) as HTMLElement | null;
        const tile = hit?.closest("[data-zoom-anchor-id]") as HTMLElement | null;
        if (tile && root.contains(tile) && tile.dataset.zoomAnchorId) {
          anchorRef.current = {
            id: tile.dataset.zoomAnchorId,
            top: tile.getBoundingClientRect().top,
          };
          return;
        }
      }

      // 2. Otherwise pick the first visible tile near the top of the scroll viewport
      const scroller = findScrollContainer(root);
      const viewportTop =
        scroller === document.documentElement ? 0 : scroller.getBoundingClientRect().top;
      const tiles = root.querySelectorAll<HTMLElement>("[data-zoom-anchor-id]");
      for (const tile of tiles) {
        const rect = tile.getBoundingClientRect();
        if (rect.bottom >= viewportTop + 56 && tile.dataset.zoomAnchorId) {
          anchorRef.current = {
            id: tile.dataset.zoomAnchorId,
            top: rect.top,
          };
          return;
        }
      }
    },
    [containerRef],
  );

  // Restore scroll position cleanly after zoom layout reflow so the user never loses their place
  useLayoutEffect(() => {
    const anchor = anchorRef.current;
    anchorRef.current = null;
    if (!anchor) return;
    const root = containerRef.current;
    if (!root) return;
    const safeId =
      typeof CSS !== "undefined" && typeof CSS.escape === "function"
        ? CSS.escape(anchor.id)
        : anchor.id.replace(/["\\]/g, "\\$&");
    const target = root.querySelector<HTMLElement>(`[data-zoom-anchor-id="${safeId}"]`);
    if (!target) return;
    const scroller = findScrollContainer(root);
    const deltaY = target.getBoundingClientRect().top - anchor.top;
    if (Math.abs(deltaY) > 1) {
      scroller.scrollTop += deltaY;
    }
  }, [containerRef, effectiveCols]);

  const setZoomIndexAnchored = useCallback(
    (updater: number | ((prev: number) => number), clientX?: number, clientY?: number) => {
      captureAnchor(clientX, clientY);
      setZoomIndex((prev) => {
        const nextRaw = typeof updater === "function" ? updater(prev) : updater;
        return Math.min(stops.length - 1, Math.max(0, nextRaw));
      });
      showHud();
    },
    [captureAnchor, showHud, stops.length],
  );

  // Higher index = MORE columns = Zoom Out (smaller tiles)
  const zoomOut = useCallback(
    (clientX?: number, clientY?: number) => {
      setZoomIndexAnchored((prev) => prev + 1, clientX, clientY);
    },
    [setZoomIndexAnchored],
  );

  // Lower index = FEWER columns = Zoom In (bigger tiles)
  const zoomIn = useCallback(
    (clientX?: number, clientY?: number) => {
      setZoomIndexAnchored((prev) => prev - 1, clientX, clientY);
    },
    [setZoomIndexAnchored],
  );

  const resetZoom = useCallback(() => {
    setZoomIndexAnchored(defaultIndex);
  }, [defaultIndex, setZoomIndexAnchored]);

  // Intercept Ctrl+Wheel (mouse + trackpad pinch) and Ctrl+ +/-/0 on active gallery pages
  useEffect(() => {
    if (!enabled) return;

    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();

      // Standard mouse wheel fires ~100px per notch; trackpad pinch sends rapid ~3-15px deltas
      const absY = Math.abs(event.deltaY);
      if (absY >= 45) {
        wheelAccumRef.current = 0;
        if (event.deltaY > 0) {
          zoomOut(event.clientX, event.clientY);
        } else {
          zoomIn(event.clientX, event.clientY);
        }
        return;
      }

      wheelAccumRef.current += event.deltaY;
      if (wheelIdleTimerRef.current !== null) {
        window.clearTimeout(wheelIdleTimerRef.current);
      }
      wheelIdleTimerRef.current = window.setTimeout(() => {
        wheelAccumRef.current = 0;
      }, 220);

      if (Math.abs(wheelAccumRef.current) >= 42) {
        const direction = wheelAccumRef.current > 0 ? 1 : -1;
        wheelAccumRef.current = 0;
        if (direction > 0) {
          zoomOut(event.clientX, event.clientY);
        } else {
          zoomIn(event.clientX, event.clientY);
        }
      }
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) {
        return;
      }
      if (event.key === "=" || event.key === "+" || event.code === "NumpadAdd") {
        event.preventDefault();
        zoomIn();
      } else if (event.key === "-" || event.key === "_" || event.code === "NumpadSubtract") {
        event.preventDefault();
        zoomOut();
      } else if (event.key === "0" || event.code === "Numpad0") {
        event.preventDefault();
        resetZoom();
      }
    };

    window.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("wheel", onWheel);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [enabled, resetZoom, zoomIn, zoomOut]);

  // Slider runs Left (-) = smallest tiles (most cols) -> Right (+) = biggest tiles (fewest cols)
  const sliderMax = stops.length - 1;
  const sliderValue = sliderMax - zoomIndex;
  const setFromSlider = useCallback(
    (nextSliderVal: number) => {
      setZoomIndexAnchored(sliderMax - nextSliderVal);
    },
    [setZoomIndexAnchored, sliderMax],
  );

  const gridStyle = useMemo(
    () => ({ "--grid-cols": String(effectiveCols) }) as CSSProperties,
    [effectiveCols],
  );

  return {
    stops,
    zoomIndex,
    targetCols,
    effectiveCols,
    densityTier,
    tierLabel,
    groupMode,
    hudVisible,
    sliderValue,
    sliderMax,
    canZoomIn: zoomIndex > 0,
    canZoomOut: zoomIndex < stops.length - 1 && targetCols < maxSafeCols,
    gridStyle,
    zoomIn,
    zoomOut,
    resetZoom,
    setFromSlider,
  };
}
