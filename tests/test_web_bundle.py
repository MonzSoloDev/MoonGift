"""Test untuk utilitas zip/unzip folder web (web_bundle.py)."""

from __future__ import annotations

import zipfile

import pytest

from moon_gift.web_bundle import unzip_web_folder, zip_web_folder


def test_zip_and_unzip_roundtrip(tmp_path):
    web_src = tmp_path / "web_src"
    (web_src / "assets").mkdir(parents=True)
    (web_src / "index.html").write_text("<h1>Original</h1>", encoding="utf-8")
    (web_src / "assets" / "styles.css").write_text("body { color: #fff; }", encoding="utf-8")

    zip_file = tmp_path / "bundle" / "web.zip"
    created = zip_web_folder(zip_file, web_src)
    assert created.is_file()

    web_dst = tmp_path / "web_dst"
    web_dst.mkdir()
    (web_dst / "index.html").write_text("<h1>Old</h1>", encoding="utf-8")

    unzip_web_folder(created, web_dst, backup=True)

    assert (web_dst / "index.html").read_text(encoding="utf-8") == "<h1>Original</h1>"
    assert (web_dst / "assets" / "styles.css").read_text(encoding="utf-8") == "body { color: #fff; }"
    assert (tmp_path / "web_dst.bak" / "index.html").read_text(encoding="utf-8") == "<h1>Old</h1>"


def test_unzip_blocks_zip_slip(tmp_path):
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../outside.txt", "malicious")

    target = tmp_path / "web_dst"
    with pytest.raises(ValueError, match="Path tidak aman"):
        unzip_web_folder(bad_zip, target, backup=False)
