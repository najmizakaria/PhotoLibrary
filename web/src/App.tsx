import { useCallback, useEffect, useState } from "react";
import {
  Copy,
  Folders,
  Image as ImageIcon,
  Images,
  LayoutDashboard,
  Moon,
  Power,
  Search,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Users,
} from "lucide-react";
import { engineApi } from "./api/client";
import type {
  AiJobMode,
  AiJobStatus,
  AiOverview,
  Album,
  AlbumType,
  EngineStatus,
  LibraryFacets,
  MediaSource,
  Person,
  SmartAlbumFilter,
  SourceType,
  SyncStatus,
  UserSettings,
} from "./api/types";
import { AlbumsView } from "./components/AlbumsView";
import { DuplicatesView } from "./components/DuplicatesView";
import { MemoriesView } from "./components/MemoriesView";
import { OverviewView } from "./components/OverviewView";
import { PeopleView } from "./components/PeopleView";
import { PhotosView } from "./components/PhotosView";
import { SearchView } from "./components/SearchView";
import { SettingsView } from "./components/SettingsView";
import { SourcesView } from "./components/SourcesView";
import { formatEtaRemaining, formatProgressPercent } from "./utils/formatEta";

type TabId =
  | "photos"
  | "search"
  | "people"
  | "memories"
  | "albums"
  | "duplicates"
  | "sources"
  | "overview"
  | "settings";

const EMPTY_SYNC: SyncStatus = {
  state: "idle",
  source_id: null,
  started_at: null,
  finished_at: null,
  last_error: null,
  stats: {
    sources_total: 0,
    sources_completed: 0,
    sources_offline: 0,
    current_source: null,
    files_discovered: 0,
    files_processed: 0,
    unchanged: 0,
    added: 0,
    updated: 0,
    moved: 0,
    missing: 0,
    thumbnails_generated: 0,
    errors_count: 0,
    recent_errors: [],
  },
};

function getInitialTheme(): "light" | "dark" {
  const saved = window.localStorage.getItem("photolibrary-theme");
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function App() {
  const [tab, setTab] = useState<TabId>("photos");
  const [theme, setTheme] = useState<"light" | "dark">(getInitialTheme);
  const [status, setStatus] = useState<EngineStatus | null>(null);
  const [sources, setSources] = useState<MediaSource[]>([]);
  const [albums, setAlbums] = useState<Album[]>([]);
  const [facets, setFacets] = useState<LibraryFacets | null>(null);
  const [aiOverview, setAiOverview] = useState<AiOverview | null>(null);
  const [activeAlbum, setActiveAlbum] = useState<Album | null>(null);
  const [activePerson, setActivePerson] = useState<Person | null>(null);
  const [sync, setSync] = useState<SyncStatus>(EMPTY_SYNC);
  const [refreshSignal, setRefreshSignal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [lastEventType, setLastEventType] = useState<string | null>(null);
  const [lastHeartbeatAt, setLastHeartbeatAt] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "success" | "error"; text: string } | null>(
    null,
  );

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    window.localStorage.setItem("photolibrary-theme", theme);
  }, [theme]);

  const loadAll = useCallback(async () => {
    setBusy(true);
    try {
      const [nextStatus, nextSources, nextAlbums, nextFacets, nextAi] = await Promise.all([
        engineApi.getStatus(),
        engineApi.listSources(),
        engineApi.listAlbums(),
        engineApi.getFacets(),
        engineApi.getAiStatus(),
      ]);
      setStatus(nextStatus);
      setSync(nextStatus.sync);
      setSources(nextSources);
      setAlbums(nextAlbums);
      setFacets(nextFacets);
      setAiOverview(nextAi);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
      setBusy(false);
    }
  }, []);

  const refreshAi = useCallback(async () => {
    try {
      setAiOverview(await engineApi.getAiStatus());
    } catch {
      // Ignore transient refresh failure
    }
  }, []);

  useEffect(() => {
    void loadAll();
    const disconnect = engineApi.connectEvents(
      (event) => {
        setLastEventType(event.type);
        if (event.type === "engine.heartbeat" || event.type === "engine.connected") {
          setLastHeartbeatAt(event.ts ?? new Date().toISOString());
        } else if (event.type.startsWith("sync.")) {
          const nextSync = event.payload as unknown as SyncStatus;
          if (nextSync && nextSync.state) {
            setSync(nextSync);
          }
          if (event.type === "sync.completed" || event.type === "sync.failed") {
            void loadAll();
            setRefreshSignal((prev) => prev + 1);
          }
        } else if (event.type.startsWith("ai.")) {
          const nextJob = event.payload as unknown as AiJobStatus;
          if (nextJob && nextJob.state) {
            setAiOverview((prev) => (prev ? { ...prev, job: nextJob } : prev));
          }
          if (event.type === "ai.completed" || event.type === "ai.failed") {
            void refreshAi();
          }
        }
      },
      (connected) => setWsConnected(connected),
    );
    return disconnect;
  }, [loadAll, refreshAi]);

  const handleTabChange = (next: TabId) => {
    setTab(next);
    setFeedback(null);
    if (next !== "photos") {
      setActiveAlbum(null);
      setActivePerson(null);
    }
  };

  const handleStartSync = async (sourceId?: string) => {
    try {
      const next = await engineApi.startSync(sourceId);
      setSync(next);
      if (tab === "sources") {
        setTab("photos");
      }
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const handlePauseSync = async () => setSync(await engineApi.pauseSync());
  const handleResumeSync = async () => setSync(await engineApi.resumeSync());
  const handleCancelSync = async () => setSync(await engineApi.cancelSync());

  const handleStartAi = async (mode: AiJobMode) => {
    try {
      const job = await engineApi.startAiIndexing(mode);
      setAiOverview((prev) => (prev ? { ...prev, job } : prev));
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };
  const handlePauseAi = async () => {
    const job = await engineApi.pauseAiIndexing();
    setAiOverview((prev) => (prev ? { ...prev, job } : prev));
  };
  const handleResumeAi = async () => {
    const job = await engineApi.resumeAiIndexing();
    setAiOverview((prev) => (prev ? { ...prev, job } : prev));
  };
  const handleCancelAi = async () => {
    const job = await engineApi.cancelAiIndexing();
    setAiOverview((prev) => (prev ? { ...prev, job } : prev));
  };

  const handleRegisterSource = async (input: {
    name: string;
    source_type: SourceType;
    root_path: string;
  }): Promise<boolean> => {
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.registerSource(input);
      await loadAll();
      setFeedback({
        kind: "success",
        text: `Registered source "${input.name}" (originals stay read-only). Click Sync to index its media.`,
      });
      return true;
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const handleUnregisterSource = async (source: MediaSource) => {
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.unregisterSource(source.id, true);
      await loadAll();
      setFeedback({
        kind: "success",
        text:
          source.media_count > 0
            ? `Unregistered "${source.name}" and cleared ${source.media_count.toLocaleString()} catalog record(s). Your original files on disk were NOT touched.`
            : `Unregistered "${source.name}". Original files on disk were untouched.`,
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

  const handleCreateAlbum = async (input: {
    title: string;
    description?: string | null;
    album_type: AlbumType;
    smart_filter?: SmartAlbumFilter | null;
  }): Promise<boolean> => {
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.createAlbum(input);
      await loadAll();
      setFeedback({ kind: "success", text: `Created virtual album "${input.title}".` });
      return true;
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteAlbum = async (album: Album) => {
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.deleteAlbum(album.id);
      if (activeAlbum?.id === album.id) setActiveAlbum(null);
      await loadAll();
      setFeedback({
        kind: "success",
        text: `Deleted virtual album "${album.title}". Original photos were untouched.`,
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

  const handlePickFolder = async (): Promise<string | null> => {
    try {
      const result = await engineApi.pickFolder();
      return result.cancelled ? null : result.path;
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
      return null;
    }
  };

  const handleUpdateSettings = async (patch: Partial<UserSettings>) => {
    setBusy(true);
    setFeedback(null);
    try {
      await engineApi.updateSettings(patch);
      await loadAll();
      setFeedback({ kind: "success", text: "Settings saved locally." });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleQuitEngine = async () => {
    try {
      await engineApi.shutdown();
      window.close();
      setError("Local engine shut down cleanly. You may close this window.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <img src="/favicon.svg" alt="" className="brand-mark-img" />
          </div>
          <div>
            <div className="brand-title">PhotoLibrary</div>
            <div className="brand-subtitle">Local-First Media</div>
          </div>
        </div>

        <nav className="nav-section">
          <div className="nav-section-label">Library</div>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "photos" && !activeAlbum && !activePerson ? "page" : undefined}
            onClick={() => {
              setActiveAlbum(null);
              setActivePerson(null);
              handleTabChange("photos");
            }}
          >
            <ImageIcon size={18} aria-hidden="true" />
            Photos
            {status && (
              <span className="nav-pill">{status.catalog.media_count.toLocaleString()}</span>
            )}
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "search" ? "page" : undefined}
            onClick={() => handleTabChange("search")}
          >
            <Search size={18} aria-hidden="true" />
            AI Search
            {aiOverview && aiOverview.indexed_vectors > 0 && (
              <span className="nav-pill">{aiOverview.indexed_vectors.toLocaleString()}</span>
            )}
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "people" || Boolean(activePerson) ? "page" : undefined}
            onClick={() => handleTabChange("people")}
          >
            <Users size={18} aria-hidden="true" />
            People
            {aiOverview && aiOverview.people_count > 0 && (
              <span className="nav-pill">{aiOverview.people_count.toLocaleString()}</span>
            )}
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "memories" ? "page" : undefined}
            onClick={() => handleTabChange("memories")}
          >
            <Sparkles size={18} aria-hidden="true" />
            Memories
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "albums" || Boolean(activeAlbum) ? "page" : undefined}
            onClick={() => handleTabChange("albums")}
          >
            <Images size={18} aria-hidden="true" />
            Albums
            <span className="nav-pill">{albums.length}</span>
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "duplicates" ? "page" : undefined}
            onClick={() => handleTabChange("duplicates")}
          >
            <Copy size={18} aria-hidden="true" />
            Duplicates
            {facets && facets.open_duplicates_count > 0 && (
              <span className="nav-pill">{facets.open_duplicates_count}</span>
            )}
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "sources" ? "page" : undefined}
            onClick={() => handleTabChange("sources")}
          >
            <Folders size={18} aria-hidden="true" />
            Sources
            <span className="nav-pill">{sources.length}</span>
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "overview" ? "page" : undefined}
            onClick={() => handleTabChange("overview")}
          >
            <LayoutDashboard size={18} aria-hidden="true" />
            Overview
          </button>
          <button
            type="button"
            className="nav-button"
            aria-current={tab === "settings" ? "page" : undefined}
            onClick={() => handleTabChange("settings")}
          >
            <SlidersHorizontal size={18} aria-hidden="true" />
            Settings
          </button>
        </nav>

        <div className="sidebar-footer">
          {(() => {
            const syncActive =
              sync.state === "running" || sync.state === "paused" || sync.state === "cancelling";
            const aiJob = aiOverview?.job;
            const aiActive = Boolean(
              aiJob &&
                (aiJob.state === "running" ||
                  aiJob.state === "downloading" ||
                  aiJob.state === "paused" ||
                  aiJob.state === "paused_battery" ||
                  aiJob.state === "cancelling"),
            );
            if (!syncActive && !aiActive) return null;

            const syncDiscovered = sync.stats.files_discovered;
            const syncProcessed = sync.stats.files_processed;
            const syncPct =
              syncDiscovered > 0
                ? Math.min(100, Math.round((syncProcessed / syncDiscovered) * 100))
                : 0;
            const syncEta = formatEtaRemaining(sync.stats.eta_seconds);

            const aiPct =
              aiJob && aiJob.stats.total_pending > 0
                ? Math.min(100, Math.round((aiJob.stats.processed / aiJob.stats.total_pending) * 100))
                : 0;
            const aiEta = formatEtaRemaining(aiJob?.stats.eta_seconds);
            const aiLabel =
              aiJob?.stats.stage === "ocr"
                ? "Local OCR"
                : aiJob?.stats.stage === "faces" || aiJob?.stats.stage === "clustering"
                  ? "Face Scan"
                  : aiJob?.stats.stage === "videos" || aiJob?.stats.stage === "video_faces"
                    ? "Video AI"
                    : "Visual AI";

            return (
              <div className="sidebar-jobs">
                {syncActive && (
                  <button
                    type="button"
                    className="sidebar-job-card"
                    onClick={() => handleTabChange("photos")}
                    title="Jump to live Sync progress"
                  >
                    <div className="sidebar-job-top">
                      <span className="sidebar-job-title">
                        {sync.state === "paused" ? "Sync Paused" : "Syncing"}
                      </span>
                      <span className="sidebar-job-pct">
                        {sync.stats.stage === "discovering"
                          ? `${syncDiscovered.toLocaleString()} found`
                          : formatProgressPercent(syncProcessed, syncDiscovered)}
                      </span>
                    </div>
                    <div className="sidebar-job-bar">
                      <div
                        className="sidebar-job-fill"
                        style={{
                          width:
                            syncDiscovered > 0 && sync.stats.stage !== "discovering"
                              ? `${Math.max(4, syncPct)}%`
                              : "30%",
                        }}
                      />
                    </div>
                    <div className="sidebar-job-sub">
                      {sync.state === "paused"
                        ? syncEta
                          ? `Paused • ${syncEta}`
                          : "Paused"
                        : sync.stats.stage === "discovering"
                          ? "Discovering files..."
                          : sync.stats.stage === "finalizing"
                            ? "Finalizing..."
                            : syncEta ?? "Estimating..."}
                    </div>
                  </button>
                )}

                {aiActive && aiJob && (
                  <button
                    type="button"
                    className="sidebar-job-card"
                    onClick={() =>
                      handleTabChange(
                        aiJob.mode === "faces" ||
                          aiJob.stats.stage === "faces" ||
                          aiJob.stats.stage === "clustering"
                          ? "people"
                          : "search",
                      )
                    }
                    title={`Jump to ${aiLabel} progress`}
                  >
                    <div className="sidebar-job-top">
                      <span className="sidebar-job-title">{aiLabel}</span>
                      <span className="sidebar-job-pct">
                        {aiJob.state === "downloading"
                          ? "DL"
                          : formatProgressPercent(aiJob.stats.processed, aiJob.stats.total_pending)}
                      </span>
                    </div>
                    <div className="sidebar-job-bar">
                      <div
                        className="sidebar-job-fill"
                        style={{
                          width:
                            aiJob.state === "downloading" ? "35%" : `${Math.max(4, aiPct)}%`,
                        }}
                      />
                    </div>
                    <div className="sidebar-job-sub">
                      {aiJob.state === "paused"
                        ? aiEta
                          ? `Paused • ${aiEta}`
                          : "Paused"
                        : aiJob.state === "paused_battery"
                          ? "Paused (Battery)"
                          : aiJob.state === "downloading"
                            ? "Downloading model..."
                            : aiJob.stats.stage === "clustering"
                              ? "Clustering faces..."
                              : aiEta ?? "Estimating..."}
                    </div>
                  </button>
                )}
              </div>
            );
          })()}

          <div className="status-badge">
            <span
              className={`status-dot ${status && wsConnected ? "online" : "offline"}`}
              aria-hidden="true"
            />
            <span>{status && wsConnected ? "Engine Connected" : "Engine Offline"}</span>
          </div>

          <div className="sidebar-actions">
            <button
              type="button"
              className="btn btn-icon"
              onClick={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
              aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
              title="Toggle light/dark theme"
            >
              {theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
              {theme === "dark" ? "Light" : "Dark"}
            </button>
            <button
              type="button"
              className="btn btn-icon"
              onClick={handleQuitEngine}
              title="Shut down local engine cleanly"
            >
              <Power size={15} aria-hidden="true" />
              Quit
            </button>
          </div>
        </div>
      </aside>

      <main className={`main-content ${tab === "photos" ? "main-content-gallery" : ""}`}>
        {loading ? (
          <div className="page-container">
            <div className="card empty-state">Connecting to local PhotoLibrary engine...</div>
          </div>
        ) : error && !status ? (
          <div className="page-container">
            <div className="card">
              <h1 className="card-title">Engine Unavailable</h1>
              <p className="card-subtitle" style={{ marginBottom: 14 }}>
                {error}
              </p>
              <button type="button" className="btn btn-primary" onClick={() => void loadAll()}>
                Retry Connection
              </button>
            </div>
          </div>
        ) : status ? (
          <>
            {tab === "photos" && (
              <PhotosView
                sources={sources}
                albums={albums}
                facets={facets}
                activeAlbum={activeAlbum}
                activePerson={activePerson}
                safeDeleteMode={status.settings.safe_delete_mode}
                sync={sync}
                refreshSignal={refreshSignal}
                onStartSync={(srcId) => void handleStartSync(srcId)}
                onPauseSync={() => void handlePauseSync()}
                onResumeSync={() => void handleResumeSync()}
                onCancelSync={() => void handleCancelSync()}
                onGoToSources={() => handleTabChange("sources")}
                onExitAlbum={() => {
                  setActiveAlbum(null);
                  setTab("albums");
                }}
                onExitPerson={() => {
                  setActivePerson(null);
                  setTab("people");
                }}
                onLibraryChanged={() => void loadAll()}
              />
            )}
            {tab === "people" && (
              <PeopleView
                aiOverview={aiOverview}
                onStartFaceScan={() => void handleStartAi("faces")}
                onPauseAi={() => void handlePauseAi()}
                onResumeAi={() => void handleResumeAi()}
                onCancelAi={() => void handleCancelAi()}
                onOpenPersonPhotos={(person) => {
                  setActiveAlbum(null);
                  setActivePerson(person);
                  setTab("photos");
                }}
                onLibraryChanged={() => void loadAll()}
              />
            )}
            {tab === "search" && (
              <SearchView
                aiOverview={aiOverview}
                albums={albums}
                safeDeleteMode={status.settings.safe_delete_mode}
                onStartAi={(mode) => void handleStartAi(mode)}
                onPauseAi={() => void handlePauseAi()}
                onResumeAi={() => void handleResumeAi()}
                onCancelAi={() => void handleCancelAi()}
                onRefreshAi={() => void refreshAi()}
                onLibraryChanged={() => void loadAll()}
              />
            )}
            {tab === "memories" && (
              <MemoriesView
                albums={albums}
                safeDeleteMode={status.settings.safe_delete_mode}
                onLibraryChanged={() => void loadAll()}
              />
            )}
            {tab === "albums" && (
              <AlbumsView
                albums={albums}
                sources={sources}
                facets={facets}
                busy={busy}
                feedback={feedback}
                onCreateAlbum={handleCreateAlbum}
                onDeleteAlbum={handleDeleteAlbum}
                onOpenAlbum={(album) => {
                  setActivePerson(null);
                  setActiveAlbum(album);
                  setTab("photos");
                }}
              />
            )}
            {tab === "duplicates" && (
              <DuplicatesView
                safeDeleteMode={status.settings.safe_delete_mode}
                onLibraryChanged={() => {
                  void loadAll();
                  setRefreshSignal((prev) => prev + 1);
                }}
              />
            )}
            {tab === "sources" && (
              <SourcesView
                sources={sources}
                sync={sync}
                busy={busy}
                feedback={feedback}
                onRegister={handleRegisterSource}
                onUnregister={handleUnregisterSource}
                onPickFolder={handlePickFolder}
                onSyncSource={(srcId) => void handleStartSync(srcId)}
                onPauseSync={() => void handlePauseSync()}
                onResumeSync={() => void handleResumeSync()}
                onCancelSync={() => void handleCancelSync()}
              />
            )}
            {tab === "overview" && (
              <OverviewView
                status={status}
                wsConnected={wsConnected}
                lastEventType={lastEventType}
                lastHeartbeatAt={lastHeartbeatAt}
                busy={busy}
                onRefresh={() => void loadAll()}
                onSyncAll={() => void handleStartSync()}
              />
            )}
            {tab === "settings" && (
              <SettingsView
                settings={status.settings}
                busy={busy}
                feedback={feedback}
                onUpdate={handleUpdateSettings}
                onLibraryChanged={() => void loadAll()}
              />
            )}
          </>
        ) : null}
      </main>
    </div>
  );
}
