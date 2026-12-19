#!/usr/bin/env bash
# =============================================================================
# Moon Gift - Setup & Interactive Launcher
# - Mendeteksi / mengunduh Python >= 3.11 bila belum ada (via uv)
# - Membuat virtual environment (.venv) dan meng-install dependency
# - Menu interaktif: Website (Web UI + API), App (Desktop), atau CLI
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VENV_DIR="${MOON_GIFT_VENV:-$ROOT/.venv}"
PYTHON_BIN="$VENV_DIR/bin/python"
TOOLS_DIR="$ROOT/.tools"
UV_DIR="$TOOLS_DIR/bin"
UV_BIN="${UV_BIN:-}"
PYTHON_MIN="3.11"
PYTHON_SPEC="${MOON_GIFT_PYTHON:-3.12}"
NONINTERACTIVE_MODE=""
SETUP_ONLY=0

if [[ -t 1 ]]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_CYAN=$'\033[36m'
  C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'
else
  C_RESET=""; C_BOLD=""; C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""
fi

info()  { printf '%s[INFO]%s %s\n' "$C_CYAN" "$C_RESET" "$*"; }
ok()    { printf '%s[OK]%s   %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn()  { printf '%s[WARN]%s %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
err()   { printf '%s[ERR]%s  %s\n' "$C_RED" "$C_RESET" "$*" >&2; }

usage() {
  cat <<'EOF'
Pemakaian: ./setup.sh [opsi]

Opsi:
  --mode website|app|cli   Langsung jalankan mode tanpa menu interaktif
  --setup-only             Hanya siapkan Python + venv + dependency, lalu keluar
  -h, --help               Tampilkan bantuan ini

Environment:
  MOON_GIFT_PYTHON         Versi Python yang diunduh via uv (default: 3.12)
  MOON_GIFT_VENV           Lokasi virtualenv (default: this_project/.venv)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      [[ $# -ge 2 ]] || { err "--mode butuh argumen: website|app|cli"; exit 2; }
      case "$2" in
        website|web) NONINTERACTIVE_MODE="web" ;;
        app|desktop) NONINTERACTIVE_MODE="desktop" ;;
        cli)         NONINTERACTIVE_MODE="cli" ;;
        *) err "Mode tidak dikenal: $2 (pilih: website|app|cli)"; exit 2 ;;
      esac
      shift 2
      ;;
    --setup-only) SETUP_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) err "Opsi tidak dikenal: $1"; usage; exit 2 ;;
  esac
done

# -----------------------------------------------------------------------------
# 1. Cari / unduh Python
# -----------------------------------------------------------------------------
python_ok() {
  local bin="$1"
  [[ -x "$bin" ]] || command -v "$bin" >/dev/null 2>&1 || return 1
  "$bin" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
    >/dev/null 2>&1
}

find_system_python() {
  local candidate
  for candidate in python3.13 python3.12 python3.11 python3 python; do
    if python_ok "$candidate"; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}

install_uv() {
  if [[ -n "$UV_BIN" && -x "$UV_BIN" ]]; then
    return 0
  fi
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
    return 0
  fi
  info "uv belum ada, mengunduh uv (installer resmi)..."
  mkdir -p "$UV_DIR"
  local installer_url="https://astral.sh/uv/install.sh"
  if command -v curl >/dev/null 2>&1; then
    if ! curl -LsSf "$installer_url" | env UV_INSTALL_DIR="$UV_DIR" UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1; then
      return 1
    fi
  elif command -v wget >/dev/null 2>&1; then
    if ! wget -qO- "$installer_url" | env UV_INSTALL_DIR="$UV_DIR" UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1; then
      return 1
    fi
  else
    return 1
  fi
  if [[ -x "$UV_DIR/uv" ]]; then
    UV_BIN="$UV_DIR/uv"
    return 0
  fi
  return 1
}

UV_READY=0
if install_uv; then
  UV_READY=1
fi

SYSTEM_PYTHON="$(find_system_python || true)"
NEED_DOWNLOAD_PYTHON=0

if [[ -z "$SYSTEM_PYTHON" ]]; then
  warn "Python >= $PYTHON_MIN tidak ditemukan di sistem."
  NEED_DOWNLOAD_PYTHON=1
  if [[ "$UV_READY" -eq 1 ]]; then
    info "Mengunduh Python $PYTHON_SPEC memakai uv..."
    if ! "$UV_BIN" python install "$PYTHON_SPEC"; then
      err "Gagal mengunduh Python $PYTHON_SPEC. Periksa koneksi internet."
      exit 1
    fi
    ok "Python $PYTHON_SPEC berhasil diunduh."
  else
    err "Python >= $PYTHON_MIN tidak ada dan uv/curl/wget tidak tersedia untuk mengunduhnya."
    err "Install Python >= $PYTHON_MIN manual (atau curl + uv), lalu jalankan ulang ./setup.sh"
    exit 1
  fi
else
  ok "Python sistem ditemukan: $SYSTEM_PYTHON ($("$SYSTEM_PYTHON" --version 2>&1))"
fi

# -----------------------------------------------------------------------------
# 2. Buat / perbarui virtualenv + install dependency
# -----------------------------------------------------------------------------
venv_ok() {
  [[ -x "$PYTHON_BIN" ]] && "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

install_extras() {
  local extras="$1"
  info "Install dependency (extras: $extras)..."
  if [[ "$UV_READY" -eq 1 ]]; then
    "$UV_BIN" pip install --python "$PYTHON_BIN" -e ".[${extras}]"
  else
    "$PYTHON_BIN" -m pip install --upgrade pip >/dev/null
    "$PYTHON_BIN" -m pip install -e ".[${extras}]"
  fi
}

if venv_ok; then
  ok "Virtualenv sudah ada dan valid: $VENV_DIR"
else
  if [[ -d "$VENV_DIR" ]]; then
    warn "Virtualenv lama rusak/tidak valid, membuat ulang: $VENV_DIR"
    rm -rf "$VENV_DIR"
  fi
  info "Membuat virtualenv di $VENV_DIR ..."
  if [[ "$UV_READY" -eq 1 ]]; then
    if [[ -n "$SYSTEM_PYTHON" && "$NEED_DOWNLOAD_PYTHON" -eq 0 ]]; then
      "$UV_BIN" venv "$VENV_DIR" --python "$SYSTEM_PYTHON"
    else
      "$UV_BIN" venv "$VENV_DIR" --python "$PYTHON_SPEC"
    fi
  else
    if [[ -z "$SYSTEM_PYTHON" ]]; then
      err "Tidak ada Python untuk membuat venv."
      exit 1
    fi
    "$SYSTEM_PYTHON" -m venv "$VENV_DIR"
  fi
  ok "Virtualenv dibuat."
fi

install_extras "dev"
ok "Dependency utama terinstall."

if [[ "$SETUP_ONLY" -eq 1 ]]; then
  ok "Setup selesai. Jalankan ./setup.sh untuk membuka menu interaktif."
  exit 0
fi

# -----------------------------------------------------------------------------
# 3. Mode aplikasi
# -----------------------------------------------------------------------------
ensure_desktop() {
  if "$PYTHON_BIN" -c 'import webview' >/dev/null 2>&1; then
    return 0
  fi
  info "pywebview belum ada, menginstall extra [desktop]..."
  if install_extras "dev,desktop"; then
    return 0
  fi
  warn "Gagal install pywebview (di Linux butuh GTK/Qt/webkit2gtk). Coba install manual."
  return 1
}

run_website() {
  local port=""
  if [[ -t 0 && -z "$NONINTERACTIVE_MODE" ]]; then
    read -r -p "Port Web (kosongkan untuk default settings): " port || true
    if [[ -n "$port" ]] && ! [[ "$port" =~ ^[0-9]+$ && "$port" -ge 1 && "$port" -le 65535 ]]; then
      warn "Port tidak valid, memakai default settings."
      port=""
    fi
  fi
  local args=(--mode web)
  [[ -n "$port" ]] && args+=(--port "$port")
  info "Menjalankan Website (Web UI + REST API)..."
  "$PYTHON_BIN" "$ROOT/start.py" "${args[@]}"
}

run_app() {
  if ! ensure_desktop; then
    warn "Membuka mode Website sebagai gantinya."
    run_website
    return
  fi
  info "Menjalankan Desktop App (pywebview)..."
  "$PYTHON_BIN" "$ROOT/start.py" --mode desktop
}

# -----------------------------------------------------------------------------
# 4. Sub-menu CLI
# -----------------------------------------------------------------------------
cli_engine() {
  local dry=""
  read -r -p "Dry-run? (tidak mengirim command ke RCON) [y/N]: " dry || true
  local args=(--mode engine)
  if [[ "$dry" =~ ^[Yy]$ ]]; then
    args+=(--dry-run)
  fi
  "$PYTHON_BIN" "$ROOT/start.py" "${args[@]}"
}

cli_simulate() {
  local gift count dry
  read -r -p "Nama gift (mis. Heart Me): " gift || true
  [[ -n "$gift" ]] || { warn "Nama gift kosong."; return; }
  read -r -p "Jumlah/quantity [1]: " count || true
  read -r -p "Dry-run? [Y/n]: " dry || true
  local args=(simulate --gift "$gift" --count "${count:-1}")
  if [[ ! "$dry" =~ ^[Nn]$ ]]; then
    args+=(--dry-run)
  fi
  "$PYTHON_BIN" -m moon_gift.cli "${args[@]}"
}

cli_gifts() {
  local search
  read -r -p "Cari gift (kosongkan untuk semua): " search || true
  "$PYTHON_BIN" -m moon_gift.cli gifts list --search "$search" --limit 50
}

cli_rules_list() {
  "$PYTHON_BIN" -m moon_gift.cli rules list
}

cli_rules_add() {
  local gift command mult cooldown
  read -r -p "Nama gift: " gift || true
  read -r -p "Command (mis. give {player} apple {amount}): " command || true
  [[ -n "$gift" && -n "$command" ]] || { warn "Gift dan command wajib diisi."; return; }
  read -r -p "Multiplier [1]: " mult || true
  read -r -p "Cooldown detik [0]: " cooldown || true
  "$PYTHON_BIN" -m moon_gift.cli rules add \
    --gift "$gift" --command "$command" \
    --multiplier "${mult:-1}" --cooldown "${cooldown:-0}"
}

cli_rules_remove() {
  local id
  "$PYTHON_BIN" -m moon_gift.cli rules list
  read -r -p "ID rule yang dihapus: " id || true
  [[ -n "$id" ]] && "$PYTHON_BIN" -m moon_gift.cli rules remove "$id"
}

cli_settings() {
  "$PYTHON_BIN" -m moon_gift.cli settings show
}

cli_set_setting() {
  local key value
  read -r -p "Key (mis. tiktok_username / rcon.port): " key || true
  read -r -p "Value: " value || true
  [[ -n "$key" ]] && "$PYTHON_BIN" -m moon_gift.cli settings set "$key" "$value"
}

cli_rcon_test() {
  local cmd dry
  read -r -p "Command RCON (mis. say hello): " cmd || true
  [[ -n "$cmd" ]] || { warn "Command kosong."; return; }
  read -r -p "Dry-run? [Y/n]: " dry || true
  local args=(rcon test "$cmd")
  if [[ ! "$dry" =~ ^[Nn]$ ]]; then
    args+=(--dry-run)
  fi
  "$PYTHON_BIN" -m moon_gift.cli "${args[@]}"
}

cli_doctor() {
  "$PYTHON_BIN" -m moon_gift.cli doctor || true
}

cli_logs() {
  "$PYTHON_BIN" -m moon_gift.cli logs --limit 30
}

cli_help() {
  "$PYTHON_BIN" -m moon_gift.cli --help
}

cli_venv_shell() {
  info "Masuk ke shell dengan virtualenv aktif. Ketik 'exit' untuk kembali."
  ( # shellcheck disable=SC1091
    source "$VENV_DIR/bin/activate"
    exec "${SHELL:-bash}"
  ) || true
}

cli_menu() {
  while true; do
    printf '\n%s=== Mode CLI (giftctl) ===%s\n' "$C_BOLD" "$C_RESET"
    printf ' 1) Jalankan engine (TikTok Live listener)\n'
    printf ' 2) Simulate gift\n'
    printf ' 3) Lihat katalog gift\n'
    printf ' 4) Lihat rules\n'
    printf ' 5) Tambah rule\n'
    printf ' 6) Hapus rule\n'
    printf ' 7) Lihat settings\n'
    printf ' 8) Ubah setting\n'
    printf ' 9) Test RCON\n'
    printf '10) Doctor (cek config, katalog, RCON)\n'
    printf '11) Lihat log\n'
    printf '12) Help semua perintah CLI\n'
    printf '13) Shell di dalam virtualenv\n'
    printf ' 0) Kembali ke menu utama\n'
    local choice
    read -r -p "Pilih [0-13]: " choice || choice="0"
    case "$choice" in
      1) cli_engine ;;
      2) cli_simulate ;;
      3) cli_gifts ;;
      4) cli_rules_list ;;
      5) cli_rules_add ;;
      6) cli_rules_remove ;;
      7) cli_settings ;;
      8) cli_set_setting ;;
      9) cli_rcon_test ;;
      10) cli_doctor ;;
      11) cli_logs ;;
      12) cli_help ;;
      13) cli_venv_shell ;;
      0) break ;;
      *) warn "Pilihan tidak valid: $choice" ;;
    esac
  done
}

run_cli() {
  if [[ -t 0 && -z "$NONINTERACTIVE_MODE" ]]; then
    cli_menu
  else
    "$PYTHON_BIN" "$ROOT/start.py" --help
  fi
}

dispatch_mode() {
  case "$1" in
    web)     run_website ;;
    desktop) run_app ;;
    cli)     run_cli ;;
    *) err "Mode tidak dikenal: $1"; return 2 ;;
  esac
}

# -----------------------------------------------------------------------------
# 5. Main menu / dispatch
# -----------------------------------------------------------------------------
if [[ -n "$NONINTERACTIVE_MODE" ]]; then
  dispatch_mode "$NONINTERACTIVE_MODE"
  exit 0
fi

while true; do
  printf '\n%s========================================%s\n' "$C_BOLD" "$C_RESET"
  printf '%s   Moon Gift - Pilih cara menjalankan%s\n' "$C_BOLD" "$C_RESET"
  printf '%s========================================%s\n' "$C_BOLD" "$C_RESET"
  printf ' 1) Website  (Web UI + REST API di browser)\n'
  printf ' 2) App      (Desktop app via pywebview) (not tested yet.)\n'
  printf ' 3) CLI      (terminal / giftctl interaktif)\n'
  printf ' 4) Setup ulang dependency\n'
  printf ' 0) Keluar\n'
  read -r -p "Pilih [0-4]: " choice || choice="0"
  case "$choice" in
    1) run_website; break ;;
    2) run_app; break ;;
    3) run_cli ;;
    4) install_extras "dev" && ok "Dependency diperbarui." ;;
    0) info "Sampai jumpa!"; break ;;
    *) warn "Pilihan tidak valid: $choice" ;;
  esac
done
