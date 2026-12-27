"""Bentuk data utama (model) yang dipakai seluruh aplikasi.

Pydantic dipakai supaya data dari file/API otomatis dicek tipenya dan
dikonversi (misalnya angka dari JSON tetap menjadi ``int``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


def _now() -> datetime:
    """Waktu sekarang dalam UTC; dipakai sebagai nilai default timestamp."""
    return datetime.now(UTC)


class Rule(BaseModel):
    """Satu aturan: 'kalau gift X terkirim, jalankan command Y'."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    # Rule cukup cocok lewat salah satu: nama gift ATAU id gift.
    gift_name: str | None = None
    gift_id: int | None = None
    command: str
    multiplier: int = Field(default=1, ge=1)  # pengali {amount}
    cooldown_seconds: int = Field(default=0, ge=0)  # jeda minimal antar eksekusi
    enabled: bool = True
    min_quantity: int = Field(default=1, ge=1)  # minimal repeat_count gift
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @model_validator(mode="after")
    def validate_rule(self) -> Rule:
        """Validasi bahwa rule memiliki target gift dan command yang tidak kosong."""
        # Rapikan nama gift lebih dulu supaya spasi kosong tidak dianggap nama.
        if self.gift_name is not None:  
            self.gift_name = self.gift_name.strip() or None

        if self.gift_name is None and self.gift_id is None:
            raise ValueError("Rule harus memiliki gift_name atau gift_id")
        if not self.command.strip():
            raise ValueError("command tidak boleh kosong")
        return self


class GiftEvent(BaseModel):
    """Data satu gift yang diterima dari TikTok Live atau dari simulator."""

    gift_name: str
    gift_id: int | None = None
    diamond_count: int = 0
    repeat_count: int = 1
    username: str = "unknown"
    timestamp: datetime = Field(default_factory=_now)
    is_bot: bool = False


class CommandResult(BaseModel):
    """Hasil satu kali eksekusi command ke RCON."""

    # status: success | cooldown | no_rule | invalid_command | error | dry_run | dropped
    status: str
    command: str | None = None
    response: str | None = None
    rule_id: str | None = None
    error: str | None = None
    duration_ms: float = 0.0
    timestamp: datetime = Field(default_factory=_now)


class GiftProcessingResult(BaseModel):
    """Hasil pemrosesan satu event gift (bisa berisi beberapa command)."""

    event: GiftEvent
    results: list[CommandResult] = Field(default_factory=list)
    status: str = "no_rule"
