"""Unit tests for desktop portable paths, startup telemetry, application settings, and first-run setup."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from src.api.live import origin_allowed
from src.utils import desktop_settings, paths, startup_state


def test_user_data_dir_respects_env_override_and_frozen_fallback(monkeypatch, tmp_path):
    custom = tmp_path / "custom_data"
    monkeypatch.setenv("AIDEN_DATA_DIR", str(custom))
    assert paths.user_data_dir() == custom

    monkeypatch.delenv("AIDEN_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "RoamingAppData"))
    assert paths.user_data_dir() == tmp_path / "RoamingAppData" / "Aiden"

    monkeypatch.setenv("APPDATA", "   ")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "Home"))
    assert paths.user_data_dir() == tmp_path / "Home" / "AppData" / "Roaming" / "Aiden"

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert paths.user_data_dir() == paths.app_root()


def test_resolve_model_path_prefers_user_data_dir_over_app_root(monkeypatch, tmp_path):
    user_dir = tmp_path / "user"
    model_dir = user_dir / "vosk_models" / "vosk-model-small-en-us-0.15"
    model_dir.mkdir(parents=True)
    monkeypatch.setenv("AIDEN_DATA_DIR", str(user_dir))

    resolved = paths.resolve_model_path("vosk_models/vosk-model-small-en-us-0.15")
    assert resolved == model_dir

    missing = paths.resolve_model_path("vosk_models/does-not-exist")
    assert missing == paths.resource_path("vosk_models", "does-not-exist")


def test_desktop_settings_round_trip_and_corrupt_recovery(tmp_path):
    cfg_path = tmp_path / "config" / "desktop_settings.json"
    defaults = desktop_settings.load_desktop_settings(cfg_path)
    assert defaults["minimize_to_tray_on_startup"] is False
    assert defaults["minimize_to_tray_on_close"] is True
    assert defaults["show_splash_screen"] is True
    assert defaults["show_startup_animation"] is True

    saved = desktop_settings.save_desktop_settings(
        {
            "minimize_to_tray_on_startup": True,
            "always_on_top": True,
            "window_state": {"width": 1440, "height": 900, "x": 120, "y": 80, "maximized": False},
        },
        cfg_path,
    )
    assert saved["minimize_to_tray_on_startup"] is True
    assert saved["always_on_top"] is True
    assert saved["window_state"]["width"] == 1440

    loaded = desktop_settings.load_desktop_settings(cfg_path)
    assert loaded == saved

    # Corrupt file must safely fall back to defaults instead of crashing startup
    cfg_path.write_text("{broken json", encoding="utf-8")
    recovered = desktop_settings.load_desktop_settings(cfg_path)
    assert recovered["minimize_to_tray_on_startup"] is False


def test_startup_state_syncs_stages_and_greeting_broadcasts(monkeypatch):
    events = []

    async def fake_broadcast(event_type, data):
        events.append((event_type, data))

    monkeypatch.setattr(startup_state, "broadcast_message", fake_broadcast)
    startup_state.reset_startup_state(desktop_host=True)

    asyncio.run(startup_state.set_startup_stage("services", "Connecting services…", 40))
    asyncio.run(startup_state.set_startup_greeting("speaking", "Good morning, Sir!"))
    snap_speaking = startup_state.get_startup_snapshot()
    assert snap_speaking["stage"] == "greeting"
    assert snap_speaking["greeting"]["state"] == "speaking"
    assert snap_speaking["greeting"]["text"] == "Good morning, Sir!"

    asyncio.run(startup_state.set_startup_greeting("done", "Good morning, Sir!"))
    snap_done = startup_state.get_startup_snapshot()
    assert snap_done["stage"] == "ready"
    assert snap_done["ready"] is True
    assert snap_done["greeting"]["state"] == "done"

    assert [e[0] for e in events] == ["startup_stage", "startup_greeting", "startup_greeting"]


def test_greet_user_always_emits_speaking_then_done_even_on_tts_error(monkeypatch):
    from src.core.assistant import AidenAssistant

    calls = []

    async def fake_set_greeting(state, text=""):
        calls.append((state, text))

    monkeypatch.setattr(startup_state, "set_startup_greeting", fake_set_greeting)
    monkeypatch.setattr(desktop_settings, "load_desktop_settings", lambda: {"start_sound_enabled": False})

    fake_self = SimpleNamespace(
        user_name="Sir",
        tts=SimpleNamespace(
            play_sound=AsyncMock(),
            speak=AsyncMock(side_effect=RuntimeError("audio device busy")),
        ),
    )

    asyncio.run(AidenAssistant.greet_user(fake_self))
    assert len(calls) == 2
    assert calls[0][0] == "speaking"
    assert calls[1][0] == "done"
    assert calls[0][1] == calls[1][1] and len(calls[0][1]) > 0
    fake_self.tts.play_sound.assert_not_awaited()


def test_live_origin_allowed_accepts_tauri_and_rejects_external():
    assert origin_allowed("http://tauri.localhost") is True
    assert origin_allowed("https://tauri.localhost") is True
    assert origin_allowed("tauri://localhost") is True
    assert origin_allowed("https://evil.example.com") is False


def test_desktop_settings_theme_defaults_and_validation(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config" / "desktop_settings.json"
    assert desktop_settings.load_desktop_settings(cfg_path)["theme"] == "blue"

    saved = desktop_settings.save_desktop_settings({"theme": "Phoenix"}, cfg_path)
    assert saved["theme"] == "phoenix"
    assert desktop_settings.load_desktop_settings(cfg_path)["theme"] == "phoenix"

    # an invalid update is ignored and keeps the saved theme
    assert desktop_settings.save_desktop_settings({"theme": "neon"}, cfg_path)["theme"] == "phoenix"
    assert desktop_settings.save_desktop_settings({"theme": 5}, cfg_path)["theme"] == "phoenix"

    # junk on disk falls back to blue without dropping other settings
    cfg_path.write_text(json.dumps({"theme": 5, "always_on_top": True}), encoding="utf-8")
    loaded = desktop_settings.load_desktop_settings(cfg_path)
    assert loaded["theme"] == "blue" and loaded["always_on_top"] is True
    cfg_path.write_text(json.dumps({"theme": "neon"}), encoding="utf-8")
    assert desktop_settings.load_desktop_settings(cfg_path)["theme"] == "blue"

    monkeypatch.setenv("AIDEN_DATA_DIR", str(tmp_path / "api"))
    from fastapi import FastAPI
    from src.api.desktop_routes import router

    app = FastAPI()

    @app.middleware("http")
    async def inject_origin(request, call_next):
        request.scope.setdefault("state", {})["access_origin"] = "local"
        return await call_next(request)

    app.include_router(router)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ok = await client.put("/api/v1/desktop/settings", json={"theme": "phoenix"})
            assert ok.status_code == 200
            assert ok.json()["settings"]["theme"] == "phoenix"
            bad = await client.put("/api/v1/desktop/settings", json={"theme": "neon"})
            assert bad.status_code == 422

    asyncio.run(_run())


def test_desktop_settings_surface_defaults_and_validation(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config" / "desktop_settings.json"
    assert desktop_settings.load_desktop_settings(cfg_path)["surface"] == "normal"

    saved = desktop_settings.save_desktop_settings({"surface": " AMOLED "}, cfg_path)
    assert saved["surface"] == "amoled" and saved["theme"] == "blue"
    assert desktop_settings.load_desktop_settings(cfg_path)["surface"] == "amoled"

    # a theme-only update keeps the surface, and invalid surfaces are ignored
    merged = desktop_settings.save_desktop_settings({"theme": "phoenix"}, cfg_path)
    assert merged["theme"] == "phoenix" and merged["surface"] == "amoled"
    assert desktop_settings.save_desktop_settings({"surface": "neon"}, cfg_path)["surface"] == "amoled"
    assert desktop_settings.save_desktop_settings({"surface": 5}, cfg_path)["surface"] == "amoled"
    assert desktop_settings.save_desktop_settings({"surface": "normal"}, cfg_path)["surface"] == "normal"

    # junk on disk falls back to normal without dropping other settings
    cfg_path.write_text(json.dumps({"surface": 5, "always_on_top": True}), encoding="utf-8")
    loaded = desktop_settings.load_desktop_settings(cfg_path)
    assert loaded["surface"] == "normal" and loaded["always_on_top"] is True
    cfg_path.write_text(json.dumps({"surface": "neon"}), encoding="utf-8")
    assert desktop_settings.load_desktop_settings(cfg_path)["surface"] == "normal"

    monkeypatch.setenv("AIDEN_DATA_DIR", str(tmp_path / "api"))
    from fastapi import FastAPI
    from src.api.desktop_routes import router

    app = FastAPI()

    @app.middleware("http")
    async def inject_origin(request, call_next):
        request.scope.setdefault("state", {})["access_origin"] = "local"
        return await call_next(request)

    app.include_router(router)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ok = await client.put("/api/v1/desktop/settings", json={"surface": "amoled"})
            assert ok.status_code == 200
            assert ok.json()["settings"]["surface"] == "amoled"
            bad = await client.put("/api/v1/desktop/settings", json={"surface": "neon"})
            assert bad.status_code == 422

    asyncio.run(_run())


def test_desktop_routes_local_access_and_remote_protection(monkeypatch, tmp_path):
    monkeypatch.setenv("AIDEN_DATA_DIR", str(tmp_path))
    from fastapi import FastAPI
    from src.api.desktop_routes import router, set_wake_word_toggle_callback

    app = FastAPI()
    origin_flag = {"value": "local"}

    @app.middleware("http")
    async def inject_origin(request, call_next):
        request.scope.setdefault("state", {})["access_origin"] = origin_flag["value"]
        return await call_next(request)

    app.include_router(router)
    set_wake_word_toggle_callback(lambda: True)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/v1/startup/status")
            assert res.status_code == 200
            body = res.json()
            assert "stage" in body and "desktop" in body

            res = await client.put(
                "/api/v1/desktop/settings",
                json={"minimize_to_tray_on_startup": True, "always_on_top": True},
            )
            assert res.status_code == 200
            assert res.json()["settings"]["minimize_to_tray_on_startup"] is True

            res = await client.post("/api/v1/system/wake-word/toggle")
            assert res.status_code == 200
            assert res.json()["enabled"] is True

            # Remote callers must be blocked from changing desktop settings or setup env
            origin_flag["value"] = "cloudflare-access"
            res_blocked = await client.put(
                "/api/v1/desktop/settings",
                json={"minimize_to_tray_on_startup": False},
            )
            assert res_blocked.status_code == 403

            res_setup_blocked = await client.post(
                "/api/v1/setup/env",
                json={
                    "llm_provider": "gemini",
                    "gemini_api_key": "k",
                    "neon_database_url": "postgresql://u:p@h/db",
                    "redis_url": "redis://localhost:6379/0",
                },
            )
            assert res_setup_blocked.status_code == 403

            # Local setup writes .env into AIDEN_DATA_DIR
            origin_flag["value"] = "local"
            res_setup = await client.post(
                "/api/v1/setup/env",
                json={
                    "llm_provider": "gemini",
                    "gemini_api_key": "test-gemini-key",
                    "groq_api_key": "test-groq-key",
                    "neon_database_url": "postgresql://u:p@h/db",
                    "redis_url": "redis://localhost:6379/0",
                    "user_name": "Sahindu",
                },
            )
            assert res_setup.status_code == 200
            env_text = (tmp_path / ".env").read_text(encoding="utf-8")
            assert "GEMINI_API_KEY=test-gemini-key" in env_text
            assert "USER_NAME=Sahindu" in env_text

    asyncio.run(_run())
    set_wake_word_toggle_callback(None)


def test_aiden_backend_spec_uses_strict_allowlist_and_excludes_secrets(monkeypatch, tmp_path):
    from types import ModuleType

    root = Path(__file__).resolve().parents[1]
    spec = root / "packaging" / "AidenBackend.spec"
    hooks = ModuleType("PyInstaller.utils.hooks")
    hooks.collect_data_files = lambda _name: []
    hooks.collect_dynamic_libs = lambda _name: []
    monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", hooks)

    recorded = {}
    bundle = SimpleNamespace(pure=[], scripts=[], binaries=[], datas=[])

    def analysis(sources, **kwargs):
        recorded["sources"] = sources
        recorded["analysis"] = kwargs
        return bundle

    def executable(*_args, **kwargs):
        recorded["executable"] = kwargs
        return bundle

    def collect(*_args, **kwargs):
        recorded["collect"] = kwargs
        return bundle

    monkeypatch.chdir(tmp_path)
    namespace = {
        "SPECPATH": str(spec.parent),
        "Analysis": analysis,
        "PYZ": lambda *_args: bundle,
        "EXE": executable,
        "COLLECT": collect,
    }
    exec(compile(spec.read_text(encoding="utf-8"), str(spec), "exec"), namespace)

    assert recorded["sources"] == [str(root / "src" / "main.py")]
    assert recorded["executable"]["name"] == "aiden-backend"
    assert recorded["executable"]["upx"] is False
    assert recorded["collect"]["upx"] is False

    bundled_sources = [Path(src).name for src, _dest in recorded["analysis"]["datas"]]
    assert ".env" not in bundled_sources
    assert "passkeys.json" not in bundled_sources
    assert "booster_config.json" not in bundled_sources
    assert "desktop_settings.json" not in bundled_sources
    assert "vosk_models" not in bundled_sources
    assert "prompts.yaml" in bundled_sources
    assert "tts_voices.json" in bundled_sources


def test_desktop_shutdown_route_is_local_only_and_safe_zip_blocks_traversal(monkeypatch, tmp_path):
    import zipfile
    from fastapi import FastAPI
    from src.api import desktop_routes

    triggered = {"count": 0}
    app = FastAPI()
    origin_flag = {"value": "cloudflare-access"}

    @app.middleware("http")
    async def inject_origin(request, call_next):
        request.scope.setdefault("state", {})["access_origin"] = origin_flag["value"]
        return await call_next(request)

    app.include_router(desktop_routes.router)
    desktop_routes.set_shutdown_callback(lambda: triggered.__setitem__("count", triggered["count"] + 1))

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            blocked = await client.post("/api/v1/desktop/shutdown")
            assert blocked.status_code == 403
            assert triggered["count"] == 0

            origin_flag["value"] = "local"
            allowed = await client.post("/api/v1/desktop/shutdown")
            assert allowed.status_code == 200
            await asyncio.sleep(0.08)
            assert triggered["count"] == 1

    asyncio.run(_run())
    desktop_routes.set_shutdown_callback(None)

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "nope")
    with zipfile.ZipFile(evil_zip, "r") as zf:
        with pytest.raises(ValueError, match="Unsafe archive member path"):
            desktop_routes._safe_extract_zip(zf, tmp_path / "extract")


def test_setup_env_restores_unconfigured_flag_on_reload_error(monkeypatch, tmp_path):
    import os
    from fastapi import FastAPI
    from src.api import desktop_routes

    monkeypatch.setenv("AIDEN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AIDEN_ALLOW_UNCONFIGURED", "1")
    monkeypatch.setattr(desktop_routes, "reload_settings", lambda: (_ for _ in ()).throw(ValueError("bad config")))

    app = FastAPI()

    @app.middleware("http")
    async def inject_local(request, call_next):
        request.scope.setdefault("state", {})["access_origin"] = "local"
        return await call_next(request)

    app.include_router(desktop_routes.router)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/v1/setup/env",
                json={
                    "llm_provider": "gemini",
                    "gemini_api_key": "k",
                    "neon_database_url": "postgresql://u:p@h/db",
                    "redis_url": "redis://localhost:6379/0",
                },
            )
            assert res.status_code == 400
            assert os.environ.get("AIDEN_ALLOW_UNCONFIGURED") == "1"

    asyncio.run(_run())


def test_main_owned_lifecycle_skips_blocking_service_init_in_lifespan(monkeypatch):
    from src.api import server

    called = {"init": 0}

    async def fake_init():
        called["init"] += 1

    monkeypatch.setattr(server, "init_api_services", fake_init)
    monkeypatch.setattr(server.manager, "start_cleanup_task", lambda: None)
    monkeypatch.setattr(server, "shutdown_live", AsyncMock())
    monkeypatch.setattr(server, "close_db_client", AsyncMock())
    monkeypatch.setattr(server, "close_redis_client", AsyncMock())
    monkeypatch.setattr(server, "close_gemini_client", AsyncMock())
    monkeypatch.setattr(server, "close_groq_client", AsyncMock())
    monkeypatch.setattr(server, "close_ollama_client", AsyncMock())
    monkeypatch.setattr(server, "close_esp32_client", AsyncMock())

    async def _run():
        server.set_main_owns_lifecycle(True)
        try:
            async with server.lifespan(server.app):
                assert called["init"] == 0
        finally:
            server.set_main_owns_lifecycle(False)

    asyncio.run(_run())

