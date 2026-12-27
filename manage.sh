#!/usr/bin/env bash
# =============================================================================
# Moon Gift - satu skrip manajemen (start / setup / uninstall / update).
# Antarmuka yang tersisa hanya server Web/Dashboard (FastAPI + Uvicorn).
#
# Pemakaian interaktif : ./manage.sh
# Pemakaian langsung   : ./manage.sh start|setup|uninstall|update
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VENV_DIR="${MOON_GIFT_VENV:-$ROOT/.venv}"
PYTHON_BIN="$VENV_DIR/bin/python"
PIP_BIN="$VENV_DIR/bin/pip"
PYTHON_MIN_MAJOR=3
PYTHON_MIN_MINOR=11

if [[ -t 1 ]]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_CYAN=$'\033[36m'
  C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'
else
  C_RESET=""; C_BOLD=""; C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""
fi

info() { printf '%s[INFO]%s %s\n' "$C_CYAN" "$C_RESET" "$*"; }
ok()   { printf '%s[OK]%s   %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '%s[WARN]%s %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
err()  { printf '%s[ERR]%s  %s\n' "$C_RED" "$C_RESET" "$*" >&2; }

check_python() {
  local candidate
  for candidate in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c \
      "import sys; raise SystemExit(0 if sys.version_info >= ($PYTHON_MIN_MAJOR, $PYTHON_MIN_MINOR) else 1)" \
      >/dev/null 2>&1; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}

venv_ready() {
  [[ -x "$PYTHON_BIN" ]] && "$PYTHON_BIN" -c \
    "import sys; raise SystemExit(0 if sys.version_info >= ($PYTHON_MIN_MAJOR, $PYTHON_MIN_MINOR) else 1)" \
    >/dev/null 2>&1
}

ensure_venv_pip() {
  if "$PYTHON_BIN" -m pip --version >/dev/null 2>&1; then
    return 0
  fi
  info "Virtualenv belum punya pip; memasang pip lewat ensurepip..."
  if "$PYTHON_BIN" -m ensurepip --upgrade >/dev/null 2>&1 \
    && "$PYTHON_BIN" -m pip --version >/dev/null 2>&1; then
    ok "pip berhasil dipasang di virtualenv."
    return 0
  fi
  warn "ensurepip gagal; membuat ulang virtualenv..."
  local system_python
  system_python="$(check_python)" || return 1
  rm -rf "$VENV_DIR"
  "$system_python" -m venv "$VENV_DIR" || return 1
  "$PYTHON_BIN" -m pip --version >/dev/null 2>&1
}

setup_program() {
  info "Menyiapkan environment Python untuk Moon Gift..."
  local system_python
  if ! system_python="$(check_python)"; then
    err "Python >= ${PYTHON_MIN_MAJOR}.${PYTHON_MIN_MINOR} tidak ditemukan. Install Python terlebih dahulu."
    return 1
  fi
  ok "Python ditemukan: $system_python ($("$system_python" --version 2>&1))"

  if venv_ready; then
    ok "Virtualenv sudah ada: $VENV_DIR"
  else
    if [[ -d "$VENV_DIR" ]]; then
      warn "Virtualenv lama tidak valid, membuat ulang: $VENV_DIR"
      rm -rf "$VENV_DIR"
    fi
    info "Membuat virtualenv di $VENV_DIR ..."
    if ! "$system_python" -m venv "$VENV_DIR"; then
      err "Gagal membuat virtualenv. Pastikan modul venv tersedia (mis. apt install python3-venv)."
      return 1
    fi
    ok "Virtualenv dibuat."
  fi

  if ! ensure_venv_pip; then
    err "Gagal menyiapkan pip di virtualenv $VENV_DIR. Pastikan modul ensurepip/venv tersedia."
    return 1
  fi

  info "Menginstall dependency project (editable)..."
  if ! "$PYTHON_BIN" -m pip install --upgrade pip >/dev/null 2>&1; then
    warn "Gagal memperbarui pip (lanjut dengan versi yang terpasang)."
  fi
  if ! "$PYTHON_BIN" -m pip install -e .; then
    err "Gagal menginstall dependency. Periksa koneksi internet, proxy, atau izin folder lalu coba lagi."
    return 1
  fi
  ok "Setup selesai. Jalankan menu 1 (Start program) untuk membuka server Web/Dashboard."
}

start_program() {
  if ! venv_ready || ! "$PYTHON_BIN" -c "import api, uvicorn" >/dev/null 2>&1; then
    warn "Environment belum siap; menjalankan setup terlebih dahulu."
    setup_program || return 1
  fi
  info "Menjalankan server Web/Dashboard Moon Gift (Ctrl+C untuk berhenti)..."
  local host port
  host="$(MOON_GIFT_ROOT="$ROOT" "$PYTHON_BIN" -c "from config import ConfigManager; print(ConfigManager().load().server_web.alamat)" 2>/dev/null || echo 127.0.0.1)"
  port="$(MOON_GIFT_ROOT="$ROOT" "$PYTHON_BIN" -c "from config import ConfigManager; print(ConfigManager().load().server_web.port)" 2>/dev/null || echo 8000)"
  if [[ "$host" == "0.0.0.0" || "$host" == "::" ]]; then host="127.0.0.1"; fi
  info "Dashboard: http://${host}:${port}/  |  Docs: http://${host}:${port}/docs"
  MOON_GIFT_ROOT="$ROOT" exec "$PYTHON_BIN" -m api
}

uninstall_program() {
  local answer
  if [[ -t 0 ]]; then
    read -r -p "Hapus virtualenv & artefak build Moon Gift? Data (data/) tetap disimpan. [y/N]: " answer || answer=""
    if [[ ! "$answer" =~ ^[Yy]$ ]]; then
      info "Uninstall dibatalkan."
      return 0
    fi
  fi
  info "Menghapus environment dan artefak build..."
  rm -rf "$VENV_DIR" "$ROOT"/src/*.egg-info "$ROOT"/build "$ROOT"/dist "$ROOT"/.pytest_cache "$ROOT"/.ruff_cache
  find "$ROOT/src" "$ROOT/tests" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
  ok "Uninstall selesai. Folder data/ tidak dihapus."
}

update_program() {
  info "Memperbarui program..."
  if [[ -d "$ROOT/.git" ]] && command -v git >/dev/null 2>&1; then
    info "Mengambil update terbaru dari remote..."
    if git -C "$ROOT" fetch --prune; then
      if [[ -n "$(git -C "$ROOT" status --porcelain)" ]]; then
        warn "Ada perubahan lokal; menyimpan sementara (git stash)..."
        git -C "$ROOT" stash push -u -m "auto-stash sebelum update $(date +%Y%m%d-%H%M%S)" >/dev/null || true
      fi
      info "Menjalankan git pull --ff-only..."
      if ! git -C "$ROOT" pull --ff-only; then
        warn "Fast-forward gagal; mencoba git pull --rebase..."
        if ! git -C "$ROOT" pull --rebase; then
          err "git pull gagal. Periksa konflik git secara manual."
          return 1
        fi
      fi
    else
      warn "git fetch gagal (periksa koneksi/remote). Melanjutkan update dependency."
    fi
  else
    warn "Folder .git tidak ditemukan; lewati git pull."
  fi
  if ! venv_ready; then
    setup_program || return 1
  fi
  if ! ensure_venv_pip; then
    err "Gagal menyiapkan pip di virtualenv $VENV_DIR."
    return 1
  fi
  info "Memperbarui dependency..."
  if ! "$PYTHON_BIN" -m pip install --upgrade -e .; then
    err "Gagal memperbarui dependency."
    return 1
  fi
  ok "Update selesai. Jalankan ulang program lewat menu 1."
}

show_menu() {
  printf '\n%s========================================%s\n' "$C_BOLD" "$C_RESET"
  printf '%s        Moon Gift - Menu Manajemen      %s\n' "$C_BOLD" "$C_RESET"
  printf '%s========================================%s\n' "$C_BOLD" "$C_RESET"
  printf ' 1) Start program\n'
  printf ' 2) Setup program\n'
  printf ' 3) Uninstall program\n'
  printf ' 4) Update program\n'
  printf ' 0) Keluar\n'
}

main() {
  if [[ $# -gt 0 ]]; then
    case "$1" in
      start) start_program ;;
      setup) setup_program ;;
      uninstall) uninstall_program ;;
      update) update_program ;;
      -h|--help) sed -n '1,12p' "$0" ;;
      *) err "Perintah tidak dikenal: $1 (pakai: start|setup|uninstall|update)"; return 2 ;;
    esac
    return $?
  fi

  while true; do
    show_menu
    local choice
    read -r -p "Pilih [0-4]: " choice || choice="0"
    case "$choice" in
      1) start_program || warn "Program berhenti dengan error." ;;
      2) setup_program || warn "Setup gagal." ;;
      3) uninstall_program || warn "Uninstall gagal." ;;
      4) update_program || warn "Update gagal." ;;
      0) info "Sampai jumpa!"; break ;;
      *) warn "Pilihan tidak valid: $choice" ;;
    esac
  done
}

main "$@"
