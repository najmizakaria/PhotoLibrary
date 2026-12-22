"""Lightweight 100% offline OCR powered by RapidOCR (DirectML GPU with safe CPU fallback)."""

from __future__ import annotations

import gc
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .runtime import detect_hardware


class LocalOcrEngine:
    """Extracts text from photos, screenshots, signs, and receipts cleanly offline."""

    def __init__(self, *, max_edge: int = 1600, max_cpu_threads: int = 2) -> None:
        self._max_edge = max_edge
        self._max_cpu_threads = max(1, max_cpu_threads)
        self._loaded_threads: int | None = None
        self._provider_used: str = "unloaded"
        self._lock = threading.RLock()
        self._ocr = None

    @property
    def provider_used(self) -> str:
        return self._provider_used

    def set_max_cpu_threads(self, threads: int) -> None:
        """Update CPU thread cap; reloads RapidOCR session on next call if changed."""
        clamped = max(1, int(threads))
        with self._lock:
            if clamped != self._max_cpu_threads:
                self._max_cpu_threads = clamped
                if self._ocr is not None and self._loaded_threads != clamped:
                    self._ocr = None
                    self._loaded_threads = None
                    self._provider_used = "unloaded"
                    gc.collect()

    def _load(self):  # type: ignore[no-untyped-def]
        if self._ocr is None:
            from rapidocr import RapidOCR

            hw = detect_hardware()
            use_dml = "DmlExecutionProvider" in hw.available_providers

            base_params: dict[str, object] = {
                "EngineConfig.onnxruntime.intra_op_num_threads": self._max_cpu_threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                "Global.log_level": "warning",
            }

            if use_dml:
                try:
                    gpu_params = {
                        **base_params,
                        "EngineConfig.onnxruntime.use_dml": True,
                    }
                    self._ocr = RapidOCR(params=gpu_params)
                    self._provider_used = "DmlExecutionProvider"
                except Exception:
                    self._ocr = RapidOCR(params=base_params)
                    self._provider_used = "CPUExecutionProvider"
            else:
                self._ocr = RapidOCR(params=base_params)
                self._provider_used = "CPUExecutionProvider"

            self._loaded_threads = self._max_cpu_threads
        return self._ocr

    def extract_text(self, image_path: Path) -> str:
        """Run offline OCR on a single image path and return normalized text."""
        with Image.open(image_path) as raw:
            rgb = ImageOps.exif_transpose(raw).convert("RGB")
            rgb.thumbnail((self._max_edge, self._max_edge), Image.Resampling.LANCZOS)
            img_np = np.asarray(rgb)

        with self._lock:
            engine = self._load()
            try:
                result = engine(img_np)
            except Exception:
                # If DirectML hits an unsupported op on an unusual image size, fall back cleanly
                if self._provider_used == "DmlExecutionProvider":
                    from rapidocr import RapidOCR

                    self._ocr = RapidOCR(
                        params={
                            "EngineConfig.onnxruntime.intra_op_num_threads": self._max_cpu_threads,
                            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                            "EngineConfig.onnxruntime.use_dml": False,
                            "Global.log_level": "warning",
                        }
                    )
                    self._provider_used = "CPUExecutionProvider"
                    result = self._ocr(img_np)
                else:
                    raise

        # RapidOCR v3 returns a RapidOCROutput object with `.txts`; v2 returns (list, elapse)
        txts = getattr(result, "txts", None)
        if txts is not None:
            lines = [str(t).strip() for t in txts if str(t).strip()]
            return " ".join(lines)

        if isinstance(result, tuple) and result and isinstance(result[0], list):
            lines = [
                str(entry[1]).strip()
                for entry in result[0]
                if isinstance(entry, (list, tuple)) and len(entry) >= 2 and str(entry[1]).strip()
            ]
            return " ".join(lines)

        return ""

    def unload(self) -> None:
        """Release OCR sessions to free GPU VRAM & RAM when background OCR finishes."""
        with self._lock:
            if self._ocr is not None:
                self._ocr = None
                self._loaded_threads = None
                self._provider_used = "unloaded"
                gc.collect()
