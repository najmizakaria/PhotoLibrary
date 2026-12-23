import { useState, type FormEvent } from "react";
import { Download, Folder, FolderOpen, FolderPlus, HardDrive, RefreshCw, Trash2 } from "lucide-react";
import type { MediaSource, SourceType, SyncStatus } from "../api/types";
import { ImportWizardModal } from "./ImportWizardModal";
import { SyncBar } from "./SyncBar";

interface SourcesViewProps {
  sources: MediaSource[];
  sync: SyncStatus;
  busy: boolean;
  feedback: { kind: "success" | "error"; text: string } | null;
  onRegister: (input: {
    name: string;
    source_type: SourceType;
    root_path: string;
  }) => Promise<boolean>;
  onUnregister: (source: MediaSource) => Promise<void>;
  onPickFolder: () => Promise<string | null>;
  onSyncSource: (sourceId?: string) => void;
  onPauseSync: () => void;
  onResumeSync: () => void;
  onCancelSync: () => void;
}

export function SourcesView({
  sources,
  sync,
  busy,
  feedback,
  onRegister,
  onUnregister,
  onPickFolder,
  onSyncSource,
  onPauseSync,
  onResumeSync,
  onCancelSync,
}: SourcesViewProps) {
  const [name, setName] = useState("");
  const [sourceType, setSourceType] = useState<SourceType>("managed");
  const [rootPath, setRootPath] = useState("");
  const [picking, setPicking] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [confirmUnregisterId, setConfirmUnregisterId] = useState<string | null>(null);

  const isSyncActive =
    sync.state === "running" || sync.state === "paused" || sync.state === "cancelling";

  const handleBrowse = async () => {
    setPicking(true);
    try {
      const chosen = await onPickFolder();
      if (chosen) {
        setRootPath(chosen);
        if (!name.trim()) {
          const segments = chosen.split(/[\\/]+/).filter(Boolean);
          const leaf = segments[segments.length - 1];
          if (leaf) setName(leaf);
        }
      }
    } finally {
      setPicking(false);
    }
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !rootPath.trim()) return;

    const ok = await onRegister({
      name: name.trim(),
      source_type: sourceType,
      root_path: rootPath.trim(),
    });
    if (ok) {
      setName("");
      setRootPath("");
    }
  };

  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Media Sources</h1>
          <p className="page-subtitle">
            Register source-separated folders (Device1, Device2, Drive3, or external drives).
            Originals are indexed in place and never modified or duplicated.
          </p>
        </div>
        {sources.length > 0 && (
          <div style={{ display: "flex", gap: 10 }}>
            <button
              type="button"
              className="btn"
              onClick={() => setShowImport(true)}
            >
              <Download size={15} aria-hidden="true" />
              Import Copy-In...
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => onSyncSource()}
              disabled={isSyncActive}
            >
              <RefreshCw size={15} className={isSyncActive ? "spin" : ""} aria-hidden="true" />
              {isSyncActive ? "Syncing..." : "Sync All Sources"}
            </button>
          </div>
        )}
      </header>

      <section className="card" aria-labelledby="add-source-heading">
        <h2 id="add-source-heading" className="card-title">
          Register Source Folder
        </h2>
        <p className="card-subtitle">
          Pick any folder on your HDD or removable USB drive. External drives are tracked by
          Windows Volume GUID so drive-letter swaps never break links.
        </p>

        <form className="form-grid" onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="source-name">Source Name</label>
            <input
              id="source-name"
              className="input"
              type="text"
              placeholder="e.g. Device1"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </div>

          <div className="field">
            <label htmlFor="source-type">Source Type</label>
            <select
              id="source-type"
              className="select"
              value={sourceType}
              onChange={(e) => setSourceType(e.target.value as SourceType)}
            >
              <option value="managed">Managed Folder</option>
              <option value="external">External Drive</option>
            </select>
          </div>

          <div className="field">
            <label htmlFor="source-path">Folder Path</label>
            <div className="path-input-group">
              <input
                id="source-path"
                className="input"
                type="text"
                placeholder="D:\PhotoLibrary\Library\Originals\Device1"
                value={rootPath}
                onChange={(e) => setRootPath(e.target.value)}
                required
              />
              <button
                type="button"
                className="btn"
                onClick={handleBrowse}
                disabled={busy || picking}
                title="Open Windows folder picker"
              >
                <FolderOpen size={16} aria-hidden="true" />
                {picking ? "Picking..." : "Browse"}
              </button>
            </div>
          </div>

          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy || !name.trim() || !rootPath.trim()}
          >
            <FolderPlus size={16} aria-hidden="true" />
            Register
          </button>
        </form>
      </section>

      {feedback && (
        <div
          className={`banner ${feedback.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
          aria-live="polite"
        >
          {feedback.text}
        </div>
      )}

      <SyncBar
        sync={sync}
        onPause={onPauseSync}
        onResume={onResumeSync}
        onCancel={onCancelSync}
      />

      <section aria-label="Registered sources list">
        {sources.length === 0 ? (
          <div className="card empty-state">
            <Folder size={30} aria-hidden="true" />
            <div>
              <strong>No sources registered yet.</strong>
            </div>
            <div>
              Click <strong>Browse</strong> above to link your first photo folder (for example{" "}
              <code>Device1</code> or <code>Drive3</code>).
            </div>
          </div>
        ) : (
          <div className="source-list">
            {sources.map((source) => {
              const online = source.status === "online" || source.status === "scanning";
              const confirming = confirmUnregisterId === source.id;
              return (
                <article key={source.id} className="source-item source-item-stack">
                  <div className="source-item-top">
                    <div className="source-main">
                      <div className="source-icon" aria-hidden="true">
                        {source.source_type === "external" ? (
                          <HardDrive size={19} />
                        ) : (
                          <Folder size={19} />
                        )}
                      </div>
                      <div style={{ minWidth: 0 }}>
                        <div className="source-heading">
                          <span>{source.name}</span>
                          <span className={`pill ${online ? "pill-online" : "pill-offline"}`}>
                            {source.status.toUpperCase()}
                          </span>
                          <span className="nav-pill">
                            {source.media_count.toLocaleString()} item(s)
                          </span>
                          {source.volume_label && (
                            <span className="nav-pill">Vol: {source.volume_label}</span>
                          )}
                        </div>
                        <div className="source-path">{source.root_path}</div>
                        {source.last_scan_completed_at && (
                          <div className="source-meta">
                            Last synced:{" "}
                            {new Date(source.last_scan_completed_at).toLocaleString()}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="source-actions">
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => onSyncSource(source.id)}
                        disabled={isSyncActive}
                      >
                        <RefreshCw size={14} aria-hidden="true" />
                        Sync
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-danger-ghost"
                        onClick={() => {
                          if (source.media_count === 0) {
                            void onUnregister(source);
                          } else {
                            setConfirmUnregisterId(confirming ? null : source.id);
                          }
                        }}
                        disabled={busy || isSyncActive}
                        aria-label={`Unregister ${source.name}`}
                        title={
                          isSyncActive
                            ? "Wait for active sync to finish before unregistering"
                            : "Unregister source from PhotoLibrary (original files on disk stay untouched)"
                        }
                      >
                        <Trash2 size={15} aria-hidden="true" />
                        Unregister
                      </button>
                    </div>
                  </div>

                  {confirming && (
                    <div className="source-confirm-bar" role="alert">
                      <div className="source-confirm-text">
                        Remove <strong>{source.name}</strong> (
                        {source.media_count.toLocaleString()} indexed item(s)) from PhotoLibrary?
                        Your original files in <code>{source.root_path}</code> will{" "}
                        <strong>NOT</strong> be deleted.
                      </div>
                      <div className="source-confirm-actions">
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy}
                          onClick={() => setConfirmUnregisterId(null)}
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          disabled={busy || isSyncActive}
                          onClick={async () => {
                            await onUnregister(source);
                            setConfirmUnregisterId(null);
                          }}
                        >
                          Confirm Unregister
                        </button>
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>

      {showImport && (
        <ImportWizardModal
          sources={sources}
          onPickFolder={onPickFolder}
          onClose={() => setShowImport(false)}
          onImported={() => onSyncSource()}
        />
      )}
    </div>
  );
}
