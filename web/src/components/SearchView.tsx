import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  BatteryWarning,
  CircleDot,
  Clock,
  Cpu,
  FileText,
  Film,
  Image as ImageIcon,
  Pause,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { engineApi, mediaThumbUrl } from "../api/client";
import type {
  AiJobMode,
  AiOverview,
  Album,
  HybridSearchResponse,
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
import { buildEtaSummaryLine, formatProgressPercent } from "../utils/formatEta";

interface SearchViewProps {
  aiOverview: AiOverview | null;
  albums: Album[];
  safeDeleteMode: SafeDeleteMode;
  onStartAi: (mode: AiJobMode) => void;
  onPauseAi: () => void;
  onResumeAi: () => void;
  onCancelAi: () => void;
  onRefreshAi: () => void;
  onLibraryChanged: () => void;
}

const EXAMPLE_QUERIES = [
  "me wearing a black shirt",
  "sunset at the beach",
  "photos from Terengganu",
  "receipt",
  "favorite photos",
  "videos",
];

export function SearchView({
  aiOverview,
  albums,
  safeDeleteMode,
  onStartAi,
  onPauseAi,
  onResumeAi,
  onCancelAi,
  onRefreshAi,
  onLibraryChanged,
}: SearchViewProps) {
  const [queryInput, setQueryInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [disabledKinds, setDisabledKinds] = useState<string[]>([]);
  const [result, setResult] = useState<HybridSearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);
  const [hoveredVideoId, setHoveredVideoId] = useState<string | null>(null);
  const [hoveredLiveId, setHoveredLiveId] = useState<string | null>(null);
  const [hoverRatio, setHoverRatio] = useState(0);
  const resultsWrapRef = useRef<HTMLDivElement | null>(null);
  const zoom = useGridZoom({
    storageKey: "photolibrary.gridZoom.photos",
    stops: PHOTO_ZOOM_STOPS,
    defaultCols: 6,
    minTilePx: 48,
    enabled: lightboxIndex === null && Boolean(result && result.hits.length > 0),
    containerRef: resultsWrapRef,
  });

  useEffect(() => {
    if (zoom.densityTier === "dense") {
      setHoveredVideoId(null);
      setHoveredLiveId(null);
    }
  }, [zoom.densityTier]);

  const runSearch = useCallback(async (q: string, disabled: string[]) => {
    const trimmed = q.trim();
    if (!trimmed) {
      setResult(null);
      setActiveQuery("");
      return;
    }
    setSearching(true);
    setError(null);
    setActiveQuery(trimmed);
    try {
      const res = await engineApi.hybridSearch({
        query: trimmed,
        limit: 80,
        disabled_kinds: disabled,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  }, []);

  useEffect(() => {
    onRefreshAi();
  }, [onRefreshAi]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    setDisabledKinds([]);
    void runSearch(queryInput, []);
  };

  const handleExample = (q: string) => {
    setQueryInput(q);
    setDisabledKinds([]);
    void runSearch(q, []);
  };

  const handleDismissChip = (kind: string) => {
    const next = [...disabledKinds, kind];
    setDisabledKinds(next);
    void runSearch(activeQuery, next);
  };

  const handleResetChips = () => {
    setDisabledKinds([]);
    void runSearch(activeQuery, []);
  };

  const job = aiOverview?.job;
  const isAiRunning =
    job?.state === "running" ||
    job?.state === "downloading" ||
    job?.state === "paused" ||
    job?.state === "paused_battery" ||
    job?.state === "cancelling";

  const pct =
    job && job.stats.total_pending > 0
      ? Math.min(100, Math.round((job.stats.processed / job.stats.total_pending) * 100))
      : 0;
  const pctLabel = job
    ? formatProgressPercent(job.stats.processed, job.stats.total_pending)
    : "0%";
  const aiUnit =
    job?.stats.stage === "videos" || job?.stats.stage === "video_faces" ? "videos" : "photos";
  const aiEtaLine = job
    ? buildEtaSummaryLine({
        state: job.state,
        stage: job.stats.stage,
        elapsedSeconds: job.stats.elapsed_seconds,
        etaSeconds: job.stats.eta_seconds,
        itemsPerSecond: job.stats.items_per_second,
        estimatedFinishAt: job.stats.estimated_finish_at,
        unit: aiUnit,
        estimatable: job.stats.stage !== "clustering" && job.stats.total_pending > 0,
      })
    : "";

  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Hybrid AI Search</h1>
          <p className="page-subtitle">
            Search naturally in English or Bahasa Melayu by scene, object, date, location, source,
            or text inside screenshots & receipts—100% locally on your PC.
          </p>
        </div>
      </header>

      <section className="card search-hero-card">
        <form className="search-hero-form" onSubmit={handleSubmit}>
          <div className="gallery-search-wrap">
            <Search size={18} className="gallery-search-icon" aria-hidden="true" />
            <input
              type="search"
              className="input search-hero-input"
              placeholder='Try "sunset at the beach in Terengganu December 2025" or "receipt"...'
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              aria-label="Natural language photo search"
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={searching || !queryInput.trim()}
          >
            <Sparkles size={16} aria-hidden="true" />
            {searching ? "Searching..." : "Search"}
          </button>
        </form>

        <div className="example-queries">
          <span className="example-label">Try:</span>
          {EXAMPLE_QUERIES.map((example) => (
            <button
              key={example}
              type="button"
              className="chip"
              onClick={() => handleExample(example)}
            >
              {example}
            </button>
          ))}
        </div>

        {result && (result.chips.length > 0 || disabledKinds.length > 0) && (
          <div className="parsed-chips-row">
            <span className="example-label">Understood:</span>
            {result.chips.map((chip) => (
              <span key={`${chip.kind}-${chip.value}`} className="parsed-chip">
                {chip.label}
                {chip.kind !== "visual" && (
                  <button
                    type="button"
                    className="parsed-chip-dismiss"
                    onClick={() => handleDismissChip(chip.kind)}
                    aria-label={`Remove ${chip.label} filter`}
                  >
                    <X size={12} />
                  </button>
                )}
              </span>
            ))}
            {disabledKinds.length > 0 && (
              <button type="button" className="btn btn-sm" onClick={handleResetChips}>
                Reset filters
              </button>
            )}
          </div>
        )}
      </section>

      {aiOverview && (
        <section className="card ai-control-card" aria-labelledby="ai-index-heading">
          <div className="ai-control-header">
            <div>
              <h2 id="ai-index-heading" className="card-title">
                Local AI Index (SigLIP 2 Base + RapidOCR)
              </h2>
              <div className="ai-hw-meta">
                <span className={`pill ${aiOverview.gpu_accelerated ? "pill-online" : "pill-offline"}`}>
                  <Cpu size={12} aria-hidden="true" />
                  {aiOverview.accelerator_label}
                </span>
                <span>
                  Visual AI:{" "}
                  <strong>
                    {aiOverview.embedded_photos.toLocaleString()} /{" "}
                    {aiOverview.total_photos.toLocaleString()}
                  </strong>{" "}
                  photos
                </span>
                <span>
                  OCR Text:{" "}
                  <strong>
                    {aiOverview.ocr_photos.toLocaleString()} /{" "}
                    {aiOverview.total_photos.toLocaleString()}
                  </strong>{" "}
                  photos
                </span>
                {aiOverview.total_videos > 0 && (
                  <span>
                    Videos:{" "}
                    <strong>
                      {aiOverview.indexed_videos.toLocaleString()} /{" "}
                      {aiOverview.total_videos.toLocaleString()}
                    </strong>{" "}
                    ({aiOverview.video_keyframes_count.toLocaleString()} keyframes)
                  </span>
                )}
                {aiOverview.on_battery && (
                  <span className="pill pill-offline">
                    <BatteryWarning size={12} aria-hidden="true" />
                    On Battery
                  </span>
                )}
              </div>
            </div>

            <div className="ai-control-buttons">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={isAiRunning || aiOverview.total_photos === 0}
                onClick={() => onStartAi("embeddings")}
                title={
                  aiOverview.model_downloaded
                    ? "Embed pending photos locally via SigLIP 2 ONNX"
                    : "Downloads SigLIP 2 ONNX (~480 MB once) then indexes photos offline"
                }
              >
                <Sparkles size={14} aria-hidden="true" />
                {aiOverview.model_downloaded ? "Index Visual AI" : "Download & Index Visual AI"}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={isAiRunning || aiOverview.total_photos === 0}
                onClick={() => onStartAi("ocr")}
              >
                <FileText size={14} aria-hidden="true" />
                Run Local OCR
              </button>
              {aiOverview.total_videos > 0 && (
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={isAiRunning}
                  onClick={() => onStartAi("videos")}
                  title="Generate hover-scrub storyboard sprites and index video scene keyframes for timestamped search"
                >
                  <Film size={14} aria-hidden="true" />
                  Index Videos
                </button>
              )}
            </div>
          </div>

          {!aiOverview.model_downloaded && !isAiRunning && (
            <p className="card-subtitle" style={{ marginTop: 8 }}>
              First-time visual indexing downloads <strong>SigLIP 2 Base ONNX (~480 MB)</strong>{" "}
              into your local AppData folder. After that, search & indexing run 100% offline with
              one model in VRAM at a time.
            </p>
          )}

          {job && (isAiRunning || job.state === "failed" || job.state === "completed") && (
            <div className="ai-job-status">
              <div className="sync-bar-top">
                <div className="sync-bar-status">
                  {isAiRunning && (
                    <RefreshCw
                      size={15}
                      className={job.state === "running" || job.state === "downloading" ? "spin" : ""}
                      aria-hidden="true"
                    />
                  )}
                  <div>
                    <div className="sync-bar-title">
                      {job.state === "downloading" &&
                        "Downloading SigLIP 2 Base ONNX model (~480 MB, one-time)..."}
                      {job.state === "running" &&
                        `Running ${
                          job.stats.stage === "ocr"
                            ? "Local OCR"
                            : job.stats.stage === "videos"
                              ? "Video Sprites & Keyframes"
                              : job.stats.stage === "video_faces"
                                ? "Video Keyframe Faces"
                                : "Visual AI Embeddings"
                        } (${job.stats.processed.toLocaleString()}/${job.stats.total_pending.toLocaleString()} • ${pctLabel})...`}
                      {job.state === "paused" &&
                        `AI indexing paused (${job.stats.processed.toLocaleString()}/${job.stats.total_pending.toLocaleString()} • ${pctLabel})`}
                      {job.state === "paused_battery" &&
                        "AI indexing auto-paused on battery power (plug in or change Settings to resume)"}
                      {job.state === "cancelling" && "Stopping AI job & releasing VRAM..."}
                      {job.state === "completed" &&
                        (job.mode === "videos"
                          ? `Video AI finished — ${job.stats.videos_processed.toLocaleString()} video(s), ${job.stats.video_sprites_generated.toLocaleString()} sprite(s), ${job.stats.video_keyframes_indexed.toLocaleString()} searchable keyframe(s)`
                          : `AI job finished — ${job.stats.embedded.toLocaleString()} embedded, ${job.stats.ocr_processed.toLocaleString()} OCR scanned (${job.stats.ocr_text_found.toLocaleString()} with text)`)}
                      {job.state === "failed" && `AI job failed: ${job.last_error ?? "Unknown error"}`}
                    </div>
                    {job.stats.provider_used && job.stats.provider_used !== "unloaded" && (
                      <div className="sync-bar-meta">
                        Active provider: {job.stats.provider_used}
                        {job.stats.errors_count > 0 ? ` • Errors: ${job.stats.errors_count}` : ""}
                      </div>
                    )}
                    {aiEtaLine && (
                      <div className="job-eta-line">
                        <Clock size={12} aria-hidden="true" />
                        <span>{aiEtaLine}</span>
                      </div>
                    )}
                  </div>
                </div>

                <div className="sync-bar-actions">
                  {job.state === "running" && (
                    <button type="button" className="btn btn-sm" onClick={onPauseAi}>
                      <Pause size={14} /> Pause
                    </button>
                  )}
                  {job.state === "paused" && (
                    <button type="button" className="btn btn-sm btn-primary" onClick={onResumeAi}>
                      <Play size={14} /> Resume
                    </button>
                  )}
                  {isAiRunning && (
                    <button type="button" className="btn btn-sm" onClick={onCancelAi}>
                      <X size={14} /> Cancel
                    </button>
                  )}
                </div>
              </div>

              {isAiRunning && (
                <div className="sync-progress-track">
                  <div
                    className="sync-progress-fill"
                    style={{
                      width: job.state === "downloading" ? "35%" : `${Math.max(4, pct)}%`,
                    }}
                  />
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {error && <div className="banner banner-error">{error}</div>}

      {result && (
        <section ref={resultsWrapRef} aria-label="Search results">
          <div className="search-results-meta">
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <strong>{result.total.toLocaleString()} result(s)</strong>
              <span>
                {result.latency_ms} ms •{" "}
                {result.used_vector_search && result.used_fts_search
                  ? "Hybrid Visual + Text/OCR (RRF)"
                  : result.used_vector_search
                    ? "Visual Semantic Search"
                    : result.used_fts_search
                      ? "Text / Location / OCR Search"
                      : "Structured Metadata Search"}
              </span>
            </div>
            {result.hits.length > 0 && (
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
            )}
          </div>

          {result.visual_query && !result.used_vector_search && result.total === 0 && (
            <div className="banner banner-info" style={{ marginBottom: 14 }}>
              <Sparkles size={17} style={{ flexShrink: 0 }} aria-hidden="true" />
              <span>
                Visual AI search is not indexed yet for your photos. Click{" "}
                <strong>Index Visual AI</strong> above to search by visual concepts like{" "}
                <em>"{result.visual_query}"</em>.
              </span>
            </div>
          )}

          {result.hits.length === 0 ? (
            <div className="card empty-state">
              <Search size={30} aria-hidden="true" />
              <strong>No matching photos found for "{result.raw_query}".</strong>
              <span>Try broader terms, dismiss a filter chip, or run Visual AI / OCR indexing.</span>
            </div>
          ) : (
            <div
              className="photo-grid photo-grid-zoomable"
              data-density={zoom.densityTier}
              style={zoom.gridStyle}
            >
              {result.hits.map((hit, idx) => {
                const item = hit.media;
                const isLive = item.media_type === "photo" && Boolean(item.has_motion_video);
                const allowHoverPlayback = zoom.densityTier !== "dense";
                return (
                  <button
                    key={item.id}
                    type="button"
                    data-zoom-anchor-id={item.id}
                    className="photo-tile search-result-tile"
                    onMouseEnter={() => {
                      if (!allowHoverPlayback) return;
                      if (item.media_type === "video") setHoveredVideoId(item.id);
                      if (isLive) setHoveredLiveId(item.id);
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
                        {item.media_type === "video" ? <Film size={26} /> : <ImageIcon size={26} />}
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
                    <div className="search-match-badges">
                      {hit.match_reasons.slice(0, 2).map((reason) => (
                        <span key={reason} className="search-match-badge">
                          {reason}
                        </span>
                      ))}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </section>
      )}

      {lightboxIndex !== null && result && result.hits[lightboxIndex] && (
        <LightboxModal
          items={result.hits.map((h) => h.media)}
          index={lightboxIndex}
          albums={albums}
          safeDeleteMode={safeDeleteMode}
          initialTimestampMs={result.hits[lightboxIndex]?.matched_timestamp_ms ?? null}
          onClose={(lastViewedId) => {
            setLightboxIndex(null);
            window.requestAnimationFrame(() =>
              revealTileIfOffscreen(resultsWrapRef.current, lastViewedId),
            );
          }}
          onNavigate={(nextIdx) => setLightboxIndex(nextIdx)}
          onMediaChanged={(change: LightboxMediaChange) => {
            onLibraryChanged();
            if (!result) return;
            if (change.kind === "deleted") {
              const nextHits = result.hits.filter((h) => h.media.id !== change.mediaId);
              const removedCount = result.hits.length - nextHits.length;
              setResult({
                ...result,
                hits: nextHits,
                total: Math.max(0, result.total - removedCount),
              });
              setLightboxIndex((cur) =>
                cur === null || nextHits.length === 0
                  ? null
                  : Math.min(cur, nextHits.length - 1),
              );
              return;
            }
            if (change.kind === "updated") {
              const u = change.media;
              if (u.is_hidden) {
                const nextHits = result.hits.filter((h) => h.media.id !== u.id);
                const removedCount = result.hits.length - nextHits.length;
                setResult({
                  ...result,
                  hits: nextHits,
                  total: Math.max(0, result.total - removedCount),
                });
                setLightboxIndex((cur) =>
                  cur === null || nextHits.length === 0
                    ? null
                    : Math.min(cur, nextHits.length - 1),
                );
                return;
              }
              setResult({
                ...result,
                hits: result.hits.map((h) =>
                  h.media.id === u.id
                    ? {
                        ...h,
                        media: {
                          ...h.media,
                          is_favorite: u.is_favorite,
                          is_hidden: u.is_hidden,
                          captured_at_utc: u.captured_at_utc,
                          date_source: u.date_source,
                          geo_city: u.geo_city,
                          geo_state: u.geo_state,
                          geo_country: u.geo_country,
                        },
                      }
                    : h,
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
