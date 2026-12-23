import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Download,
  Folder,
  FolderOpen,
  FolderPlus,
  HardDrive,
  RefreshCw,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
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
  const [unregisterTarget, setUnregisterTarget] = useState<MediaSource | null>(null);
  const [unregisterStep, setUnregisterStep] = useState<2 | 3 | 4>(2);
  const [step3Input, setStep3Input] = useState("");
  const [step4Input, setStep4Input] = useState("");
  const modalInputRef = useRef<HTMLInputElement | null>(null);

  const isSyncActive =
    sync.state === "running" || sync.state === "paused" || sync.state === "cancelling";

  const openUnregisterFlow = (source: MediaSource) => {
    setUnregisterTarget(source);
    setUnregisterStep(2);
    setStep3Input("");
    setStep4Input("");
  };

  const closeUnregisterFlow = () => {
    if (busy) return;
    setUnregisterTarget(null);
    setUnregisterStep(2);
    setStep3Input("");
    setStep4Input("");
  };

  useEffect(() => {
    if (!unregisterTarget) return;
    if (unregisterStep === 3 || unregisterStep === 4) {
      window.setTimeout(() => modalInputRef.current?.focus(), 0);
    }
  }, [unregisterTarget, unregisterStep]);

  useEffect(() => {
    if (!unregisterTarget) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        closeUnregisterFlow();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const step3Valid = step3Input.trim() === "UNREGISTER";
  const step4Valid = step4Input.trim() === "CONFIRM";

  const handleUnregisterModalSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!unregisterTarget || busy || isSyncActive) return;
    if (unregisterStep === 2) {
      setUnregisterStep(3);
      return;
    }
    if (unregisterStep === 3) {
      if (!step3Valid) return;
      setStep4Input("");
      setUnregisterStep(4);
      return;
    }
    if (unregisterStep === 4) {
      if (!step4Valid) return;
      const target = unregisterTarget;
      await onUnregister(target);
      setUnregisterTarget(null);
      setUnregisterStep(2);
      setStep3Input("");
      setStep4Input("");
    }
  };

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
              return (
                <article key={source.id} className="source-item">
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
                      onClick={() => openUnregisterFlow(source)}
                      disabled={busy || isSyncActive}
                      aria-label={`Unregister ${source.name}`}
                      title={
                        isSyncActive
                          ? "Wait for active sync to finish before unregistering"
                          : "Unregister source (4-step safety confirmation; original files stay untouched)"
                      }
                    >
                      <Trash2 size={15} aria-hidden="true" />
                      Unregister
                    </button>
                  </div>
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

      {unregisterTarget && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="unregister-modal-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeUnregisterFlow();
          }}
        >
          <form className="modal-card unregister-modal" onSubmit={handleUnregisterModalSubmit}>
            <div className="modal-header">
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <AlertTriangle size={20} style={{ color: "var(--danger)" }} aria-hidden="true" />
                <div>
                  <h2 id="unregister-modal-title" className="card-title" style={{ margin: 0 }}>
                    Unregister Source — Step {unregisterStep} of 4
                  </h2>
                  <div className="card-subtitle">
                    {unregisterTarget.name} ({unregisterTarget.media_count.toLocaleString()}{" "}
                    indexed item(s))
                  </div>
                </div>
              </div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={closeUnregisterFlow}
                disabled={busy}
                aria-label="Close confirmation dialog"
              >
                <X size={15} />
              </button>
            </div>

            <div className="modal-body">
              <div className="unregister-steps-bar" aria-label="Confirmation steps">
                <span className="unregister-step-pill done">1. Unregister</span>
                <span
                  className={`unregister-step-pill ${
                    unregisterStep === 2 ? "active" : "done"
                  }`}
                >
                  2. Review
                </span>
                <span
                  className={`unregister-step-pill ${
                    unregisterStep === 3 ? "active" : unregisterStep > 3 ? "done" : ""
                  }`}
                >
                  3. UNREGISTER
                </span>
                <span
                  className={`unregister-step-pill ${unregisterStep === 4 ? "active" : ""}`}
                >
                  4. CONFIRM
                </span>
              </div>

              {unregisterStep === 2 && (
                <>
                  <div className="banner banner-error">
                    <AlertTriangle size={18} style={{ flexShrink: 0 }} aria-hidden="true" />
                    <div>
                      Removing <strong>{unregisterTarget.name}</strong> clears all{" "}
                      <strong>{unregisterTarget.media_count.toLocaleString()}</strong> indexed
                      catalog item(s), cached thumbnails, AI search vectors, and face detections
                      from this source. You will need to re-sync to bring it back.
                    </div>
                  </div>
                  <div className="banner banner-info">
                    <ShieldCheck size={18} style={{ flexShrink: 0 }} aria-hidden="true" />
                    <div>
                      Your original files in <code>{unregisterTarget.root_path}</code> will{" "}
                      <strong>NOT</strong> be modified or deleted.
                    </div>
                  </div>
                </>
              )}

              {unregisterStep === 3 && (
                <div className="field">
                  <label htmlFor="unregister-word-input">
                    Step 3 of 4 — Type <code>UNREGISTER</code> (all caps) to continue:
                  </label>
                  <input
                    ref={modalInputRef}
                    id="unregister-word-input"
                    className="input unregister-confirm-input"
                    type="text"
                    value={step3Input}
                    onChange={(e) => setStep3Input(e.target.value)}
                    placeholder="Type UNREGISTER"
                    autoComplete="off"
                    spellCheck={false}
                    disabled={busy}
                  />
                  <div className="card-subtitle">
                    Source: <strong>{unregisterTarget.name}</strong> —{" "}
                    <code>{unregisterTarget.root_path}</code>
                  </div>
                </div>
              )}

              {unregisterStep === 4 && (
                <>
                  <div className="banner banner-error">
                    <AlertTriangle size={18} style={{ flexShrink: 0 }} aria-hidden="true" />
                    <div>
                      <strong>Final Confirmation:</strong> Unregister{" "}
                      <strong>{unregisterTarget.name}</strong> (
                      {unregisterTarget.media_count.toLocaleString()} item(s)) from PhotoLibrary.
                      Originals on disk remain untouched.
                    </div>
                  </div>
                  <div className="field">
                    <label htmlFor="confirm-word-input">
                      Step 4 of 4 — Type <code>CONFIRM</code> (all caps) to complete unregistration:
                    </label>
                    <input
                      ref={modalInputRef}
                      id="confirm-word-input"
                      className="input unregister-confirm-input"
                      type="text"
                      value={step4Input}
                      onChange={(e) => setStep4Input(e.target.value)}
                      placeholder="Type CONFIRM"
                      autoComplete="off"
                      spellCheck={false}
                      disabled={busy}
                    />
                  </div>
                </>
              )}
            </div>

            <div className="modal-footer">
              {unregisterStep > 2 && (
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => setUnregisterStep((prev) => (prev === 4 ? 3 : 2))}
                >
                  Back
                </button>
              )}
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={closeUnregisterFlow}
              >
                Cancel
              </button>
              {unregisterStep === 2 && (
                <button type="submit" className="btn btn-danger" disabled={busy || isSyncActive}>
                  Continue to Step 3
                </button>
              )}
              {unregisterStep === 3 && (
                <button
                  type="submit"
                  className="btn btn-danger"
                  disabled={!step3Valid || busy || isSyncActive}
                >
                  Continue to Step 4
                </button>
              )}
              {unregisterStep === 4 && (
                <button
                  type="submit"
                  className="btn btn-danger"
                  disabled={!step4Valid || busy || isSyncActive}
                >
                  <Trash2 size={15} aria-hidden="true" />
                  {busy ? "Unregistering..." : "Unregister Source"}
                </button>
              )}
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
