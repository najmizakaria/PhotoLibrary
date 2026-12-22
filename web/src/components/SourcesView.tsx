import { useState, type FormEvent } from "react";
import { Folder, FolderOpen, FolderPlus, HardDrive, Trash2 } from "lucide-react";
import type { MediaSource, SourceType } from "../api/types";

interface SourcesViewProps {
  sources: MediaSource[];
  busy: boolean;
  feedback: { kind: "success" | "error"; text: string } | null;
  onRegister: (input: {
    name: string;
    source_type: SourceType;
    root_path: string;
  }) => Promise<boolean>;
  onUnregister: (source: MediaSource) => Promise<void>;
  onPickFolder: () => Promise<string | null>;
}

export function SourcesView({
  sources,
  busy,
  feedback,
  onRegister,
  onUnregister,
  onPickFolder,
}: SourcesViewProps) {
  const [name, setName] = useState("");
  const [sourceType, setSourceType] = useState<SourceType>("managed");
  const [rootPath, setRootPath] = useState("");
  const [picking, setPicking] = useState(false);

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
      </header>

      <section className="card" aria-labelledby="add-source-heading">
        <h2 id="add-source-heading" className="card-title">
          Register Source Folder
        </h2>
        <p className="card-subtitle">
          Pick any folder on your HDD or removable USB drive. Disconnected drives stay visible as
          OFFLINE until reconnected.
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
                          {online ? "ONLINE" : "OFFLINE"}
                        </span>
                        <span className="nav-pill">{source.source_type}</span>
                      </div>
                      <div className="source-path">{source.root_path}</div>
                    </div>
                  </div>

                  <button
                    type="button"
                    className="btn btn-danger-ghost"
                    onClick={() => onUnregister(source)}
                    disabled={busy}
                    aria-label={`Unregister ${source.name}`}
                    title="Unregister source (keeps original files untouched)"
                  >
                    <Trash2 size={16} aria-hidden="true" />
                    Unregister
                  </button>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
