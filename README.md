# 🌙 Moon Gift

Translator **TikTok Live gift → Minecraft command** dengan empat antarmuka di atas satu core yang sama:

- **CLI** (`giftctl`)
- **REST API + WebSocket** (FastAPI)
- **Web UI** (disajikan langsung oleh API)
- **Desktop app** (pywebview, opsional)

Fitur utama:

- Rule gift → command dengan placeholder `{player}`, `{gift}`, `{diamond}`, `{count}`, `{username}`, `{amount}`.
- **Whitelist command** di core: command berbahaya (`stop`, `op`, `ban`, `kick`, `reload`, dll) selalu ditolak.
- Multiplier, `min_quantity`, cooldown per rule, dan rate limit global command ke server.
- Antrian gift bounded + worker async, aman terhadap spam/combo.
- RCON client dengan retry, reconnect, timeout, health check, dan **dry-run**.
- Logging JSON terstruktur + rotasi + audit log.
- Config tervalidasi (Pydantic), atomic write, path relatif terhadap root project.
- UI web untuk dashboard, rules, gift catalog, simulator, live feed, dan settings.
- **Live chat** TikTok (buffer memori, opsional diteruskan ke `say` Minecraft).
- **Music changer** dengan CRUD trek di `data/music.json`: pengguna bisa menambah lagu sendiri berupa sound vanilla/resource pack custom (`namespace:sound`, diputar via RCON) **atau mengunggah file audio sendiri** (mis. `lagu.mp3`, disimpan di `data/music/` dan diputar di browser/Web UI).
- **Soundboard** (efek suara manual atau pemicu gift): sound Minecraft via RCON, atau file audio unggahan sendiri (mis. `soundboard.mp3`) yang diputar di browser.
- **Plugin Hub** (hook `on_load`/`on_gift`/`on_chat`/`on_unload`) + **Plugin Maker**: katalog & file plugin diambil dari URL Plugin Hub (`plugin_hub_url`), lalu diunduh ke folder `plugins/`.
- **Website tampilan (`/hub/`)**: bisa diubah pengguna lewat tombol **Zip Website** / **Unzip Website** di tab Plugin Hub. ZIP berisi `index.html`, `style.css`, `logic.js`, dan `prompt.md`; sebelum website kustom diunggah, `/hub/` menampilkan placeholder "websitenya belum gw buat".

---

## Instalasi

Prasyarat: Python ≥ 3.11. Untuk eksekusi nyata: server Minecraft (Paper/Spigot) dengan RCON aktif.

```bash
cd MOON_GIFT
uv venv .venv --python 3.14
uv pip install --python .venv/bin/python -e ".[dev]"
# opsional desktop:
uv pip install --python .venv/bin/python -e ".[desktop]"
```

Aktifkan environment: `source .venv/bin/activate`.

Konfigurasi default ada di `data/settings.json`. Path relatif di-resolve dari root project (`MOON_GIFT/`). Override lokasi settings dengan env `MOON_GIFT_SETTINGS`.

Contoh `data/settings.json`:

```json
{
  "schema_version": 1,
  "tiktok_username": "username_kamu",
  "fetching_gift_id": true,
  "gift_id_pathfile": "data/gift_id.json",
  "gift_id_pathfile_backup": "data/gift_id_backup.txt",
  "rules_pathfile": "data/rules.json",
  "log_dir": "data/logs",
  "target_player": "@p",
  "min_diamond": 0,
  "ignore_bots": true,
  "max_queue_size": 1000,
  "rate_limit_per_second": 10,
  "cooldown_seconds": 0,
  "livechat_enabled": true,
  "livechat_to_minecraft": false,
  "soundboard_pathfile": "data/soundboard.json",
  "soundboard_media_dir": "data/soundboard",
  "music_pathfile": "data/music.json",
  "music_media_dir": "data/music",
  "plugins_dir": "plugins",
  "plugin_state_pathfile": "data/plugins.json",
  "plugin_hub_url": "http://127.0.0.1:8000/hub",
  "website_dir": "data/website",
  "rcon": {"host": "127.0.0.1", "port": 25575, "password": "123", "timeout": 5},
  "server": {"web_host": "127.0.0.1", "web_port": 8000}
}
```

---

## Menyiapkan server Minecraft (RCON)

Di `server.properties`:

```properties
enable-rcon=true
rcon.port=25575
rcon.password=ganti-password-kuat
```

Lalu sesuaikan bagian `rcon` di `data/settings.json`. **Jangan** buka port RCON ke internet; gunakan firewall/localhost.

---

## Cara Pakai

### CLI

```bash
giftctl settings show
giftctl settings set tiktok_username username_kamu
giftctl settings set rcon.port 25575

giftctl gifts list --search heart
giftctl gifts refresh                 # ambil ulang daftar gift dari TikTok

giftctl rules add --gift "Heart Me" --command "give {player} apple {amount}"
giftctl rules list
giftctl rules edit <rule_id> --command "give {player} apple 3"
giftctl rules toggle <rule_id>
giftctl rules remove <rule_id>

giftctl rcon test "say hello"
giftctl rcon test --dry-run "say hello"
giftctl rcon ping

giftctl simulate --gift "Heart Me" --count 2 --username alice --dry-run
giftctl run                           # listen TikTok Live -> eksekusi command
giftctl logs --limit 50
giftctl doctor

giftctl livechat show --limit 20
giftctl music tracks                  # alias: giftctl music list
giftctl music play calm --dry-run
giftctl music stop --dry-run
giftctl music add --name "Lagu Saya" --sound mypack:lagu_saya --description "Lagu custom"
giftctl music add --name "Lagu HP" --file ./lagu.mp3        # file audio diputar di browser
giftctl music edit lagu_hp --file ./lagu_baru.mp3          # ganti file audio trek
giftctl music add --name "Calm Duplikat?" --sound minecraft:music.game --id calm --description "..."  # ditolak jika id sudah ada
giftctl music edit lagu_saya --name "Lagu Baru" --sound mypack:lagu_baru
giftctl music toggle lagu_saya
giftctl music remove lagu_saya
giftctl music reset                   # kembalikan ke 5 trek bawaan
giftctl soundboard add --name Bell --sound block.note_block.bell --gift "Heart Me"
giftctl soundboard add --name "Soundboard HP" --file ./soundboard.mp3 --gift "Heart Me"
giftctl soundboard list
giftctl soundboard play <id> --dry-run
giftctl plugins list
giftctl plugins create "Gift Announcer" --description "Balas gift lewat chat"
giftctl plugins disable gift_announcer
giftctl plugins reload gift_announcer
giftctl plugins hub list                 # katalog dari website Plugin Hub lokal
giftctl plugins hub install gift_announcer
giftctl plugins hub install gift_announcer --overwrite
```

File audio yang diunggah harus berekstensi `.mp3`, `.wav`, `.ogg`, `.oga`, `.m4a`, `.aac`, `.flac`, `.opus`, atau `.webm` dan maksimal **25 MB**. File disimpan dengan nama acak aman di folder media; menghapus trek/entri atau mengganti file akan menghapus file lama. Audio file diputar di browser lewat elemen `Audio` (event `music_changed` / `soundboard_played` berisi `audio_url` + `play_id`), bukan lewat RCON.

Placeholder template:

| Placeholder | Nilai |
|---|---|
| `{player}` | `target_player` dari settings (default `@p`) |
| `{gift}` | Nama gift |
| `{diamond}` | Diamond count gift |
| `{count}` | `repeat_count`/quantity event |
| `{username}` | Username pengirim |
| `{amount}` | `diamond_count × multiplier × repeat_count` |

### Web UI + API

```bash
moon-gift-api
# atau
.venv/bin/python -m moon_gift.api
```

Buka `http://127.0.0.1:8000/`. API docs interaktif: `http://127.0.0.1:8000/docs`.

Endpoint utama:

| Method | Path | Keterangan |
|---|---|---|
| GET | `/healthz` | Liveness |
| GET | `/readyz` | Readiness + checks |
| GET | `/api/status` | Status engine, RCON, counters |
| POST | `/api/engine/start` | `{ "username": "..." }` |
| POST | `/api/engine/stop` | Stop engine |
| POST | `/api/shutdown` | Matikan program: engine, RCON, dan server Web/desktop (butuh token bila auth aktif) |
| GET/PUT | `/api/settings` | Settings (password di-mask `***`) |
| GET | `/api/gifts?search=&limit=` | Cari gift |
| POST | `/api/gifts/refresh` | Refresh katalog dari TikTok |
| GET/POST | `/api/rules` | List / tambah rule |
| PUT/DELETE | `/api/rules/{id}` | Edit / hapus rule |
| POST | `/api/rules/{id}/toggle` | Enable/disable rule |
| POST | `/api/rcon/test` | `{ "command": "say hello" }` |
| POST | `/api/simulate` | `{ "gift_name", "quantity", "username", "diamond_count"? }` |
| GET | `/api/logs?limit=100` | Log live |
| GET | `/api/minecraft/players` | Via RCON `list` |
| WS | `/ws/events` | Stream event realtime |
| GET/POST/DELETE | `/api/livechat` | Lihat / kirim chat uji / kosongkan buffer chat |
| GET | `/api/music/tracks` | Daftar trek musik + trek aktif |
| POST | `/api/music/tracks` | Tambah trek `{ "label", "sound", "description"?, "id"? }` |
| POST | `/api/music/tracks/upload` | Unggah file audio (multipart: `label`, `file`, `description`?, `id`?) |
| PUT | `/api/music/tracks/{id}/audio` | Ganti file audio trek (multipart: `file`) |
| GET | `/api/music/tracks/{id}/audio` | Stream file audio untuk browser (`?token=` bila auth aktif) |
| PUT/DELETE | `/api/music/tracks/{id}` | Ubah / hapus trek |
| POST | `/api/music/tracks/{id}/toggle` | Aktifkan/nonaktifkan trek |
| POST | `/api/music/reset` | Kembalikan daftar trek ke bawaan |
| POST | `/api/music/play`, `/api/music/stop` | Putar / hentikan musik |
| GET/POST | `/api/soundboard` | List / tambah soundboard (sound Minecraft) |
| POST | `/api/soundboard/upload` | Unggah file audio soundboard (multipart: `name`, `file`, `volume`?, `pitch`?, `gift_name`?) |
| PUT | `/api/soundboard/{id}/audio` | Ganti file audio soundboard (multipart: `file`) |
| GET | `/api/soundboard/{id}/audio` | Stream file audio soundboard (`?token=` bila auth aktif) |
| PUT/DELETE | `/api/soundboard/{id}` | Ubah / hapus soundboard |
| POST | `/api/soundboard/{id}/toggle` | Aktifkan/nonaktifkan soundboard |
| POST | `/api/soundboard/{id}/play` | Putar soundboard (sound via RCON, file via event browser) |
| GET | `/api/plugin-hub` | Katalog plugin dari website Plugin Hub (`plugin_hub_url`) |
| POST | `/api/plugin-hub/{id}/install` | `{ "overwrite": false }` unduh & pasang plugin dari website hub |
| GET | `/api/website` | Status website kustom: ready, daftar file, nama ZIP |
| GET | `/api/website/zip` | Unduh ZIP website (`index.html`, `style.css`, `logic.js`, `prompt.md`) |
| POST | `/api/website/unzip` | Unggah & ekstrak ZIP website (multipart: `file`) |
| GET/PUT | `/api/website/prompt` | Baca / simpan isi `prompt.md` (`{ "content": "..." }`) |
| GET/POST | `/api/plugins` | List / buat plugin baru (Plugin Maker) |
| POST | `/api/plugins/{id}/enable|disable|reload` | Kontrol plugin |
| GET | `/hub`, `/hub/`, `/hub/{asset}` | Website tampilan kustom; placeholder "websitenya belum gw buat" bila belum diunggah |

**Mematikan program:**

- **Web UI / desktop:** buka Dashboard, klik **Matikan program**, lalu konfirmasi. Engine TikTok dihentikan, koneksi RCON diputus, dan server (jendela desktop ikut tertutup) berhenti. Tab lama boleh ditutup.
- **Setara lewat API:** `POST /api/shutdown` (sertakan token bila `MOON_GIFT_API_TOKEN` aktif); respons `{"status": "shutting_down"}` dikirim sebelum server berhenti.
- **CLI / terminal:** tekan **Ctrl+C** pada `giftctl run`, `python start.py`, `start.py --mode engine`, atau `moon-gift-api`. Mode engine dan web menangani SIGINT/SIGTERM untuk memutus koneksi dengan rapi.
- Jika server dirakit manual tanpa hook shutdown (mis. `create_app` saja), endpoint memakai fallback mengirim `SIGINT` ke proses setelah respons terkirim.

**Auth lokal (disarankan di production):** set env `MOON_GIFT_API_TOKEN=token-panjang-acak`. Semua `/api/*`, `/readyz`, dan WebSocket wajib mengirim token (`X-API-Token`, `Authorization: Bearer`, atau `?token=` untuk WS dan stream audio). Token juga otomatis di-inject ke halaman web yang disajikan server.

Bind default hanya `127.0.0.1`. Override dengan `MOON_GIFT_HOST` / `MOON_GIFT_PORT` bila perlu.

### Website tampilan (`/hub/`) — ZIP / Unzip

Website disimpan di folder `website_dir` (default `data/website`, relatif terhadap root project). Kalau folder itu belum berisi `index.html`, halaman `http://127.0.0.1:8000/hub/` menampilkan placeholder **"websitenya belum gw buat"**.

Di Web UI tab **Plugin Hub** tersedia panel **Website tampilan**:

- **Zip Website** (`GET /api/website/zip`) mengunduh `moon-gift-website.zip` berisi `index.html`, `style.css`, `logic.js`, dan `prompt.md`. File template yang belum ada otomatis diisi dari starter.
- Edit file di komputer sesukamu, lalu zip kembali (boleh ada folder pembungkus; folder induk tunggal akan dilepas otomatis dan metadata `__MACOSX`/`.DS_Store` diabaikan).
- **Unzip Website** (`POST /api/website/unzip`, multipart `file`) mengekstrak ZIP ke `website_dir` dan langsung menggantikan website lama secara atomic. Refresh `/hub/` untuk melihat hasilnya.
- ZIP wajib berisi `index.html`; ekstensi yang diizinkan adalah file statis umum (`.html`, `.css`, `.js`, `.json`, `.md`, `.svg`, `.png`, `.jpg`, `.woff2`, audio/video web, dll). Path traversal, symlink, file terenkripsi, ekstensi eksekusi (`.py`, `.sh`, dll), ukuran ZIP > 10 MB, total ekstrak > 25 MB, dan > 200 file ditolak.
- `GET /api/website` mengembalikan `{"ready", "url", "files", "required_files", "zip_name"}` untuk status website.
- Di panel yang sama ada **text box isi `prompt.md`** dengan tombol **Simpan prompt.md** (`PUT /api/website/prompt`). Prompt bisa diedit kapan saja, termasuk sebelum website diunggah; isinya langsung dipakai saat ZIP diunduh/diunggah.

Catatan Plugin Hub:
- `GET /api/plugin-hub` membaca `{plugin_hub_url}/catalog.json`, menandai plugin yang sudah terpasang, dan mengembalikan `download_url` tiap plugin. Selama website kustom belum diunggah, endpoint ini wajar mengembalikan error karena katalog belum tersedia.
- `POST /api/plugin-hub/{id}/install` (atau `giftctl plugins hub install <id>`) mengunduh file plugin dari URL di bawah `plugin_hub_url`, memvalidasi path tetap di bawah base URL hub, ukuran maksimal 256 KB, harus `.py` dan bisa di-compile, lalu menulis atomic ke `plugins/<id>.py` dan memuatnya ke Plugin Hub.
- Website kustom bisa sekaligus menyediakan `catalog.json` dan file plugin di `/hub/`; arahkan `plugin_hub_url` ke `http://127.0.0.1:8000/hub` (default) atau URL lain.
- Saat token API aktif, endpoint `/api/website*` dan `/api/plugin-hub*` butuh token seperti endpoint `/api/*` lainnya; halaman `/hub/` tetap publik di localhost.

### Desktop

```bash
uv pip install --python .venv/bin/python -e ".[desktop]"
moon-gift-desktop
```

Desktop membuka FastAPI di port lokal acak lalu menampilkannya lewat window pywebview.

---

## Keamanan & Production

- **Whitelist command** ditegakkan di core (`commands.py`) — semua input CLI/API/Web lewat validasi yang sama.
- **Dry-run** (`--dry-run` / `dry_run=True`) tidak menyentuh server RCON sama sekali.
- **Password RCON** di-mask di response API, output CLI, log, dan `repr`.
- **Atomic write** untuk `settings.json`, `rules.json`, katalog gift.
- **Audit log** di `data/logs/audit.log`; log aplikasi JSON di `data/logs/moon_gift.log` (rotasi 5 MB × 5).
- Rate limit global default 10 command/detik — sesuaikan `rate_limit_per_second`.
- File `rules.json` yang korup otomatis di-backup ke `rules.json.bak-<timestamp>`.
- Jalankan dengan user non-root bila sebagai service; lihat contoh unit systemd di `packaging/moon-gift.service`.

Deploy headless (ringkas):

```bash
sudo useradd --system --home /opt/moon-gift moon
sudo mkdir -p /opt/moon-gift && sudo chown -R moon:moon /opt/moon-gift
# copy project, buat .venv, install -e .
sudo cp packaging/moon-gift.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now moon-gift
```

Backup berkala: `data/settings.json`, `data/rules.json`, `data/gift_id.json`, `data/soundboard.json`, `data/music.json`, folder media `data/music/` & `data/soundboard/`, `plugins/`, dan `data/website/`. Lokasi default log: `data/logs/`.

---

## Testing & QA

```bash
.venv/bin/python -m pytest
.venv/bin/python -m ruff check src tests
```

Test mencakup: validasi config, whitelist command adversarial, rule engine (match, cooldown, multiplier, rate limit), katalog gift, RCON retry/dry-run, engine pipeline, API (auth, masking password, CRUD, simulate), upload file audio music/soundboard (multipart, stream audio, cleanup file, token query), website `/hub/` (placeholder, zip/unzip `index.html`/`style.css`/`logic.js`/`prompt.md`, validasi path traversal/symlink/ukuran/ekstensi) serta fetch katalog & unduh plugin via HTTP lokal (validasi path traversal/ukuran/syntax), dan CLI.

---

## Troubleshooting

| Gejala | Penyebab umum | Solusi |
|---|---|---|
| `Gagal connect RCON` | server MC mati / RCON belum aktif / password salah | cek `server.properties`, `giftctl rcon ping`, `giftctl doctor` |
| `tidak ada rule` saat simulate | nama gift tidak cocok / rule disabled / kena cooldown | cek `giftctl rules list`, nama case-insensitive |
| Engine error saat `run` | username salah/tidak live, jaringan | cek `giftctl settings show`, coba username yang sedang live |
| `Command tidak ada di whitelist` | command di luar daftar aman | gunakan command yang didukung atau tambah di `SAFE_PREFIXES` (review keamanan dulu) |
| Settings ditolak | field/tipenya invalid | pesan error menyebut field yang salah |

---

## Lisensi

MIT
