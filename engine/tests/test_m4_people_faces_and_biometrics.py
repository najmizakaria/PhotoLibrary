"""Milestone 4 tests: DPAPI+AES biometric store, face clustering, locks, hybrid search & purge."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photolibrary_engine.ai.biometric_store import BiometricStore
from photolibrary_engine.ai.faces import FaceAnalyzer
from photolibrary_engine.ai.hybrid_search import HybridSearchEngine, parse_natural_query
from photolibrary_engine.config import EngineRuntimeConfig


class _ShirtConceptEmbedder:
    """Deterministic 768-dim embedder for testing person-constrained hybrid search."""

    model_version = "test-shirt-embedder-v1"

    def is_downloaded(self) -> bool:
        return True

    def embed_concept(self, text: str) -> np.ndarray:
        vec = np.zeros(768, dtype=np.float32)
        low = text.lower()
        if "black" in low:
            vec[0] = 1.0
            vec[1] = 0.4
        if "white" in low:
            vec[2] = 1.0
            vec[3] = 0.4
        if "shirt" in low or "wearing" in low:
            vec[4] = 0.35
        if np.linalg.norm(vec) == 0:
            vec[9] = 1.0
        return vec / np.linalg.norm(vec)

    def embed_text(self, query: str) -> np.ndarray:
        return self.embed_concept(query)


def _unit_vec(seed: int, dim: int = 512) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = rng.standard_normal(dim).astype(np.float32)
    return v / np.linalg.norm(v)


def _jitter_vec(base: np.ndarray, seed: int, noise: float = 0.025) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = base + rng.standard_normal(base.shape).astype(np.float32) * noise
    return (v / np.linalg.norm(v)).astype(np.float32)


def _seed_synced_photos(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
    filenames: list[str],
) -> list[str]:
    originals = tmp_path / "Originals" / "Device1"
    originals.mkdir(parents=True, exist_ok=True)
    colors = [(30, 30, 35), (235, 235, 240), (45, 70, 120), (160, 90, 60), (90, 150, 110)]
    for idx, fname in enumerate(filenames):
        img = Image.new("RGB", (320, 240), color=colors[idx % len(colors)])
        img.save(originals / fname, format="JPEG", quality=90)

    src_resp = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "Device1", "source_type": "managed", "root_path": str(originals)},
    )
    assert src_resp.status_code == 201
    src_id = src_resp.json()["id"]

    # Run synchronous scan directly via SyncEngine for deterministic test execution
    from photolibrary_engine.scanner.sync import SyncEngine

    sync_engine = SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    )
    sync_engine.sync_sources(source_id=src_id)

    media_resp = client.get("/api/v1/media", headers=auth_headers)
    assert media_resp.status_code == 200
    by_name = {item["file_name"]: item["id"] for item in media_resp.json()["items"]}
    return [by_name[fname] for fname in filenames]


def _insert_face(
    client: TestClient,
    *,
    media_id: str,
    embedding: np.ndarray,
    det_confidence: float = 0.92,
    quality_score: float = 140.0,
) -> str:
    face_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()

    crops_dir = client.app.state.config.face_crops_dir
    crops_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), color=(180, 140, 110)).save(
        crops_dir / f"{face_id}.webp",
        format="WEBP",
    )
    client.app.state.biometric_store.put_many({face_id: embedding})

    with client.app.state.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO face_detections (
                id, media_id, bbox_x, bbox_y, bbox_w, bbox_h,
                det_confidence, quality_score, embedding_ref,
                assignment_source, created_at, updated_at
            )
            VALUES (?, ?, 0.25, 0.20, 0.30, 0.35, ?, ?, ?, 'auto', ?, ?);
            """,
            (face_id, media_id, det_confidence, quality_score, face_id, now, now),
        )
        conn.execute(
            """
            UPDATE media_pipeline_state
            SET face_state = 'done', face_model_ver = 'test-v1', updated_at = ?
            WHERE media_id = ?;
            """,
            (now, media_id),
        )
    return face_id


def test_biometric_store_dpapi_aes_gcm_roundtrip_and_purge(tmp_path: Path) -> None:
    bio_dir = tmp_path / "Biometrics"
    store = BiometricStore(bio_dir, dim=512)
    v1 = _unit_vec(101)
    v2 = _unit_vec(202)

    store.put_many({"face-alpha-secret": v1, "face-beta-secret": v2})
    assert store.key_path.is_file()
    assert store.store_path.is_file()
    assert store.count() == 2

    raw_blob = store.store_path.read_bytes()
    assert raw_blob.startswith(b"PLBIO1")
    # Plaintext identifiers and raw float bytes must NEVER appear unencrypted on disk
    assert b"face-alpha-secret" not in raw_blob
    assert v1.astype(np.float16).tobytes() not in raw_blob

    # Re-open fresh BiometricStore to force full DPAPI unwrap + AES-256-GCM decryption
    reopened = BiometricStore(bio_dir, dim=512)
    assert reopened.count() == 2
    dec_v1 = reopened.get("face-alpha-secret")
    dec_v2 = reopened.get("face-beta-secret")
    assert dec_v1 is not None and dec_v2 is not None
    assert float(np.dot(dec_v1, v1)) > 0.9995
    assert float(np.dot(dec_v2, v2)) > 0.9995

    reopened.purge()
    assert reopened.count() == 0
    assert not store.store_path.exists()
    assert not store.key_path.exists()


def test_people_clustering_split_cannot_link_merge_and_ignore(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    media_ids = _seed_synced_photos(
        client,
        auth_headers,
        tmp_path,
        [
            "IMG_20250101_100000.jpg",
            "IMG_20250102_100000.jpg",
            "IMG_20250103_100000.jpg",
            "IMG_20250104_100000.jpg",
            "IMG_20250105_100000.jpg",
        ],
    )

    person_a_base = _unit_vec(11)
    person_b_base = _unit_vec(99)

    # 3 faces of Person A (nearly identical), 2 faces of Person B
    f_a1 = _insert_face(client, media_id=media_ids[0], embedding=_jitter_vec(person_a_base, 1))
    f_a2 = _insert_face(client, media_id=media_ids[1], embedding=_jitter_vec(person_a_base, 2))
    f_a3 = _insert_face(client, media_id=media_ids[2], embedding=_jitter_vec(person_a_base, 3))
    f_b1 = _insert_face(client, media_id=media_ids[3], embedding=_jitter_vec(person_b_base, 4))
    f_b2 = _insert_face(client, media_id=media_ids[4], embedding=_jitter_vec(person_b_base, 5))

    recluster = client.post("/api/v1/people/recluster", headers=auth_headers)
    assert recluster.status_code == 200
    assert recluster.json()["total_people"] == 2

    people = client.get("/api/v1/people", headers=auth_headers).json()
    assert len(people) == 2
    by_count = {p["face_count"]: p for p in people}
    person_a = by_count[3]
    person_b = by_count[2]

    # Face crop endpoint serves WebP avatar
    crop_resp = client.get(f"/api/v1/faces/{f_a1}/crop", headers=auth_headers)
    assert crop_resp.status_code == 200
    assert crop_resp.headers["content-type"] == "image/webp"

    # Media endpoint supports person_id filtering
    filtered = client.get(
        f"/api/v1/media?person_id={person_a['id']}",
        headers=auth_headers,
    ).json()
    assert filtered["total"] == 3

    # SPLIT ("Not This Person"): detach f_a3 into a separate person with permanent CANNOT_LINK
    split_resp = client.post(
        f"/api/v1/people/{person_a['id']}/detach-faces",
        headers=auth_headers,
        json={"face_ids": [f_a3]},
    )
    assert split_resp.status_code == 200
    split_person = split_resp.json()
    assert split_person["id"] != person_a["id"]
    assert split_person["face_count"] == 1

    # Detaching an unknown face_id returns 404 (not an orphan empty person)
    bad_split = client.post(
        f"/api/v1/people/{person_a['id']}/detach-faces",
        headers=auth_headers,
        json={"face_ids": ["nonexistent-face-id"]},
    )
    assert bad_split.status_code == 404

    # Re-cluster again: f_a3 MUST NOT re-merge with Person A despite ~0.99 cosine similarity!
    recluster2 = client.post("/api/v1/people/recluster", headers=auth_headers)
    assert recluster2.status_code == 200
    assert recluster2.json()["total_people"] == 3

    a_faces_after = client.get(
        f"/api/v1/people/{person_a['id']}/faces", headers=auth_headers
    ).json()
    assert {f["id"] for f in a_faces_after} == {f_a1, f_a2}

    # MERGE: merge split_person back into Person B (creates permanent MUST_LINK)
    merge_resp = client.post(
        "/api/v1/people/merge",
        headers=auth_headers,
        json={"target_person_id": person_b["id"], "source_person_ids": [split_person["id"]]},
    )
    assert merge_resp.status_code == 200
    assert merge_resp.json()["face_count"] == 3

    # Re-cluster preserves user merge
    recluster3 = client.post("/api/v1/people/recluster", headers=auth_headers)
    assert recluster3.status_code == 200
    assert recluster3.json()["total_people"] == 2

    # IGNORE: ignore Person B's cover face -> cover_face_id must rotate to a valid remaining face
    b_before = next(
        p
        for p in client.get("/api/v1/people", headers=auth_headers).json()
        if p["id"] == person_b["id"]
    )
    old_cover = b_before["cover_face_id"]
    assert old_cover in {f_b1, f_b2, f_a3}

    ign_resp = client.post(
        "/api/v1/faces/ignore",
        headers=auth_headers,
        json={"face_ids": [old_cover]},
    )
    assert ign_resp.status_code == 200
    assert ign_resp.json()["ignored_count"] == 1

    b_after = next(
        p
        for p in client.get("/api/v1/people", headers=auth_headers).json()
        if p["id"] == person_b["id"]
    )
    assert b_after["face_count"] == 2
    assert b_after["cover_face_id"] != old_cover
    assert b_after["cover_face_id"] is not None


def test_people_aware_hybrid_search_me_saya_and_named(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    media_ids = _seed_synced_photos(
        client,
        auth_headers,
        tmp_path,
        [
            "IMG_20251201_100000.jpg",  # Najmi in black shirt
            "IMG_20251202_100000.jpg",  # Najmi in white shirt
            "IMG_20251203_100000.jpg",  # Aiman in black shirt
        ],
    )
    m_najmi_black, m_najmi_white, m_aiman_black = media_ids

    najmi_vec = _unit_vec(7)
    aiman_vec = _unit_vec(88)
    _insert_face(client, media_id=m_najmi_black, embedding=_jitter_vec(najmi_vec, 10))
    _insert_face(client, media_id=m_najmi_white, embedding=_jitter_vec(najmi_vec, 11))
    _insert_face(client, media_id=m_aiman_black, embedding=_jitter_vec(aiman_vec, 12))

    assert client.post("/api/v1/people/recluster", headers=auth_headers).status_code == 200
    people = client.get("/api/v1/people", headers=auth_headers).json()
    najmi = next(p for p in people if p["photo_count"] == 2)
    aiman = next(p for p in people if p["photo_count"] == 1)

    # Mark Najmi as "This is Me" and name Aiman
    r1 = client.patch(
        f"/api/v1/people/{najmi['id']}",
        headers=auth_headers,
        json={"display_name": "Najmi", "is_self": True},
    )
    assert r1.status_code == 200
    assert r1.json()["is_self"] is True

    r2 = client.patch(
        f"/api/v1/people/{aiman['id']}",
        headers=auth_headers,
        json={"display_name": "Aiman"},
    )
    assert r2.status_code == 200

    # Inject deterministic shirt concept vectors into real USearch store + HybridSearchEngine
    embedder = _ShirtConceptEmbedder()
    client.app.state.vector_store.upsert_embeddings(
        [
            (m_najmi_black, embedder.embed_concept("wearing a black shirt")),
            (m_najmi_white, embedder.embed_concept("wearing a white shirt")),
            (m_aiman_black, embedder.embed_concept("wearing a black shirt")),
        ],
        model_ver=embedder.model_version,
    )
    client.app.state.hybrid_search = HybridSearchEngine(
        db=client.app.state.db,
        vector_store=client.app.state.vector_store,
        embedder=embedder,
    )

    # 1. "Me wearing a black shirt" -> MUST restrict to Najmi AND rank black shirt #1!
    res = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "Me wearing a black shirt", "limit": 20},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["visual_query"] == "wearing a black shirt"
    assert any(c["kind"] == "person" and "Najmi (Me)" in c["label"] for c in body["chips"])
    hit_ids = [h["media"]["id"] for h in body["hits"]]
    assert m_najmi_black in hit_ids
    assert hit_ids[0] == m_najmi_black
    assert m_aiman_black not in hit_ids

    # 2. Bahasa Melayu self-pronoun "saya" -> returns ONLY Najmi's 2 photos
    res_bm = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "saya", "limit": 20},
    )
    assert res_bm.status_code == 200
    assert {h["media"]["id"] for h in res_bm.json()["hits"]} == {m_najmi_black, m_najmi_white}

    # 3. Named person "Aiman" -> returns ONLY Aiman's photo
    res_aiman = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "Aiman", "limit": 20},
    )
    assert res_aiman.status_code == 200
    assert [h["media"]["id"] for h in res_aiman.json()["hits"]] == [m_aiman_black]

    # 4. Dismissing the person chip returns BOTH black-shirt photos
    res_unfiltered = client.post(
        "/api/v1/search/hybrid",
        headers=auth_headers,
        json={"query": "Me wearing a black shirt", "disabled_kinds": ["person"], "limit": 20},
    )
    assert res_unfiltered.status_code == 200
    unfiltered_ids = {h["media"]["id"] for h in res_unfiltered.json()["hits"]}
    assert {m_najmi_black, m_aiman_black}.issubset(unfiltered_ids)

    # 5. Direct parser check for multi-person query
    parsed = parse_natural_query(
        "photos of me and Aiman wearing a black shirt",
        known_sources=[],
        known_locations=[],
        known_people=[(najmi["id"], "Najmi", True), (aiman["id"], "Aiman", False)],
    )
    assert parsed.person_ids == [najmi["id"], aiman["id"]]
    assert parsed.visual_query == "wearing a black shirt"


def test_biometrics_disabled_and_purge_preserves_photos_and_albums(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    media_ids = _seed_synced_photos(
        client,
        auth_headers,
        tmp_path,
        ["IMG_20250601_120000.jpg"],
    )
    mid = media_ids[0]
    original_file = tmp_path / "Originals" / "Device1" / "IMG_20250601_120000.jpg"
    assert original_file.is_file()

    # Create a virtual album containing the photo
    alb = client.post(
        "/api/v1/albums",
        headers=auth_headers,
        json={"title": "Keep Me Safe", "album_type": "manual"},
    ).json()
    client.post(
        f"/api/v1/albums/{alb['id']}/items",
        headers=auth_headers,
        json={"media_ids": [mid]},
    )

    # Seed face & cluster
    _insert_face(client, media_id=mid, embedding=_unit_vec(55))
    assert client.post("/api/v1/people/recluster", headers=auth_headers).status_code == 200
    assert len(client.get("/api/v1/people", headers=auth_headers).json()) == 1

    # Turn OFF biometrics in Settings -> face indexing MUST be blocked with 403
    patch_set = client.patch(
        "/api/v1/settings",
        headers=auth_headers,
        json={"biometrics_enabled": False},
    )
    assert patch_set.status_code == 200
    blocked = client.post(
        "/api/v1/ai/index",
        headers=auth_headers,
        json={"mode": "faces"},
    )
    assert blocked.status_code == 403

    # Purge without confirm=true MUST fail with 400
    bad_purge = client.post(
        "/api/v1/people/purge-biometrics",
        headers=auth_headers,
        json={"confirm": False},
    )
    assert bad_purge.status_code == 400

    # Purge with confirm=true wipes ALL biometric data while leaving photos & albums intact
    purge = client.post(
        "/api/v1/people/purge-biometrics",
        headers=auth_headers,
        json={"confirm": True},
    )
    assert purge.status_code == 200
    p_data = purge.json()
    assert p_data["faces_deleted"] == 1
    assert p_data["people_deleted"] == 1
    assert p_data["crops_deleted"] == 1

    assert not client.app.state.biometric_store.store_path.exists()
    assert not client.app.state.biometric_store.key_path.exists()
    assert list(client.app.state.config.face_crops_dir.glob("*.webp")) == []
    assert client.get("/api/v1/people", headers=auth_headers).json() == []

    # Verify original file, DB media item, and album are 100% untouched
    assert original_file.is_file()
    assert client.get("/api/v1/media", headers=auth_headers).json()["total"] == 1
    albums_after = client.get("/api/v1/albums", headers=auth_headers).json()
    assert len(albums_after) == 1
    assert albums_after[0]["item_count"] == 1

    # Verify audit log recorded the purge and pipeline face_state reset to pending
    with client.app.state.db.connection() as conn:
        audit_row = conn.execute(
            "SELECT action FROM audit_log WHERE action = 'biometrics.purged';"
        ).fetchone()
        state_row = conn.execute(
            "SELECT face_state FROM media_pipeline_state WHERE media_id = ?;", (mid,)
        ).fetchone()
    assert audit_row is not None
    assert state_row["face_state"] == "pending"


def test_sibling_safe_recluster_and_move_to_existing_person(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    """Siblings (~0.53 cosine) + low-confidence bridge face stay separated; Move-to-Person works."""
    media_ids = _seed_synced_photos(
        client,
        auth_headers,
        tmp_path,
        [f"IMG_2025090{i}_100000.jpg" for i in range(1, 8)],
    )

    # Construct Sister 1 and Sister 5 vectors with exact ~0.53 cosine similarity
    s1_base = _unit_vec(301)
    orth = _unit_vec(302)
    orth = orth - float(np.dot(orth, s1_base)) * s1_base
    orth = orth / np.linalg.norm(orth)
    s5_base = (0.53 * s1_base + float(np.sqrt(1.0 - 0.53**2)) * orth).astype(np.float32)
    s5_base = s5_base / np.linalg.norm(s5_base)

    # Low-confidence covered/side-angle bridge face sitting halfway between Sister 1 and Sister 5
    bridge_vec = (s1_base + s5_base) / np.linalg.norm(s1_base + s5_base)

    f_s1_a = _insert_face(client, media_id=media_ids[0], embedding=_jitter_vec(s1_base, 1, 0.015))
    f_s1_b = _insert_face(client, media_id=media_ids[1], embedding=_jitter_vec(s1_base, 2, 0.015))
    f_s1_c = _insert_face(client, media_id=media_ids[2], embedding=_jitter_vec(s1_base, 3, 0.015))
    f_s5_a = _insert_face(client, media_id=media_ids[3], embedding=_jitter_vec(s5_base, 4, 0.015))
    f_s5_b = _insert_face(client, media_id=media_ids[4], embedding=_jitter_vec(s5_base, 5, 0.015))
    f_s5_c = _insert_face(client, media_id=media_ids[5], embedding=_jitter_vec(s5_base, 6, 0.015))
    _insert_face(
        client,
        media_id=media_ids[6],
        embedding=bridge_vec,
        det_confidence=0.62,
        quality_score=20.0,
    )

    # Sibling-safe re-cluster MUST keep Sister 1 (3 faces) and Sister 5 (3 faces) separated
    rec = client.post(
        "/api/v1/people/recluster",
        headers=auth_headers,
        json={"rebuild_auto": True, "sim_threshold": 0.58},
    )
    assert rec.status_code == 200
    people = client.get("/api/v1/people", headers=auth_headers).json()
    three_face_groups = [p for p in people if p["face_count"] == 3]
    assert len(three_face_groups) == 2

    # Identify which group is Sister 1 vs Sister 5 and name both
    g0_faces = {
        f["id"]
        for f in client.get(
            f"/api/v1/people/{three_face_groups[0]['id']}/faces", headers=auth_headers
        ).json()
    }
    if f_s1_a in g0_faces:
        s1_id, s5_id = three_face_groups[0]["id"], three_face_groups[1]["id"]
    else:
        s1_id, s5_id = three_face_groups[1]["id"], three_face_groups[0]["id"]

    assert client.patch(
        f"/api/v1/people/{s1_id}", headers=auth_headers, json={"display_name": "Sister 1"}
    ).status_code == 200
    assert client.patch(
        f"/api/v1/people/{s5_id}", headers=auth_headers, json={"display_name": "Sister 5"}
    ).status_code == 200

    # Move f_s1_c straight into existing Sister 5 in 1 click (detach with target_person_id)
    move = client.post(
        f"/api/v1/people/{s1_id}/detach-faces",
        headers=auth_headers,
        json={"face_ids": [f_s1_c], "target_person_id": s5_id},
    )
    assert move.status_code == 200
    assert move.json()["id"] == s5_id
    assert move.json()["face_count"] == 4

    # Re-cluster again (rebuild_auto=True): moved face MUST remain permanently in Sister 5!
    rec2 = client.post(
        "/api/v1/people/recluster",
        headers=auth_headers,
        json={"rebuild_auto": True, "sim_threshold": 0.58},
    )
    assert rec2.status_code == 200
    s5_faces_after = {
        f["id"]
        for f in client.get(f"/api/v1/people/{s5_id}/faces", headers=auth_headers).json()
    }
    assert {f_s5_a, f_s5_b, f_s5_c, f_s1_c}.issubset(s5_faces_after)
    s1_faces_after = {
        f["id"]
        for f in client.get(f"/api/v1/people/{s1_id}/faces", headers=auth_headers).json()
    }
    assert f_s1_c not in s1_faces_after
    assert {f_s1_a, f_s1_b}.issubset(s1_faces_after)


def test_real_insightface_onnx_sessions_if_present(tmp_path: Path) -> None:
    """Verify real downloaded SCRFD + ArcFace ONNX models load & infer cleanly."""
    default_cfg = EngineRuntimeConfig()
    analyzer = FaceAnalyzer(default_cfg.models_dir, max_cpu_threads=2)
    if not analyzer.is_downloaded():
        pytest.skip("InsightFace buffalo_l ONNX models not downloaded locally.")

    blank = tmp_path / "blank.jpg"
    Image.new("RGB", (640, 480), color=(120, 120, 120)).save(blank, format="JPEG")
    try:
        faces = analyzer.analyze_image(blank)
        assert faces == []
        assert analyzer.provider_used in ("DmlExecutionProvider", "CPUExecutionProvider")
    finally:
        analyzer.unload()
        assert analyzer.provider_used == "unloaded"


def test_ghost_people_auto_pruned_and_clear_all_names_preserves_faces(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    from photolibrary_engine.scanner.sync import SyncEngine

    # Create two separate sources: OldDrive (will be unregistered) and NewHDD (stays registered)
    old_dir = tmp_path / "Originals" / "OldDrive"
    new_dir = tmp_path / "Originals" / "NewHDD"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    Image.new("RGB", (320, 240), color=(40, 80, 120)).save(old_dir / "old1.jpg", format="JPEG")
    Image.new("RGB", (320, 240), color=(90, 130, 70)).save(new_dir / "new1.jpg", format="JPEG")

    s_old = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "OldDrive", "source_type": "managed", "root_path": str(old_dir)},
    ).json()["id"]
    s_new = client.post(
        "/api/v1/sources",
        headers=auth_headers,
        json={"name": "NewHDD", "source_type": "external", "root_path": str(new_dir)},
    ).json()["id"]

    SyncEngine(
        db=client.app.state.db,
        thumbnails_dir=client.app.state.config.thumbnails_dir,
    ).sync_sources()

    items = client.get("/api/v1/media", headers=auth_headers).json()["items"]
    by_name = {i["file_name"]: i["id"] for i in items}

    _insert_face(client, media_id=by_name["old1.jpg"], embedding=_unit_vec(701))
    _insert_face(client, media_id=by_name["new1.jpg"], embedding=_unit_vec(702))

    rec = client.post("/api/v1/people/recluster", headers=auth_headers)
    assert rec.status_code == 200
    people = client.get("/api/v1/people", headers=auth_headers).json()
    assert len(people) == 2

    # Name both people (marking one as "Me")
    p_old = next(
        p for p in people
        if client.get(f"/api/v1/people/{p['id']}/faces", headers=auth_headers).json()[0]["media_id"]
        == by_name["old1.jpg"]
    )
    p_new = next(p for p in people if p["id"] != p_old["id"])
    assert client.patch(
        f"/api/v1/people/{p_old['id']}",
        headers=auth_headers,
        json={"display_name": "Adam Danish"},
    ).status_code == 200
    assert client.patch(
        f"/api/v1/people/{p_new['id']}",
        headers=auth_headers,
        json={"display_name": "Najmi", "is_self": True},
    ).status_code == 200

    # Mark NewHDD temporarily offline and unregister OldDrive:
    # OldDrive's 0-photo ghost ("Adam Danish") must be auto-pruned,
    # while offline NewHDD's person ("Najmi") MUST remain intact!
    with client.app.state.db.transaction() as conn:
        conn.execute(
            "UPDATE media_items SET availability = 'offline' WHERE source_id = ?;",
            (s_new,),
        )
    unreg = client.delete(f"/api/v1/sources/{s_old}?force=true", headers=auth_headers)
    assert unreg.status_code == 204

    people_after_unreg = client.get("/api/v1/people", headers=auth_headers).json()
    assert [p["display_name"] for p in people_after_unreg] == ["Najmi"]
    assert people_after_unreg[0]["photo_count"] == 1

    # Also inject a pre-existing 0-photo ghost row directly to test cleanup via clear-names
    ghost_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    with client.app.state.db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO people (id, display_name, is_self, is_hidden, created_at, updated_at)
            VALUES (?, 'Legacy Ghost', 0, 0, ?, ?);
            """,
            (ghost_id, now, now),
        )

    # Deleting a person who still has photos must be rejected with 409
    assert client.delete(f"/api/v1/people/{p_new['id']}", headers=auth_headers).status_code == 409

    # Clear All Names clears "Najmi" + is_self, removes Legacy Ghost, clears FTS, keeps faces!
    cleared = client.post(
        "/api/v1/people/clear-names",
        headers=auth_headers,
        json={"confirm": True},
    )
    assert cleared.status_code == 200
    assert cleared.json()["names_cleared"] == 2
    assert cleared.json()["empty_removed"] == 1

    people_final = client.get("/api/v1/people", headers=auth_headers).json()
    assert len(people_final) == 1
    assert people_final[0]["display_name"] is None
    assert people_final[0]["is_self"] is False
    assert people_final[0]["face_count"] == 1

    with client.app.state.db.connection() as conn:
        fts_people = [
            str(r["people_text"])
            for r in conn.execute("SELECT people_text FROM media_fts;").fetchall()
        ]
    assert all(text == "" for text in fts_people)
