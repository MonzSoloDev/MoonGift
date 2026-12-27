# 🌙 Moon Gift

**TikTok Live gift → Minecraft command bridge** dengan panel Web permanen, dashboard user yang bisa diedit, REST API, dan WebSocket realtime.

Moon Gift menghubungkan event gift/chat TikTok Live ke server Minecraft lewat RCON. Semua konfigurasi, rule, musik, soundboard, dan tampilan dashboard dikelola dari satu tempat.

---

## Fitur Utama

- **Panel utama permanen di `/`** — tidak ikut terganti saat user mengunggah ZIP dashboard. Berisi ringkasan engine, rules, katalog gift, simulator, live chat, music changer, soundboard, pengelola dashboard, live feed, dan settings.
- **Dashboard user di `/dashboard`** — tampilan aktif milik user yang bisa diedit lewat **Zip / Unzip Dashboard**, lengkap dengan tombol **Quit ke Panel Utama** untuk kembali ke `/`.
- **Preview embedded** — dashboard user tampil di dalam panel utama (iframe `/preview`) dan otomatis refresh setelah upload/aktivasi.
- **Riwayat dashboard** — backup otomatis sebelum import/aktivasi, bisa rename, jadikan primary, unduh, hapus, dan atur nama kustom (maks. 80 karakter).
- **Rule gift → command** dengan placeholder `{player}`, `{gift}`, `{diamond}`, `{count}`, `{username}`, `{amount}`.
- **Keamanan command** — whitelist di core menolak command berbahaya (`stop`, `op`, `ban`, `kick`, `reload`, dll).
- **Engine** — antrean bounded, cooldown per rule, multiplier, rate limit, RCON retry/timeout, dry-run.
- **Live chat, music changer, soundboard** — trek/efek bisa berupa sound Minecraft via RCON atau file audio yang diputar di browser.
- **Tema Light/Dark** tanpa flicker, tersimpan di server dan localStorage.
- **MoonAPI adapter** — aktif/nonaktif lewat settings; saat nonaktif memakai fallback mock yang aman.
- **10 endpoint API final** + WebSocket event realtime.

---

## Struktur Proyek

```text
moon-gift/
├── src/
│   ├── api.py            # FastAPI app, routing, auth token, static/dashboard serving
│   ├── app.py            # GiftService (orkestrasi aplikasi)
│   ├── config.py         # Settings tervalidasi (data/settings.json)
│   ├── engine.py         # Engine event gift + antrean command
│   ├── rules.py          # Rule store
│   ├── commands.py       # Whitelist command Minecraft
│   ├── rcon_client.py    # RCON client
│   ├── website.py        # Dashboard aktif, backup/riwayat, zip/unzip
│   ├── panel/            # Panel admin permanen (HTML/CSS/JS)
│   ├── web/              # Dashboard user aktif (bisa diganti ZIP)
│   ├── services/         # Adapter MoonAPI
│   └── ...               # media, music, soundboard, livechat, logging, dll
├── tests/                # pytest
├── packaging/            # contoh service systemd + env
├── data/                 # runtime (gitignored): settings, rules, log, backup, media
└── manage.sh             # menu start / setup / uninstall / update
```

---

## Instalasi Cepat

Prasyarat: Python ≥ 3.11. Untuk eksekusi nyata: server Minecraft (Paper/Spigot) dengan RCON aktif.

```bash
cd moon-gift
./manage.sh setup     # buat .venv + install dependency editable
./manage.sh start     # jalankan server Web/API
```

Atau jalankan menu interaktif:

```bash
./manage.sh
```

Tanpa `manage.sh`:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m api
```

Buka:
- Panel utama: `http://127.0.0.1:8000/`
- Dashboard user: `http://127.0.0.1:8000/dashboard`
- Dokumentasi API interaktif: `http://127.0.0.1:8000/docs`

---

## Routing Web

| Route | Fungsi |
|---|---|
| `/` | **Panel utama permanen** — selalu tersedia, tidak ikut terganti ZIP. |
| `/dashboard`, `/dashboard/` | **Dashboard user aktif** yang bisa diedit + tombol **Quit ke Panel Utama**. |
| `/dashboard/{asset}` | Aset relatif dashboard user (mis. `/dashboard/style.css`). |
| `/preview`, `/preview/` | Render dashboard user tanpa tombol quit (dipakai iframe preview panel). |
| `/preview/{asset}` | Aset relatif untuk preview. |
| `/panel/{asset}` | Aset panel permanen (`/panel/styles.css`, `/panel/logic.js`). |
| `/static/{asset}` | Aset dashboard user aktif (`/static/style.css`, `/static/logic.js`). |
| `/hub/`, `/hub/{asset}` | Alias lama untuk dashboard user aktif. |
| `/api/health` | Health check publik. |
| `/ws/events` | WebSocket event realtime. |

> Saat `MOON_GIFT_API_TOKEN` diisi, semua `/api/*` kecuali `/api/health` dan `/ws/events` wajib menyertakan token (`X-API-Token`, `Authorization: Bearer <token>`, atau `?token=` untuk stream audio/WebSocket).

---

## Konfigurasi

Konfigurasi utama ada di `data/settings.json` (dibuat otomatis dari default bila belum ada). Field memakai nama bahasa Indonesia; kunci lama berbahasa Inggris otomatis dimigrasikan saat dibaca.

Contoh sebagian:

```json
{
  "versi_skema": 2,
  "username_tiktok": "username_kamu",
  "pemain_target": "@p",
  "minimal_diamond": 0,
  "abaikan_bot": true,
  "antrean_maksimal": 1000,
  "batas_perintah_per_detik": 10,
  "jeda_detik": 0,
  "aktifkan_livechat": true,
  "kirim_chat_ke_minecraft": false,
  "folder_web": "src/web",
  "folder_backup_website": "data/backups/website",
  "tema_dashboard": "light",
  "minecraft_rcon": {
    "alamat": "127.0.0.1",
    "port": 25575,
    "kata_sandi": "ganti-password-kuat",
    "batas_waktu": 5
  },
  "server_web": {
    "alamat": "127.0.0.1",
    "port": 8000
  },
  "moonapi": {
    "aktif": false,
    "url_dasar": "http://127.0.0.1:8100",
    "kunci_api": ""
  }
}
```

Field lain: `ambil_katalog_gift`, `file_katalog_gift`, `file_backup_gift`, `file_aturan`, `folder_log`, `file_soundboard`, `folder_audio_soundboard`, `file_musik`, `folder_audio_musik`.

### Environment Variable

| Env | Default | Fungsi |
|---|---|---|
| `MOON_GIFT_ROOT` | root project | Lokasi root data/runtime. |
| `MOON_GIFT_SETTINGS` | `<root>/data/settings.json` | Path file settings. |
| `MOON_GIFT_HOST` | `settings.server_web.alamat` | Bind host server Web (`0.0.0.0` untuk publik). |
| `MOON_GIFT_PORT` | `settings.server_web.port` (`8000`) | Port server Web/API. |
| `MOON_GIFT_API_TOKEN` | kosong | Token auth; **wajib diisi untuk server publik**. |

### Server Minecraft (RCON)

Di `server.properties`:

```properties
enable-rcon=true
rcon.port=25575
rcon.password=ganti-password-kuat
```

Sesuaikan bagian `minecraft_rcon` di `data/settings.json`. Jangan buka port RCON ke internet.

---

## API

Endpoint final (10):

| # | Method | Path | Deskripsi |
|---|---|---|---|
| 1 | `GET` | `/api/health` | Health check publik. |
| 2 | `GET` | `/api/status` | Status engine, RCON, MoonAPI, counter. |
| 3 | `GET` | `/api/settings` | Baca settings (secret dimask). |
| 4 | `PUT` | `/api/settings` | Ubah settings (validasi + atomic write). |
| 5 | `GET` | `/api/resources/{resource}` | Baca resource: `rules`, `gifts`, `livechat`, `music`, `soundboard`, `website`, `website_prompt`, `logs`, `players`. |
| 6 | `POST` | `/api/actions/{action}` | Semua aksi/CRUD aplikasi. |
| 7 | `GET` | `/api/website/zip` | Unduh ZIP dashboard aktif / dashboard riwayat (`?id=`). |
| 8 | `POST` | `/api/website/unzip` | Import ZIP dashboard (multipart `file`, opsional `name`). |
| 9 | `POST` | `/api/moonapi/{action}` | Adapter MoonAPI: `health`, `request`, `send`. |
| 10 | `WS` | `/ws/events` | Event realtime (gift, command, chat, musik, soundboard, log). |

Contoh resource/action penting:

```bash
# Status
curl -s http://127.0.0.1:8000/api/status

# Daftar dashboard + riwayat
curl -s http://127.0.0.1:8000/api/resources/website

# Tetapkan dashboard primary (tampil di /dashboard)
curl -X POST http://127.0.0.1:8000/api/actions/website.set_primary \
  -H 'Content-Type: application/json' \
  -d '{"id":"website-backup-..."}'

# Ganti nama dashboard (id "active" atau id riwayat; name kosong = reset)
curl -X POST http://127.0.0.1:8000/api/actions/website.rename \
  -H 'Content-Type: application/json' \
  -d '{"id":"active","name":"Tema Utama"}'

# Hapus dashboard riwayat
curl -X POST http://127.0.0.1:8000/api/actions/website.delete \
  -H 'Content-Type: application/json' \
  -d '{"id":"website-backup-..."}'

# Upload ZIP dashboard baru + nama opsional
curl -X POST http://127.0.0.1:8000/api/website/unzip \
  -F file=@dashboard.zip -F name="Tema Baru"
```

Resource/action lainnya: `engine.start`, `engine.stop`, `shutdown`, `rules.create/update/delete/toggle`, `gifts.refresh`, `rcon.test`, `simulate`, `livechat.create/clear`, `music.*`, `soundboard.*`, `website.save_prompt`.

---

## Mengelola Dashboard User

1. Buka panel utama di `/` → tab **Dashboard user**.
2. Lihat preview embedded, atau klik **Buka /dashboard ↗** untuk tampilan penuh.
3. **Zip Dashboard** untuk mengunduh dashboard aktif, edit lokal (`index.html`, `styles.css`, `logic.js`, `prompt.md`), lalu **Unzip Dashboard** untuk mengunggah.
4. Setiap import/aktivasi otomatis mem-backup dashboard sebelumnya ke `data/backups/website/website-backup-*.zip`.
5. Riwayat bisa diunduh, dijadikan **primary**, diberi nama, atau dihapus.
6. Di `/dashboard`, tombol **✕ Quit ke Panel Utama** mengembalikan ke `/`.

Validasi ZIP: wajib `index.html`, ekstensi statis umum saja, tolak path traversal/symlink/file terenkripsi/eksekusi, ZIP maks. 10 MB, hasil ekstrak maks. 25 MB, maks. 200 file.

---

## Testing

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q
.venv/bin/python -m ruff check src tests
```

---

## Deploy ke Server

### systemd

```bash
sudo useradd --system --home /opt/moon-gift --shell /usr/sbin/nologin moon
sudo mkdir -p /opt/moon-gift && sudo chown -R moon:moon /opt/moon-gift
# salin project ke /opt/moon-gift, lalu:
cd /opt/moon-gift
sudo -u moon python3 -m venv .venv
sudo -u moon .venv/bin/pip install --upgrade pip
sudo -u moon .venv/bin/pip install .
sudo cp packaging/moon-gift.service /etc/systemd/system/
sudo cp packaging/moon-gift.env.example /etc/moon-gift.env
sudo chmod 600 /etc/moon-gift.env   # isi MOON_GIFT_API_TOKEN
sudo systemctl daemon-reload && sudo systemctl enable --now moon-gift
```

---

## Troubleshooting

| Gejala | Penyebab umum | Solusi |
|---|---|---|
| `Gagal connect RCON` | Server MC mati / RCON belum aktif / password salah | Cek `server.properties` dan `minecraft_rcon` di settings. |
| Rule tidak jalan saat simulate | Nama gift tidak cocok / rule disabled / cooldown | Cek daftar rules dan status enabled. |
| `Command tidak ada di whitelist` | Command di luar daftar aman | Gunakan command yang didukung atau review `SAFE_PREFIXES`. |
| Mendapat `401 Unauthorized` | `MOON_GIFT_API_TOKEN` aktif tapi token tidak dikirim | Kirim `X-API-Token` / Bearer / `?token=`. |
| Dashboard user hilang setelah upload | ZIP tidak berisi `index.html` atau validasi gagal | Cek pesan error; dashboard lama tetap aman di riwayat. |
| Perubahan UI tidak muncul | Cache browser | Hard refresh (`Ctrl+Shift+R`); aset memakai cache busting `?v=`. |

---

## Lisensi

MIT — lihat [LICENSE](LICENSE).
