"""Keamanan command Minecraft dan penggantian placeholder template.

Ini lapisan pelindung: command berasal dari aturan buatan pengguna dan
sebagian nilainya berasal dari event TikTok. Sebelum dikirim ke RCON,
command harus lolos whitelist, bebas karakter kontrol, dan placeholder-nya
dikenal.
"""

from __future__ import annotations

import re

from errors import CommandError

MAX_COMMAND_LENGTH = 256

# Hanya command dengan awalan di daftar ini yang boleh dijalankan.
SAFE_PREFIXES = frozenset(
    {
        "give",
        "summon",
        "effect",
        "say",
        "title",
        "playsound",
        "stopsound",
        "time",
        "weather",
        "tp",
        "teleport",
        "execute",
        "particle",
        "tellraw",
        "setblock",
        "fill",
        "locate",
        "list",
        "seed",
        "help",
        "msg",
        "tell",
    }
)

# Command administratif/berbahaya yang selalu ditolak, kapan pun muncul.
BLOCKED_TOKENS = frozenset(
    {
        "stop",
        "op",
        "deop",
        "ban",
        "ban-ip",
        "pardon",
        "kick",
        "whitelist",
        "reload",
        "restart",
        "save-off",
        "save-on",
        "save-all",
        "publish",
        "perf",
        "spark",
        "debug",
        "jfr",
        "function",
        "datapack",
        "gamerule",
        "difficulty",
        "defaultgamemode",
        "setidletimeout",
        "setworldspawn",
        "spawnpoint",
    }
)

PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
ALLOWED_PLACEHOLDERS = frozenset({"player", "gift", "diamond", "count", "username", "amount"})
CONTROL_CHARS = ("\n", "\r", "\x00", "\t")


def _has_control_chars(text: str) -> bool:
    """True kalau ada newline/tab/null (bisa dipakai menyisipkan command lain)."""
    return any(ch in text for ch in CONTROL_CHARS)


def _check_tokens(command: str) -> None:
    """Tolak token terlarang, termasuk command di dalam ``execute ... run``."""
    tokens = [token.strip().strip("/").lower() for token in command.split() if token.strip()]
    for token in tokens:
        if token in BLOCKED_TOKENS: raise CommandError(f"Command mengandung token terlarang: {token}")

    # Contoh: "execute as @p run give ..." -> bagian setelah "run" juga dicek.
    if not tokens or tokens[0] != "execute" or "run" not in tokens: return
    run_index = tokens.index("run")
    if run_index + 1 >= len(tokens): raise CommandError("execute tanpa command setelah run")
    subcommand = tokens[run_index + 1]
    if subcommand not in SAFE_PREFIXES: raise CommandError(f"Sub-command execute tidak diizinkan: {subcommand}")


def validate_command(command: str) -> str:
    """Pastikan command aman; kembalikan bentuk bersihnya atau lempar CommandError."""
    command = command.strip()
    if command.startswith("/"): command = command[1:].strip()  # pengguna biasa menulis "/give ..."
    if not command: raise CommandError("Command tidak boleh kosong")
    if len(command) > MAX_COMMAND_LENGTH: raise CommandError(f"Command terlalu panjang (maks {MAX_COMMAND_LENGTH} karakter)")
    if _has_control_chars(command): raise CommandError("Command mengandung karakter kontrol")

    prefix = command.split()[0].lower()
    if prefix in BLOCKED_TOKENS: raise CommandError(f"Command terlarang: {prefix}")
    if prefix not in SAFE_PREFIXES: raise CommandError(f"Command tidak ada di whitelist: {prefix}")
    _check_tokens(command)
    return command


def _clean_value(value: object, name: str) -> str:
    """Ubah nilai placeholder menjadi teks dan tolak karakter kontrol."""
    if _has_control_chars(str(value).strip()): raise CommandError(f"Nilai placeholder {name} mengandung karakter kontrol")
    return str(value).strip()


def render_template(template: str, context: dict[str, object]) -> str:
    """Isi ``{player}``, ``{gift}``, ``{amount}``, dll lalu validasi hasilnya.

    Placeholder tak dikenal atau nilai yang berisi newline akan ditolak.
    """

    def replace(match: re.Match) -> str:
        """Ganti satu kecocokan placeholder dengan nilai konteks yang sudah dibersihkan."""
        name = match.group(1)
        if name not in ALLOWED_PLACEHOLDERS: raise CommandError(f"Placeholder tidak dikenal: {{{name}}}")
        if name not in context: raise CommandError(f"Placeholder tidak tersedia: {{{name}}}")
        return _clean_value(context[name], name)
    return validate_command(PLACEHOLDER_RE.sub(replace, template))
