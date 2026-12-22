# Enhanced Plan: Local-First Photo & Video Management Application

> [!NOTE]
> This plan builds directly on [local_photo_management_app_plan.md](file:///c:/Users/najmi/Downloads/local_photo_management_app_plan.md). It preserves every core principle you defined—local-first ownership, source-separated read-only originals, unified gallery, and phased delivery—while closing architectural, performance, AI, metadata, and safety gaps needed to build a reliable Windows desktop application for tens of thousands of photos and videos.

---

## 1. Executive Summary & Key Enhancements

The application is a **local-first, Google Photos–inspired desktop media manager** that unifies photos and videos across multiple source folders and drives into one fast, searchable gallery without ever moving, renaming, modifying, or duplicating original files.

### What Was Enhanced Over the Initial Draft

| Area | Original Draft | Enhanced Architecture |
|---|---|---|
| **Storage & Drives** | Fixed `D:\PhotoLibrary\Originals\...` folders + general offline note | **Hybrid Source Registry** (managed + external drives tracked by **Windows Volume GUID** so drive-letter changes never break links) + **SSD/HDD split** (fast SSD for DB/cache, large HDD for originals) |
| **Thumbnail Cache** | Flat `Cache/Thumbnails` folder | **2-level hex-sharded WebP cache** (`ab/cd/<id>_sm.webp`, `_md.webp`) + **ThumbHash/BlurHash** in SQLite for zero-jank scrolling at 100k+ items |
| **Metadata & Dates** | Basic EXIF extraction | **5-level Capture Date Waterfall** (timezone-aware EXIF → video atoms → sidecar → filename patterns → mtime with confidence flags) + **100% offline GeoNames reverse geocoding** (GPS → Country/State/City) |
| **Sync & File Moves** | General hash & metadata check | **Two-stage fast sync** (stat check → partial BLAKE3 → full SHA-256) with **in-place move/rename reconciliation** that preserves albums, face labels, and embeddings |
| **Search** | Pure CLIP embeddings + basic filters | **Hybrid Search Engine**: Structured Query Parser (person + location + date + source) + SQL pre-filter + **SigLIP 2 / Multilingual-CLIP** vectors (**USearch HNSW**) + **SQLite FTS5** (captions, geo, OCR) fused via RRF |
| **Face Recognition** | Generic MediaPipe + face embeddings | **InsightFace (SCRFD + ArcFace ONNX)** + face quality gate + incremental clustering + persistent **Must-Link / Cannot-Link** user overrides + **Windows DPAPI / AES-GCM** biometric encryption |
| **Videos** | Metadata + preview frames | **Phased Video Engine**: M1 poster frame + **hover-scrub storyboard sprites**; M5 scene-change keyframe sampling for **timestamped semantic & face search** |
| **App ↔ Engine Design** | High-level Flutter + FastAPI note | **Local desktop window architecture**: `Launch-PhotoLibrary` spawns loopback-only FastAPI + WebSocket engine serving a **React + TypeScript + Vite** UI inside a dedicated frameless Edge/Chrome `--app` window with **single-use HttpOnly cookie auth** (zero Visual Studio required) |
| **Safety & Backup** | Manual delete warning + undecided backup | **3-tier backup strategy** (automated SQLite online snapshots + portable JSON export + disposable caches) + **Recycle Bin / 30-day Quarantine** safe-delete |

### Non-Negotiable Core Invariants

1. **Read-Only Originals by Default:** Scanning, thumbnailing, metadata reading, album editing, and AI inference strictly open original files in read-only mode.
2. **100% Local & Private:** Zero cloud uploads, zero telemetry, zero external API calls required for search, geocoding, or face recognition.
3. **Graceful Offline Resilience:** Disconnected external drives remain browsable via cached thumbnails and searchable via metadata, clearly badged as `Offline`.
4. **Strict Separation of Truth vs. Derived Data:** Original media (`Originals`), user curation (`Database`), and regenerable artifacts (`Cache`, `AI_Data`) are cleanly separated so derived caches can be deleted and rebuilt at any time without data loss.
5. **Human-in-the-Loop AI:** Face clusters, duplicate suggestions, and auto-memories are always reversible suggestions; user corrections are permanently respected across re-scans and re-clustering.

---

## 2. Storage, Multi-Drive & Folder Architecture

### 2.1 Hybrid Source Registry (Managed + External Drives)

Instead of forcing every drive into one root folder, the app maintains a **Source Registry** supporting two source types side-by-side:

- **Managed Sources:** Subfolders inside your main library originals directory (e.g., `D:\PhotoLibrary\Originals\Device1`, `Device2`) where you manually copy phone or camera folders.
- **Linked External Sources:** Any existing folder on another internal drive or removable USB HDD (e.g., `E:\Drive3\CameraBackups`, `F:\OldArchive`), indexed directly in place without copying gigabytes of data.

> [!IMPORTANT]
> **Windows Drive-Letter Resilience:** Windows frequently reassigns drive letters (`E:` becomes `F:`) when USB drives are plugged in a different order. Every registered source is anchored by its **Windows Volume GUID** (`\\?\Volume{...}\`), volume serial number, and a lightweight read-only fingerprint (never writing hidden files into read-only folders unless explicitly enabled). If a drive mounts under a new letter, the app automatically re-binds it without re-indexing.

### 2.2 Tiered Storage Layout (SSD-Aware & Clean Code Separation)

> [!WARNING]
> **Keep Code Separate from Media Data:** Because your current workspace is `d:\PhotoLibrary` (the same path used for your photo library root in the original draft), keep the **application source repository** cleanly separated from **photo library runtime data** (for example, `D:\PhotoLibrary\App\` for source code or a dedicated repo folder, and `D:\PhotoLibrary\Library\` for media/data—configured via settings and ignored by Git).

For best desktop performance, **Originals** can reside on a large HDD while **App Data** (`Database`, `Cache`, `AI_Data`) defaults to a fast local SSD (or can optionally live inside `D:\PhotoLibrary\Library\` for single-drive portability):

```text
<Media Root> (e.g., D:\PhotoLibrary\Library\ — HDD-friendly)
└── Originals\                        # Read-only during normal app operation
    ├── Device1\                      # Manually copied source folder
    ├── Device2\
    └── Drive3\

<External Linked Sources> (optional, tracked by Volume GUID)
└── E:\ExternalArchive\               # Indexed in-place, never moved

<App Data Root> (recommended on SSD; configurable to <Media Root>\AppData\)
├── Database\
│   ├── photolibrary.db               # SQLite main catalog (WAL mode)
│   ├── photolibrary.db-wal
│   └── Backups\                      # Automatic daily/weekly compressed DB snapshots
│       └── photolibrary_2026-12-22.db.zst
├── Cache\                            # 100% regenerable; exclude from backups
│   ├── Thumbnails\                   # 2-level hex sharded WebP (avoids NTFS flat-dir slowdown)
│   │   └── a4\
│   │       └── f9\
│   │           ├── a4f9..._sm.webp   # 320px grid thumbnail
│   │           └── a4f9..._md.webp   # 1280px fast lightbox preview
│   └── VideoPreviews\                # Sharded poster frames + hover-scrub sprite sheets
├── AI_Data\                          # Regenerable indexes + encrypted biometrics
│   ├── Models\                       # Downloaded local ONNX models (version-pinned)
│   ├── Vectors\
│   │   ├── image_embeddings.usearch  # HNSW vector index (SigLIP 2 / OpenCLIP)
│   │   └── video_keyframes.usearch   # HNSW vector index for sampled video frames (M5)
│   └── Biometrics\
│       └── face_store.enc            # Encrypted face embeddings (Windows DPAPI + AES-GCM)
├── GeoData\
│   └── geonames_offline.db           # Bundled offline reverse-geocoding lookup (~30 MB)
└── Logs\
    └── engine.log                    # Rotating structured logs (JSONL)
```

### 2.3 Source Drive State Machine

```mermaid
stateDiagram-v2
    [*] --> ONLINE: Register source and verify path
    ONLINE --> SCANNING: Manual sync or watcher trigger
    SCANNING --> ONLINE: Sync completed cleanly
    ONLINE --> OFFLINE: Volume GUID not mounted
    SCANNING --> OFFLINE: Drive disconnected mid-scan (checkpoint saved)
    OFFLINE --> RELOCATED: Volume GUID detected at new drive letter
    RELOCATED --> ONLINE: Path remapped automatically
    OFFLINE --> ONLINE: Same drive letter and Volume GUID reconnected
    ONLINE --> REMOVED: User explicitly unregisters source
    OFFLINE --> REMOVED: User explicitly unregisters source
```

### 2.4 Optional Non-Destructive Copy-In Importer

In addition to manual copying into `Originals/<Source>`, an optional **Import Wizard** can be added cleanly in M2:
1. User selects a source folder/SD card and target managed source (e.g., `Device1`).
2. App computes hashes and skips any file already present in the library.
3. Copies files cleanly, verifies destination `SHA-256`, and immediately queues indexing.
4. **Never deletes** files from the source camera/SD card automatically.

---

## 3. System Architecture & Desktop Experience

### 3.1 Component Architecture

```mermaid
flowchart LR
    subgraph UI["React + TypeScript + Vite (Edge/Chrome --app Desktop Window)"]
        Gallery["Virtualized Timeline Grid"]
        Viewer["Lightbox & HTML5 Video Player"]
        SearchUI["Hybrid Search & Filters"]
        PeopleUI["People, Albums & Memories"]
        JobsUI["Sync & Job Control Center"]
    end

    subgraph IPC["Local Loopback IPC (127.0.0.1, HttpOnly Session Auth)"]
        REST["FastAPI REST API & Static UI"]
        WS["WebSocket Live Events"]
        ThumbStream["Immutable-Cached WebP Thumbnail Endpoint"]
    end

    subgraph Engine["Python Local Processing Engine"]
        Supervisor["Job Scheduler (P0 / P1 / P2 Queues)"]
        Scanner["Fast Sync & Move Reconciler"]
        MediaProc["ExifTool, Pillow/HEIF/RawPy & FFmpeg"]
        HybridSearch["Query Parser & RRF Ranker"]
        AIEngine["ONNX Runtime (SigLIP2, InsightFace, OCR)"]
    end

    subgraph Data["Local Persistence Layer"]
        SQLite["SQLite (WAL + FTS5)"]
        USearch["USearch HNSW Vector Index"]
        GeoDB["Offline GeoNames DB"]
        ThumbCache["Sharded WebP Cache"]
        Originals["Read-Only Originals & External Drives"]
    end

    UI --> REST
    UI --> WS
    Gallery --> ThumbStream
    ThumbStream --> ThumbCache

    REST --> HybridSearch
    REST --> Supervisor
    Supervisor --> Scanner
    Supervisor --> MediaProc
    Supervisor --> AIEngine
    Supervisor --> WS

    Scanner --> Originals
    MediaProc --> Originals
    MediaProc --> ThumbCache
    MediaProc --> GeoDB
    Scanner --> SQLite
    HybridSearch --> SQLite
    HybridSearch --> USearch
    AIEngine --> USearch
    AIEngine --> SQLite
```

### 3.2 Process Lifecycle & Local Security

- **Single-Launch Desktop UX:** Running `Launch-PhotoLibrary.bat` / `.ps1` starts the local Python FastAPI engine bound strictly to `127.0.0.1` on an ephemeral port (no firewall prompt, no LAN exposure) and opens a frameless Edge/Chrome `--app` desktop window using an isolated profile. Closing the window triggers graceful SQLite WAL checkpointing and engine shutdown.
- **Per-Session Authentication:** Each launch generates a random 256-bit session token and a single-use bootstrap code (`/auth/bootstrap?code=...`) that exchanges for an `HttpOnly`, `SameSite=Strict` loopback session cookie (while API clients/tests can also use `Authorization: Bearer <token>`).
- **Zero-Latency Thumbnails:** Cached `_sm.webp` thumbnails stream over loopback `127.0.0.1` with `Cache-Control: max-age=31536000, immutable` so browser disk/memory caching makes scrolling 100k+ photos instantaneous.

### 3.3 UI/UX Performance Blueprint (100,000+ Media Scale)

- **Justified Timeline Grid with Bucket Pagination:** Fetch lightweight month/day bucket counts first so the right-hand **timeline scrub bar** immediately reflects the entire history (e.g., 2014 → 2026) and jumps smoothly to any month without loading all 100k rows into RAM.
- **Instant Visual Feedback:** Each tile renders its SQLite-stored **ThumbHash** instantly while the sharded `_sm.webp` decodes asynchronously.
- **Keyboard-First Lightbox:** Instant `_md.webp` preview seamlessly upgrading to full original resolution on zoom; arrow keys (`←`/`→`), `F` (favorite), `I` (EXIF/source/location inspector drawer), `A` (add to album), and hardware-accelerated video playback (`media_kit`).
- **Source & Offline Clarity:** Subtle badges when filtering by source (`Device1`, `Drive3`) and a clear non-intrusive indicator when viewing an offline drive's cached preview.

---

## 4. Media Formats, Metadata & Sync Engine

### 4.1 Supported Formats Strategy

| Category | Formats | Handling Strategy |
|---|---|---|
| **Standard Photos** | `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.gif` | Pillow / OpenCV with EXIF auto-orientation applied to thumbnails only |
| **Apple / Modern Mobile** | `.heic`, `.heif`, `.avif` | `pillow-heif` (essential for iPhones & modern Android phones) |
| **Camera RAW** | `.dng`, `.cr2`, `.cr3`, `.nef`, `.arw`, `.raf`, `.orf` | Extract embedded full-res JPEG preview via `ExifTool` / `rawpy` (10× faster than full demosaicing) |
| **Live / Motion Photos** | Paired `IMG_1234.HEIC` + `IMG_1234.MOV`, Samsung/Pixel embedded MP4 | Link paired companion clip via `live_photo_group_id` so gallery shows one clean tile with a Live icon instead of duplicate clutter |
| **Videos** | `.mp4`, `.mov`, `.mkv`, `.avi`, `.3gp`, `.m4v`, `.webm` | `ffprobe` metadata + `ffmpeg` poster frame + multi-frame scrub storyboard sprite |

### 4.2 Capture Date Resolution Waterfall

Real-world libraries often mix camera photos, WhatsApp exports (stripped EXIF), and scanned images. Capture timestamps are resolved in strict priority order and stored in UTC alongside timezone offset and a `date_source` confidence flag:

1. **EXIF / XMP Original Date (`HIGH`):** `DateTimeOriginal` + `OffsetTimeOriginal` (or `CreateDate`).
2. **Video Container Metadata (`HIGH`):** QuickTime/MP4 `CreationDate` (with timezone) or `MediaCreateDate` (UTC).
3. **Sidecar Metadata (`MEDIUM`):** Optional `.xmp` or Google Takeout `.json` companion file if present.
4. **Filename Pattern Extraction (`MEDIUM`):** Regex parser for common camera/chat formats (`IMG_20251214_183022`, `VID-20250501-WA0012`, `2025-12-14 18.30.22`).
5. **Filesystem Modified Time (`LOW`):** `mtime` fallback, tagged `date_source = 'mtime'` so users can easily filter and fix undated photos in the database without modifying the original files.

### 4.3 Offline Reverse Geocoding

To support queries like *"Photos from Terengganu"* completely offline:
- Bundle a compact **GeoNames** SQLite/R-Tree spatial lookup (`geonames_offline.db`, ~30 MB) covering countries, states/provinces, cities, and major localities.
- During metadata extraction, any item with GPS coordinates is matched offline to `(country, admin1_state, city, locality)` and indexed in both relational columns and FTS5.

### 4.4 Two-Stage Fast Sync & Move/Rename Reconciliation

```mermaid
flowchart TD
    Walk["Scan Source Directory Tree"] --> Stat{"Same relative_path, size and mtime?"}
    Stat -- Yes --> Skip["Skip Immediately (Fast Path)"]
    Stat -- No --> PartialHash["Compute Fast Partial Hash (BLAKE3 3x64KB + size)"]
    PartialHash --> CheckExisting{"Matches an existing missing record hash?"}
    CheckExisting -- Yes --> FullVerify["Verify Full SHA-256"]
    FullVerify -- Match --> Reconcile["Update Path/Source In-Place (Preserve Albums, Faces, Embeddings)"]
    FullVerify -- Mismatch --> NewOrMod["Insert New or Mark Modified for Re-Processing"]
    CheckExisting -- No --> NewOrMod
    NewOrMod --> Queue["Enqueue P1 Metadata/Thumb and P2 AI Jobs"]
```

- **Why this matters:** Re-scanning 50,000 unchanged photos takes only a few seconds (pure stat checks). If you manually rename or reorganize a subfolder inside `Originals/Device1`, the reconciler detects the moved files by hash and preserves every album assignment, face tag, favorite, and AI embedding automatically.

### 4.5 Duplicate & Near-Duplicate Management

- **Exact Duplicates:** Grouped automatically via `content_hash` (SHA-256), even across different sources (e.g., same photo backed up in both `Device1` and `Drive3`).
- **Near-Duplicates / Bursts:** Grouped using 64-bit perceptual hash (`pHash` / `dHash` Hamming distance) refined by image embedding cosine similarity within a configurable time window.
- **Review Experience:** Side-by-side comparison showing resolution, file size, source folder, sharpness/blur score, and a **"Keep Both / Dismiss Group"** action so ignored pairs never reappear. No file is ever auto-deleted.

---

## 5. Data Model & Indexing Architecture

### 5.1 Entity-Relationship Overview

```mermaid
erDiagram
    SOURCES ||--o{ MEDIA_ITEMS : contains
    MEDIA_ITEMS ||--o| MEDIA_EXIF : has_metadata
    MEDIA_ITEMS ||--|| MEDIA_PIPELINE_STATE : tracks_jobs
    MEDIA_ITEMS ||--o{ VIDEO_KEYFRAMES : samples
    MEDIA_ITEMS ||--o{ FACE_DETECTIONS : contains_faces
    PEOPLE ||--o{ FACE_DETECTIONS : identifies
    ALBUMS ||--o{ ALBUM_ITEMS : groups
    MEDIA_ITEMS ||--o{ ALBUM_ITEMS : belongs_to
    MEMORIES ||--o{ MEMORY_ITEMS : curates
    MEDIA_ITEMS ||--o{ MEMORY_ITEMS : appears_in
    DUPLICATE_GROUPS ||--o{ DUPLICATE_GROUP_ITEMS : clusters
    MEDIA_ITEMS ||--o{ DUPLICATE_GROUP_ITEMS : member_of
```

### 5.2 Core SQLite Tables & Pragmas

**Mandatory SQLite Runtime Configuration:**
- `PRAGMA journal_mode = WAL;` (concurrent UI reads while background workers write)
- `PRAGMA foreign_keys = ON;`
- `PRAGMA synchronous = NORMAL;`
- `PRAGMA busy_timeout = 5000;`
- `PRAGMA temp_store = MEMORY;`

**Key Table Highlights:**

1. `sources`: `id`, `name`, `source_type` (`managed` | `external`), `volume_guid`, `volume_label`, `root_path`, `status` (`online` | `offline`), `last_scan_started_at`, `last_scan_completed_at`.
2. `media_items`: `id` (UUID/ULID), `source_id`, `relative_path`, `file_name`, `extension`, `media_type` (`photo` | `video`), `size_bytes`, `mtime_ns`, `fast_hash`, `content_hash` (SHA-256), `phash`, `width`, `height`, `orientation`, `duration_ms`, `captured_at_utc`, `captured_tz_offset`, `date_source` (`exif` | `video` | `sidecar` | `filename` | `mtime` | `user_override`), `gps_lat`, `gps_lon`, `geo_country`, `geo_state`, `geo_city`, `geo_locality`, `thumbhash`, `aesthetic_score`, `blur_score`, `user_caption`, `is_favorite`, `is_hidden`, `availability` (`available` | `offline` | `missing` | `trashed`), `live_photo_group_id`.
   - **Composite Indexes:** `(availability, is_hidden, captured_at_utc DESC, id)` for instant timeline pagination; `(source_id, relative_path)` unique index; `(content_hash)` for exact duplicate lookups; `(geo_country, geo_state, geo_city)` for location filters.
3. `media_pipeline_state`: `media_id`, `metadata_state`, `thumb_state`, `phash_state`, `embed_state`, `embed_model_ver`, `face_state`, `face_model_ver`, `ocr_state`, `retry_count`, `last_error`, `updated_at`.
   - **Model Versioning:** Tracking `embed_model_ver` and `face_model_ver` enables safe incremental re-indexing if you upgrade to a better local AI model in the future.
4. `albums` & `album_items`: Supports both **Manual Virtual Albums** and **Smart Rule Albums** (saved filter JSON, e.g., *"All Favorites from Device1 in 2025"*).
5. `people`, `face_detections`, & `face_constraints`:
   - `face_detections`: `id`, `media_id`, `bbox_x/y/w/h`, `det_confidence`, `quality_score`, `person_id`, `cluster_id`, `assignment_source` (`auto` | `user_confirmed` | `user_ignored`), `embedding_ref`.
   - `face_constraints`: Stores explicit `MUST_LINK` and `CANNOT_LINK` pairs created by user merges/splits so background re-clustering never reverses user decisions.
6. `video_keyframes`: `id`, `media_id`, `timestamp_ms`, `frame_thumb_path`, `vector_id` (maps semantic/face hits directly to exact video timestamps).
7. `memories` & `memory_items`: `id`, `memory_type` (`on_this_day` | `yearly` | `trip` | `event` | `person`), `title`, `start_date`, `end_date`, `cover_media_id`, `is_user_edited`, `is_dismissed`.
8. `media_fts` (**SQLite FTS5 Virtual Table**): Full-text index across `file_name`, `user_caption`, `geo_country/state/city/locality`, `people_names`, `album_names`, and `ocr_text`.

---

## 6. Local AI, Hybrid Search & Face Recognition

### 6.1 Hardware-Adaptive Local AI Stack (Windows-First)

All models run locally via **ONNX Runtime** with automatic hardware provider detection:
1. **NVIDIA GPU:** `CUDAExecutionProvider` (fastest; processes 50k photos in minutes).
2. **AMD / Intel / Integrated GPU:** `DmlExecutionProvider` (**Windows DirectML** — works out-of-the-box on modern Windows GPUs without CUDA setup!).
3. **CPU Fallback:** `CPUExecutionProvider` with quantized INT8/FP16 models and configurable background thread limits.

### 6.2 Recommended Concrete Technology Stack

| Layer | Recommended Choice | Why This Over Alternatives |
|---|---|---|
| **Desktop UI** | **React + TypeScript + Vite (Edge/Chrome `--app` Window)** | Smooth 60/120fps virtualized DOM gallery, native hardware-accelerated HTML5 `<video>`, native Windows folder picker, zero Visual Studio C++ toolchain needed |
| **Local Engine / API** | **Python 3.12 + FastAPI + Uvicorn** | Richest local AI/media ecosystem; clean async REST + WebSocket streaming |
| **Catalog & Full-Text** | **SQLite 3 (WAL + FTS5)** | Zero-server, single-file durability, handles 500k+ media rows effortlessly |
| **Vector Search** | **USearch (HNSW)** | Fast memory-mapped local ANN index, clean Windows wheels, supports **dynamic single-item add/delete** cleanly (unlike basic flat FAISS indexes) |
| **Image–Text Search** | **SigLIP 2** (e.g., `siglip2-base-patch16-256` or `so400m` ONNX; multilingual-capable) | Outperforms classic OpenCLIP on fine-grained attributes (*"black shirt"*, *"sunset"*) and understands multilingual queries (English + Bahasa Melayu) |
| **Face Detection & Recognition** | **InsightFace (`buffalo_l`: SCRFD + ArcFace w600k_r50 ONNX)** | Production-grade accuracy across lighting, angles, and age; far stronger recognition than MediaPipe alone |
| **Local OCR (M3/M4)** | **RapidOCR (ONNX)** | Lightweight, fast offline text extraction for screenshots, signs, receipts, and documents |
| **Media & Metadata** | **ExifTool (stay-open daemon mode)** + **Pillow + pillow-heif + rawpy** + **FFmpeg/ffprobe** | `ExifTool -stay_open` avoids per-file process spawn overhead (10–20× faster on Windows); complete HEIC/RAW/video coverage |
| **Offline Geocoding** | **Bundled GeoNames SQLite / R-Tree** | Instant offline GPS → Country / State / City resolution with zero internet required |

### 6.3 Hybrid Search Engine (Why Pure Vector Search Isn't Enough)

Consider your example query: **"Me wearing a black shirt in Terengganu in December 2025"**

A single CLIP/SigLIP vector search struggles with personal identities ("Me"), exact dates ("December 2025"), and specific regional names ("Terengganu"). The enhanced **Hybrid Search Pipeline** solves this cleanly:

```mermaid
flowchart LR
    Query["User Query: Me wearing a black shirt in Terengganu Dec 2025"] --> Parser["Structured Query Parser"]
    Parser --> Struct["Structured Filters: person=Me, geo=Terengganu, date=2025-12"]
    Parser --> Visual["Visual Residual: wearing a black shirt"]
    Parser --> Keywords["Text Tokens: black shirt Terengganu"]

    Struct --> SQLFilter["SQLite Pre-Filter Candidate Set"]
    Visual --> VectorSearch["SigLIP 2 Text Embed -> USearch Filtered Top-K"]
    Keywords --> FTS["SQLite FTS5 Match (Captions, Geo, OCR)"]

    SQLFilter --> VectorSearch
    SQLFilter --> FTS
    VectorSearch --> Fusion["Reciprocal Rank Fusion (RRF) + Score Calibration"]
    FTS --> Fusion
    Fusion --> Results["Ranked Gallery Results + Match Explanations"]
```

- **Self-Profile Support:** User can mark one named person as *"This is me"*, enabling natural queries like `"me"`, `"my photos"`, `"me with <Name>"`.
- **Interactive Filter Chips:** The UI displays parsed filters as editable chips (`Person: Me ×`, `Place: Terengganu ×`, `Date: Dec 2025 ×`, `Visual: "wearing a black shirt"`) so the user can see and tweak what the app understood.

### 6.4 Face Recognition & Biometric Privacy Governance

1. **Detection + Quality Gate:** SCRFD locates faces and 5-point landmarks; faces that are too small (`< 40×40 px`), severely blurred, or extreme side-profiles are stored as detections but excluded from polluting cluster centroids.
2. **Two-Phase Clustering:**
   - *Initial Batch:* **HDBSCAN** (or Chinese Whispers graph clustering) forms tight high-precision clusters—preferring slightly conservative splits over embarrassing false merges.
   - *Incremental Imports:* New faces compare cosine similarity against confirmed person prototypes (`threshold ≥ high` auto-suggests, `medium` queues for "Is this the same person?" review).
3. **Permanent User Overrides:**
   - **Merge People:** Combines identities and creates positive links.
   - **Split / "Not this person":** Detaches face(s) and writes a `CANNOT_LINK` constraint so future clustering never re-merges them.
   - **Hide / Ignore Stranger:** Marks background passersby as ignored so the People screen stays clean.
4. **Biometric Privacy Controls:**
   - Face embedding vectors are stored locally inside `AI_Data/Biometrics/face_store.enc`, encrypted with **AES-256-GCM** using a key protected by **Windows DPAPI** (tied to the user's Windows account).
   - Dedicated settings toggle to **disable face processing** or **permanently wipe all face data** without affecting photos, albums, or metadata.

### 6.5 Memories & Automatic Collections Engine

All memories are database-backed virtual collections (editable, dismissible, never touching originals):
- **On This Day:** Exact calendar month/day across past years, ranked by aesthetic/blur score and face presence to pick strong cover photos.
- **Yearly Highlights:** Top curated moments per year (balancing time spread, favorites, people, and visual diversity so one event doesn't dominate).
- **Trips (Geo + Time Clustering):** Automatically detects multi-day clusters located >50 km from inferred "home" region (calculated from the most frequent GPS cluster in the library).
- **Events:** Time-density burst detection (e.g., ≥20 photos in a few hours) enriched with top detected people and location names.
- **People Spotlights:** "Best of `<Person>`" and "Together: `<Person A>` & `<Person B>`".

---

## 7. Background Pipeline, Priority Queue & Resource Governance

### 7.1 Decoupled Pipeline Stages

```mermaid
flowchart LR
    S1["1. Discovery & Fast Sync"] --> S2["2. EXIF, Date Waterfall & Offline Geo"]
    S2 --> S3["3. Sharded WebP Thumbs & Video Sprites"]
    S3 --> Ready["Gallery Immediately Browsable"]
    Ready --> S4["4. SigLIP2 Embeddings + pHash"]
    Ready --> S5["5. Face Detection & Clustering"]
    Ready --> S6["6. Local OCR & Video Keyframes"]
```

Users can **browse the unified gallery as soon as Stages 1–3 complete**, while heavier AI stages (4–6) run steadily in the background.

### 7.2 3-Tier Priority Queue & Throttling

- **`P0 — Interactive (Preemptive):`** Search queries, on-demand thumbnails for items currently scrolled into view, manual metadata edits. Always jumps to the front of the queue.
- **`P1 — Fast Indexing:`** Directory sync, EXIF/Geo extraction, thumbnail & poster generation.
- **`P2 — Background AI:`** Semantic embeddings, face recognition, OCR, video keyframe analysis, duplicate clustering.

**System-Friendly Controls:**
- **Resumable Checkpoints:** Progress persists per item in `media_pipeline_state` in small committed batches (e.g., 50 items); closing the app or unplugging a drive resumes cleanly from the last uncommitted item.
- **Resource Profiles:** `Quiet` (2 CPU threads, low I/O priority), `Balanced` (default, 50% cores), `Turbo` (full GPU/CPU for initial import).
- **Auto-Pause on Battery** (for laptops) + per-stage Pause / Resume / Retry Failed Items UI with an inspectable **"Needs Attention"** error drawer (e.g., corrupted JPEGs, unsupported codecs).

---

## 8. Safety, Privacy & 3-Tier Backup Strategy

### 8.1 Non-Destructive Guardrails & Safe Deletion

- **Read-Only Default:** All scanning/analysis jobs open media read-only.
- **Explicit Delete Confirmation + Safe Recovery:** If the user explicitly chooses *"Delete Original File"* (e.g., after reviewing duplicates):
  - Default action moves the file to the **Windows Recycle Bin** (`send2trash`) or a configurable **30-Day App Trash/Quarantine** folder—never immediate irreversible `unlink()`.
  - Every destructive action is recorded in `audit_log` with timestamp, source, and path.

### 8.2 3-Tier Backup & Recovery Policy

| Tier | What It Contains | Size | Backup Policy |
|---|---|---|---|
| **Tier 1: Irreplaceable Originals** | `Originals\*` and External Linked Drives | GBs–TBs | Managed by user's external/3-2-1 backup; app stays read-only and never interferes with backup tools |
| **Tier 2: High-Value User Curation** | `Database\photolibrary.db` (albums, face names, date/caption fixes, favorites, memory edits) | ~10–200 MB | **Automated in-app SQLite Online Backup API** snapshots (safe during WAL writes, compressed with zstd, daily/weekly rotation) + **Portable JSON Export** of albums/people/captions so you are never locked in |
| **Tier 3: Regenerable Derived Data** | `Cache\*` and `AI_Data\Vectors\*` | ~1–15 GB | **Exclude from backups.** Built-in maintenance tools: *"Verify Database Integrity"*, *"Rebuild Missing Thumbnails"*, *"Rebuild Vector Index"* |

---

## 9. Recommended Decisions for Open Items (from Original Section 14)

| Open Question from Draft | Recommended Decision | Rationale |
|---|---|---|
| **1. Sources inside one root vs. separate drives directly?** | **Support both (Hybrid Source Registry)** | Keep `Originals/Device1...` for easy manual dumps, *and* allow linking external drives directly via Volume GUID without forcing duplicate copies |
| **2. Include an in-app Import function?** | **Yes, as an optional verified Copy-In Wizard in M2** | Manual copying remains first-class, while optional hash-verified import prevents accidental duplicates from SD cards/phones |
| **3. Final Desktop UI & Local AI stack?** | **React + Vite (`--app` Desktop Window) + Python/FastAPI + SQLite + USearch + ONNX Runtime (SigLIP 2 + InsightFace)** | Smooth 60fps desktop UX with zero Visual Studio requirement, CUDA acceleration on GTX 1650 (4 GB VRAM), multilingual search quality, and long-term maintainability |
| **4. Video content analysis in v1?** | **Phased:** M1 metadata + poster + hover-scrub sprites; M5 keyframe semantic/face search | Delivers fast, polished video browsing in MVP without stalling v1 behind heavy video inference |
| **5. Backup strategy for DB, cache, and AI data?** | **Automated SQLite Online Snapshots + Portable JSON Export; exclude Cache/Vectors** | Protects all human curation automatically in megabytes while keeping backups fast and clean |

---

## 10. Structured Development Roadmap (Milestones M0–M6)

### Milestone 0 — Foundation & Architecture Skeleton
- **Goal:** Establish clean repo layout, Flutter ↔ Python sidecar IPC, database migrations, and developer tooling.
- **Deliverables:**
  - Monorepo layout (separating `frontend/`, `backend/`, `docs/` cleanly from runtime photo data).
  - Flutter Desktop shell spawning loopback FastAPI sidecar with per-session bearer token + health heartbeat + WebSocket event channel.
  - SQLite schema migration runner (`PRAGMA user_version` / Alembic-lite) + WAL setup + structured logging.
  - Configurable Settings (`AppData` path vs `Media` paths, resource throttling profile).
- **Acceptance Criteria:** App launches cleanly on Windows, auto-starts & cleanly terminates Python sidecar on exit, passes authenticated health/WebSocket round-trip test.

### Milestone 1 — MVP: Multi-Source Scanner, Fast Sync & Unified Gallery
- **Goal:** Safe, fast indexing across multiple sources and smooth chronological browsing.
- **Deliverables:**
  - Hybrid Source Registry (managed folders + external drives with Windows Volume GUID detection and offline state handling).
  - Two-stage Fast Sync engine (stat fast-path + BLAKE3/SHA-256 move/rename reconciliation).
  - ExifTool stay-open metadata extractor, 5-level Capture Date Waterfall, HEIC/RAW/Video (`ffprobe`/`ffmpeg`) support.
  - 2-level sharded WebP thumbnailer (`_sm`, `_md`), ThumbHash generator, and video poster frames.
  - Unified virtualized justified timeline gallery with sticky date headers, fast timeline scrub bar, Lightbox viewer (`media_kit` video playback), EXIF/source drawer, and live Sync Progress panel.
- **Acceptance Criteria:** Indexes 5,000+ mixed photos/videos (JPG/HEIC/MP4) across ≥2 sources without altering a single original file byte; re-syncing unchanged files finishes in `< 5s`; disconnecting a source shows `Offline` while thumbnails remain browsable; moving a file between folders preserves its `media_id`.

### Milestone 2 — Organization, Offline Geo, Metadata Fixes & Duplicate Review
- **Goal:** Everyday library management, curation, and safe cleanup tools.
- **Deliverables:**
  - Virtual manual albums & smart rule-based albums, favorites, hidden items, source/date/media-type/camera filters.
  - Bundled offline GeoNames reverse geocoding + location filter & map-ready coordinates.
  - Non-destructive metadata overrides (fix wrong capture date/timezone, add caption/tags in DB).
  - Exact duplicate (SHA-256) and near-duplicate (pHash) side-by-side review UI with "Dismiss Group" and safe Recycle Bin deletion.
  - Optional non-destructive Copy-In Import Wizard (skip-by-hash + SHA-256 verification).
- **Acceptance Criteria:** One photo can belong to multiple albums and remain stored once; deleting an album never touches originals; offline geocoding maps GPS coordinates to Country/State/City with network disabled; duplicate review safely sends chosen copy to Recycle Bin with audit log entry.

### Milestone 3 — Hybrid Intelligent Search & Local OCR
- **Goal:** Google Photos–caliber natural-language search running 100% locally.
- **Deliverables:**
  - ONNX Runtime execution manager (CUDA / DirectML / CPU auto-detection + throttling + pause/resume).
  - Local **SigLIP 2** (or Multilingual-CLIP) image/text embedding pipeline + **USearch** persistent HNSW vector index.
  - **SQLite FTS5** index + optional **RapidOCR** background worker for text-in-images.
  - Structured Query Parser (date expressions, location names, sources, media types) + SQL pre-filtering + RRF fusion + interactive search filter chips in Flutter UI.
- **Acceptance Criteria:** Natural queries like *"sunset at the beach"*, *"photos from Terengganu in December 2025"*, and *"receipt"* return accurate top results within `< 300 ms` on a 25k-item library, completely offline.

### Milestone 4 — Privacy-First Face Detection & People Organization
- **Goal:** Accurate, user-controlled people grouping and people-aware search.
- **Deliverables:**
  - **InsightFace (SCRFD + ArcFace ONNX)** detection/embedding stage + blur/size quality gate.
  - HDBSCAN / incremental face clustering + People screen (name, cover face, merge, split, ignore stranger, mark *"This is me"*).
  - Persistent `MUST_LINK` / `CANNOT_LINK` constraint enforcement across re-clustering.
  - People-integrated Hybrid Search (*"Me wearing a black shirt"*).
  - Windows DPAPI + AES-GCM encrypted biometric storage + one-click *"Purge All Biometric Data"* control.
- **Acceptance Criteria:** User can name, merge, and split clusters; re-running clustering never undoes user splits; purging biometric data removes encrypted embeddings and face records while preserving all photos and albums.

### Milestone 5 — Memories, Auto-Collections & Video Intelligence
- **Goal:** Passive rediscovery of personal history and searchable videos.
- **Deliverables:**
  - Automatic memory generators: *On This Day*, *Yearly Highlights*, *Geo-Clustered Trips*, *Burst Events*, and *People Spotlights*, using blur/aesthetic scores for cover selection.
  - Full memory editing (rename, remove items, adjust dates, dismiss) without touching originals.
  - Video hover-scrub storyboard sprites in the gallery grid.
  - Scene-change video keyframe sampling → SigLIP 2 & face indexing → clicking a video search result jumps directly to the matching timestamp.
- **Acceptance Criteria:** Memories generate cleanly and remain user-editable; hovering over video tiles smoothly scrubs previews; searching a scene inside a video opens playback at the matched timestamp.

### Milestone 6 — Scale Hardening, Automated Backups & Windows Packaging
- **Goal:** Long-term reliability for 50k–200k+ media libraries.
- **Deliverables:**
  - Automated scheduled SQLite online backup snapshots (`zstd` compressed) + Portable JSON export/import of curation data.
  - Maintenance & Repair Center (DB integrity check, orphan cache cleanup, rebuild thumbnails, rebuild vector index, model upgrade re-indexer).
  - Stress & benchmark suite (synthetic 50,000-item library test: memory usage, UI frame-time, sync speed, mid-scan crash recovery, drive disconnect/reconnect chaos test).
  - Self-contained Windows packaging (Inno Setup / portable bundle with embedded Python runtime, compiled React UI bundle, ExifTool, and FFmpeg; on-demand first-run model download manager with SHA-256 verification).
- **Acceptance Criteria:** Smooth 60fps scrolling on 50k items; forced process kill mid-AI-job resumes cleanly with zero DB corruption; full DB restore recovers all albums and people names accurately.

---

## 11. Proposed Application Repository Layout

Keeping your **codebase** isolated from your **photo library media folder**:

```text
PhotoLibrary\                         # Git repository (code only; personal photos strictly gitignored)
├── Launch-PhotoLibrary.bat           # One-click Windows desktop app launcher
├── Launch-PhotoLibrary.ps1           # Starts loopback engine + frameless Edge/Chrome --app window
├── web\                              # React + TypeScript + Vite desktop UI
│   ├── src\
│   │   ├── api\                      # Cookie-authenticated REST & WebSocket client
│   │   ├── components\               # Overview, Sources, Settings, Gallery, Search, People, Memories
│   │   ├── styles\                   # Semantic light/dark CSS design tokens
│   │   └── App.tsx
│   └── package.json
├── engine\                           # Local Python FastAPI & AI Processing Engine
│   ├── photolibrary_engine\
│   │   ├── api\                      # REST routes, WebSocket hub, SPA serving, folder picker
│   │   ├── db\                       # SQLite WAL connection, migrations, repositories, FTS5
│   │   ├── scanner\                  # Volume GUID resolver, fast sync, hash reconciler (M1)
│   │   ├── media\                    # ExifTool daemon, date waterfall, GeoNames, WebP/FFmpeg (M1-M2)
│   │   ├── ai\                       # ONNX runtime (CUDA GTX 1650), SigLIP2, InsightFace, USearch (M3-M4)
│   │   └── jobs\                     # Priority worker queue (P0/P1/P2) & throttling (M1-M3)
│   └── tests\                        # Unit, integration, crash-recovery & scale benchmarks
└── docs\
    └── ARCHITECTURE_PLAN.md          # Living copy of this plan
```
