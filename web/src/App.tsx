import { useCallback, useEffect, useState } from "react";
import {
  Folders,
  Image as ImageIcon,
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
import type { EngineStatus, MediaSource, SourceType, UserSettings } from "./api/types";
import { OverviewView } from "./components/OverviewView";
import { SettingsView } from "./components/SettingsView";
import { SourcesView } from "./components/SourcesView";

type TabId = "overview" | "sources" | "settings";

function getInitialTheme(): "light" | "dark" {
  const saved = window.localStorage.getItem("photolibrary-theme");
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function App() {
  const [tab, setTab] = useState<TabId>("overview");
  const [theme, setTheme] = useState<"light" | "dark">(getInitialTheme);
  const [status, setStatus] = useState<EngineStatus | null>(null);
  const [sources, setSources] = useState<MediaSource[]>([]);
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
      const [nextStatus, nextSources] = await Promise.all([
        engineApi.getStatus(),
        engineApi.listSources(),
      ]);
      setStatus(nextStatus);
      setSources(nextSources);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
    const disconnect = engineApi.connectEvents(
      (event) => {
        setLastEventType(event.type);
        if (event.type === "engine.heartbeat" || event.type === "engine.connected") {
          setLastHeartbeatAt(event.ts ?? new Date().toISOString());
        }
      },
      (connected) => setWsConnected(connected),
    );
    return disconnect;
  }, [loadAll]);

  const handleTabChange = (next: TabId) => {
    setTab(next);
    setFeedback(null);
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
        text: `Registered source "${input.name}" (originals stay read-only).`,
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
      await engineApi.unregisterSource(source.id);
      await loadAll();
      setFeedback({
        kind: "success",
        text: `Unregistered "${source.name}". Original files on disk were untouched.`,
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
            <ImageIcon size={19} />
          </div>
          <div>
            <div className="brand-title">PhotoLibrary</div>
            <div className="brand-subtitle">Local-First Media</div>
          </div>
        </div>

        <nav className="nav-section">
          <div className="nav-section-label">Workspace</div>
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
            aria-current={tab === "settings" ? "page" : undefined}
            onClick={() => handleTabChange("settings")}
          >
            <SlidersHorizontal size={18} aria-hidden="true" />
            Settings
          </button>
        </nav>

        <nav className="nav-section" aria-label="Upcoming milestones">
          <div className="nav-section-label">Coming Next</div>
          <button type="button" className="nav-button" disabled>
            <ImageIcon size={18} aria-hidden="true" />
            Photos
            <span className="nav-pill">M1</span>
          </button>
          <button type="button" className="nav-button" disabled>
            <Search size={18} aria-hidden="true" />
            AI Search
            <span className="nav-pill">M3</span>
          </button>
          <button type="button" className="nav-button" disabled>
            <Users size={18} aria-hidden="true" />
            People
            <span className="nav-pill">M4</span>
          </button>
          <button type="button" className="nav-button" disabled>
            <Sparkles size={18} aria-hidden="true" />
            Memories
            <span className="nav-pill">M5</span>
          </button>
        </nav>

        <div className="sidebar-footer">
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

      <main className="main-content">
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
            {tab === "overview" && (
              <OverviewView
                status={status}
                wsConnected={wsConnected}
                lastEventType={lastEventType}
                lastHeartbeatAt={lastHeartbeatAt}
                busy={busy}
                onRefresh={() => void loadAll()}
              />
            )}
            {tab === "sources" && (
              <SourcesView
                sources={sources}
                busy={busy}
                feedback={feedback}
                onRegister={handleRegisterSource}
                onUnregister={handleUnregisterSource}
                onPickFolder={handlePickFolder}
              />
            )}
            {tab === "settings" && (
              <SettingsView
                settings={status.settings}
                busy={busy}
                feedback={feedback}
                onUpdate={handleUpdateSettings}
              />
            )}
          </>
        ) : null}
      </main>
    </div>
  );
}
