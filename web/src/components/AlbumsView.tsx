import { useState, type FormEvent } from "react";
import { FolderHeart, Images, Plus, Sparkles, Trash2 } from "lucide-react";
import { mediaThumbUrl } from "../api/client";
import type {
  Album,
  AlbumType,
  LibraryFacets,
  MediaSource,
  MediaType,
  SmartAlbumFilter,
} from "../api/types";

interface AlbumsViewProps {
  albums: Album[];
  sources: MediaSource[];
  facets: LibraryFacets | null;
  busy: boolean;
  feedback: { kind: "success" | "error"; text: string } | null;
  onCreateAlbum: (input: {
    title: string;
    description?: string | null;
    album_type: AlbumType;
    smart_filter?: SmartAlbumFilter | null;
  }) => Promise<boolean>;
  onDeleteAlbum: (album: Album) => Promise<void>;
  onOpenAlbum: (album: Album) => void;
}

export function AlbumsView({
  albums,
  sources,
  facets,
  busy,
  feedback,
  onCreateAlbum,
  onDeleteAlbum,
  onOpenAlbum,
}: AlbumsViewProps) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [albumType, setAlbumType] = useState<AlbumType>("manual");
  const [smartFavorites, setSmartFavorites] = useState(false);
  const [smartSource, setSmartSource] = useState("");
  const [smartType, setSmartType] = useState<MediaType | "">("");
  const [smartState, setSmartState] = useState("");
  const [smartYear, setSmartYear] = useState("");

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;

    let smartFilter: SmartAlbumFilter | null = null;
    if (albumType === "smart") {
      smartFilter = {};
      if (smartFavorites) smartFilter.favorites_only = true;
      if (smartSource) smartFilter.source_id = smartSource;
      if (smartType) smartFilter.media_type = smartType;
      if (smartState.trim()) smartFilter.geo_state = smartState.trim();
      if (smartYear.trim()) smartFilter.year = smartYear.trim();
    }

    const ok = await onCreateAlbum({
      title: title.trim(),
      description: description.trim() || null,
      album_type: albumType,
      smart_filter: smartFilter,
    });
    if (ok) {
      setTitle("");
      setDescription("");
      setSmartFavorites(false);
      setSmartSource("");
      setSmartType("");
      setSmartState("");
      setSmartYear("");
    }
  };

  return (
    <div className="page-container">
      <header className="page-header">
        <div>
          <h1 className="page-title">Virtual Albums</h1>
          <p className="page-subtitle">
            Organize photos into Manual or Smart Rule albums without copying or moving original
            files. One photo can belong to many albums while staying stored once on disk.
          </p>
        </div>
      </header>

      <section className="card" aria-labelledby="create-album-heading">
        <h2 id="create-album-heading" className="card-title">
          Create Virtual Album
        </h2>

        <div className="segmented" role="group" aria-label="Album type">
          <button
            type="button"
            aria-pressed={albumType === "manual"}
            onClick={() => setAlbumType("manual")}
          >
            <FolderHeart size={15} aria-hidden="true" />
            Manual Album
          </button>
          <button
            type="button"
            aria-pressed={albumType === "smart"}
            onClick={() => setAlbumType("smart")}
          >
            <Sparkles size={15} aria-hidden="true" />
            Smart Rule Album
          </button>
        </div>

        <form className="album-form" onSubmit={handleCreate}>
          <div className="album-form-row">
            <div className="field">
              <label htmlFor="album-title">Album Title</label>
              <input
                id="album-title"
                className="input"
                type="text"
                placeholder={
                  albumType === "smart" ? "e.g. Terengganu 2025 Favorites" : "e.g. Beach Trip"
                }
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                required
              />
            </div>

            <div className="field">
              <label htmlFor="album-desc">Description (Optional)</label>
              <input
                id="album-desc"
                className="input"
                type="text"
                placeholder="Notes about this collection..."
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>
          </div>

          {albumType === "smart" && (
            <div className="smart-rules-box">
              <div className="smart-rules-grid">
                <div className="field">
                  <label htmlFor="smart-source">Source</label>
                  <select
                    id="smart-source"
                    className="select"
                    value={smartSource}
                    onChange={(e) => setSmartSource(e.target.value)}
                  >
                    <option value="">Any Source</option>
                    {sources.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field">
                  <label htmlFor="smart-type">Media Type</label>
                  <select
                    id="smart-type"
                    className="select"
                    value={smartType}
                    onChange={(e) => setSmartType(e.target.value as MediaType | "")}
                  >
                    <option value="">Photos & Videos</option>
                    <option value="photo">Photos Only</option>
                    <option value="video">Videos Only</option>
                  </select>
                </div>

                <div className="field">
                  <label htmlFor="smart-state">State / Region</label>
                  <input
                    id="smart-state"
                    className="input"
                    list="smart-states-list"
                    placeholder="e.g. Terengganu"
                    value={smartState}
                    onChange={(e) => setSmartState(e.target.value)}
                  />
                  <datalist id="smart-states-list">
                    {facets?.states.map((st) => (
                      <option key={st.value} value={st.value} />
                    ))}
                  </datalist>
                </div>

                <div className="field">
                  <label htmlFor="smart-year">Year</label>
                  <input
                    id="smart-year"
                    className="input"
                    type="text"
                    placeholder="e.g. 2025"
                    maxLength={4}
                    value={smartYear}
                    onChange={(e) => setSmartYear(e.target.value)}
                  />
                </div>
              </div>

              <label className="checkbox-inline">
                <input
                  type="checkbox"
                  checked={smartFavorites}
                  onChange={(e) => setSmartFavorites(e.target.checked)}
                />
                Favorites only
              </label>
            </div>
          )}

          <div>
            <button type="submit" className="btn btn-primary" disabled={busy || !title.trim()}>
              <Plus size={16} aria-hidden="true" />
              Create {albumType === "smart" ? "Smart Album" : "Album"}
            </button>
          </div>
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

      {albums.length === 0 ? (
        <div className="card empty-state">
          <Images size={34} aria-hidden="true" />
          <strong>No virtual albums yet.</strong>
          <span>
            Create a manual album (then select photos in the Photos tab to add them) or a smart
            rule album above.
          </span>
        </div>
      ) : (
        <section className="albums-grid" aria-label="Albums list">
          {albums.map((album) => (
            <article key={album.id} className="album-card">
              <button
                type="button"
                className="album-cover-btn"
                onClick={() => onOpenAlbum(album)}
              >
                {album.cover_media_id ? (
                  <img
                    src={mediaThumbUrl(album.cover_media_id, "sm")}
                    alt={album.title}
                    loading="lazy"
                  />
                ) : (
                  <div className="album-cover-placeholder">
                    {album.album_type === "smart" ? (
                      <Sparkles size={28} aria-hidden="true" />
                    ) : (
                      <Images size={28} aria-hidden="true" />
                    )}
                  </div>
                )}
                <span className="album-type-badge">
                  {album.album_type === "smart" ? "SMART" : "MANUAL"}
                </span>
              </button>

              <div className="album-card-footer">
                <div style={{ minWidth: 0 }}>
                  <button
                    type="button"
                    className="album-title-link"
                    onClick={() => onOpenAlbum(album)}
                  >
                    {album.title}
                  </button>
                  <div className="album-count">
                    {album.item_count.toLocaleString()} item(s)
                    {album.description ? ` • ${album.description}` : ""}
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-sm btn-danger-ghost"
                  onClick={() => void onDeleteAlbum(album)}
                  disabled={busy}
                  aria-label={`Delete album ${album.title}`}
                  title="Delete virtual album (never deletes original files)"
                >
                  <Trash2 size={15} aria-hidden="true" />
                </button>
              </div>
            </article>
          ))}
        </section>
      )}
    </div>
  );
}
