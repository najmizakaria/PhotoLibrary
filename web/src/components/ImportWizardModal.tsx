import { useState } from "react";
import { CheckCircle2, Download, FolderOpen, ShieldCheck, X } from "lucide-react";
import { engineApi } from "../api/client";
import type { ImportExecuteResult, ImportPreview, MediaSource } from "../api/types";
import { useElapsedSeconds } from "../hooks/useElapsedSeconds";
import { formatElapsed } from "../utils/formatEta";

interface ImportWizardModalProps {
  sources: MediaSource[];
  onPickFolder: () => Promise<string | null>;
  onClose: () => void;
  onImported: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function ImportWizardModal({
  sources,
  onPickFolder,
  onClose,
  onImported,
}: ImportWizardModalProps) {
  const onlineSources = sources.filter((s) => s.status !== "offline");
  const [importDir, setImportDir] = useState("");
  const [targetSourceId, setTargetSourceId] = useState(onlineSources[0]?.id ?? "");
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [result, setResult] = useState<ImportExecuteResult | null>(null);
  const [busy, setBusy] = useState(false);
  const busyElapsed = useElapsedSeconds(busy);
  const [error, setError] = useState<string | null>(null);

  const handleBrowse = async () => {
    const chosen = await onPickFolder();
    if (chosen) {
      setImportDir(chosen);
      setPreview(null);
      setResult(null);
      setError(null);
    }
  };

  const handleAnalyze = async () => {
    if (!importDir.trim()) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await engineApi.previewImport(importDir.trim());
      setPreview(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleExecute = async () => {
    if (!importDir.trim() || !targetSourceId) return;
    setBusy(true);
    setError(null);
    try {
      const res = await engineApi.executeImport({
        import_dir: importDir.trim(),
        target_source_id: targetSourceId,
        auto_sync: true,
      });
      setResult(res);
      onImported();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Copy-In Import Wizard">
      <div className="modal-card">
        <div className="modal-header">
          <div>
            <h2 className="card-title" style={{ margin: 0 }}>
              Safe Copy-In Import Wizard
            </h2>
            <p className="card-subtitle">
              Copies only new photos & videos with SHA-256 verification. Never deletes files from
              your SD card or phone folder.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={onClose}
            aria-label="Close import wizard"
          >
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="field">
            <label htmlFor="import-src-dir">1. External Folder / SD Card to Copy From</label>
            <div className="path-input-group">
              <input
                id="import-src-dir"
                className="input"
                type="text"
                placeholder="e.g. F:\DCIM\100CANON"
                value={importDir}
                onChange={(e) => {
                  setImportDir(e.target.value);
                  setPreview(null);
                }}
              />
              <button type="button" className="btn" onClick={() => void handleBrowse()}>
                <FolderOpen size={15} aria-hidden="true" />
                Browse
              </button>
            </div>
          </div>

          <div className="field">
            <label htmlFor="import-target-source">2. Destination Registered Source</label>
            <select
              id="import-target-source"
              className="select"
              value={targetSourceId}
              onChange={(e) => setTargetSourceId(e.target.value)}
            >
              {onlineSources.map((src) => (
                <option key={src.id} value={src.id}>
                  {src.name} — {src.root_path}
                </option>
              ))}
            </select>
          </div>

          {error && <div className="banner banner-error">{error}</div>}

          {preview && !result && (
            <div className="import-summary-box">
              <div className="import-stat">
                <span>Total media found</span>
                <strong>{preview.total_found}</strong>
              </div>
              <div className="import-stat">
                <span>New files to copy</span>
                <strong>
                  {preview.new_count} ({formatBytes(preview.total_new_bytes)})
                </strong>
              </div>
              <div className="import-stat">
                <span>Already in library (skipped by SHA-256)</span>
                <strong>{preview.duplicate_skipped_count}</strong>
              </div>
              {preview.sample_new_files.length > 0 && (
                <div className="card-subtitle" style={{ marginTop: 8 }}>
                  Sample: {preview.sample_new_files.slice(0, 6).join(", ")}
                  {preview.new_count > 6 ? " ..." : ""}
                </div>
              )}
            </div>
          )}

          {result && (
            <div className="banner banner-success">
              <CheckCircle2 size={18} style={{ flexShrink: 0 }} aria-hidden="true" />
              <div>
                <strong>Import verified into {result.target_source_name}:</strong>{" "}
                {result.copied_count} copied (SHA-256 verified), {result.skipped_duplicates} already
                present skipped
                {result.failed_count > 0 ? `, ${result.failed_count} failed` : ""}. Sync started
                automatically.
              </div>
            </div>
          )}

          <div className="banner banner-info">
            <ShieldCheck size={17} style={{ flexShrink: 0 }} aria-hidden="true" />
            <span>
              Original files in the source folder/SD card remain completely untouched after import.
            </span>
          </div>
        </div>

        <div className="modal-footer">
          <button type="button" className="btn" onClick={onClose}>
            Close
          </button>
          {!preview ? (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !importDir.trim() || !targetSourceId}
              onClick={() => void handleAnalyze()}
            >
              {busy
                ? busyElapsed >= 1
                  ? `Analyzing... (${formatElapsed(busyElapsed)})`
                  : "Analyzing..."
                : "Analyze Folder"}
            </button>
          ) : !result ? (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || preview.new_count === 0}
              onClick={() => void handleExecute()}
            >
              <Download size={15} aria-hidden="true" />
              {busy
                ? busyElapsed >= 1
                  ? `Copying & Verifying... (${formatElapsed(busyElapsed)})`
                  : "Copying & Verifying..."
                : `Copy ${preview.new_count} New File(s)`}
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
