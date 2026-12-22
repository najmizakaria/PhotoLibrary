"""Structured rotating JSONL logging for the PhotoLibrary local engine."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path


class JsonLineFormatter(logging.Formatter):
    """Formats log records as compact single-line JSON entries."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(logs_dir: Path, level: int = logging.INFO) -> logging.Logger:
    """Attach a rotating JSONL file handler and clean stderr handler."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("photolibrary_engine")
    logger.setLevel(level)
    logger.propagate = False

    # Avoid duplicating handlers if called repeatedly (e.g., in tests)
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()

    file_handler = RotatingFileHandler(
        logs_dir / "engine.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(JsonLineFormatter())
    file_handler.setLevel(level)

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    stderr_handler.setLevel(level)

    logger.addHandler(file_handler)
    logger.addHandler(stderr_handler)
    return logger
