"""Local ONNX Runtime SigLIP 2 Base embedder (multilingual EN + BM, VRAM-safe on 4 GB GPUs)."""

from __future__ import annotations

import gc
import threading
from pathlib import Path
from typing import Protocol

import numpy as np
from PIL import Image, ImageOps

from .runtime import detect_hardware

SIGLIP2_REPO_ID = "onnx-community/siglip2-base-patch16-256-ONNX"
SIGLIP2_MODEL_VER = "siglip2-base-patch16-256-onnx-v1"
SIGLIP2_VISION_FILE = "onnx/vision_model_fp16.onnx"
SIGLIP2_TEXT_FILE = "onnx/text_model_int8.onnx"
SIGLIP2_TOKENIZER_FILE = "tokenizer.json"
SIGLIP2_IMAGE_SIZE = 256
SIGLIP2_MAX_TEXT_TOKENS = 64
SIGLIP2_EOS_TOKEN_ID = 1
SIGLIP2_PAD_TOKEN_ID = 0
SIGLIP2_EMBED_DIM = 768


class TextEmbedderProtocol(Protocol):
    @property
    def model_version(self) -> str: ...

    def embed_text(self, query: str) -> np.ndarray: ...


class Siglip2Embedder:
    """Downloads and runs SigLIP 2 Base via ONNX Runtime without PyTorch.

    VRAM discipline for 4 GB GPUs (e.g. GTX 1650):
    - Vision encoder uses FP16 (~178 MB) on DirectML/CUDA GPU during bulk indexing and can be
      unloaded immediately afterward to reclaim VRAM.
    - Text encoder uses INT8 (~270 MB) on CPU so live search queries finish in ~30-50 ms with
      zero GPU VRAM contention.
    """

    def __init__(self, models_dir: Path, *, max_cpu_threads: int = 4) -> None:
        self._model_dir = models_dir / "siglip2-base-patch16-256-ONNX"
        self._max_cpu_threads = max(1, max_cpu_threads)
        self._lock = threading.RLock()
        self._vision_session = None
        self._text_session = None
        self._tokenizer = None
        self._vision_provider_used: str = "unloaded"

    @property
    def model_version(self) -> str:
        return SIGLIP2_MODEL_VER

    @property
    def model_dir(self) -> Path:
        return self._model_dir

    @property
    def vision_path(self) -> Path:
        return self._model_dir / SIGLIP2_VISION_FILE

    @property
    def text_path(self) -> Path:
        return self._model_dir / SIGLIP2_TEXT_FILE

    @property
    def tokenizer_path(self) -> Path:
        return self._model_dir / SIGLIP2_TOKENIZER_FILE

    @property
    def vision_provider_used(self) -> str:
        return self._vision_provider_used

    def is_downloaded(self) -> bool:
        return (
            self.vision_path.is_file()
            and self.text_path.is_file()
            and self.tokenizer_path.is_file()
        )

    def ensure_downloaded(self) -> None:
        """Download required SigLIP 2 ONNX files once into local AppData (offline afterward)."""
        if self.is_downloaded():
            return

        from huggingface_hub import hf_hub_download

        self._model_dir.mkdir(parents=True, exist_ok=True)
        for filename in (SIGLIP2_TOKENIZER_FILE, SIGLIP2_VISION_FILE, SIGLIP2_TEXT_FILE):
            target = self._model_dir / filename
            if target.is_file():
                continue
            hf_hub_download(
                repo_id=SIGLIP2_REPO_ID,
                filename=filename,
                local_dir=str(self._model_dir),
            )

    def set_max_cpu_threads(self, threads: int) -> None:
        """Update ONNX CPU thread limit dynamically when the user changes compute profile."""
        clamped = max(1, int(threads))
        with self._lock:
            if clamped != self._max_cpu_threads:
                self._max_cpu_threads = clamped
                self._vision_session = None
                self._text_session = None
                self._vision_provider_used = "unloaded"
                gc.collect()

    def _load_vision_session(self):  # type: ignore[no-untyped-def]
        if self._vision_session is not None:
            return self._vision_session

        self.ensure_downloaded()
        import onnxruntime as ort

        hw = detect_hardware()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self._max_cpu_threads
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        # Prefer GPU (CUDA / DirectML) with safe automatic CPU fallback if driver rejects FP16
        try:
            session = ort.InferenceSession(
                str(self.vision_path),
                sess_options=opts,
                providers=hw.preferred_vision_providers,
            )
        except Exception:
            session = ort.InferenceSession(
                str(self.vision_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )

        active = session.get_providers()
        self._vision_provider_used = active[0] if active else "CPUExecutionProvider"
        self._vision_session = session
        return session

    def _load_text_session(self):  # type: ignore[no-untyped-def]
        if self._text_session is not None and self._tokenizer is not None:
            return self._text_session, self._tokenizer

        self.ensure_downloaded()
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self._max_cpu_threads
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        # Keep INT8 text encoder on CPU so search uses 0 GPU VRAM and never stalls indexing
        opts.inter_op_num_threads = 1
        self._text_session = ort.InferenceSession(
            str(self.text_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        raw_tok = Tokenizer.from_file(str(self.tokenizer_path))
        # tokenizers >= 1.0 requires .compile() before calling .encode()
        self._tokenizer = raw_tok.compile() if hasattr(raw_tok, "compile") else raw_tok
        return self._text_session, self._tokenizer

    @staticmethod
    def _preprocess_image(image_path: Path, dtype: np.dtype) -> np.ndarray:
        with Image.open(image_path) as raw:
            rgb = ImageOps.exif_transpose(raw).convert("RGB")
            resized = rgb.resize(
                (SIGLIP2_IMAGE_SIZE, SIGLIP2_IMAGE_SIZE),
                Image.Resampling.BILINEAR,
            )
            arr = np.asarray(resized, dtype=np.float32)
        # SigLIP 2 normalization: rescale [0, 255] -> [-1, 1] via (x / 127.5) - 1.0
        arr = (arr / 127.5) - 1.0
        chw = np.transpose(arr, (2, 0, 1))
        return chw.astype(dtype, copy=False)

    @staticmethod
    def _pick_embedding_output(outputs: list[np.ndarray]) -> np.ndarray:
        # Prefer 2D pooled/projected embedding tensor (B, 768) over 3D sequence hidden state
        for out in outputs:
            arr = np.asarray(out, dtype=np.float32)
            if arr.ndim == 2 and arr.shape[-1] == SIGLIP2_EMBED_DIM:
                return arr
        # Fallback: mean pool if only 3D tensor returned
        first = np.asarray(outputs[0], dtype=np.float32)
        if first.ndim == 3:
            return first.mean(axis=1)
        return first

    @staticmethod
    def _l2_normalize(vectors: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(vectors, axis=-1, keepdims=True)
        norms = np.where(norms > 1e-12, norms, 1.0)
        return (vectors / norms).astype(np.float32)

    def embed_images(self, image_paths: list[Path]) -> list[np.ndarray]:
        """Embed a batch of image files into L2-normalized 768-dim SigLIP 2 vectors."""
        if not image_paths:
            return []

        with self._lock:
            session = self._load_vision_session()
            inp = session.get_inputs()[0]
            input_dtype = np.float16 if "float16" in inp.type else np.float32

            batch_tensors = [self._preprocess_image(p, np.dtype(input_dtype)) for p in image_paths]
            pixel_values = np.stack(batch_tensors, axis=0)
            outputs = session.run(None, {inp.name: pixel_values})
            embeds = self._l2_normalize(self._pick_embedding_output(outputs))
            return [embeds[i] for i in range(embeds.shape[0])]

    def _encode_single_prompt(
        self,
        session,  # type: ignore[no-untyped-def]
        tokenizer,  # type: ignore[no-untyped-def]
        text: str,
    ) -> np.ndarray:
        encoded = tokenizer.encode(text)
        ids = list(encoded.ids[:SIGLIP2_MAX_TEXT_TOKENS])
        # Ensure <eos> token is present when tokenizer didn't append it automatically
        if SIGLIP2_EOS_TOKEN_ID not in ids:
            if len(ids) >= SIGLIP2_MAX_TEXT_TOKENS:
                ids[-1] = SIGLIP2_EOS_TOKEN_ID
            else:
                ids.append(SIGLIP2_EOS_TOKEN_ID)
        if len(ids) < SIGLIP2_MAX_TEXT_TOKENS:
            ids.extend([SIGLIP2_PAD_TOKEN_ID] * (SIGLIP2_MAX_TEXT_TOKENS - len(ids)))

        input_ids = np.asarray([ids], dtype=np.int64)
        feed: dict[str, np.ndarray] = {}
        for inp in session.get_inputs():
            if "attention" in inp.name:
                mask = np.where(input_ids != SIGLIP2_PAD_TOKEN_ID, 1, 0).astype(np.int64)
                feed[inp.name] = mask
            else:
                feed[inp.name] = input_ids

        outputs = session.run(None, feed)
        embeds = self._l2_normalize(self._pick_embedding_output(outputs))
        return embeds[0]

    def embed_text(self, query: str) -> np.ndarray:
        """Embed a natural-language search query into an L2-normalized 768-dim SigLIP 2 vector."""
        cleaned = query.strip().lower()
        prompts = [cleaned]
        if cleaned and "photo of" not in cleaned and "picture of" not in cleaned:
            prompts.append(f"a photo of {cleaned}")

        with self._lock:
            session, tokenizer = self._load_text_session()
            vecs = [self._encode_single_prompt(session, tokenizer, p) for p in prompts]

        avg = np.mean(np.stack(vecs, axis=0), axis=0, keepdims=True)
        return self._l2_normalize(avg)[0]

    def unload_vision(self) -> None:
        """Release the GPU vision session immediately after indexing to free VRAM."""
        with self._lock:
            if self._vision_session is not None:
                self._vision_session = None
                self._vision_provider_used = "unloaded"
                gc.collect()

    def unload_all(self) -> None:
        with self._lock:
            self._vision_session = None
            self._text_session = None
            self._tokenizer = None
            self._vision_provider_used = "unloaded"
            gc.collect()
