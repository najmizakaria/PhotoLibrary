# Local Photo Management Application (PhotoLibrary)

A local-first, privacy-respecting personal photo & video management desktop application inspired by Google Photos.

- **Read-only originals:** Source folders (`Originals/Device1`, `Device2`, `Drive3`, and linked external drives) are never modified, moved, renamed, or duplicated automatically.
- **Native-feeling desktop window (zero Visual Studio required):** React + TypeScript + Vite UI served locally by Python FastAPI on `127.0.0.1` and launched in a dedicated frameless Edge/Chrome `--app` window.
- **100% offline capable:** SQLite (WAL + FTS5) catalog, offline geocoding, and local ONNX Runtime AI embeddings & face recognition (accelerated on your NVIDIA GTX 1650).

## Repository Structure

```text
PhotoLibrary/
├── Launch-PhotoLibrary.bat  # Double-click launcher (starts engine + opens desktop window)
├── Launch-PhotoLibrary.ps1  # PowerShell launcher with graceful engine shutdown
├── web/                     # React + TypeScript + Vite desktop UI
├── engine/                  # Local Python FastAPI & SQLite processing engine
└── docs/                    # Architecture plan & technical documentation
```

> **Note:** Personal photo files (`Library/`, `Originals/`, `Cache/`, `Database/`, `AI_Data/`) are strictly excluded via `.gitignore` and are never tracked by Git.

## Documentation

- [Architecture & Milestone Plan](docs/ARCHITECTURE_PLAN.md)

## Quick Start

Verified environment: Windows x64, Python 3.11.9 (`uv`), Node.js v24.14.0, Microsoft Edge / Chrome, NVIDIA GeForce GTX 1650 (4 GB VRAM).

### Launch the Desktop App (One Click / One Command)
Double-click **`Launch-PhotoLibrary.bat`** in `D:\PhotoLibrary`, or run:

```powershell
cd D:\PhotoLibrary
.\Launch-PhotoLibrary.ps1
```

Closing the app window automatically flushes SQLite WAL and shuts down the local Python engine cleanly.

### Development & Testing

#### Python Engine
```powershell
cd D:\PhotoLibrary\engine
.\.venv\Scripts\pytest.exe
.\.venv\Scripts\ruff.exe check .
```

#### Desktop Web UI
```powershell
cd D:\PhotoLibrary\web
npm run build
```
