"""Antarmuka baris perintah ``giftctl`` (memakai Click).

Semua perintah CLI hanya pembungkus tipis dari ``GiftService``; logika
utama tetap di modul masing-masing.
"""

from __future__ import annotations

import asyncio
import json
import signal

import click
from pydantic import ValidationError

from moon_gift.app import GiftService
from moon_gift.config import resolve_path
from moon_gift.errors import MoonGiftError
from moon_gift.models import Rule
from moon_gift.soundboard import SoundEntry


def _service(dry_run: bool = False) -> GiftService:
    """Buat service baru dari settings aktif (env MOON_GIFT_SETTINGS)."""
    return GiftService(dry_run=dry_run)


def _print(data) -> None:
    """Tampilkan hasil: string apa adanya, selain itu JSON rapi."""
    if isinstance(data, str):
        click.echo(data)
    else:
        click.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _parse_value(value: str):
    """Ubah teks CLI menjadi angka/boolean/JSON bila bisa; kalau tidak, tetap teks."""
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _nested_patch(key: str, value) -> dict:
    """Ubah ``"rcon.port"`` menjadi ``{"rcon": {"port": value}}``."""
    patch: dict = {}
    cursor = patch
    for part in key.split(".")[:-1]:
        cursor[part] = {}
        cursor = cursor[part]
    cursor[key.split(".")[-1]] = value
    return patch


@click.group()
def cli() -> None:
    """Moon Gift: TikTok Live gift -> Minecraft command."""


# --- settings ---------------------------------------------------------------
@cli.group()
def settings() -> None:
    """Lihat dan ubah settings."""


@settings.command("show")
def settings_show() -> None:
    """Tampilkan settings (password RCON disamarkan)."""
    _print(_service().get_settings())


@settings.command("set")
@click.argument("key")
@click.argument("value")
def settings_set(key: str, value: str) -> None:
    """Ubah satu nilai, misalnya: giftctl settings set rcon.port 25576."""
    service = _service()
    _print(service.update_settings(_nested_patch(key, _parse_value(value))))


# --- gifts ------------------------------------------------------------------
@cli.group()
def gifts() -> None:
    """Katalog gift TikTok."""


@gifts.command("list")
@click.option("--search", default="", help="Cari nama gift")
@click.option("--limit", default=50, type=int)
def gifts_list(search: str, limit: int) -> None:
    """Cari gift di katalog."""
    service = _service()
    _print(service.catalog.search(search, limit))


@gifts.command("refresh")
@click.option("--username", default=None)
def gifts_refresh(username: str | None) -> None:
    """Ambil ulang katalog gift dari TikTok Live."""
    service = _service()
    try:
        result = asyncio.run(service.refresh_gifts(username))
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    _print(result)


# --- rules ------------------------------------------------------------------
@cli.group()
def rules() -> None:
    """Aturan gift -> command."""


@rules.command("list")
def rules_list() -> None:
    """Tampilkan semua rule."""
    service = _service()
    _print([rule.model_dump(mode="json") for rule in service.store.list()])


@rules.command("add")
@click.option("--gift", "gift_name", default=None)
@click.option("--gift-id", default=None, type=int)
@click.option("--command", "command", required=True)
@click.option("--multiplier", default=1, type=int)
@click.option("--cooldown", default=0, type=int)
@click.option("--min-quantity", default=1, type=int)
def rules_add(gift_name, gift_id, command, multiplier, cooldown, min_quantity) -> None:
    """Tambah rule baru."""
    service = _service()
    try:
        rule = Rule(
            gift_name=gift_name,
            gift_id=gift_id,
            command=command,
            multiplier=multiplier,
            cooldown_seconds=cooldown,
            min_quantity=min_quantity,
        )
        created = service.store.create(rule)
    except (ValidationError, MoonGiftError) as exc:
        raise click.ClickException(str(exc)) from exc
    _print(created.model_dump(mode="json"))


@rules.command("edit")
@click.argument("rule_id")
@click.option("--command", "command", default=None)
@click.option("--multiplier", default=None, type=int)
@click.option("--cooldown", default=None, type=int)
@click.option("--min-quantity", default=None, type=int)
def rules_edit(rule_id, command, multiplier, cooldown, min_quantity) -> None:
    """Ubah sebagian field rule berdasarkan ID."""
    service = _service()
    # Hanya field yang benar-benar diberikan yang dimasukkan ke patch.
    patch = {
        key: value
        for key, value in (
            ("command", command),
            ("multiplier", multiplier),
            ("cooldown_seconds", cooldown),
            ("min_quantity", min_quantity),
        )
        if value is not None
    }
    try:
        _print(service.store.update(rule_id, patch).model_dump(mode="json"))
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc


@rules.command("remove")
@click.argument("rule_id")
def rules_remove(rule_id: str) -> None:
    """Hapus rule berdasarkan ID."""
    service = _service()
    try:
        service.store.delete(rule_id)
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc
    _print({"deleted": rule_id})


@rules.command("toggle")
@click.argument("rule_id")
def rules_toggle(rule_id: str) -> None:
    """Aktifkan/nonaktifkan rule."""
    service = _service()
    try:
        _print(service.store.toggle(rule_id).model_dump(mode="json"))
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc


# --- rcon -------------------------------------------------------------------
@cli.group()
def rcon() -> None:
    """Operasi RCON ke server Minecraft."""


@rcon.command("test")
@click.argument("command")
@click.option("--dry-run", is_flag=True)
def rcon_test(command: str, dry_run: bool) -> None:
    """Validasi lalu kirim satu command (atau simulasi dengan --dry-run)."""
    service = _service(dry_run=dry_run)
    try:
        _print(service.rcon_test(command))
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc


@rcon.command("ping")
def rcon_ping() -> None:
    """Cek apakah server RCON bisa dihubungi."""
    service = _service()
    _print({"ok": service.rcon.ping()})


# --- livechat ---------------------------------------------------------------
@cli.group()
def livechat() -> None:
    """Live chat TikTok (buffer di memori)."""


@livechat.command("show")
@click.option("--limit", default=50, type=int)
def livechat_show(limit: int) -> None:
    """Tampilkan chat terbaru."""
    _print(_service().livechat_list(limit))


@livechat.command("say")
@click.argument("username")
@click.argument("message")
def livechat_say(username: str, message: str) -> None:
    """Masukkan chat uji lewat pipeline yang sama dengan TikTok."""
    try:
        entry = asyncio.run(_service().simulate_chat(username, message))
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc
    _print(entry)


@livechat.command("clear")
def livechat_clear() -> None:
    """Kosongkan buffer live chat."""
    service = _service()
    service.livechat_clear()
    _print({"cleared": True})


# --- music ------------------------------------------------------------------
@cli.group()
def music() -> None:
    """Pengganti musik latar Minecraft."""


def _print_music_tracks() -> None:
    """Cetak daftar trek yang tersedia (dipakai ``tracks`` dan alias ``list``)."""
    service = _service()
    _print({"items": service.music_tracks(), "current": service.music.current})


@music.command("tracks")
def music_tracks() -> None:
    """Tampilkan daftar trek yang tersedia."""
    _print_music_tracks()


@music.command("list")
def music_list() -> None:
    """Alias dari ``music tracks``."""
    _print_music_tracks()


@music.command("add")
@click.option("--name", "label", required=True, help="Nama tampilan trek")
@click.option("--sound", default=None, help="Sound ID, mis. music.game atau mypack:lagu_saya")
@click.option(
    "--file", "audio_file", type=click.Path(exists=True, dir_okay=False), default=None,
    help="File audio unggahan (mis. lagu.mp3) yang diputar di browser",
)
@click.option("--id", "track_id", default=None, help="Id trek (opsional, otomatis dari nama)")
@click.option("--description", default="", help="Keterangan singkat")
@click.option("--disabled", is_flag=True, help="Tambahkan dalam keadaan nonaktif")
def music_add(
    label: str,
    sound: str | None,
    audio_file: str | None,
    track_id: str | None,
    description: str,
    disabled: bool,
) -> None:
    """Tambah lagu/trek baru: sound Minecraft (--sound) atau file audio (--file)."""
    if bool(sound) == bool(audio_file):
        raise click.ClickException("Isi salah satu: --sound atau --file")
    service = _service()
    try:
        if audio_file:
            path = resolve_path(audio_file)
            with path.open("rb") as handle:
                created = service.music_create_file(
                    label, path.name, handle, description=description,
                    track_id=track_id, enabled=not disabled,
                )
        else:
            created = service.music_create(
                label, str(sound), description, track_id, enabled=not disabled
            )
        _print(created)
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc


@music.command("edit")
@click.argument("track_id")
@click.option("--name", "label", default=None)
@click.option("--sound", default=None)
@click.option("--file", "audio_file", type=click.Path(exists=True, dir_okay=False), default=None,
              help="Ganti file audio trek (trek menjadi tipe file)")
@click.option("--description", default=None)
def music_edit(
    track_id: str,
    label: str | None,
    sound: str | None,
    audio_file: str | None,
    description: str | None,
) -> None:
    """Ubah nama, sound, file audio, atau keterangan trek berdasarkan id."""
    if sound is not None and audio_file is not None:
        raise click.ClickException("Tidak bisa memakai --sound dan --file bersamaan")
    service = _service()
    patch = {
        key: value
        for key, value in (
            ("label", label),
            ("sound", sound),
            ("description", description),
        )
        if value is not None
    }
    try:
        updated = None
        if audio_file:
            path = resolve_path(audio_file)
            with path.open("rb") as handle:
                updated = service.music_replace_audio(track_id, path.name, handle)
        if patch:
            updated = service.music_update(track_id, patch)
        if updated is None:
            updated = service.music_update(track_id, {})
        _print(updated)
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@music.command("remove")
@click.argument("track_id")
def music_remove(track_id: str) -> None:
    """Hapus trek musik berdasarkan id."""
    try:
        _service().music_delete(track_id)
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc
    _print({"deleted": track_id})


@music.command("toggle")
@click.argument("track_id")
def music_toggle(track_id: str) -> None:
    """Aktifkan/nonaktifkan trek musik."""
    try: _print(_service().music_toggle(track_id))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@music.command("reset")
def music_reset() -> None:
    """Kembalikan daftar trek ke bawaan."""
    _print({"items": _service().music_reset()})


@music.command("play")
@click.argument("track")
@click.option("--player", default="@a")
@click.option("--dry-run", is_flag=True)
def music_play(track: str, player: str, dry_run: bool) -> None:
    """Putar trek (id pendek atau nama sound seperti minecraft:music.game)."""
    try: _print(_service(dry_run=dry_run).music_play(track, player))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@music.command("stop")
@click.option("--player", default="@a")
@click.option("--dry-run", is_flag=True)
def music_stop(player: str, dry_run: bool) -> None:
    """Hentikan musik."""
    try: _print(_service(dry_run=dry_run).music_stop(player))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


# --- soundboard -------------------------------------------------------------
@cli.group()
def soundboard() -> None:
    """Efek suara cepat (manual atau terikat gift)."""


@soundboard.command("list")
def soundboard_list() -> None:
    """Tampilkan semua entri soundboard."""
    _print(_service().soundboard_list())


@soundboard.command("add")
@click.option("--name", required=True)
@click.option("--sound", default=None, help="Sound ID Minecraft, mis. block.note_block.bell")
@click.option(
    "--file", "audio_file", type=click.Path(exists=True, dir_okay=False), default=None,
    help="File audio unggahan (mis. soundboard.mp3) yang diputar di browser",
)
@click.option("--pitch", default=1.0, type=float)
@click.option("--volume", default=1.0, type=float)
@click.option("--gift", "gift_name", default=None)
def soundboard_add(
    name: str,
    sound: str | None,
    audio_file: str | None,
    pitch: float,
    volume: float,
    gift_name: str | None,
) -> None:
    """Tambah tombol soundboard: sound Minecraft (--sound) atau file audio (--file)."""
    if bool(sound) == bool(audio_file):
        raise click.ClickException("Isi salah satu: --sound atau --file")
    service = _service()
    try:
        if audio_file:
            path = resolve_path(audio_file)
            with path.open("rb") as handle:
                created = service.soundboard_create_file(
                    name, path.name, handle,
                    volume=volume, pitch=pitch, gift_name=gift_name,
                )
        else:
            entry = SoundEntry(name=name, sound=str(sound), pitch=pitch, volume=volume, gift_name=gift_name)
            created = service.soundboard_create_entry(entry)
        _print(created)
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc
    except Exception as exc: raise click.ClickException(str(exc)) from exc


@soundboard.command("play")
@click.argument("entry_id")
@click.option("--dry-run", is_flag=True)
def soundboard_play(entry_id: str, dry_run: bool) -> None:
    """Putar satu tombol soundboard sekarang."""
    try: _print(_service(dry_run=dry_run).soundboard_play(entry_id))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@soundboard.command("remove")
@click.argument("entry_id")
def soundboard_remove(entry_id: str) -> None:
    """Hapus entri soundboard."""
    service = _service()
    try: service.soundboard.delete(entry_id)
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc
    _print({"deleted": entry_id})


@soundboard.command("toggle")
@click.argument("entry_id")
def soundboard_toggle(entry_id: str) -> None:
    """Aktif/nonaktifkan entri soundboard."""
    try: _print(_service().soundboard.toggle(entry_id).model_dump(mode="json"))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


# --- plugins ----------------------------------------------------------------
@cli.group()
def plugins() -> None:
    """Plugin Hub & Plugin Maker."""


@plugins.command("list")
def plugins_list() -> None:
    """Tampilkan plugin yang terdeteksi."""
    service = _service()
    _print(service.plugins.list_plugins())


@plugins.command("create")
@click.argument("name")
@click.option("--description", default="")
def plugins_create(name: str, description: str) -> None:
    """Buat file plugin baru dari template."""
    try: _print(_service().plugin_create(name, description))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@plugins.command("enable")
@click.argument("plugin_id")
def plugins_enable(plugin_id: str) -> None:
    """Aktifkan dan muat plugin."""
    try: _print(_service().plugin_enable(plugin_id))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@plugins.command("disable")
@click.argument("plugin_id")
def plugins_disable(plugin_id: str) -> None:
    """Nonaktifkan dan lepas plugin."""
    try: _print(_service().plugin_disable(plugin_id))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@plugins.command("reload")
@click.argument("plugin_id")
def plugins_reload(plugin_id: str) -> None:
    """Muat ulang plugin."""
    try: _print(_service().plugin_reload(plugin_id))
    except MoonGiftError as exc: raise click.ClickException(str(exc)) from exc


@plugins.group("hub")
def plugins_hub() -> None:
    """Katalog & unduhan plugin dari website statis Plugin Hub (localhost)."""


@plugins_hub.command("list")
def plugins_hub_list() -> None:
    """Tampilkan katalog plugin yang tersedia di website Plugin Hub."""
    service = _service()
    try:
        items = service.plugin_hub_catalog()
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc
    _print({"url": service.settings.plugin_hub_url, "items": items})


@plugins_hub.command("install")
@click.argument("plugin_id")
@click.option("--overwrite", is_flag=True, help="Timpa plugin yang sudah ada")
def plugins_hub_install(plugin_id: str, overwrite: bool) -> None:
    """Unduh dan pasang plugin dari website Plugin Hub."""
    service = _service()
    try:
        _print(service.plugin_hub_install(plugin_id, overwrite=overwrite))
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc


# --- simulate / run / logs / doctor ----------------------------------------
@cli.command("simulate")
@click.option("--gift", "gift_name", required=True)
@click.option("--count", "quantity", default=1, type=int)
@click.option("--username", default="simulator")
@click.option("--diamond", "diamond_count", default=None, type=int)
@click.option("--dry-run", is_flag=True)
def simulate_cmd(gift_name, quantity, username, diamond_count, dry_run) -> None:
    """Proses gift palsu tanpa TikTok Live."""
    service = _service(dry_run=dry_run)
    result = asyncio.run(
        service.simulate(
            gift_name, quantity=quantity, username=username, diamond_count=diamond_count
        )
    )
    _print(result.model_dump(mode="json"))


@cli.command("run")
@click.option("--username", default=None)
@click.option("--dry-run", is_flag=True)
def run_cmd(username: str | None, dry_run: bool) -> None:
    """Jalankan listener TikTok Live sampai Ctrl+C."""
    service = _service(dry_run=dry_run)

    async def runner() -> None:
        await service.start_engine(username)
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass  # Windows tidak mendukung add_signal_handler
        click.echo("Engine berjalan. Tekan Ctrl+C untuk berhenti.")
        await stop_event.wait()
        await service.stop_engine()

    try:
        asyncio.run(runner())
    except MoonGiftError as exc:
        raise click.ClickException(str(exc)) from exc


@cli.command("logs")
@click.option("--limit", default=50, type=int)
def logs_cmd(limit: int) -> None:
    """Tampilkan baris terakhir log aplikasi (atau event di memori)."""
    service = _service()
    log_path = resolve_path(service.settings.log_dir) / "moon_gift.log"
    if log_path.exists():
        lines = log_path.read_text(encoding="UTF-8", errors="replace").splitlines()[-limit:]
        for line in lines:
            click.echo(line)
        return
    _print(service.bus.recent()[-limit:])


@cli.command("doctor")
def doctor_cmd() -> None:
    """Cek kesehatan config, katalog, RCON, rule, dan engine."""
    service = _service()
    checks = service.doctor()
    _print(checks)
    if not all(check.get("ok") for check in checks.values()):
        raise click.exceptions.Exit(1)


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
