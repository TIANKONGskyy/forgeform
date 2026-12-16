"""Installer path rules: non-C default, desktop -> one ForgeForm folder, no drive-root scatter."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from boot import ff_boot

ROOT = Path(__file__).resolve().parent.parent
PS1 = ROOT / "boot" / "install_paths.ps1"


def test_normalize_desktop_and_home(tmp_path):
    desktop = tmp_path / "Desktop"
    home = tmp_path / "Home"
    desktop.mkdir()
    home.mkdir()
    assert ff_boot.normalize_dest(desktop, desktop=desktop, home=home) == desktop / "ForgeForm"
    assert ff_boot.normalize_dest(desktop / "ForgeForm", desktop=desktop, home=home) == desktop / "ForgeForm"
    assert ff_boot.normalize_dest(desktop / "MyScene", desktop=desktop, home=home) == desktop / "MyScene"
    assert ff_boot.normalize_dest(home, desktop=desktop, home=home) == home / "ForgeForm"
    assert ff_boot.normalize_dest(desktop / "ForgeForm" / "sub", desktop=desktop, home=home) == desktop / "ForgeForm" / "sub"


def test_normalize_drive_root():
    if os.name == "nt":
        assert ff_boot.normalize_dest("D:\\") == Path("D:/ForgeForm")
        assert ff_boot.normalize_dest("C:\\") == Path("C:/ForgeForm")
    else:
        assert ff_boot.normalize_dest("/") == Path("/ForgeForm")


def test_choose_default_prefers_non_c(tmp_path):
    home = tmp_path / "Home"
    # D: wins when >= 30GB.
    assert ff_boot.choose_default_dest([("C", 200), ("D", 100)], home=home) == Path("D:/ForgeForm")
    # D: too small but another non-C drive has room -> other non-C.
    assert ff_boot.choose_default_dest([("C", 200), ("D", 20), ("E", 40)], home=home) == Path("E:/ForgeForm")
    # 10-30GB non-C is still preferred over C.
    assert ff_boot.choose_default_dest([("C", 200), ("D", 20)], home=home) == Path("D:/ForgeForm")
    # Only C has usable room -> user profile fallback (not Desktop, not C:\).
    assert ff_boot.choose_default_dest([("C", 200), ("D", 1), ("E", 2)], home=home) == home / "ForgeForm"
    assert ff_boot.choose_default_dest([("C", 200)], home=home) == home / "ForgeForm"


def test_install_into_desktop_creates_single_folder(tmp_path, monkeypatch):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(ff_boot, "_desktop_dir", lambda: desktop)
    # Minimal source tar with one top-level dir.
    src = tmp_path / "src" / "forgeform-v-test"
    src.mkdir(parents=True)
    (src / "app.py").write_text("print('ok')", encoding="utf-8")
    (src / "VERSION").write_text("v-test", encoding="utf-8")
    tar_path = tmp_path / "forgeform-v-test.tar"
    with tarfile.open(tar_path, "w") as tf:
        tf.add(src, arcname="forgeform-v-test")
    rc = ff_boot.install("v-test", desktop, local=str(tar_path))
    assert rc == 0
    # Everything is inside Desktop/ForgeForm; nothing scattered on Desktop.
    assert (desktop / "ForgeForm" / "app.py").is_file()
    assert (desktop / "ForgeForm" / "VERSION").is_file()
    top = {p.name for p in desktop.iterdir()}
    assert top == {"ForgeForm"}, top


def _ps(cmd: str) -> dict:
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
         f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; . '{PS1}'; ({cmd}) | ConvertTo-Json -Compress"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert r.returncode == 0, r.stderr[-1000:]
    return json.loads(r.stdout.strip())


def test_ps_default_dest_and_desktop_resolution(tmp_path):
    desktop = tmp_path / "Desktop"
    home = tmp_path / "Home"
    desktop.mkdir()
    home.mkdir()
    cases = [
        ("@(@{Name='C';Root='C:\\';Free=200GB;Type='Fixed'}, @{Name='D';Root='D:\\';Free=100GB;Type='Fixed'})", "D:\\ForgeForm"),
        ("@(@{Name='C';Root='C:\\';Free=200GB;Type='Fixed'}, @{Name='D';Root='D:\\';Free=20GB;Type='Fixed'}, @{Name='E';Root='E:\\';Free=40GB;Type='Fixed'})", "E:\\ForgeForm"),
        ("@(@{Name='C';Root='C:\\';Free=200GB;Type='Fixed'}, @{Name='D';Root='D:\\';Free=20GB;Type='Fixed'})", "D:\\ForgeForm"),
    ]
    for drives, expected in cases:
        got = _ps(f"(Get-DefaultDest -Drives {drives})")
        assert got == expected, (drives, got)
    # Only C: fallback to USERPROFILE\ForgeForm.
    got = _ps("(Get-DefaultDest -Drives @(@{Name='C';Root='C:\\';Free=200GB;Type='Fixed'}))")
    assert got.lower() == str(Path(os.environ["USERPROFILE"]) / "ForgeForm").lower()
    # Desktop -> Desktop\ForgeForm (case-insensitive), drive root -> <drive>\ForgeForm.
    got = _ps(f"(Resolve-InstallDest -Path '{desktop}' -Desktop '{desktop}' -UserHome '{home}')")
    assert got == str(desktop / "ForgeForm")
    got = _ps(f"(Resolve-InstallDest -Path '{desktop}\\ForgeForm' -Desktop '{desktop}' -UserHome '{home}')")
    assert got == str(desktop / "ForgeForm")
    got = _ps(f"(Resolve-InstallDest -Path '{home}' -Desktop '{desktop}' -UserHome '{home}')")
    assert got == str(home / "ForgeForm")
    got = _ps("(Resolve-InstallDest -Path 'D:\\' -Desktop 'X:\\Nope' -UserHome 'X:\\Nope')")
    assert got == "D:\\ForgeForm"


def test_payload_contains_path_rules():
    from tools.make_setup_bat import build_payload
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(build_payload(ROOT / "boot"))).namelist()
    assert "install_paths.ps1" in names
    assert "install.ps1" in names
