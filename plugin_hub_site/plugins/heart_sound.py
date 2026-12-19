"""Plugin contoh: bunyikan lonceng saat gift Heart Me masuk."""

from __future__ import annotations

NAME = "Heart Sound"
VERSION = "1.0.0"
DESCRIPTION = "Putar suara lonceng di Minecraft setiap kali gift Heart Me masuk."


def on_load(ctx) -> None:
    ctx.log("Heart Sound aktif")


def on_gift(event, ctx) -> None:
    if event.get("gift_name") == "Heart Me":
        ctx.play_sound("block.note_block.bell", pitch=1.2, volume=1.0)


def on_unload(ctx) -> None:
    ctx.log("Heart Sound dilepas")
