# PhotoLibrary — Local-First Desktop Photo & Video Manager

A 100% local, privacy-respecting personal photo & video management desktop application for Windows inspired by Google Photos — **zero cloud uploads, zero subscriptions, and strictly read-only on original media files**.

## Core Guarantees
- **Read-only originals:** Source folders (`Device1`, `Device2`, `Drive3`, external USB drives) are indexed in place and never altered, renamed, or duplicated automatically.
- **Native desktop experience (zero Visual Studio required):** React 19 + TypeScript + Vite UI served locally by Python FastAPI (`127.0.0.1` loopback, `HttpOnly` cookie + Bearer auth) inside a dedicated frameless Chrome/Edge `--app` desktop window.
- **100% offline & GPU-accelerated:** SQLite (WAL + FTS5) catalog, offline reverse geocoding, and pure ONNX Runtime DirectML AI models (**SigLIP 2**, **RapidOCR**, **InsightFace SCRFD + ArcFace**) running strictly one model in VRAM at a time.

## Implemented Features (Milestones 0–6 Complete)
- **M0 — Foundation:** Loopback FastAPI sidecar with per-session auth, SQLite WAL migrations, structured logging, native Windows folder picker, and clean window-exit shutdown.
- **M1 — Multi-Source Fast Sync & Unified Gallery:** Windows Volume GUID external drive tracking, two-stage fast sync & BLAKE2b/SHA-256 move reconciliation, 5-level capture date waterfall, HEIC/RAW/FFmpeg support, 2-level hex-sharded WebP thumbnails, timeline scrubber, and Lightbox viewer.
- **M2 — Organization, Offline Geo & Safe Cleanup:** Virtual Manual & Smart Rule Albums, offline reverse geocoding, non-destructive metadata/date/caption overrides, exact (SHA-256) & near-duplicate (`dHash`) review, Recycle Bin / 30-day Quarantine safe delete, and SHA-256 verified Copy-In Importer.
- **M3 — Hybrid AI Search & Local OCR:** DirectML GPU-accelerated **SigLIP 2** embeddings + persistent **USearch** HNSW cosine index + **RapidOCR** text extraction + bilingual English/Bahasa Melayu structured query parser & RRF ranking.
- **M4 — Privacy-First People & Biometrics:** DirectML GPU **InsightFace `buffalo_l`** (`SCRFD-10GF` + `ArcFace R50`), **Windows DPAPI + AES-256-GCM** encrypted embeddings, sibling-safe constrained clustering with permanent `MUST_LINK` / `CANNOT_LINK` locks, click-and-drag box selection, Move-to-Existing-Person, `"Me"` / `"saya"` hybrid search, and two-step **Purge All Biometric Data**.
- **M5 — Memories & Video Intelligence:** Automatic *On This Day*, *Yearly Highlights*, *Geo-Clustered Trips*, *Burst Events*, and *People Spotlights* with non-destructive editing/dismissal, FFmpeg video hover-scrub storyboard sprites, and scene-change keyframe indexing with jump-to-timestamp playback.
- **M6 — Scale Hardening, Backups & Windows Packaging:** Automated daily online SQLite compressed snapshots (`Database/Backups/`), SHA-256 verified restore with automatic pre-restore safety snapshot, portable JSON curation export/import, Maintenance & Repair Center (integrity checks, orphan cache cleanup, missing catalog purge, DB compaction), 50k-item scale & crash-recovery tests, silent launcher, Desktop/Start Menu shortcut installer, and Inno Setup packaging.

## Quick Start

### Prerequisites & First-Time Setup
- **Windows 10/11 (x64)** with **Python 3.11+** and **Node.js 20+**
- **Optional media tools** (recommended for full video thumbnails, hover-scrub sprites, Live/Motion Photos, and RAW/video metadata):
  - `ffmpeg` / `ffprobe` (e.g. `winget install Gyan.FFmpeg`)
  - `exiftool` (e.g. `winget install OliverBetz.ExifTool`)

From the repository root:
```powershell
# 1. Create Python virtual environment and install the local engine (+ dev tools)
python -m venv .\engine\.venv
.\engine\.venv\Scripts\python.exe -m pip install -e ".\engine[dev]"

# 2. Install frontend dependencies and build the React UI bundle
cd .\web
npm install
npm run build
cd ..
```

### Launch Desktop App
- Double-click **`Launch-PhotoLibrary.bat`** (or **`Launch-PhotoLibrary-Silent.vbs`** for zero console window).
- Install clean Desktop & Start Menu shortcuts (from the repository root):
  ```powershell
  powershell.exe -ExecutionPolicy Bypass -File .\Install-Desktop-Shortcut.ps1
  ```

### Run Verification & Packaging
```powershell
# Python lint & full test suite (including 50k-item scale & crash-recovery tests)
.\engine\.venv\Scripts\ruff.exe check .\engine
.\engine\.venv\Scripts\pytest.exe .\engine\tests

# Build React production UI bundle
cd .\web
npm run build
cd ..

# Build portable release ZIP (output in dist-release/)
powershell.exe -ExecutionPolicy Bypass -File .\packaging\Build-Portable-Bundle.ps1
```

> **Privacy Note:** Personal photos, SQLite databases, backups, thumbnails, vector indexes, and encrypted biometric files (`Library/`, `Originals/`, `Database/`, `Cache/`, `AI_Data/`, `dist-release/`, `*.db`, `*.enc`, `*.dpapi`) are strictly excluded via `.gitignore`.
