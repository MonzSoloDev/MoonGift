"""Plugin contoh: catat live chat dan sapa penonton baru."""

from __future__ import annotations

NAME = "Welcome Chat"
VERSION = "1.0.0"
DESCRIPTION = "Log pesan live chat penonton dan sapa penonton tertentu."

SEEN: set[str] = set()


def on_load(ctx) -> None:
    SEEN.clear()
    ctx.log("Welcome Chat aktif")


def on_chat(message, ctx) -> None:
    username = str(message.get("username", "viewer"))
    text = str(message.get("message", ""))
    ctx.log(f"chat {username}: {text}")
    if username not in SEEN:
        SEEN.add(username)
        ctx.say(f"Selamat datang di live, {username}!")


def on_unload(ctx) -> None:
    SEEN.clear()
    ctx.log("Welcome Chat dilepas")
