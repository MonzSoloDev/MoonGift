"""Soundboard: daftar efek suara yang bisa diputar manual atau lewat gift.

Entri disimpan di ``data/soundboard.json`` dengan atomic write, sama seperti
rules. Sebuah entri bisa berupa:
- **sound Minecraft** (``sound``) yang dikirim lewat ``playsound`` RCON; atau
- **file audio unggahan** (``file``, mis. ``soundboard.mp3``) yang disimpan di
  folder media dan diputar di browser/Web UI lewat event ``soundboard_played``.

Entri bisa diikat ke nama gift (``gift_name``); kalau gift itu masuk, engine
otomatis menjalankan sound/event-nya.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from commands import validate_command
from errors import (
    CommandError,
    MediaError,
    NotFoundError,
    RuleError,
    StorageError,
)
from logging_setup import log_event
from media import (
    delete_audio,
    save_audio,
    soundboard_audio_url,
    validate_stored_name,
)
from music_changer import PLAYER_RE, normalize_sound
from storage import atomic_write_json, backup_corrupt_file, read_json


class SoundEntry(BaseModel):
    """Satu tombol soundboard: sound Minecraft ATAU file audio, plus pemicu gift."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str
    sound: str | None = None
    file: str | None = None
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    pitch: float = Field(default=1.0, ge=0.5, le=2.0)
    gift_name: str | None = None
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        """Rapikan spasi dan validasi panjang nama soundboard."""
        value = " ".join(str(value).split())
        if not value: raise ValueError("Nama soundboard tidak boleh kosong")
        if len(value) > 60: raise ValueError("Nama soundboard maksimal 60 karakter")
        return value

    @field_validator("sound")
    @classmethod
    def clean_sound(cls, value: str | None) -> str | None:
        """Normalkan nama sound Minecraft jika diisi."""
        if value is None or not str(value).strip(): return None
        try: return normalize_sound(value)
        except CommandError as exc: raise ValueError(str(exc)) from exc

    @field_validator("file")
    @classmethod
    def clean_file(cls, value: str | None) -> str | None:
        """Validasi nama file audio yang tersimpan jika diisi."""
        if value is None or not str(value).strip(): return None
        try: return validate_stored_name(value)
        except MediaError as exc: raise ValueError(str(exc)) from exc

    @field_validator("gift_name")
    @classmethod
    def clean_gift(cls, value: str | None) -> str | None:
        """Rapikan nama gift pemicu atau kembalikan ``None`` jika kosong."""
        if value is None: return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def check_source(self) -> SoundEntry:
        """Pastikan entri hanya memiliki satu sumber: sound Minecraft atau file audio."""
        if bool(self.sound) == bool(self.file):
            raise ValueError("Soundboard harus punya salah satu: sound Minecraft atau file audio")
        return self


def _validation_detail(exc: ValidationError) -> list[dict]:
    """Ubah error Pydantic jadi list JSON-aman."""
    return json.loads(exc.json(include_url=False))


def build_sound_command(
    sound: str, *, player: str = "@p", volume: float = 1.0, pitch: float = 1.0
) -> str:
    """Command ``playsound`` aman untuk satu entri soundboard."""
    if not sound: raise CommandError("Sound soundboard kosong")
    player = str(player or "").strip()
    if not PLAYER_RE.match(player): raise CommandError(f"Target pemain tidak valid: {player!r}")
    command = f"playsound {normalize_sound(sound)} master {player} {float(volume):g} {float(pitch):g}"
    return validate_command(command)


def play_entry(rcon, entry: SoundEntry, player: str = "@p", logger=None) -> dict:
    """Kirim command soundboard sound ke RCON (blocking; panggil lewat thread)."""
    if entry.file:
        raise RuleError("Soundboard file audio diputar lewat browser, bukan RCON")
    command = build_sound_command(str(entry.sound), player=player, volume=entry.volume, pitch=entry.pitch)
    response = rcon.command(command)
    if logger: log_event(logger, "soundboard played", sound=entry.sound, name=entry.name, command=command)
    return {
        "id": entry.id,
        "name": entry.name,
        "sound": entry.sound,
        "command": command,
        "response": response,
        "status": "dry_run" if getattr(rcon, "dry_run", False) else "success",
    }


def file_play_event(entry: SoundEntry, *, source: str = "manual") -> dict:
    """Data event ``soundboard_played`` agar browser memutar file audio soundboard."""
    return {
        "play_id": uuid4().hex,
        "id": entry.id,
        "name": entry.name,
        "file": entry.file,
        "audio_url": soundboard_audio_url(entry.id),
        "volume": entry.volume,
        "pitch": entry.pitch,
        "source": source,
        "status": "browser",
    }


class SoundboardStore:
    """Baca/tulis entri soundboard dengan lock, validasi, dan folder media audio."""

    def __init__(self, path: str | Path, *, media_dir: str | Path | None = None):
        """Inisialisasi store soundboard dengan path JSON dan folder media audio."""
        self.path = Path(path)
        self.media_dir = Path(media_dir) if media_dir is not None else self.path.parent / "soundboard"
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[SoundEntry]:
        """Baca daftar entri soundboard dari JSON tanpa lock; backup jika rusak."""
        if not self.path.exists(): return []
        try:
            raw = read_json(self.path, default=[])
        except StorageError:
            backup_corrupt_file(self.path)
            return []
        if not isinstance(raw, list):
            backup_corrupt_file(self.path)
            return []
        entries: list[SoundEntry] = []
        for item in raw:
            try: entries.append(SoundEntry.model_validate(item))
            except ValidationError: continue  # lewati entri lama yang tidak valid
        return entries

    def _save_unlocked(self, entries: list[SoundEntry]) -> None:
        """Tulis daftar entri soundboard ke file JSON secara atomik tanpa lock."""
        try:
            atomic_write_json(self.path, [entry.model_dump(mode="json") for entry in entries])
        except StorageError as exc:
            raise RuleError(f"Gagal menyimpan soundboard: {exc}") from exc

    def list(self) -> list[SoundEntry]:
        """Kembalikan seluruh entri soundboard yang tersimpan."""
        with self._lock: return self._load_unlocked()

    def get(self, entry_id: str) -> SoundEntry:
        """Ambil satu entri soundboard berdasarkan ``entry_id`` atau lempar ``NotFoundError``."""
        for entry in self.list():
            if entry.id == entry_id: return entry
        raise NotFoundError(f"Soundboard {entry_id} tidak ditemukan")

    def create(self, entry: SoundEntry) -> SoundEntry:
        """Tambah entri sound Minecraft (validasi command dulu sebelum simpan)."""
        if entry.file: raise RuleError("Gunakan create_file untuk soundboard file audio")
        build_sound_command(str(entry.sound), volume=entry.volume, pitch=entry.pitch)
        with self._lock:
            entries = self._load_unlocked()
            entries.append(entry)
            self._save_unlocked(entries)
        return entry

    def create_file(
        self,
        *,
        name: str,
        filename: str,
        fileobj: BinaryIO,
        volume: float = 1.0,
        pitch: float = 1.0,
        gift_name: str | None = None,
        enabled: bool = True,
    ) -> SoundEntry:
        """Buat entri soundboard baru dari file audio unggahan pengguna."""
        entry_id = str(uuid4())
        stored = save_audio(self.media_dir, "sound", filename, fileobj)
        try:
            entry = SoundEntry(
                id=entry_id,
                name=name,
                file=stored,
                volume=volume,
                pitch=pitch,
                gift_name=gift_name,
                enabled=enabled,
            )
        except ValidationError as exc:
            delete_audio(self.media_dir, stored)
            raise RuleError("Soundboard tidak valid", detail=_validation_detail(exc)) from exc
        with self._lock:
            entries = self._load_unlocked()
            entries.append(entry)
            try:
                self._save_unlocked(entries)
            except Exception:
                delete_audio(self.media_dir, stored)
                raise
        return entry

    def replace_audio(self, entry_id: str, filename: str, fileobj: BinaryIO) -> SoundEntry:
        """Ganti file audio entri soundboard (sound Minecraft dikosongkan)."""
        with self._lock:
            entries = self._load_unlocked()
            for idx, entry in enumerate(entries):
                if entry.id != entry_id: continue
                new_file = save_audio(self.media_dir, "sound", filename, fileobj)
                data = entry.model_dump(mode="json")
                data.update({"sound": None, "file": new_file})
                try:
                    updated = SoundEntry.model_validate(data)
                except ValidationError as exc:
                    delete_audio(self.media_dir, new_file)
                    raise RuleError("Soundboard tidak valid", detail=_validation_detail(exc)) from exc
                entries[idx] = updated
                try:
                    self._save_unlocked(entries)
                except Exception:
                    delete_audio(self.media_dir, new_file)
                    raise
                delete_audio(self.media_dir, entry.file)
                return updated
        raise NotFoundError(f"Soundboard {entry_id} tidak ditemukan")

    def update(self, entry_id: str, patch: dict) -> SoundEntry:
        """Perbarui sebagian field entri soundboard berdasarkan ``entry_id``."""
        if not isinstance(patch, dict): raise RuleError("Update soundboard harus berupa object")
        with self._lock:
            entries = self._load_unlocked()
            for idx, entry in enumerate(entries):
                if entry.id != entry_id: continue
                if "file" in patch:
                    raise RuleError("File audio soundboard hanya bisa diganti lewat unggahan")
                if entry.file and patch.get("sound"):
                    raise RuleError("Soundboard file tidak bisa diubah ke sound; unggah file baru atau hapus entri")
                data = entry.model_dump(mode="json")
                data.update(patch)
                data["id"] = entry.id  # id tidak boleh diubah lewat patch
                try: updated = SoundEntry.model_validate(data)
                except ValidationError as exc: raise RuleError("Soundboard tidak valid", detail=_validation_detail(exc)) from exc
                if updated.sound:
                    build_sound_command(updated.sound, volume=updated.volume, pitch=updated.pitch)
                entries[idx] = updated
                self._save_unlocked(entries)
                return updated
        raise NotFoundError(f"Soundboard {entry_id} tidak ditemukan")

    def delete(self, entry_id: str) -> None:
        """Hapus entri soundboard dan file audio terkait berdasarkan ``entry_id``."""
        with self._lock:
            entries = self._load_unlocked()
            removed = [entry for entry in entries if entry.id == entry_id]
            remaining = [entry for entry in entries if entry.id != entry_id]
            if len(remaining) == len(entries): raise NotFoundError(f"Soundboard {entry_id} tidak ditemukan")
            self._save_unlocked(remaining)
            for entry in removed: delete_audio(self.media_dir, entry.file)

    def toggle(self, entry_id: str) -> SoundEntry:
        """Balikkan status aktif/nonaktif entri soundboard berdasarkan ``entry_id``."""
        with self._lock:
            entry = self.get(entry_id)
            return self.update(entry_id, {"enabled": not entry.enabled})

    def audio_path(self, entry_id: str) -> Path:
        """Path file audio entri soundboard; 404 (NotFoundError) bila tidak ada."""
        try: entry = self.get(entry_id)
        except NotFoundError as exc: raise NotFoundError(f"Soundboard {entry_id} tidak ditemukan") from exc
        if not entry.file: raise NotFoundError(f"Soundboard {entry.id!r} tidak punya file audio")
        try: path = (self.media_dir / validate_stored_name(entry.file)).resolve()
        except MediaError as exc: raise NotFoundError(str(exc)) from exc
        if not path.is_file() or path.parent != self.media_dir.resolve():
            raise NotFoundError(f"File audio soundboard {entry.id!r} tidak ada di disk")
        return path

    def commands_for(self, gift_name: str, player: str = "@p") -> list[str]:
        """Command ``playsound`` dari entri sound aktif yang terikat ke gift ini."""
        target = gift_name.strip().lower()
        if not target: return []
        commands: list[str] = []
        for entry in self.list():
            if not entry.enabled or not entry.gift_name or entry.file: continue
            if entry.gift_name.lower() != target: continue
            commands.append(
                build_sound_command(str(entry.sound), player=player, volume=entry.volume, pitch=entry.pitch)
            )
        return commands

    def files_for(self, gift_name: str) -> list[SoundEntry]:
        """Entri soundboard file aktif yang terikat ke gift ini (untuk browser)."""
        target = str(gift_name or "").strip().lower()
        if not target: return []
        return [
            entry
            for entry in self.list()
            if entry.enabled and entry.file and entry.gift_name and entry.gift_name.lower() == target
        ]
