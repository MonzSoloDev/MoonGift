"""Pengaturan log: log aplikasi dan log audit dalam format JSON.

Log ditulis sebagai satu baris JSON per kejadian supaya mudah dicari
(grep/jq) dan mudah dibaca mesin. File log diputar otomatis (rotasi) agar
tidak memenuhi disk.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path


class JsonFormatter(logging.Formatter):
    """Ubah satu record log Python menjadi satu baris JSON."""

    def format(self, record: logging.LogRecord) -> str:
        """Format ``LogRecord`` menjadi string JSON satu baris."""
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Field tambahan (gift, username, command, dll) digabung ke JSON.
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(log_dir: str | Path, level: str = "INFO") -> logging.Logger:
    """Siapkan logger ``moon_gift`` dan ``moon_gift.audit``.

    Dipanggil sekali saat aplikasi mulai. Kalau logger sudah punya handler,
    pemanggilan berikutnya tidak menambah handler dobel.
    """
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("moon_gift")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False  # jangan diteruskan ke logging bawaan Python
    if logger.handlers:
        return logger

    formatter = JsonFormatter()

    # 1) Tampilkan log ke terminal.
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    # 2) Log aplikasi: maksimal 5 MB per file, simpan 5 file lama.
    file_handler = RotatingFileHandler(
        log_dir / "moon_gift.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="UTF-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # 3) Log audit terpisah untuk jejak command yang dikirim.
    audit_handler = RotatingFileHandler(
        log_dir / "audit.log", maxBytes=5 * 1024 * 1024, backupCount=10, encoding="UTF-8"
    )
    audit_handler.setFormatter(formatter)
    audit_logger = logging.getLogger("moon_gift.audit")
    audit_logger.setLevel(logging.INFO)
    audit_logger.propagate = False
    if not audit_logger.handlers:
        audit_logger.addHandler(audit_handler)
    return logger


def log_event(logger: logging.Logger, message: str, /, level: int = logging.INFO, **fields) -> None:
    """Catat satu kejadian beserta field tambahan (gift, user, status, dll)."""
    logger.log(level, message, extra={"extra_fields": fields})
