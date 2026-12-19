"""Plugin contoh: umumkan gift yang masuk lewat chat Minecraft."""

from __future__ import annotations

NAME = "Gift Announcer"
VERSION = "1.0.0"
DESCRIPTION = "Umumkan gift yang masuk ke chat Minecraft dengan pesan yang ramah."


def on_load(ctx) -> None:
    ctx.log("Gift Announcer aktif")


def on_gift(event, ctx) -> None:
    username = event.get("username", "viewer")
    gift = event.get("gift_name", "gift")
    count = event.get("repeat_count") or event.get("quantity") or 1
    ctx.say(f"Terima kasih {username} sudah mengirim {count}x {gift}!")


def on_unload(ctx) -> None:
    ctx.log("Gift Announcer dilepas")
