"""Pengganti musik latar Minecraft lewat command RCON + CRUD trek musik.

Daftar trek disimpan di ``data/music.json`` (atomic write, sama seperti
rules/soundboard). Sebuah trek bisa berupa:
- **sound Minecraft** (vanilla atau resource pack custom, mis. ``music.game``
  atau ``mypack:lagu_saya``) yang diputar lewat ``playsound`` RCON; atau
- **file audio unggahan pengguna** (``.mp3``/``.wav``/``.ogg``/...) yang
  disimpan di folder media dan diputar di browser/Web UI (tanpa RCON).

Untuk menghentikan musik sound dipakai ``stopsound music``; musik file cukup
dihentikan di pemutar browser lewat event ``music_changed``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from pydantic import BaseModel, ValidationError, field_validator, model_validator

from commands import validate_command
from errors import (
    CommandError,
    MediaError,
    MusicError,
    NotFoundError,
    StorageError,
)
from logging_setup import log_event
from media import (
    delete_audio,
    music_audio_url,
    save_audio,
    validate_stored_name,
)
from storage import atomic_write_json, backup_corrupt_file, read_json

SOUND_RE = re.compile(r"^[a-z0-9_.-]+(?::[a-z0-9_./-]+)?$")
PLAYER_RE = re.compile(r"^(?:@[aeprs](?:\[[^\]\n]{0,80}\])?|[A-Za-z0-9_]{1,16})$")
TRACK_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

# Trek bawaan; dipakai untuk mengisi data/music.json saat pertama kali dibuat.
TRACKS = (
    {"id": "calm", "label": "Calm", "sound": "minecraft:music.game", "description": "Musik santai overworld"},
    {"id": "nether", "label": "Nether", "sound": "minecraft:music.nether.crimson_forest", "description": "Suasana Crimson Forest"},
    {"id": "end", "label": "The End", "sound": "minecraft:music.end", "description": "Musik dimensi End"},
    {"id": "credits", "label": "Credits", "sound": "minecraft:music.credits", "description": "Musik penutup"},
    {"id": "pigstep", "label": "Pigstep", "sound": "minecraft:music_disc.pigstep", "description": "Disc klasik Pigstep"},
)


def normalize_sound(value: str) -> str:
    """Rapikan id sound; tanpa namespace dianggap ``minecraft:``."""
    sound = str(value or "").strip().lower()
    if ":" not in sound: sound = f"minecraft:{sound}"
    if not SOUND_RE.match(sound): raise CommandError(f"Sound tidak valid: {value!r}")
    return sound


def _check_player(player: str) -> str:
    """Validasi format target pemain Minecraft."""
    player = str(player or "").strip()
    if not PLAYER_RE.match(player): raise CommandError(f"Target pemain tidak valid: {player!r}")
    return player


def build_play_command(sound: str, player: str = "@a") -> str:
    """Susun command ``playsound`` yang aman (musik untuk semua/satu target)."""
    return validate_command(f"playsound {normalize_sound(sound)} master {_check_player(player)}")


def build_stop_command(player: str = "@a") -> str:
    """Command menghentikan musik pada target tertentu."""
    return validate_command(f"stopsound {_check_player(player)} music")


def _validation_detail(exc: ValidationError) -> list[dict]:
    """Ubah error Pydantic jadi list JSON-aman (tanpa objek ValueError)."""
    return json.loads(exc.json(include_url=False))


def slugify_track(label: str) -> str:
    """Buat id trek dari label (huruf kecil, angka, underscore)."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(label or "").strip().lower()).strip("_")
    if slug and not slug[0].isalpha(): slug = f"track_{slug}"
    return slug[:32].rstrip("_")


class MusicTrack(BaseModel):
    """Satu trek musik: punya ``sound`` Minecraft ATAU ``file`` audio unggahan."""

    id: str
    label: str
    sound: str | None = None
    file: str | None = None
    description: str = ""
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def clean_id(cls, value: str) -> str:
        """Normalkan dan validasi format id trek musik."""
        value = str(value or "").strip().lower()
        if not TRACK_ID_RE.match(value): raise ValueError("id trek tidak valid (huruf kecil/angka/underscore)")
        return value

    @field_validator("label")
    @classmethod
    def clean_label(cls, value: str) -> str:
        """Rapikan spasi dan validasi panjang nama trek."""
        value = " ".join(str(value or "").split())
        if not value: raise ValueError("Nama trek tidak boleh kosong")
        if len(value) > 60: raise ValueError("Nama trek maksimal 60 karakter")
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

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        """Rapikan spasi dan batasi panjang deskripsi trek."""
        return " ".join(str(value or "").split())[:200]

    @model_validator(mode="after")
    def check_source(self) -> MusicTrack:
        """Pastikan trek hanya memiliki satu sumber: sound Minecraft atau file audio."""
        if bool(self.sound) == bool(self.file):
            raise ValueError("Trek harus punya salah satu: sound Minecraft atau file audio")
        return self


class MusicStore:
    """CRUD trek musik di ``data/music.json`` + folder media file unggahan."""

    def __init__(self, path: str | Path, *, media_dir: str | Path | None = None):
        """Inisialisasi store musik dengan path JSON dan folder media audio."""
        self.path = Path(path)
        self.media_dir = Path(media_dir) if media_dir is not None else self.path.parent / "music"
        self._lock = threading.RLock()

    def _defaults(self) -> list[MusicTrack]:
        """Bangun daftar trek musik bawaan dalam bentuk model ``MusicTrack``."""
        return [MusicTrack.model_validate(track) for track in TRACKS]

    def _load_unlocked(self) -> list[MusicTrack]:
        """Baca daftar trek musik dari JSON tanpa lock; inisialisasi atau backup jika perlu."""
        if not self.path.exists():
            tracks = self._defaults()
            self._save_unlocked(tracks)
            return tracks
        try:
            raw = read_json(self.path, default=[])
        except StorageError:
            backup_corrupt_file(self.path)
            return []
        if not isinstance(raw, list):
            backup_corrupt_file(self.path)
            return []
        tracks: list[MusicTrack] = []
        for item in raw:
            try: tracks.append(MusicTrack.model_validate(item))
            except ValidationError: continue  # lewati entri lama yang tidak valid
        return tracks

    def _save_unlocked(self, tracks: list[MusicTrack]) -> None:
        """Tulis daftar trek musik ke file JSON secara atomik tanpa lock."""
        try:
            atomic_write_json(self.path, [track.model_dump(mode="json") for track in tracks])
        except StorageError as exc:
            raise MusicError(f"Gagal menyimpan daftar trek: {exc}") from exc

    def list(self) -> list[MusicTrack]:
        """Kembalikan seluruh trek musik yang tersimpan."""
        with self._lock: return self._load_unlocked()

    def get(self, track_id: str) -> MusicTrack:
        """Ambil satu trek musik berdasarkan ``track_id`` atau lempar ``MusicError``."""
        key = str(track_id or "").strip().lower()
        for track in self.list():
            if track.id == key: return track
        raise MusicError(f"Trek musik {track_id!r} tidak ditemukan")

    def create(
        self,
        *,
        label: str,
        sound: str | None = None,
        description: str = "",
        track_id: str | None = None,
        enabled: bool = True,
        audio: tuple[str, BinaryIO] | None = None,
    ) -> MusicTrack:
        """Tambah trek baru (sound atau file audio); id otomatis dari label bila kosong."""
        with self._lock:
            tracks = self._load_unlocked()
            slug = str(track_id).strip().lower() if track_id else slugify_track(label)
            if not slug: raise MusicError("Nama trek tidak bisa dijadikan id")
            if any(track.id == slug for track in tracks):
                raise MusicError(f"Trek dengan id {slug!r} sudah ada")
            stored_file: str | None = None
            if audio is not None:
                filename, fileobj = audio
                stored_file = save_audio(self.media_dir, slug, filename, fileobj)
                sound = None
            try:
                track = MusicTrack(
                    id=slug,
                    label=label,
                    sound=sound,
                    file=stored_file,
                    description=description,
                    enabled=enabled,
                )
            except ValidationError as exc:
                delete_audio(self.media_dir, stored_file)
                raise MusicError("Trek musik tidak valid", detail=_validation_detail(exc)) from exc
            except Exception:
                delete_audio(self.media_dir, stored_file)
                raise
            tracks.append(track)
            try:
                self._save_unlocked(tracks)
            except Exception:
                delete_audio(self.media_dir, stored_file)
                raise
            return track

    def replace_audio(self, track_id: str, filename: str, fileobj: BinaryIO) -> MusicTrack:
        """Ganti file audio sebuah trek (trek jadi bertipe file, sound dikosongkan)."""
        with self._lock:
            tracks = self._load_unlocked()
            key = str(track_id or "").strip().lower()
            for idx, track in enumerate(tracks):
                if track.id != key: continue
                new_file = save_audio(self.media_dir, track.id, filename, fileobj)
                data = track.model_dump(mode="json")
                data.update({"sound": None, "file": new_file})
                try:
                    updated = MusicTrack.model_validate(data)
                except ValidationError as exc:
                    delete_audio(self.media_dir, new_file)
                    raise MusicError("Trek musik tidak valid", detail=_validation_detail(exc)) from exc
                tracks[idx] = updated
                try:
                    self._save_unlocked(tracks)
                except Exception:
                    delete_audio(self.media_dir, new_file)
                    raise
                delete_audio(self.media_dir, track.file)
                return updated
            raise MusicError(f"Trek musik {track_id!r} tidak ditemukan")

    def update(self, track_id: str, patch: dict) -> MusicTrack:
        """Perbarui sebagian field trek musik berdasarkan ``track_id``."""
        if not isinstance(patch, dict): raise MusicError("Update trek harus berupa object")
        with self._lock:
            tracks = self._load_unlocked()
            for idx, track in enumerate(tracks):
                if track.id != str(track_id).strip().lower(): continue
                if "file" in patch:
                    raise MusicError("File audio hanya bisa diganti lewat unggahan")
                if track.file and patch.get("sound"):
                    raise MusicError("Trek file tidak bisa diubah ke sound; unggah file baru atau hapus trek")
                data = track.model_dump(mode="json")
                data.update(patch)
                data["id"] = track.id  # id tidak boleh diubah lewat patch
                try: updated = MusicTrack.model_validate(data)
                except ValidationError as exc:
                    raise MusicError("Trek musik tidak valid", detail=_validation_detail(exc)) from exc
                tracks[idx] = updated
                self._save_unlocked(tracks)
                return updated
        raise MusicError(f"Trek musik {track_id!r} tidak ditemukan")

    def delete(self, track_id: str) -> None:
        """Hapus trek musik dan file audio terkait berdasarkan ``track_id``."""
        key = str(track_id or "").strip().lower()
        with self._lock:
            tracks = self._load_unlocked()
            removed = [track for track in tracks if track.id == key]
            remaining = [track for track in tracks if track.id != key]
            if len(remaining) == len(tracks): raise MusicError(f"Trek musik {track_id!r} tidak ditemukan")
            self._save_unlocked(remaining)
            for track in removed: delete_audio(self.media_dir, track.file)

    def toggle(self, track_id: str) -> MusicTrack:
        """Balikkan status aktif/nonaktif trek musik berdasarkan ``track_id``."""
        with self._lock:
            track = self.get(track_id)
            return self.update(track_id, {"enabled": not track.enabled})

    def reset(self) -> list[MusicTrack]:
        """Kembalikan daftar trek ke bawaan dan hapus file audio lama."""
        with self._lock:
            old_files = [track.file for track in self._load_unlocked() if track.file]
            tracks = self._defaults()
            self._save_unlocked(tracks)
            for name in old_files: delete_audio(self.media_dir, name)
            return tracks

    def audio_path(self, track_id: str) -> Path:
        """Path file audio trek; 404 (NotFoundError) bila tidak ada."""
        key = str(track_id or "").strip().lower()
        try: track = self.get(key)
        except MusicError as exc: raise NotFoundError(f"Trek musik {track_id!r} tidak ditemukan") from exc
        if not track.file: raise NotFoundError(f"Trek musik {track.id!r} tidak punya file audio")
        try: path = (self.media_dir / validate_stored_name(track.file)).resolve()
        except MediaError as exc: raise NotFoundError(str(exc)) from exc
        if not path.is_file() or path.parent != self.media_dir.resolve():
            raise NotFoundError(f"File audio trek {track.id!r} tidak ada di disk")
        return path


class MusicChanger:
    """Daftar trek musik (dari MusicStore) dan eksekusi play/stop."""

    def __init__(self, rcon, *, store: MusicStore | None = None, bus=None, logger: logging.Logger | None = None):
        """Inisialisasi pengubah musik dengan klien RCON, store, bus, dan logger."""
        self.rcon = rcon
        self.store = store
        self.bus = bus
        self.logger = logger
        self.current: str | None = None
        self._lock = threading.Lock()

    def list_tracks(self) -> list[dict]:
        """Kembalikan daftar trek musik dari store atau daftar bawaan."""
        if self.store is not None: return [track.model_dump(mode="json") for track in self.store.list()]
        return [dict(track, enabled=True) for track in TRACKS]

    def _find(self, key: str) -> MusicTrack | None:
        """Cari trek musik di store berdasarkan ``key``; kembalikan ``None`` jika tidak ada."""
        if self.store is None: return None
        try: return self.store.get(key)
        except MusicError: return None

    def forget(self, track_id: str) -> None:
        """Lupakan trek aktif kalau trek itu dihapus/dinonaktifkan."""
        with self._lock:
            if self.current == track_id: self.current = None

    def _publish(self, action: str, **data) -> None:
        """Terbitkan event perubahan musik ke event bus jika tersedia."""
        if self.bus is not None: self.bus.publish("music_changed", {"action": action, **data})

    def _play_file(self, track: MusicTrack) -> dict:
        """Trek file diputar di browser/Web UI (tanpa RCON)."""
        play_id = uuid4().hex
        url = music_audio_url(track.id)
        with self._lock: self.current = track.id
        if self.logger:
            log_event(self.logger, "music file played", track=track.id, file=track.file, url=url)
        self._publish("play", track=track.id, file=track.file, audio_url=url, play_id=play_id)
        return {
            "track": track.id,
            "file": track.file,
            "audio_url": url,
            "play_id": play_id,
            "status": "browser",
        }

    def play(self, track: str, player: str = "@a") -> dict:
        """Putar trek: sound lewat RCON, atau file audio lewat browser."""
        key = str(track or "").strip().lower()
        found = self._find(key)
        if found is None and self.store is not None:
            # Cari juga berdasarkan nama sound persis (mis. "minecraft:music.game").
            try: normalized = normalize_sound(track)
            except CommandError: normalized = None
            if normalized is not None:
                for item in self.store.list():
                    if item.sound == normalized: found = item; break
        if found is not None:
            if not found.enabled: raise MusicError(f"Trek musik {found.id!r} sedang dinonaktifkan")
            if found.file: return self._play_file(found)
            key, sound = found.id, str(found.sound)
        else:
            sound, key = normalize_sound(track), None
        command = build_play_command(sound, player)
        response = self.rcon.command(command)
        with self._lock: self.current = key or sound
        if self.logger: log_event(self.logger, "music changed", track=key, sound=sound, command=command)
        self._publish("play", track=key or sound, sound=sound, command=command)
        return {
            "track": key or sound,
            "sound": sound,
            "command": command,
            "response": response,
            "status": "dry_run" if getattr(self.rcon, "dry_run", False) else "success",
        }

    def stop(self, player: str = "@a") -> dict:
        """Hentikan musik yang sedang berjalan (file atau sound)."""
        with self._lock: current = self.current
        current_track = self._find(current) if current else None
        if current_track is not None and current_track.file:
            with self._lock: self.current = None
            if self.logger: log_event(self.logger, "music file stopped", track=current_track.id)
            self._publish("stop", track=current_track.id)
            return {"track": current_track.id, "status": "browser"}
        command = build_stop_command(player)
        response = self.rcon.command(command)
        with self._lock: self.current = None
        if self.logger: log_event(self.logger, "music stopped", command=command)
        self._publish("stop", command=command)
        return {
            "command": command,
            "response": response,
            "status": "dry_run" if getattr(self.rcon, "dry_run", False) else "success",
        }
