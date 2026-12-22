import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ArrowLeft,
  Check,
  Eye,
  EyeOff,
  GitMerge,
  Images,
  Lock,
  Pause,
  Play,
  RefreshCw,
  Scissors,
  ShieldAlert,
  Star,
  Trash2,
  User,
  UserCheck,
  UserMinus,
  Users,
  X,
} from "lucide-react";
import { engineApi, faceCropUrl } from "../api/client";
import type { AiOverview, FaceDetection, Person } from "../api/types";

interface PeopleViewProps {
  aiOverview: AiOverview | null;
  onStartFaceScan: () => void;
  onPauseAi: () => void;
  onResumeAi: () => void;
  onCancelAi: () => void;
  onOpenPersonPhotos: (person: Person) => void;
  onLibraryChanged: () => void;
}

export function PeopleView({
  aiOverview,
  onStartFaceScan,
  onPauseAi,
  onResumeAi,
  onCancelAi,
  onOpenPersonPhotos,
  onLibraryChanged,
}: PeopleViewProps) {
  const [people, setPeople] = useState<Person[]>([]);
  const [includeHidden, setIncludeHidden] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  // Merge mode state
  const [mergeMode, setMergeMode] = useState(false);
  const [selectedPersonIds, setSelectedPersonIds] = useState<string[]>([]);

  // Purge confirmation
  const [confirmPurge, setConfirmPurge] = useState(false);

  // Selected person detail + split mode
  const [selectedPerson, setSelectedPerson] = useState<Person | null>(null);
  const [personFaces, setPersonFaces] = useState<FaceDetection[]>([]);
  const [nameDraft, setNameDraft] = useState("");
  const [selectedFaceIds, setSelectedFaceIds] = useState<Set<string>>(new Set());

  const loadPeople = useCallback(async () => {
    setLoading(true);
    try {
      const list = await engineApi.listPeople(includeHidden);
      setPeople(list);
      if (selectedPerson) {
        const refreshed = list.find((p) => p.id === selectedPerson.id) ?? null;
        setSelectedPerson(refreshed);
        if (refreshed) {
          setNameDraft(refreshed.display_name ?? "");
        }
      }
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLoading(false);
    }
  }, [includeHidden, selectedPerson?.id]);

  useEffect(() => {
    void loadPeople();
  }, [loadPeople, aiOverview?.faces_detected, aiOverview?.people_count]);

  const openPersonDetail = async (person: Person) => {
    setSelectedPerson(person);
    setNameDraft(person.display_name ?? "");
    setSelectedFaceIds(new Set());
    setMessage(null);
    try {
      setPersonFaces(await engineApi.listPersonFaces(person.id));
    } catch (err) {
      setMessage({
        kind: "error",
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const handleRenameSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedPerson) return;
    setBusy(true);
    setMessage(null);
    try {
      const updated = await engineApi.updatePerson(selectedPerson.id, {
        display_name: nameDraft.trim() || null,
      });
      setSelectedPerson(updated);
      await loadPeople();
      onLibraryChanged();
      setMessage({ kind: "success", text: `Saved name "${updated.display_name ?? "Unnamed"}".` });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleSelf = async () => {
    if (!selectedPerson) return;
    setBusy(true);
    setMessage(null);
    try {
      const updated = await engineApi.updatePerson(selectedPerson.id, {
        is_self: !selectedPerson.is_self,
      });
      setSelectedPerson(updated);
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: updated.is_self
          ? 'Marked as "This is Me" — you can now search "Me wearing a black shirt" in AI Search!'
          : 'Removed "Me" profile marker.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleHidden = async () => {
    if (!selectedPerson) return;
    setBusy(true);
    try {
      const updated = await engineApi.updatePerson(selectedPerson.id, {
        is_hidden: !selectedPerson.is_hidden,
      });
      setSelectedPerson(updated);
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: updated.is_hidden ? "Hidden from People screen." : "Restored to People screen.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSetCover = async (faceId: string) => {
    if (!selectedPerson) return;
    setBusy(true);
    try {
      const updated = await engineApi.updatePerson(selectedPerson.id, {
        cover_face_id: faceId,
      });
      setSelectedPerson(updated);
      await loadPeople();
      setMessage({ kind: "success", text: "Updated cover avatar." });
    } finally {
      setBusy(false);
    }
  };

  const handleSplitSelectedFaces = async () => {
    if (!selectedPerson || selectedFaceIds.size === 0) return;
    setBusy(true);
    setMessage(null);
    try {
      await engineApi.detachFaces(selectedPerson.id, Array.from(selectedFaceIds));
      setSelectedFaceIds(new Set());
      setPersonFaces(await engineApi.listPersonFaces(selectedPerson.id));
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: "Split selected face(s) into a separate person with permanent CANNOT_LINK lock.",
      });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleIgnoreSelectedFaces = async () => {
    if (!selectedPerson || selectedFaceIds.size === 0) return;
    setBusy(true);
    setMessage(null);
    try {
      const res = await engineApi.ignoreFaces(Array.from(selectedFaceIds));
      setSelectedFaceIds(new Set());
      setPersonFaces(await engineApi.listPersonFaces(selectedPerson.id));
      await loadPeople();
      onLibraryChanged();
      setMessage({ kind: "success", text: `Ignored ${res.ignored_count} face detection(s).` });
    } finally {
      setBusy(false);
    }
  };

  const handleMergeSelectedPeople = async () => {
    if (selectedPersonIds.length < 2) return;
    const [targetId, ...sourceIds] = selectedPersonIds;
    setBusy(true);
    setMessage(null);
    try {
      const merged = await engineApi.mergePeople(targetId, sourceIds);
      setMergeMode(false);
      setSelectedPersonIds([]);
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Merged ${sourceIds.length + 1} groups into "${merged.display_name ?? "Unnamed Person"}" with permanent MUST_LINK lock.`,
      });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleRecluster = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await engineApi.reclusterPeople();
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Re-clustered ${res.faces_considered} faces into ${res.total_people} people (all user merges & splits preserved).`,
      });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handlePurgeBiometrics = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await engineApi.purgeBiometrics();
      setConfirmPurge(false);
      setSelectedPerson(null);
      setPersonFaces([]);
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Purged encrypted biometric store, ${res.faces_deleted} face record(s), and ${res.people_deleted} people group(s). All original photos & albums remain untouched.`,
      });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const job = aiOverview?.job;
  const isFaceJobActive =
    job &&
    (job.mode === "faces" || job.mode === "all") &&
    (job.state === "running" ||
      job.state === "downloading" ||
      job.state === "paused" ||
      job.state === "paused_battery" ||
      job.state === "cancelling");

  const pct =
    job && job.stats.total_pending > 0
      ? Math.min(100, Math.round((job.stats.processed / job.stats.total_pending) * 100))
      : 0;

  // --- Person Detail & Split View ---
  if (selectedPerson) {
    return (
      <div className="page-container">
        <div className="album-context-banner">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setSelectedPerson(null);
              setSelectedFaceIds(new Set());
              setMessage(null);
            }}
          >
            <ArrowLeft size={14} aria-hidden="true" />
            All People
          </button>

          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", flex: 1 }}>
            <strong style={{ fontSize: 17 }}>
              {selectedPerson.display_name ?? "Unnamed Person"}
            </strong>
            {selectedPerson.is_self && <span className="pill pill-online">THIS IS ME</span>}
            {selectedPerson.is_hidden && <span className="pill pill-offline">HIDDEN</span>}
            <span className="card-subtitle">
              {selectedPerson.photo_count} photo(s) • {personFaces.length} face(s)
            </span>
          </div>

          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => onOpenPersonPhotos(selectedPerson)}
          >
            <Images size={14} aria-hidden="true" />
            View Photos in Gallery
          </button>
        </div>

        <section className="card person-controls-card">
          <form className="person-rename-form" onSubmit={handleRenameSubmit}>
            <div className="field" style={{ flex: 1, minWidth: 200 }}>
              <label htmlFor="person-name-input">Person Name</label>
              <input
                id="person-name-input"
                className="input"
                type="text"
                placeholder="e.g. Najmi, Mom, Aiman..."
                value={nameDraft}
                onChange={(e) => setNameDraft(e.target.value)}
              />
            </div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              Save Name
            </button>
            <button
              type="button"
              className={`btn ${selectedPerson.is_self ? "btn-primary" : ""}`}
              disabled={busy}
              onClick={() => void handleToggleSelf()}
            >
              <UserCheck size={15} aria-hidden="true" />
              {selectedPerson.is_self ? 'Marked as "Me"' : 'Mark "This is Me"'}
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => void handleToggleHidden()}
            >
              {selectedPerson.is_hidden ? <Eye size={15} /> : <EyeOff size={15} />}
              {selectedPerson.is_hidden ? "Unhide" : "Hide Stranger"}
            </button>
          </form>
        </section>

        {message && (
          <div
            className={`banner ${message.kind === "success" ? "banner-success" : "banner-error"}`}
            role="status"
          >
            {message.text}
          </div>
        )}

        <section className="card">
          <div className="person-faces-header">
            <div>
              <h2 className="card-title">Review Grouped Faces</h2>
              <p className="card-subtitle">
                Click any wrong face to select it, then split it out with a permanent{" "}
                <code>CANNOT_LINK</code> lock so AI never merges it back.
              </p>
            </div>
            {selectedFaceIds.size > 0 && (
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busy}
                  onClick={() => void handleSplitSelectedFaces()}
                >
                  <Scissors size={14} aria-hidden="true" />
                  Not This Person ({selectedFaceIds.size})
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-danger-ghost"
                  disabled={busy}
                  onClick={() => void handleIgnoreSelectedFaces()}
                >
                  <UserMinus size={14} aria-hidden="true" />
                  Ignore False Face
                </button>
              </div>
            )}
          </div>

          <div className="faces-review-grid">
            {personFaces.map((face) => {
              const isSelected = selectedFaceIds.has(face.id);
              const isCover = selectedPerson.cover_face_id === face.id;
              return (
                <div
                  key={face.id}
                  className={`face-review-card ${isSelected ? "selected" : ""}`}
                >
                  <button
                    type="button"
                    className="face-review-crop-btn"
                    onClick={() => {
                      setSelectedFaceIds((prev) => {
                        const next = new Set(prev);
                        if (next.has(face.id)) next.delete(face.id);
                        else next.add(face.id);
                        return next;
                      });
                    }}
                  >
                    <img src={faceCropUrl(face.id)} alt={face.file_name ?? "Detected face"} />
                    <span className={`tile-select-check ${isSelected ? "checked" : ""}`}>
                      {isSelected && <Check size={12} strokeWidth={3} />}
                    </span>
                    {face.assignment_source === "user_confirmed" && (
                      <span className="face-lock-badge" title="User confirmed">
                        Locked
                      </span>
                    )}
                  </button>
                  <div className="face-review-footer">
                    <span className="dup-stats" title={face.file_name ?? ""}>
                      {Math.round(face.det_confidence * 100)}% • {face.file_name ?? ""}
                    </span>
                    <button
                      type="button"
                      className={`btn btn-sm ${isCover ? "btn-primary" : ""}`}
                      title="Set as person cover avatar"
                      disabled={busy || isCover}
                      onClick={() => void handleSetCover(face.id)}
                    >
                      <Star size={12} fill={isCover ? "currentColor" : "none"} />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      </div>
    );
  }

  // --- Main People Grid View ---
  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">People & Faces</h1>
          <p className="page-subtitle">
            100% local InsightFace ONNX recognition with encrypted biometric storage. Name yourself
            as <strong>"Me"</strong> to search queries like <em>"Me wearing a black shirt"</em>.
          </p>
        </div>
      </header>

      {aiOverview && (
        <section className="card ai-control-card">
          <div className="ai-control-header">
            <div>
              <h2 className="card-title">Privacy-First Local Face Engine (SCRFD + ArcFace ONNX)</h2>
              <div className="ai-hw-meta">
                <span className="pill pill-online">
                  <Lock size={12} aria-hidden="true" />
                  {aiOverview.biometrics_encryption}
                </span>
                <span>
                  Scanned:{" "}
                  <strong>
                    {aiOverview.faces_photos.toLocaleString()} /{" "}
                    {aiOverview.total_photos.toLocaleString()}
                  </strong>{" "}
                  photos
                </span>
                <span>
                  Faces: <strong>{aiOverview.faces_detected.toLocaleString()}</strong>
                </span>
              </div>
            </div>

            <div className="ai-control-buttons">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={
                  Boolean(isFaceJobActive) ||
                  !aiOverview.biometrics_enabled ||
                  aiOverview.total_photos === 0
                }
                onClick={onStartFaceScan}
              >
                <Users size={14} aria-hidden="true" />
                {aiOverview.face_model_downloaded ? "Scan Faces" : "Download & Scan Faces"}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={Boolean(isFaceJobActive) || busy || aiOverview.faces_detected === 0}
                onClick={() => void handleRecluster()}
              >
                <RefreshCw size={14} aria-hidden="true" />
                Re-Cluster
              </button>
            </div>
          </div>

          {!aiOverview.biometrics_enabled && (
            <div className="banner banner-error">
              <ShieldAlert size={16} aria-hidden="true" />
              Local Face Recognition is currently disabled in Settings. Turn it on in Settings to
              scan faces.
            </div>
          )}

          {!aiOverview.face_model_downloaded && aiOverview.biometrics_enabled && !isFaceJobActive && (
            <p className="card-subtitle">
              First-time scan downloads <strong>InsightFace buffalo_l ONNX (~191 MB)</strong> into
              local AppData. Face embeddings are encrypted with{" "}
              <strong>{aiOverview.biometrics_encryption}</strong> and never leave your PC.
            </p>
          )}

          {job &&
            (job.mode === "faces" || job.mode === "all") &&
            job.state === "failed" &&
            job.last_error && (
              <div className="banner banner-error" role="alert">
                Face scan failed: {job.last_error}
              </div>
            )}

          {job && isFaceJobActive && (
            <div className="ai-job-status">
              <div className="sync-bar-top">
                <div className="sync-bar-status">
                  <RefreshCw
                    size={15}
                    className={
                      job.state === "running" || job.state === "downloading" ? "spin" : ""
                    }
                    aria-hidden="true"
                  />
                  <div>
                    <div className="sync-bar-title">
                      {job.state === "downloading" &&
                        "Downloading InsightFace buffalo_l ONNX (~191 MB, one-time)..."}
                      {job.state === "running" &&
                        (job.stats.stage === "clustering"
                          ? "Grouping faces into People clusters..."
                          : `Detecting faces (${job.stats.processed}/${job.stats.total_pending}) — ${job.stats.faces_detected} found`)}
                      {job.state === "paused" && "Face scan paused"}
                      {job.state === "paused_battery" && "Face scan auto-paused on battery"}
                      {job.state === "cancelling" && "Stopping face scan & releasing VRAM..."}
                    </div>
                    {job.stats.provider_used && job.stats.provider_used !== "unloaded" && (
                      <div className="sync-bar-meta">
                        Active provider: {job.stats.provider_used}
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
                  <button type="button" className="btn btn-sm" onClick={onCancelAi}>
                    <X size={14} /> Cancel
                  </button>
                </div>
              </div>
              <div className="sync-progress-track">
                <div
                  className="sync-progress-fill"
                  style={{
                    width: job.state === "downloading" ? "35%" : `${Math.max(4, pct)}%`,
                  }}
                />
              </div>
            </div>
          )}

          <div className="people-privacy-toolbar">
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className={`btn btn-sm ${mergeMode ? "btn-primary" : ""}`}
                disabled={people.length < 2}
                onClick={() => {
                  setMergeMode((prev) => !prev);
                  setSelectedPersonIds([]);
                }}
              >
                <GitMerge size={14} aria-hidden="true" />
                {mergeMode ? "Cancel Merge" : "Merge People"}
              </button>

              {mergeMode && selectedPersonIds.length >= 2 && (
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busy}
                  onClick={() => void handleMergeSelectedPeople()}
                >
                  Merge {selectedPersonIds.length} Selected (Keep First)
                </button>
              )}

              <button
                type="button"
                className={`btn btn-sm ${includeHidden ? "btn-primary" : ""}`}
                onClick={() => setIncludeHidden((prev) => !prev)}
              >
                <EyeOff size={14} aria-hidden="true" />
                {includeHidden ? "Showing Hidden" : "Show Hidden"}
              </button>
            </div>

            <div>
              {confirmPurge ? (
                <div className="confirm-row">
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    disabled={busy}
                    onClick={() => void handlePurgeBiometrics()}
                  >
                    Confirm Wipe All Biometrics
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setConfirmPurge(false)}
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="btn btn-sm btn-danger-ghost"
                  disabled={busy || (aiOverview.faces_detected === 0 && people.length === 0)}
                  onClick={() => setConfirmPurge(true)}
                  title="Permanently delete encrypted face embeddings and face clusters (photos stay untouched)"
                >
                  <Trash2 size={14} aria-hidden="true" />
                  Purge All Biometric Data
                </button>
              )}
            </div>
          </div>
        </section>
      )}

      {message && (
        <div
          className={`banner ${message.kind === "success" ? "banner-success" : "banner-error"}`}
          role="status"
          aria-live="polite"
        >
          {message.text}
        </div>
      )}

      {loading ? (
        <div className="card empty-state">Loading people groups...</div>
      ) : people.length === 0 ? (
        <div className="card empty-state">
          <Users size={34} aria-hidden="true" />
          <strong>No people grouped yet.</strong>
          <span>
            Click <strong>Scan Faces</strong> above to detect faces locally and organize your
            photos by person.
          </span>
        </div>
      ) : (
        <section className="people-grid" aria-label="People groups">
          {people.map((person, idx) => {
            const mergeIdx = selectedPersonIds.indexOf(person.id);
            const isSelected = mergeIdx >= 0;
            return (
              <button
                key={person.id}
                type="button"
                className={`person-card ${isSelected ? "selected" : ""}`}
                onClick={() => {
                  if (mergeMode) {
                    setSelectedPersonIds((prev) =>
                      prev.includes(person.id)
                        ? prev.filter((id) => id !== person.id)
                        : [...prev, person.id],
                    );
                  } else {
                    void openPersonDetail(person);
                  }
                }}
              >
                <div className="person-avatar-wrap">
                  {person.cover_face_id ? (
                    <img
                      src={faceCropUrl(person.cover_face_id)}
                      alt={person.display_name ?? `Person ${idx + 1}`}
                      loading="lazy"
                    />
                  ) : (
                    <div className="person-avatar-placeholder">
                      <User size={32} aria-hidden="true" />
                    </div>
                  )}
                  {person.is_self && <span className="person-me-badge">ME</span>}
                  {mergeMode && (
                    <span className={`tile-select-check ${isSelected ? "checked" : ""}`}>
                      {isSelected && (mergeIdx === 0 ? "1" : <Check size={12} strokeWidth={3} />)}
                    </span>
                  )}
                </div>

                <div className="person-name">
                  {person.display_name ?? `Unnamed #${idx + 1}`}
                </div>
                <div className="person-sub">
                  {person.photo_count.toLocaleString()} photo(s)
                  {person.is_hidden ? " • Hidden" : ""}
                </div>
              </button>
            );
          })}
        </section>
      )}
    </div>
  );
}
