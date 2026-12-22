"""Windows DPAPI + AES-256-GCM encrypted local biometric embedding store."""

from __future__ import annotations

import ctypes
import io
import json
import secrets
import struct
import sys
import threading
from pathlib import Path

import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = b"PLBIO1"
_NONCE_LEN = 12
_KEY_LEN = 32
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_ulong),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    """Wrap key bytes with Windows DPAPI tied strictly to the current Windows user account."""
    if sys.platform != "win32":
        return plaintext
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    blob_in = _DataBlob(len(plaintext), buf)
    blob_out = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "PhotoLibrary Biometric Key",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptProtectData failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    """Unwrap key bytes previously protected with Windows DPAPI."""
    if sys.platform != "win32":
        return ciphertext
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    blob_in = _DataBlob(len(ciphertext), buf)
    blob_out = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptUnprotectData failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


class BiometricStore:
    """Encrypted local store for 512-dim face embeddings (DPAPI key + AES-256-GCM blob)."""

    def __init__(self, biometrics_dir: Path, *, dim: int = 512) -> None:
        self._dir = biometrics_dir
        self._dim = dim
        self._key_path = biometrics_dir / "face_key.dpapi"
        self._store_path = biometrics_dir / "face_store.enc"
        self._lock = threading.RLock()
        self._embeddings: dict[str, np.ndarray] = {}
        self._loaded = False

    @property
    def store_path(self) -> Path:
        return self._store_path

    @property
    def key_path(self) -> Path:
        return self._key_path

    @property
    def encryption_scheme(self) -> str:
        return "Windows DPAPI + AES-256-GCM" if sys.platform == "win32" else "AES-256-GCM"

    def _get_or_create_key(self) -> bytes:
        self._dir.mkdir(parents=True, exist_ok=True)
        if self._key_path.is_file():
            protected = self._key_path.read_bytes()
            key = _dpapi_unprotect(protected)
            if len(key) != _KEY_LEN:
                raise ValueError("Corrupted biometric key length.")
            return key

        raw_key = secrets.token_bytes(_KEY_LEN)
        protected = _dpapi_protect(raw_key)
        tmp = self._key_path.with_suffix(".dpapi.tmp")
        tmp.write_bytes(protected)
        tmp.replace(self._key_path)
        return raw_key

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self._store_path.is_file():
            self._embeddings = {}
            return

        blob = self._store_path.read_bytes()
        if len(blob) < len(_MAGIC) + _NONCE_LEN + 16 or not blob.startswith(_MAGIC):
            raise ValueError("Invalid biometric store file header.")

        nonce = blob[len(_MAGIC) : len(_MAGIC) + _NONCE_LEN]
        ciphertext = blob[len(_MAGIC) + _NONCE_LEN :]
        key = self._get_or_create_key()
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _MAGIC)

        stream = io.BytesIO(plaintext)
        header_len = struct.unpack(">I", stream.read(4))[0]
        header = json.loads(stream.read(header_len).decode("utf-8"))
        refs: list[str] = header["refs"]
        dim = int(header["dim"])
        raw_matrix = stream.read()
        if refs:
            matrix = np.frombuffer(raw_matrix, dtype=np.float16).reshape(len(refs), dim)
            self._embeddings = {
                ref: matrix[idx].astype(np.float32) for idx, ref in enumerate(refs)
            }
        else:
            self._embeddings = {}

    def _save_locked(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        key = self._get_or_create_key()
        refs = sorted(self._embeddings.keys())
        header_bytes = json.dumps({"refs": refs, "dim": self._dim}).encode("utf-8")

        buf = io.BytesIO()
        buf.write(struct.pack(">I", len(header_bytes)))
        buf.write(header_bytes)
        if refs:
            mat = np.stack(
                [self._embeddings[r].astype(np.float16) for r in refs],
                axis=0,
            )
            buf.write(mat.tobytes())

        nonce = secrets.token_bytes(_NONCE_LEN)
        ciphertext = AESGCM(key).encrypt(nonce, buf.getvalue(), _MAGIC)
        tmp = self._store_path.with_suffix(".enc.tmp")
        tmp.write_bytes(_MAGIC + nonce + ciphertext)
        tmp.replace(self._store_path)

    def count(self) -> int:
        with self._lock:
            self._ensure_loaded()
            return len(self._embeddings)

    def put_many(self, items: dict[str, np.ndarray]) -> None:
        if not items:
            return
        with self._lock:
            self._ensure_loaded()
            for ref, vec in items.items():
                arr = np.asarray(vec, dtype=np.float32).reshape(-1)
                if arr.shape[0] != self._dim:
                    raise ValueError(f"Expected {self._dim}-dim face vector, got {arr.shape[0]}")
                norm = float(np.linalg.norm(arr))
                if norm > 0:
                    arr = arr / norm
                self._embeddings[ref] = arr
            self._save_locked()

    def get_all(self) -> dict[str, np.ndarray]:
        with self._lock:
            self._ensure_loaded()
            return {ref: vec.copy() for ref, vec in self._embeddings.items()}

    def get(self, ref: str) -> np.ndarray | None:
        with self._lock:
            self._ensure_loaded()
            vec = self._embeddings.get(ref)
            return vec.copy() if vec is not None else None

    def remove_many(self, refs: list[str]) -> int:
        if not refs:
            return 0
        with self._lock:
            self._ensure_loaded()
            removed = 0
            for ref in refs:
                if ref in self._embeddings:
                    del self._embeddings[ref]
                    removed += 1
            if removed:
                self._save_locked()
            return removed

    def purge(self) -> None:
        """Permanently delete encrypted biometric embeddings and DPAPI key file."""
        with self._lock:
            self._embeddings.clear()
            self._loaded = True
            for path in (self._store_path, self._key_path):
                if path.exists():
                    path.unlink(missing_ok=True)
