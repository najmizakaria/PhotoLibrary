"""Pure ONNX Runtime SCRFD-10GF face detector + ArcFace ResNet50 embedder (no C++ build needed)."""

from __future__ import annotations

import gc
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .runtime import detect_hardware

FACE_REPO_ID = "immich-app/buffalo_l"
FACE_MODEL_VER = "buffalo_l-scrfd10g-arcface50-v1"
FACE_DET_FILE = "detection/model.onnx"
FACE_REC_FILE = "recognition/model.onnx"
FACE_DET_SIZE = 640
FACE_EMBED_DIM = 512
FACE_CROP_SIZE = 160

# Standard ArcFace 112x112 5-point alignment target coordinates
_ARCFACE_REF_KPS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


@dataclass(frozen=True)
class DetectedFace:
    """Normalized face detection + 512-dim ArcFace embedding + sharpness quality metric."""

    bbox_x: float  # Normalized [0..1]
    bbox_y: float
    bbox_w: float
    bbox_h: float
    det_confidence: float
    quality_score: float
    embedding: np.ndarray
    crop_image: Image.Image


def _nms_boxes(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.4) -> list[int]:
    if len(boxes) == 0:
        return []
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1 + 1.0) * np.maximum(0.0, y2 - y1 + 1.0)
    order = scores.argsort()[::-1]

    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1 + 1.0)
        h = np.maximum(0.0, yy2 - yy1 + 1.0)
        inter = w * h
        iou = inter / np.maximum(1e-6, areas[i] + areas[order[1:]] - inter)
        inds = np.where(iou <= iou_thresh)[0]
        order = order[inds + 1]
    return keep


def _align_face_112(img_rgb: np.ndarray, kps_5x2: np.ndarray) -> np.ndarray:
    matrix, _ = cv2.estimateAffinePartial2D(
        kps_5x2.astype(np.float32),
        _ARCFACE_REF_KPS,
        method=cv2.LMEDS,
    )
    if matrix is None:
        # Fallback: direct crop/resize around landmark bounds
        x_min = max(0, int(kps_5x2[:, 0].min() - 20))
        y_min = max(0, int(kps_5x2[:, 1].min() - 20))
        x_max = min(img_rgb.shape[1], int(kps_5x2[:, 0].max() + 20))
        y_max = min(img_rgb.shape[0], int(kps_5x2[:, 1].max() + 20))
        crop = img_rgb[y_min:y_max, x_min:x_max]
        if crop.size == 0:
            return cv2.resize(img_rgb, (112, 112))
        return cv2.resize(crop, (112, 112))
    return cv2.warpAffine(img_rgb, matrix, (112, 112), borderValue=(0, 0, 0))


def _crop_avatar_with_margin(
    img_rgb: np.ndarray,
    box_xyxy: np.ndarray,
    *,
    margin: float = 0.35,
) -> Image.Image:
    h, w = img_rgb.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in box_xyxy]
    bw = max(1.0, x2 - x1)
    bh = max(1.0, y2 - y1)
    side = max(bw, bh) * (1.0 + margin * 2.0)
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0

    nx1 = max(0, int(round(cx - side / 2.0)))
    ny1 = max(0, int(round(cy - side / 2.0)))
    nx2 = min(w, int(round(cx + side / 2.0)))
    ny2 = min(h, int(round(cy + side / 2.0)))
    crop = img_rgb[ny1:ny2, nx1:nx2]
    if crop.size == 0:
        crop = img_rgb
    pil_crop = Image.fromarray(crop)
    pil_crop.thumbnail((FACE_CROP_SIZE, FACE_CROP_SIZE), Image.Resampling.LANCZOS)
    return pil_crop


class FaceAnalyzer:
    """Runs SCRFD-10GF face detection + ArcFace w600k_r50 recognition purely via ONNX Runtime."""

    def __init__(
        self,
        models_dir: Path,
        *,
        max_cpu_threads: int = 4,
        min_confidence: float = 0.55,
        min_face_px: int = 36,
    ) -> None:
        self._model_dir = models_dir / "buffalo_l"
        self._max_cpu_threads = max(1, max_cpu_threads)
        self._min_confidence = min_confidence
        self._min_face_px = min_face_px
        self._lock = threading.RLock()
        self._det_session = None
        self._rec_session = None
        self._provider_used: str = "unloaded"
        self._anchor_cache: dict[tuple[int, int, int], np.ndarray] = {}

    @property
    def model_version(self) -> str:
        return FACE_MODEL_VER

    @property
    def det_path(self) -> Path:
        return self._model_dir / FACE_DET_FILE

    @property
    def rec_path(self) -> Path:
        return self._model_dir / FACE_REC_FILE

    @property
    def provider_used(self) -> str:
        return self._provider_used

    def is_downloaded(self) -> bool:
        return self.det_path.is_file() and self.rec_path.is_file()

    def set_max_cpu_threads(self, threads: int) -> None:
        clamped = max(1, int(threads))
        with self._lock:
            if clamped != self._max_cpu_threads:
                self._max_cpu_threads = clamped
                self.unload()

    def ensure_downloaded(self) -> None:
        if self.is_downloaded():
            return
        from huggingface_hub import hf_hub_download

        self._model_dir.mkdir(parents=True, exist_ok=True)
        for filename in (FACE_DET_FILE, FACE_REC_FILE):
            target = self._model_dir / filename
            if target.is_file():
                continue
            hf_hub_download(
                repo_id=FACE_REPO_ID,
                filename=filename,
                local_dir=str(self._model_dir),
            )

    def _create_session(self, model_path: Path):  # type: ignore[no-untyped-def]
        import onnxruntime as ort

        hw = detect_hardware()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self._max_cpu_threads
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        try:
            session = ort.InferenceSession(
                str(model_path),
                sess_options=opts,
                providers=hw.preferred_vision_providers,
            )
        except Exception:
            session = ort.InferenceSession(
                str(model_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
        active = session.get_providers()
        self._provider_used = active[0] if active else "CPUExecutionProvider"
        return session

    def _ensure_loaded(self) -> None:
        if self._det_session is not None and self._rec_session is not None:
            return
        self.ensure_downloaded()
        self._det_session = self._create_session(self.det_path)
        self._rec_session = self._create_session(self.rec_path)

    def _get_anchors(self, height: int, width: int, stride: int, num_anchors: int) -> np.ndarray:
        key = (height, width, stride)
        cached = self._anchor_cache.get(key)
        if cached is not None:
            return cached
        centers = np.stack(np.mgrid[:height, :width][::-1], axis=-1).astype(np.float32)
        centers = (centers * stride).reshape((-1, 2))
        if num_anchors > 1:
            centers = np.stack([centers] * num_anchors, axis=1).reshape((-1, 2))
        self._anchor_cache[key] = centers
        return centers

    def _detect_raw(
        self,
        img_rgb: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Run SCRFD-10GF detection and return `(boxes_xyxy, scores, kps_Nx5x2)`."""
        orig_h, orig_w = img_rgb.shape[:2]
        im_ratio = orig_h / max(1, orig_w)
        if im_ratio > 1.0:
            new_h = FACE_DET_SIZE
            new_w = max(1, int(round(new_h / im_ratio)))
        else:
            new_w = FACE_DET_SIZE
            new_h = max(1, int(round(new_w * im_ratio)))
        det_scale = new_h / max(1, orig_h)

        resized = cv2.resize(img_rgb, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((FACE_DET_SIZE, FACE_DET_SIZE, 3), dtype=np.uint8)
        canvas[:new_h, :new_w, :] = resized

        # SCRFD normalization: (RGB - 127.5) / 128.0, NCHW float32
        blob = (canvas.astype(np.float32) - 127.5) / 128.0
        blob = np.transpose(blob, (2, 0, 1))[None, :, :, :]

        inp_name = self._det_session.get_inputs()[0].name  # type: ignore[union-attr]
        outputs = self._det_session.run(None, {inp_name: blob})  # type: ignore[union-attr]

        strides = (8, 16, 32)
        fmc = 3
        num_anchors = 2

        scores_list: list[np.ndarray] = []
        boxes_list: list[np.ndarray] = []
        kps_list: list[np.ndarray] = []

        for idx, stride in enumerate(strides):
            scores = np.asarray(outputs[idx], dtype=np.float32).reshape(-1)
            bbox_preds = np.asarray(outputs[idx + fmc], dtype=np.float32).reshape(-1, 4) * stride
            kps_preds = (
                np.asarray(outputs[idx + fmc * 2], dtype=np.float32).reshape(-1, 10) * stride
            )

            feat_h = FACE_DET_SIZE // stride
            feat_w = FACE_DET_SIZE // stride
            anchors = self._get_anchors(feat_h, feat_w, stride, num_anchors)

            pos_inds = np.where(scores >= self._min_confidence)[0]
            if pos_inds.size == 0:
                continue

            pos_scores = scores[pos_inds]
            pos_anchors = anchors[pos_inds]
            pos_bbox = bbox_preds[pos_inds]
            pos_kps = kps_preds[pos_inds]

            x1 = pos_anchors[:, 0] - pos_bbox[:, 0]
            y1 = pos_anchors[:, 1] - pos_bbox[:, 1]
            x2 = pos_anchors[:, 0] + pos_bbox[:, 2]
            y2 = pos_anchors[:, 1] + pos_bbox[:, 3]
            decoded_boxes = np.stack([x1, y1, x2, y2], axis=-1) / det_scale

            decoded_kps = np.empty((pos_inds.size, 5, 2), dtype=np.float32)
            for k in range(5):
                decoded_kps[:, k, 0] = (pos_anchors[:, 0] + pos_kps[:, k * 2]) / det_scale
                decoded_kps[:, k, 1] = (pos_anchors[:, 1] + pos_kps[:, k * 2 + 1]) / det_scale

            scores_list.append(pos_scores)
            boxes_list.append(decoded_boxes)
            kps_list.append(decoded_kps)

        if not scores_list:
            return (
                np.zeros((0, 4), dtype=np.float32),
                np.zeros((0,), dtype=np.float32),
                np.zeros((0, 5, 2), dtype=np.float32),
            )

        all_scores = np.concatenate(scores_list, axis=0)
        all_boxes = np.concatenate(boxes_list, axis=0)
        all_kps = np.concatenate(kps_list, axis=0)

        keep = _nms_boxes(all_boxes, all_scores, iou_thresh=0.40)
        return all_boxes[keep], all_scores[keep], all_kps[keep]

    def _embed_aligned_face(self, aligned_rgb_112: np.ndarray) -> np.ndarray:
        blob = (aligned_rgb_112.astype(np.float32) - 127.5) / 127.5
        blob = np.transpose(blob, (2, 0, 1))[None, :, :, :]
        inp_name = self._rec_session.get_inputs()[0].name  # type: ignore[union-attr]
        out = self._rec_session.run(None, {inp_name: blob})[0]  # type: ignore[union-attr]
        vec = np.asarray(out, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 1e-12 else vec

    def analyze_image(self, image_path: Path) -> list[DetectedFace]:
        """Detect, quality-filter, align, and embed all valid faces in an image."""
        with Image.open(image_path) as raw:
            rgb_pil = ImageOps.exif_transpose(raw).convert("RGB")
            img_rgb = np.asarray(rgb_pil)

        orig_h, orig_w = img_rgb.shape[:2]
        if orig_h < self._min_face_px or orig_w < self._min_face_px:
            return []

        with self._lock:
            self._ensure_loaded()
            boxes, scores, kps = self._detect_raw(img_rgb)
            results: list[DetectedFace] = []

            for idx in range(len(scores)):
                box = boxes[idx]
                x1 = max(0.0, float(box[0]))
                y1 = max(0.0, float(box[1]))
                x2 = min(float(orig_w), float(box[2]))
                y2 = min(float(orig_h), float(box[3]))
                bw = x2 - x1
                bh = y2 - y1

                # Quality gate: filter tiny background faces
                if min(bw, bh) < self._min_face_px:
                    continue

                aligned = _align_face_112(img_rgb, kps[idx])
                gray = cv2.cvtColor(aligned, cv2.COLOR_RGB2GRAY)
                sharpness = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)

                embedding = self._embed_aligned_face(aligned)
                crop = _crop_avatar_with_margin(img_rgb, np.array([x1, y1, x2, y2]))

                results.append(
                    DetectedFace(
                        bbox_x=round(x1 / orig_w, 5),
                        bbox_y=round(y1 / orig_h, 5),
                        bbox_w=round(bw / orig_w, 5),
                        bbox_h=round(bh / orig_h, 5),
                        det_confidence=round(float(scores[idx]), 4),
                        quality_score=sharpness,
                        embedding=embedding,
                        crop_image=crop,
                    )
                )

            return results

    def unload(self) -> None:
        """Unload SCRFD and ArcFace ONNX sessions to release GPU VRAM."""
        with self._lock:
            self._det_session = None
            self._rec_session = None
            self._provider_used = "unloaded"
            gc.collect()
