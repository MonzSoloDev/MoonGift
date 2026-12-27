"""Client/adapter komunikasi MoonAPI.

Modul ini sengaja hanya berisi adapter tipis: tidak ada endpoint MoonAPI yang
di-hardcode karena project MoonAPI belum dibuat. Konfigurasi diambil dari
``settings.json`` bagian ``moonapi`` (``url_dasar``, ``kunci_api``, timeout,
retry, serta ``jalur_health`` / ``jalur_event`` yang diisi saat MoonAPI siap).

Saat ``moonapi.aktif`` bernilai ``false`` (default), semua fungsi memakai
fallback mock yang aman sehingga aplikasi tetap berjalan tanpa layanan
MoonAPI. Untuk menghubungkan ke MoonAPI nanti: isi ``url_dasar`` dan
``kunci_api``, isi ``jalur_health`` / ``jalur_event`` sesuai kontrak server
MoonAPI, lalu set ``aktif`` ke ``true``.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from config import MoonAPIConfig
from errors import MoonAPIError

RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class MoonAPIClient:
    """Adapter HTTP untuk MoonAPI dengan retry, timeout, dan fallback mock."""

    def __init__(
        self,
        config: MoonAPIConfig | dict[str, Any] | None = None,
        *,
        logger: logging.Logger | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        """Inisialisasi client dari konfigurasi ``MoonAPIConfig``."""
        if config is None:
            self.config = MoonAPIConfig()
        elif isinstance(config, MoonAPIConfig):
            self.config = config
        else:
            self.config = MoonAPIConfig.model_validate(config)
        self.logger = logger
        self.transport = transport

    # --- konfigurasi -------------------------------------------------------
    @property
    def active(self) -> bool:
        """True bila integrasi MoonAPI diaktifkan di settings."""
        return bool(self.config.aktif)

    def update_config(self, config: MoonAPIConfig) -> None:
        """Ganti konfigurasi secara in-place tanpa membuat ulang service."""
        self.config = config

    def _mock_response(self, action: str, **extra: Any) -> dict[str, Any]:
        """Respons stub aman saat MoonAPI nonaktif/belum tersedia."""
        return {
            "ok": True,
            "mock": True,
            "active": False,
            "action": action,
            "message": (
                "MoonAPI belum aktif (mode mock). Isi bagian moonapi di "
                "settings.json lalu set aktif=true untuk koneksi nyata."
            ),
            **extra,
        }

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Susun header default termasuk API key bila diisi."""
        headers = {"Accept": "application/json"}
        if self.config.kunci_api:
            headers["Authorization"] = f"Bearer {self.config.kunci_api}"
        if extra:
            headers.update(extra)
        return headers

    def _build_url(self, path: str) -> str:
        """Gabungkan ``url_dasar`` dan path yang diberikan pemanggil."""
        path = str(path or "").strip()
        if not path.startswith("/"):
            raise MoonAPIError("Path MoonAPI harus diawali '/'")
        if ".." in path:
            raise MoonAPIError("Path MoonAPI tidak boleh mengandung '..'")
        base = self.config.url_dasar.rstrip("/")
        if not base:
            raise MoonAPIError("moonapi.url_dasar belum diisi")
        return f"{base}{path}"

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Kirim request generik ke MoonAPI dengan timeout dan retry.

        Saat integrasi nonaktif, fungsi mengembalikan respons mock yang aman
        tanpa melakukan koneksi jaringan.
        """
        method = str(method or "GET").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise MoonAPIError(f"Method MoonAPI tidak didukung: {method}")
        if not self.active:
            return self._mock_response(
                "request", method=method, path=str(path or ""), data=json
            )

        url = self._build_url(path)
        attempts = max(0, int(self.config.percobaan_ulang)) + 1
        last_error = "tidak diketahui"
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            try:
                with httpx.Client(
                    timeout=self.config.batas_waktu,
                    transport=self.transport,
                    follow_redirects=False,
                ) as client:
                    response = client.request(
                        method,
                        url,
                        params=params,
                        json=json,
                        headers=self._headers(headers),
                    )
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                if response.status_code in RETRY_STATUS_CODES and attempt < attempts:
                    last_error = f"HTTP {response.status_code}"
                    self._log_retry(method, url, attempt, last_error)
                    time.sleep(self.config.jeda_retry * attempt)
                    continue
                if response.status_code >= 400:
                    snippet = response.text[:300]
                    raise MoonAPIError(
                        f"MoonAPI membalas HTTP {response.status_code}",
                        detail={"status": response.status_code, "body": snippet, "url": url},
                    )
                try:
                    payload: Any = response.json() if response.content else {}
                except ValueError:
                    payload = {"text": response.text}
                return {
                    "ok": True,
                    "mock": False,
                    "active": True,
                    "status": response.status_code,
                    "data": payload,
                    "duration_ms": duration_ms,
                }
            except MoonAPIError:
                raise
            except httpx.HTTPError as exc:
                last_error = str(exc)
                if attempt < attempts:
                    self._log_retry(method, url, attempt, last_error)
                    time.sleep(self.config.jeda_retry * attempt)
                    continue
                raise MoonAPIError(
                    f"Gagal menghubungi MoonAPI ({url}): {exc}",
                    detail={"attempts": attempts, "url": url},
                ) from exc
        raise MoonAPIError(f"MoonAPI tidak merespons setelah {attempts} percobaan: {last_error}")

    def _log_retry(self, method: str, url: str, attempt: int, error: str) -> None:
        """Catat percobaan ulang ke logger bila tersedia."""
        if self.logger:
            self.logger.warning(
                "moonapi retry %s %s attempt=%s error=%s", method, url, attempt, error
            )

    def get(self, path: str, **kwargs: Any) -> dict[str, Any]:
        """Kirim request GET generik ke path MoonAPI yang diberikan."""
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> dict[str, Any]:
        """Kirim request POST generik ke path MoonAPI yang diberikan."""
        return self.request("POST", path, **kwargs)

    def health_check(self, path: str | None = None) -> dict[str, Any]:
        """Cek kesehatan MoonAPI lewat ``jalur_health`` yang dikonfigurasi."""
        if not self.active:
            return self._mock_response("health", configured=False)
        target = (path if path is not None else self.config.jalur_health).strip()
        if not target:
            return {
                "ok": False,
                "mock": False,
                "active": True,
                "configured": False,
                "action": "health",
                "message": (
                    "moonapi.jalur_health belum diisi. Isi dengan path health "
                    "dari server MoonAPI (mis. sesuai dokumentasi MoonAPI)."
                ),
            }
        result = self.request("GET", target)
        return {**result, "action": "health", "path": target, "configured": True}

    def send_event(self, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Kirim data/event ke MoonAPI lewat ``jalur_event`` yang dikonfigurasi."""
        event_type = str(event_type or "").strip()
        if not event_type:
            raise MoonAPIError("event_type MoonAPI tidak boleh kosong")
        payload = {"event": event_type, "data": data or {}}
        if not self.active:
            return self._mock_response("send", event=event_type, data=data or {})
        target = self.config.jalur_event.strip()
        if not target:
            raise MoonAPIError(
                "moonapi.jalur_event belum diisi; isi path event sesuai kontrak MoonAPI"
            )
        result = self.post(target, json=payload)
        return {**result, "action": "send", "event": event_type, "path": target}

    def status(self) -> dict[str, Any]:
        """Ringkasan konfigurasi MoonAPI (tanpa membocorkan API key)."""
        return {
            "aktif": self.config.aktif,
            "url_dasar": self.config.url_dasar,
            "kunci_api_terisi": bool(self.config.kunci_api),
            "batas_waktu": self.config.batas_waktu,
            "percobaan_ulang": self.config.percobaan_ulang,
            "jalur_health_terisi": bool(self.config.jalur_health),
            "jalur_event_terisi": bool(self.config.jalur_event),
        }
