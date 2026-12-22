"""ONNX Runtime execution provider detection and Windows battery power monitoring."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class HardwareCapabilities:
    available_providers: list[str]
    preferred_vision_providers: list[str]
    accelerator_label: str
    gpu_accelerated: bool


def detect_hardware() -> HardwareCapabilities:
    """Detect ONNX Runtime providers (CUDA -> DirectML GPU -> CPU fallback)."""
    try:
        import onnxruntime as ort

        available = list(ort.get_available_providers())
    except Exception:
        return HardwareCapabilities(
            available_providers=[],
            preferred_vision_providers=["CPUExecutionProvider"],
            accelerator_label="CPU (ONNX Runtime unavailable)",
            gpu_accelerated=False,
        )

    preferred: list[str] = []
    if "CUDAExecutionProvider" in available:
        preferred.append("CUDAExecutionProvider")
    if "DmlExecutionProvider" in available:
        preferred.append("DmlExecutionProvider")
    if "CPUExecutionProvider" in available or not preferred:
        preferred.append("CPUExecutionProvider")

    if "CUDAExecutionProvider" in preferred:
        label = "NVIDIA CUDA GPU (ONNX Runtime)"
        gpu = True
    elif "DmlExecutionProvider" in preferred:
        label = "Windows DirectML GPU (ONNX Runtime)"
        gpu = True
    else:
        label = "CPU (ONNX Runtime)"
        gpu = False

    return HardwareCapabilities(
        available_providers=available,
        preferred_vision_providers=preferred,
        accelerator_label=label,
        gpu_accelerated=gpu,
    )


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def set_background_thread_priority() -> None:
    """Lower the current worker thread priority on Windows so the PC stays responsive."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        thread_handle = kernel32.GetCurrentThread()
        # THREAD_PRIORITY_BELOW_NORMAL = -1
        kernel32.SetThreadPriority(thread_handle, -1)
    except Exception:
        pass


def is_running_on_battery() -> bool:
    """Return True on Windows laptops when running unplugged on battery power."""
    if sys.platform != "win32":
        return False
    try:
        status = _SystemPowerStatus()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))  # type: ignore[attr-defined]
        if not ok:
            return False
        # ACLineStatus: 0 = Offline (battery), 1 = Online (AC power), 255 = Unknown
        return int(status.ACLineStatus) == 0
    except Exception:
        return False
