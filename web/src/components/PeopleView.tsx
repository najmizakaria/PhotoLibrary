import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent,
} from "react";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Clock,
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
import { GridZoomControl, GridZoomHud } from "./GridZoomControl";
import { FACE_ZOOM_STOPS, useGridZoom } from "../hooks/useGridZoom";
import { buildEtaSummaryLine, formatProgressPercent } from "../utils/formatEta";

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

  // Purge & clear-names confirmations
  const [confirmPurge, setConfirmPurge] = useState(false);
  const [confirmClearNames, setConfirmClearNames] = useState(false);

  // Selected person detail + split mode
  const [selectedPerson, setSelectedPerson] = useState<Person | null>(null);
  const [personFaces, setPersonFaces] = useState<FaceDetection[]>([]);
  const [nameDraft, setNameDraft] = useState("");
  const [selectedFaceIds, setSelectedFaceIds] = useState<Set<string>>(new Set());
  const [moveTargetId, setMoveTargetId] = useState("");
  const [marqueeRect, setMarqueeRect] = useState<{
    left: number;
    top: number;
    width: number;
    height: number;
  } | null>(null);

  const facesGridRef = useRef<HTMLDivElement | null>(null);
  const lastClickedIdxRef = useRef<number | null>(null);
  const suppressClickRef = useRef(false);
  const selectedFaceIdsRef = useRef<Set<string>>(selectedFaceIds);
  selectedFaceIdsRef.current = selectedFaceIds;

  const faceZoom = useGridZoom({
    storageKey: "photolibrary.gridZoom.faces",
    stops: FACE_ZOOM_STOPS,
    defaultCols: 6,
    minTilePx: 56,
    enabled: selectedPerson !== null,
    containerRef: facesGridRef,
  });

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

  const otherPeopleOptions = useMemo(() => {
    if (!selectedPerson) return [];
    const others = people.filter((p) => p.id !== selectedPerson.id);
    const named = others
      .filter((p) => p.display_name || p.is_self)
      .sort((a, b) => {
        if (a.is_self !== b.is_self) return a.is_self ? -1 : 1;
        return (a.display_name ?? "").localeCompare(b.display_name ?? "");
      });
    const unnamed = others
      .filter((p) => !p.display_name && !p.is_self)
      .sort((a, b) => b.photo_count - a.photo_count)
      .slice(0, 40);
    return [...named, ...unnamed];
  }, [people, selectedPerson]);

  const openPersonDetail = async (person: Person) => {
    setSelectedPerson(person);
    setNameDraft(person.display_name ?? "");
    setSelectedFaceIds(new Set());
    setMoveTargetId("");
    lastClickedIdxRef.current = null;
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

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && selectedFaceIdsRef.current.size > 0) {
        setSelectedFaceIds(new Set());
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleFaceClick = (faceId: string, idx: number, event: MouseEvent<HTMLButtonElement>) => {
    if (suppressClickRef.current) {
      suppressClickRef.current = false;
      return;
    }
    if (event.shiftKey && lastClickedIdxRef.current !== null) {
      const start = Math.min(lastClickedIdxRef.current, idx);
      const end = Math.max(lastClickedIdxRef.current, idx);
      setSelectedFaceIds((prev) => {
        const next = new Set(prev);
        for (let i = start; i <= end; i += 1) {
          const target = personFaces[i];
          if (target) next.add(target.id);
        }
        return next;
      });
      lastClickedIdxRef.current = idx;
      return;
    }
    setSelectedFaceIds((prev) => {
      const next = new Set(prev);
      if (next.has(faceId)) next.delete(faceId);
      else next.add(faceId);
      return next;
    });
    lastClickedIdxRef.current = idx;
  };

  const handleGridMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement | null;
    if (target?.closest("[data-no-drag='true']")) return;

    const gridEl = facesGridRef.current;
    if (!gridEl) return;

    const scrollEl =
      (gridEl.closest(".main-content") as HTMLElement | null) ?? document.documentElement;
    const startRect = scrollEl.getBoundingClientRect();
    const originContentX = event.clientX - startRect.left + scrollEl.scrollLeft;
    const originContentY = event.clientY - startRect.top + scrollEl.scrollTop;
    const startClientX = event.clientX;
    const startClientY = event.clientY;

    const startCard = target?.closest("[data-face-id]") as HTMLElement | null;
    const startFaceId = startCard?.dataset.faceId ?? null;
    const baseSelection = new Set(selectedFaceIdsRef.current);
    const dragMode: "select" | "deselect" =
      startFaceId && baseSelection.has(startFaceId) ? "deselect" : "select";

    let curClientX = startClientX;
    let curClientY = startClientY;
    let dragging = false;
    let rafId: number | null = null;

    const updateSelectionFromMarquee = () => {
      const containerRect = scrollEl.getBoundingClientRect();
      const anchorX = originContentX + containerRect.left - scrollEl.scrollLeft;
      const anchorY = originContentY + containerRect.top - scrollEl.scrollTop;

      const left = Math.min(anchorX, curClientX);
      const right = Math.max(anchorX, curClientX);
      const top = Math.min(anchorY, curClientY);
      const bottom = Math.max(anchorY, curClientY);

      setMarqueeRect({
        left,
        top,
        width: Math.max(1, right - left),
        height: Math.max(1, bottom - top),
      });

      const next = new Set(baseSelection);
      const cards = gridEl.querySelectorAll<HTMLElement>("[data-face-id]");
      for (const card of cards) {
        const fid = card.dataset.faceId;
        if (!fid) continue;
        const r = card.getBoundingClientRect();
        const intersects = r.right >= left && r.left <= right && r.bottom >= top && r.top <= bottom;
        if (intersects) {
          if (dragMode === "select") next.add(fid);
          else next.delete(fid);
        }
      }
      setSelectedFaceIds(next);
    };

    const autoScrollStep = () => {
      if (!dragging) return;
      const containerRect = scrollEl.getBoundingClientRect();
      const edgeZone = 72;
      let deltaY = 0;
      if (curClientY > containerRect.bottom - edgeZone) {
        const ratio = Math.min(1, (curClientY - (containerRect.bottom - edgeZone)) / edgeZone);
        deltaY = Math.ceil(6 + ratio * 16);
      } else if (curClientY < containerRect.top + edgeZone) {
        const ratio = Math.min(1, (containerRect.top + edgeZone - curClientY) / edgeZone);
        deltaY = -Math.ceil(6 + ratio * 16);
      }
      if (deltaY !== 0) {
        const before = scrollEl.scrollTop;
        scrollEl.scrollTop += deltaY;
        if (scrollEl.scrollTop !== before) {
          updateSelectionFromMarquee();
        }
      }
      rafId = window.requestAnimationFrame(autoScrollStep);
    };

    const onMouseMove = (moveEvent: globalThis.MouseEvent) => {
      curClientX = moveEvent.clientX;
      curClientY = moveEvent.clientY;
      if (!dragging) {
        if (Math.hypot(curClientX - startClientX, curClientY - startClientY) < 6) {
          return;
        }
        dragging = true;
        suppressClickRef.current = true;
        rafId = window.requestAnimationFrame(autoScrollStep);
      }
      updateSelectionFromMarquee();
    };

    const onMouseUp = () => {
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
      }
      setMarqueeRect(null);
      if (dragging) {
        window.setTimeout(() => {
          suppressClickRef.current = false;
        }, 0);
      }
    };

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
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
        text: "Split selected face(s) into a new person with permanent CANNOT_LINK lock.",
      });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleMoveSelectedFaces = async () => {
    if (!selectedPerson || !moveTargetId || selectedFaceIds.size === 0) return;
    const count = selectedFaceIds.size;
    const targetPerson = people.find((p) => p.id === moveTargetId);
    const targetLabel = targetPerson?.display_name ?? "selected person";
    setBusy(true);
    setMessage(null);
    try {
      await engineApi.detachFaces(selectedPerson.id, Array.from(selectedFaceIds), moveTargetId);
      setSelectedFaceIds(new Set());
      setPersonFaces(await engineApi.listPersonFaces(selectedPerson.id));
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Moved ${count} face(s) into "${targetLabel}" with permanent CANNOT_LINK & MUST_LINK locks.`,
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
      const res = await engineApi.reclusterPeople(true, 0.58);
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Sibling-safe re-cluster finished: ${res.faces_considered} faces grouped into ${res.total_people} people (all names, "Me", merges & splits preserved).`,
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

  const handleClearAllNames = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await engineApi.clearAllPersonNames();
      setConfirmClearNames(false);
      setSelectedPerson(null);
      setPersonFaces([]);
      await loadPeople();
      onLibraryChanged();
      setMessage({
        kind: "success",
        text: `Cleared ${res.names_cleared} saved name(s) and removed ${res.empty_removed} empty ghost group(s). All scanned faces were preserved.`,
      });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleRemovePersonName = async () => {
    if (!selectedPerson) return;
    setBusy(true);
    setMessage(null);
    try {
      if (selectedPerson.photo_count === 0) {
        await engineApi.deleteEmptyPerson(selectedPerson.id);
        setSelectedPerson(null);
        setPersonFaces([]);
        await loadPeople();
        onLibraryChanged();
        setMessage({ kind: "success", text: "Removed empty 0-photo person record." });
      } else {
        const updated = await engineApi.updatePerson(selectedPerson.id, {
          display_name: null,
          is_self: false,
        });
        setSelectedPerson(updated);
        setNameDraft("");
        await loadPeople();
        onLibraryChanged();
        setMessage({ kind: "success", text: "Cleared saved name (all faces kept)." });
      }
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
  const pctLabel = job
    ? formatProgressPercent(job.stats.processed, job.stats.total_pending)
    : "0%";
  const faceEtaLine = job
    ? buildEtaSummaryLine({
        state: job.state,
        stage: job.stats.stage,
        elapsedSeconds: job.stats.elapsed_seconds,
        etaSeconds: job.stats.eta_seconds,
        itemsPerSecond: job.stats.items_per_second,
        estimatedFinishAt: job.stats.estimated_finish_at,
        unit: "photos",
        estimatable: job.stats.stage !== "clustering" && job.stats.total_pending > 0,
      })
    : "";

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
            {(selectedPerson.display_name ||
              selectedPerson.is_self ||
              selectedPerson.photo_count === 0) && (
              <button
                type="button"
                className="btn btn-danger-ghost"
                disabled={busy}
                onClick={() => void handleRemovePersonName()}
                title={
                  selectedPerson.photo_count === 0
                    ? "Delete this empty 0-photo person card"
                    : "Clear this person's saved name without deleting any scanned faces"
                }
              >
                <X size={15} aria-hidden="true" />
                {selectedPerson.photo_count === 0 ? "Delete Empty" : "Remove Name"}
              </button>
            )}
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
          <div className="person-faces-header person-faces-header-sticky">
            <div>
              <h2 className="card-title">Review Grouped Faces</h2>
              <p className="card-subtitle">
                <strong>Click &amp; drag</strong> a box across faces (or{" "}
                <strong>Shift+Click</strong>) to select fast, then split with a permanent{" "}
                <code>CANNOT_LINK</code> lock.
              </p>
            </div>
            <div className="person-faces-actions">
              <GridZoomControl
                effectiveCols={faceZoom.effectiveCols}
                sliderValue={faceZoom.sliderValue}
                sliderMax={faceZoom.sliderMax}
                canZoomIn={faceZoom.canZoomIn}
                canZoomOut={faceZoom.canZoomOut}
                onZoomIn={() => faceZoom.zoomIn()}
                onZoomOut={() => faceZoom.zoomOut()}
                onSliderChange={faceZoom.setFromSlider}
                onReset={faceZoom.resetZoom}
              />
              {selectedFaceIds.size > 0 ? (
                <>
                  {otherPeopleOptions.length > 0 && (
                    <div className="move-person-group">
                      <select
                        className="select move-person-select"
                        value={moveTargetId}
                        onChange={(e) => setMoveTargetId(e.target.value)}
                        aria-label="Move selected faces to existing person"
                        disabled={busy}
                      >
                        <option value="">Move to existing person…</option>
                        {otherPeopleOptions.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.display_name
                              ? `${p.display_name}${p.is_self ? " (Me)" : ""} (${p.photo_count})`
                              : `Unnamed (${p.photo_count} photos)`}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={busy || !moveTargetId}
                        onClick={() => void handleMoveSelectedFaces()}
                        title="Move selected faces straight into the chosen person with permanent locks"
                      >
                        <ArrowRight size={14} aria-hidden="true" />
                        Move ({selectedFaceIds.size})
                      </button>
                    </div>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => void handleSplitSelectedFaces()}
                    title="Split selected faces into a brand-new separate person"
                  >
                    <Scissors size={14} aria-hidden="true" />
                    Split as New ({selectedFaceIds.size})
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
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => {
                      const next = new Set<string>();
                      for (const f of personFaces) {
                        if (!selectedFaceIds.has(f.id)) next.add(f.id);
                      }
                      setSelectedFaceIds(next);
                    }}
                    title="Swap selected and unselected faces"
                  >
                    Invert
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => setSelectedFaceIds(new Set())}
                  >
                    Clear
                  </button>
                </>
              ) : (
                personFaces.length > 1 && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => setSelectedFaceIds(new Set(personFaces.map((f) => f.id)))}
                  >
                    Select All ({personFaces.length})
                  </button>
                )
              )}
            </div>
          </div>

          <div
            ref={facesGridRef}
            className={`faces-review-grid faces-review-grid-zoomable ${marqueeRect ? "is-dragging" : ""}`}
            data-density={faceZoom.densityTier}
            style={faceZoom.gridStyle}
            onMouseDown={handleGridMouseDown}
          >
            {personFaces.map((face, idx) => {
              const isSelected = selectedFaceIds.has(face.id);
              const isCover = selectedPerson.cover_face_id === face.id;
              return (
                <div
                  key={face.id}
                  data-face-id={face.id}
                  data-zoom-anchor-id={face.id}
                  className={`face-review-card ${isSelected ? "selected" : ""}`}
                >
                  <button
                    type="button"
                    className="face-review-crop-btn"
                    onClick={(e) => handleFaceClick(face.id, idx, e)}
                  >
                    <img
                      src={faceCropUrl(face.id)}
                      alt={face.file_name ?? "Detected face"}
                      draggable={false}
                    />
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
                      data-no-drag="true"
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

          {marqueeRect && (
            <div
              className="drag-marquee-box"
              style={{
                left: marqueeRect.left,
                top: marqueeRect.top,
                width: marqueeRect.width,
                height: marqueeRect.height,
              }}
              aria-hidden="true"
            />
          )}
        </section>

        <GridZoomHud
          visible={faceZoom.hudVisible}
          effectiveCols={faceZoom.effectiveCols}
          tierLabel={faceZoom.tierLabel}
          densityTier={faceZoom.densityTier}
          sliderValue={faceZoom.sliderValue}
          sliderMax={faceZoom.sliderMax}
        />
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
                title="Re-cluster unconfirmed faces using stricter sibling-safe thresholds while preserving all names, 'Me', merges, and splits"
              >
                <RefreshCw size={14} aria-hidden="true" />
                Re-Cluster (Sibling-Safe)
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
                          : `Detecting faces (${job.stats.processed.toLocaleString()}/${job.stats.total_pending.toLocaleString()} • ${pctLabel}) — ${job.stats.faces_detected.toLocaleString()} found`)}
                      {job.state === "paused" &&
                        `Face scan paused (${job.stats.processed.toLocaleString()}/${job.stats.total_pending.toLocaleString()} • ${pctLabel})`}
                      {job.state === "paused_battery" && "Face scan auto-paused on battery"}
                      {job.state === "cancelling" && "Stopping face scan & releasing VRAM..."}
                    </div>
                    {job.stats.provider_used && job.stats.provider_used !== "unloaded" && (
                      <div className="sync-bar-meta">
                        Active provider: {job.stats.provider_used}
                      </div>
                    )}
                    {faceEtaLine && (
                      <div className="job-eta-line">
                        <Clock size={12} aria-hidden="true" />
                        <span>{faceEtaLine}</span>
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

              {confirmClearNames ? (
                <div className="confirm-row">
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    disabled={busy}
                    onClick={() => void handleClearAllNames()}
                  >
                    Confirm Clear All Names
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setConfirmClearNames(false)}
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => setConfirmClearNames(true)}
                  title="Remove all saved person names & 'Me' markers and clean 0-photo ghost people (keeps all scanned faces)"
                >
                  <X size={14} aria-hidden="true" />
                  Clear All Names
                </button>
              )}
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
