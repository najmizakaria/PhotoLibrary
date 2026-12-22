"""Milestone 3 tests: hardware detection, bilingual parser, USearch, RRF hybrid search & OCR."""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from photolibrary_engine.ai.hybrid_search import HybridSearchEngine, parse_natural_query
from photolibrary_engine.ai.ocr import LocalOcrEngine
from photolibrary_engine.ai.runtime import detect_hardware
from photolibrary_engine.ai.vector_store import VectorStore
from photolibrary_engine.db import CatalogRepository, DatabaseManager, run_migrations
from photolibrary_engine.scanner.sync import SyncEngine


class _DeterministicEmbedder:
    """Fast deterministic 768-dim text/concept embedder for unit-testing real USearch + RRF."""

    model_version = "test-embedder-v1"

    def is_downloaded(self) -> bool:
        return True

    def embed_concept(self, concept: str) -> np.ndarray:
        vec = np.zeros(768, dtype=np.float32)
        low = concept.lower()
        if any(w in low for w in ("beach", "sunset", "ocean", "sea")):
            vec[0] = 1.0
            vec[1] = 0.6
        if any(w in low for w in ("mountain", "hike", "forest")):
            vec[2] = 1.0
            vec[3] = 0.5
        if any(w in low for w in ("receipt", "invoice", "document", "text")):
            vec[4] = 1.0
        if np.linalg.norm(vec) == 0:
            vec[10] = 1.0
        return vec / np.linalg.norm(vec)

    def embed_text(self, query: str) -> np.ndarray:
        return self.embed_concept(query)


def test_hardware_detection_finds_directml_or_cpu() -> None:
    hw = detect_hardware()
    assert len(hw.preferred_vision_providers) >= 1
    assert "CPUExecutionProvider" in hw.preferred_vision_providers


def test_bilingual_structured_query_parser() -> None:
    sources = [("s1", "Device1"), ("s2", "Drive3")]
    locations = ["Malaysia", "Terengganu", "Kuala Terengganu", "Sabah"]
    ref_today = date(2026, 12, 22)

    q1 = parse_natural_query(
        "photos from Terengganu in December 2025",
        known_sources=sources,
        known_locations=locations,
        today=ref_today,
    )
    assert q1.media_type == "photo"
    assert q1.location_term == "Terengganu"
    assert q1.date_from == "2025-12-01T00:00:00"
    assert q1.date_to == "2025-12-31T23:59:59"
    assert q1.visual_query == ""

    # Bahasa Melayu month + descriptive visual query
    q2 = parse_natural_query(
        "sunset at the beach di Terengganu Disember 2025",
        known_sources=sources,
        known_locations=locations,
        today=ref_today,
    )
    assert q2.location_term == "Terengganu"
    assert q2.date_label == "Dec 2025"
    assert q2.visual_query == "sunset at the beach"

    # Relative date + source + media type + favorites
    q3 = parse_natural_query(
        "favorite videos from Device1 last year",
        known_sources=sources,
        known_locations=locations,
        today=ref_today,
    )
    assert q3.favorites_only is True
    assert q3.media_type == "video"
    assert q3.source_id == "s1"
    assert q3.date_from == "2025-01-01T00:00:00"
    assert q3.date_to == "2025-12-31T23:59:59"

    # Multi-word location matched before shorter state name
    q4 = parse_natural_query(
        "gambar di Kuala Terengganu 2025",
        known_sources=sources,
        known_locations=locations,
        today=ref_today,
    )
    assert q4.media_type == "photo"
    assert q4.location_term == "Kuala Terengganu"
    assert q4.date_label == "2025"


def test_usearch_persistence_and_hybrid_rrf_search_with_ocr(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "AppData" / "Database" / "photolibrary.db")
    thumbs_dir = tmp_path / "AppData" / "Cache" / "Thumbnails"
    thumbs_dir.mkdir(parents=True)
    with db.connection() as conn:
        run_migrations(conn)

    dev1 = tmp_path / "Originals" / "Device1"
    dev1.mkdir(parents=True)

    p_beach = dev1 / "IMG_20251214_183000.jpg"
    p_mountain = dev1 / "IMG_20240710_090000.jpg"
    p_receipt = dev1 / "IMG_20251215_120000.jpg"
    for p, color in (
        (p_beach, (250, 140, 60)),
        (p_mountain, (40, 120, 60)),
        (p_receipt, (245, 245, 245)),
    ):
        Image.new("RGB", (320, 240), color).save(p, format="JPEG")

    repo = CatalogRepository(db)
    repo.create_source(name="Device1", source_type="managed", root_path=str(dev1))
    SyncEngine(db=db, thumbnails_dir=thumbs_dir).sync_sources()

    items, total = repo.list_media(limit=10)
    assert total == 3
    by_name = {i.file_name: i.id for i in items}
    beach_id = by_name["IMG_20251214_183000.jpg"]
    mountain_id = by_name["IMG_20240710_090000.jpg"]
    receipt_id = by_name["IMG_20251215_120000.jpg"]

    # Assign offline location metadata + OCR text
    repo.update_media_metadata(
        beach_id,
        {"geo_country": "Malaysia", "geo_state": "Terengganu", "geo_city": "Kuala Terengganu"},
    )
    repo.update_media_metadata(
        mountain_id,
        {"geo_country": "Malaysia", "geo_state": "Sabah", "geo_city": "Kota Kinabalu"},
    )
    with db.transaction() as conn:
        conn.execute(
            "UPDATE media_items SET ocr_text = ? WHERE id = ?;",
            ("WARUNG NASI DAGANG TOTAL RM 18.50", receipt_id),
        )
        conn.execute(
            "UPDATE media_fts SET ocr_text = ? WHERE media_id = ?;",
            ("WARUNG NASI DAGANG TOTAL RM 18.50", receipt_id),
        )

    # Upsert vectors into persistent USearch index and reload from disk
    embedder = _DeterministicEmbedder()
    idx_path = tmp_path / "AppData" / "AI_Data" / "Vectors" / "image_embeddings.usearch"
    store = VectorStore(db=db, index_path=idx_path, ndim=768)
    store.upsert_embeddings(
        [
            (beach_id, embedder.embed_concept("sunset at the beach")),
            (mountain_id, embedder.embed_concept("mountain hike")),
            (receipt_id, embedder.embed_concept("receipt document")),
        ],
        model_ver=embedder.model_version,
    )
    assert idx_path.is_file()

    # Reload fresh VectorStore instance to prove HNSW persistence
    reloaded_store = VectorStore(db=db, index_path=idx_path, ndim=768)
    assert reloaded_store.count() == 3

    engine = HybridSearchEngine(db=db, vector_store=reloaded_store, embedder=embedder)

    # 1. Hybrid structured + semantic query
    res1 = engine.search("sunset at the beach in Terengganu December 2025")
    assert res1.used_vector_search is True
    assert res1.total == 1
    assert res1.hits[0].media.id == beach_id
    assert any("Terengganu" in r for r in res1.hits[0].match_reasons)
    assert any(r.startswith("Visual ") for r in res1.hits[0].match_reasons)
    assert res1.latency_ms < 300.0

    # 2. OCR text hit via FTS5 channel
    res2 = engine.search("nasi dagang")
    assert res2.used_fts_search is True
    assert res2.hits[0].media.id == receipt_id
    assert "Text / OCR" in res2.hits[0].match_reasons

    # 3. Dismissing location chip relaxes Terengganu constraint
    res3 = engine.search("mountain hike in Terengganu")
    assert res3.total == 0
    res4 = engine.search("mountain hike in Terengganu", disabled_kinds={"location"})
    assert res4.total >= 1
    assert res4.hits[0].media.id == mountain_id

    # 4. Dynamic vector removal
    assert reloaded_store.remove_media(mountain_id) is True
    assert reloaded_store.count() == 2


def test_real_local_rapidocr_extracts_text_from_image(tmp_path: Path) -> None:
    """Verify RapidOCR genuinely reads clear rendered text offline on this PC."""
    img_path = tmp_path / "receipt_test.png"
    img = Image.new("RGB", (600, 180), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 48)
    except OSError:
        font = ImageFont.load_default()
    draw.text((40, 60), "TERENGGANU 2025", fill=(10, 10, 10), font=font)
    img.save(img_path, format="PNG")

    ocr = LocalOcrEngine()
    try:
        text = ocr.extract_text(img_path)
    finally:
        ocr.unload()

    assert "2025" in text or "TERENGGANU" in text.upper()


def test_ai_status_and_hybrid_search_api_endpoints(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    dev1 = tmp_path / "Originals" / "Device1"
    dev1.mkdir(parents=True)
    Image.new("RGB", (300, 200), (100, 150, 220)).save(
        dev1 / "IMG_20251220_170000.jpg", format="JPEG"
    )
    client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(dev1)},
    )
    client.post("/api/v1/sync", headers=auth_headers)
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if client.get("/api/v1/sync/status", headers=auth_headers).json()["state"] == "completed":
            break
        time.sleep(0.05)

    ai_status = client.get("/api/v1/ai/status", headers=auth_headers)
    assert ai_status.status_code == 200
    body = ai_status.json()
    assert body["total_photos"] == 1
    assert "CPUExecutionProvider" in body["available_providers"]

    # Structured hybrid API search works immediately even before downloading visual model
    search_resp = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "photos from Device1 December 2025"},
    )
    assert search_resp.status_code == 200
    data = search_resp.json()
    assert data["total"] == 1
    assert len(data["chips"]) == 3
