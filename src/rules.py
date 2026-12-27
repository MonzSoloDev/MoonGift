"""Aturan gift -> command: penyimpanan, pencocokan, cooldown, rate limit."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from pydantic import ValidationError

from commands import render_template, validate_command
from errors import CommandError, NotFoundError, RuleError, StorageError
from models import GiftEvent, Rule
from storage import atomic_write_json, backup_corrupt_file, read_json


class TokenBucket:
    """Pembatas kecepatan sederhana (token bucket).

    Analogi: ember berisi token. Setiap command mengambil 1 token. Token
    diisi ulang terus-menerus sebanyak ``rate_per_second`` per detik sampai
    kapasitas ``burst``. Kalau token habis, command ditolak dulu.
    """

    def __init__(self, rate_per_second: float, burst: float | None = None, clock=time.monotonic):
        """Inisialisasi token bucket dengan laju pengisian dan kapasitas burst."""
        self.rate = float(rate_per_second)
        self.capacity = float(burst if burst is not None else max(1.0, rate_per_second))
        self.tokens = self.capacity
        self.clock = clock
        self._last = clock()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        """Ambil 1 token jika tersedia; kembalikan ``False`` jika kuota habis."""
        with self._lock:
            now = self.clock()
            elapsed = max(0.0, now - self._last)
            self._last = now
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


class RuleStore:
    """Baca/tulis daftar rule ke ``rules.json`` dengan lock dan backup file rusak."""

    def __init__(self, path: str | Path):
        """Inisialisasi store rule dengan path file JSON target."""
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[Rule]:
        """Baca semua rule; file rusak dibackup lalu dianggap kosong."""
        if not self.path.exists():
            return []
        try:
            raw = read_json(self.path, default=[])
        except StorageError:
            backup_corrupt_file(self.path)
            return []
        if not isinstance(raw, list):
            backup_corrupt_file(self.path)
            return []

        rules: list[Rule] = []
        for item in raw:
            try:
                rules.append(Rule.model_validate(item))
            except ValidationError:
                continue  # lewati entri lama yang tidak lagi valid
        return rules

    def _save_unlocked(self, rules: list[Rule]) -> None:
        """Tulis daftar rule ke file JSON secara atomik tanpa lock."""
        atomic_write_json(self.path, [rule.model_dump(mode="json") for rule in rules])

    def list(self) -> list[Rule]:
        """Kembalikan seluruh rule yang tersimpan."""
        with self._lock:
            return self._load_unlocked()

    def get(self, rule_id: str) -> Rule:
        """Ambil satu rule berdasarkan ``rule_id`` atau lempar ``NotFoundError``."""
        for rule in self.list():
            if rule.id == rule_id:
                return rule
        raise NotFoundError(f"Rule {rule_id} tidak ditemukan")

    def create(self, rule: Rule) -> Rule:
        """Validasi command lalu tambahkan rule baru ke penyimpanan."""
        # Command dicek dulu sebelum menyentuh file.
        validate_command(rule.command)
        with self._lock:
            rules = self._load_unlocked()
            rules.append(rule)
            self._save_unlocked(rules)
        return rule

    def update(self, rule_id: str, patch: dict) -> Rule:
        """Perbarui sebagian field rule berdasarkan ``rule_id``."""
        with self._lock:
            rules = self._load_unlocked()
            for idx, rule in enumerate(rules):
                if rule.id != rule_id:
                    continue
                data = rule.model_dump(mode="json")
                data.update(patch)
                data["id"] = rule.id  # id tidak boleh diubah lewat patch
                try:
                    updated = Rule.model_validate(data)
                except ValidationError as exc:
                    raise RuleError("Rule tidak valid", detail=exc.errors()) from exc
                validate_command(updated.command)
                rules[idx] = updated
                self._save_unlocked(rules)
                return updated
        raise NotFoundError(f"Rule {rule_id} tidak ditemukan")

    def delete(self, rule_id: str) -> None:
        """Hapus rule berdasarkan ``rule_id`` atau lempar ``NotFoundError``."""
        with self._lock:
            rules = self._load_unlocked()
            new_rules = [rule for rule in rules if rule.id != rule_id]
            if len(new_rules) == len(rules):
                raise NotFoundError(f"Rule {rule_id} tidak ditemukan")
            self._save_unlocked(new_rules)

    def toggle(self, rule_id: str) -> Rule:
        """Balikkan status aktif/nonaktif rule berdasarkan ``rule_id``."""
        with self._lock:
            rule = self.get(rule_id)
            return self.update(rule_id, {"enabled": not rule.enabled})


class RuleEngine:
    """Cocokkan event gift dengan rule, lalu hasilkan command siap kirim."""

    def __init__(
        self,
        store: RuleStore,
        *,
        target_player: str = "@p",
        rate_limit_per_second: float = 10.0,
        default_cooldown: int = 0,
        clock=time.monotonic,
    ):
        """Inisialisasi engine pencocokan rule dengan rate limiter dan cooldown."""
        self.store = store
        self.target_player = target_player
        self.default_cooldown = default_cooldown
        self.clock = clock
        self.rate_limiter = TokenBucket(rate_limit_per_second, clock=clock)
        self._cooldowns: dict[str, float] = {}  # rule_id -> waktu terakhir jalan
        self._lock = threading.Lock()

    def _matches(self, rule: Rule, event: GiftEvent) -> bool:
        """Periksa apakah ``rule`` aktif dan cocok dengan ``event`` gift."""
        if not rule.enabled:
            return False
        if rule.min_quantity > event.repeat_count:
            return False
        # Cocokkan nama gift (case-insensitive) ATAU id gift.
        if rule.gift_name and rule.gift_name.lower() == event.gift_name.lower():
            return True
        if rule.gift_id is not None and event.gift_id is not None:
            return rule.gift_id == event.gift_id
        return False

    def _is_on_cooldown(self, rule: Rule, now: float) -> bool:
        """Periksa apakah rule masih berada dalam masa jeda."""
        cooldown = rule.cooldown_seconds or self.default_cooldown
        if cooldown <= 0:
            return False
        with self._lock:
            last = self._cooldowns.get(rule.id)
            return last is not None and (now - last) < cooldown

    def _build_context(self, rule: Rule, event: GiftEvent) -> dict[str, object]:
        """Susun variabel konteks untuk interpolasi template command."""
        return {
            "player": self.target_player,
            "gift": event.gift_name,
            "diamond": event.diamond_count,
            "count": event.repeat_count,
            "username": event.username,
            "amount": event.diamond_count * rule.multiplier * event.repeat_count,
        }

    def match(self, event: GiftEvent) -> list[str]:
        """Kembalikan daftar command yang siap dikirim untuk event ini."""
        commands: list[str] = []
        now = self.clock()

        for rule in self.store.list():
            if not self._matches(rule, event) or self._is_on_cooldown(rule, now):
                continue

            try:
                command = render_template(rule.command, self._build_context(rule, event))
            except CommandError:
                continue  # template tidak valid -> lewati rule ini

            if not self.rate_limiter.allow():
                break  # terlalu banyak command dalam waktu singkat
            with self._lock:
                self._cooldowns[rule.id] = now
            if re.search(r"\bsummon\b", command, re.IGNORECASE):
                commands.extend([command] * rule.multiplier)
            else:
                commands.append(command)

        return commands

    def reset_cooldowns(self) -> None:
        """Hapus seluruh catatan cooldown rule yang sedang aktif."""
        with self._lock:
            self._cooldowns.clear()
