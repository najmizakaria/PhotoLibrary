"""Local AI runtime, ONNX SigLIP 2 embeddings, USearch vector store, RapidOCR, & hybrid search."""

from .runtime import HardwareCapabilities, detect_hardware, is_running_on_battery

__all__ = [
    "HardwareCapabilities",
    "detect_hardware",
    "is_running_on_battery",
]
