# -*- mode: python ; coding: utf-8 -*-
"""Clean allowlist PyInstaller spec for Aiden's desktop sidecar (aiden-backend.exe).

Strictly excludes all secrets (.env), personal configs (passkeys.json, booster_config.json,
desktop_settings.json), and bulky offline Vosk models (downloaded on first run or migrated locally).
"""

import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

project_root = Path(SPECPATH).resolve().parent

vosk_binaries = collect_dynamic_libs("vosk")
pvporcupine_data = collect_data_files("pvporcupine")
openwakeword_data = collect_data_files("openwakeword")

allowlisted_datas = []
for rel_src, dest in (
    ("config/prompts.yaml", "config"),
    ("config/tts_voices.json", "config"),
    ("sounds", "sounds"),
    ("dashboard/build", "dashboard/build"),
    (".env.example", "."),
):
    src_path = project_root / rel_src
    if not src_path.exists() and rel_src == "sounds":
        # Sound files are gitignored; worktree or CI builds point AIDEN_SOUNDS_DIR at a copy.
        override = os.environ.get("AIDEN_SOUNDS_DIR", "").strip()
        if override and Path(override).exists():
            src_path = Path(override)
    if src_path.exists():
        allowlisted_datas.append((str(src_path), dest))

hidden_imports = [
    "engineio.async_drivers.threading",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "websockets",
    "multipart",
    "src.api.desktop_routes",
    "src.api.booster_routes",
    "src.api.passkey_routes",
    "src.api.speech_options",
    "src.api.live",
]

a = Analysis(
    [str(project_root / "src" / "main.py")],
    pathex=[str(project_root)],
    binaries=vosk_binaries,
    datas=allowlisted_datas + pvporcupine_data + openwakeword_data,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["webrtcvad", "tkinter", "matplotlib", "IPython", "pytest"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="aiden-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(project_root / "desktop" / "src-tauri" / "icons" / "icon.ico")],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="aiden-backend",
)
