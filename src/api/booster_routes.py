"""REST API endpoints for Aiden Game Booster & App Manager."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.execution.game_booster import get_game_booster

router = APIRouter(prefix="/api/v1/booster", tags=["booster"])


class BoostRequest(BaseModel):
    profile_id: Optional[str] = None
    app_overrides: Optional[Dict[str, str]] = None


class RestoreRequest(BaseModel):
    app_keys: Optional[List[str]] = None


class ProfileUpsertRequest(BaseModel):
    name: str
    description: str = ""
    switch_power_plan: bool = True
    power_plan_mode: str = "high_performance"
    app_rules: Dict[str, str] = Field(default_factory=dict)
    set_active: bool = False


class WatchedGameItem(BaseModel):
    exe: str
    name: str
    profile_id: str = "gaming"
    enabled: bool = True
    source: str = "custom"


class WatchedGamesUpdateRequest(BaseModel):
    games: List[WatchedGameItem]


class BoosterSettingsUpdateRequest(BaseModel):
    auto_boost_enabled: Optional[bool] = None
    auto_restore_on_exit: Optional[bool] = None
    launch_confirm_seconds: Optional[int] = None
    exit_grace_seconds: Optional[int] = None
    switch_power_plan: Optional[bool] = None
    power_plan_mode: Optional[str] = None
    only_switch_power_on_ac: Optional[bool] = None
    trim_ram_on_suspend: Optional[bool] = None
    graceful_close_timeout_seconds: Optional[float] = None
    force_kill_unresponsive: Optional[bool] = None
    relaunch_delay_ms: Optional[int] = None
    boost_game_priority: Optional[bool] = None
    stop_services_enabled: Optional[bool] = None
    services_to_stop: Optional[List[str]] = None
    notify_on_auto_boost: Optional[bool] = None
    memory_clean_on_boost: Optional[bool] = None
    memory_clean_cooldown_seconds: Optional[int] = None
    memory_clean_working_sets: Optional[bool] = None
    memory_clean_file_cache: Optional[bool] = None
    memory_clean_modified: Optional[bool] = None
    memory_clean_purge_standby: Optional[bool] = None
    memory_clean_combine: Optional[bool] = None
    memory_clean_registry: Optional[bool] = None
    auto_clean_threshold_percent: Optional[int] = None


class ProtectedExtrasUpdateRequest(BaseModel):
    protected_extras: List[str]


@router.get("/status")
async def get_booster_status() -> Dict[str, Any]:
    booster = get_game_booster()
    return {"success": True, **booster.get_status()}


@router.get("/apps")
async def get_running_apps(include_protected: bool = False) -> Dict[str, Any]:
    booster = get_game_booster()
    apps = await asyncio.to_thread(booster.list_running_app_groups, include_protected)
    return {"success": True, "apps": apps, "count": len(apps)}


@router.post("/boost")
async def trigger_boost(payload: BoostRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    result = await booster.boost(
        profile_id=payload.profile_id,
        app_overrides=payload.app_overrides,
        trigger="manual",
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("message", "Boost failed"))
    return result


@router.post("/memory/clean")
@router.post("/clean-memory")
async def clean_memory() -> Dict[str, Any]:
    """Free cached memory like Mem Reduct. System-wide steps need Admin mode; no UAC prompt is shown."""
    booster = get_game_booster()
    return await booster.clean_memory(trigger="manual")


@router.post("/profiles/{profile_id}/reset")
async def reset_profile(profile_id: str) -> Dict[str, Any]:
    booster = get_game_booster()
    ok, msg, profile = booster.reset_profile(profile_id)
    if not ok:
        raise HTTPException(status_code=404 if profile is None and "built-in" in msg else 400, detail=msg)
    return {"success": True, "message": msg, "profile": profile}


@router.post("/restore")
async def trigger_restore(payload: RestoreRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    # User-initiated from the dashboard, so an app that needs admin may show Windows' UAC prompt.
    return await booster.restore(app_keys=payload.app_keys, allow_elevation_prompt=True)


@router.post("/retry-admin")
async def retry_as_admin(payload: RestoreRequest) -> Dict[str, Any]:
    """Retry skipped/failed items with one UAC prompt instead of restarting Aiden as Administrator."""
    booster = get_game_booster()
    return await booster.retry_with_admin(app_keys=payload.app_keys)


@router.post("/dismiss")
async def dismiss_apps(payload: RestoreRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    if not payload.app_keys:
        raise HTTPException(status_code=400, detail="app_keys is required")
    return await booster.dismiss(payload.app_keys)


@router.get("/profiles")
async def list_profiles() -> Dict[str, Any]:
    booster = get_game_booster()
    cfg = booster.get_config()
    return {
        "success": True,
        "active_profile_id": cfg.get("active_profile_id"),
        "profiles": list(cfg.get("profiles", {}).values()),
    }


@router.put("/profiles/{profile_id}")
async def upsert_profile(profile_id: str, payload: ProfileUpsertRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    profile = booster.upsert_profile(profile_id, payload.model_dump())
    return {"success": True, "profile": profile, "active_profile_id": booster.get_config().get("active_profile_id")}


@router.post("/profiles/{profile_id}/activate")
async def activate_profile(profile_id: str) -> Dict[str, Any]:
    booster = get_game_booster()
    if not booster.set_active_profile(profile_id):
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"success": True, "active_profile_id": profile_id}


@router.delete("/profiles/{profile_id}")
async def remove_profile(profile_id: str) -> Dict[str, Any]:
    booster = get_game_booster()
    ok, msg = booster.delete_profile(profile_id)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}


@router.get("/games")
async def list_watched_games() -> Dict[str, Any]:
    booster = get_game_booster()
    cfg = booster.get_config()
    return {
        "success": True,
        "games": cfg.get("watched_games", []),
        "auto_boost_enabled": cfg.get("settings", {}).get("auto_boost_enabled", True),
    }


@router.put("/games")
async def update_watched_games(payload: WatchedGamesUpdateRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    games = booster.set_watched_games([g.model_dump() for g in payload.games])
    return {"success": True, "games": games}


@router.post("/games/scan")
async def scan_installed_games() -> Dict[str, Any]:
    booster = get_game_booster()
    discovered = booster.scan_installed_games()
    return {"success": True, "games": discovered, "count": len(discovered)}


@router.put("/settings")
async def update_booster_settings(payload: BoosterSettingsUpdateRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    settings = booster.update_settings(updates)
    return {"success": True, "settings": settings}


@router.get("/services")
async def list_booster_services() -> Dict[str, Any]:
    booster = get_game_booster()
    return {"success": True, "services": booster.list_manageable_services()}


@router.put("/protected")
async def update_protected_extras(payload: ProtectedExtrasUpdateRequest) -> Dict[str, Any]:
    booster = get_game_booster()
    items = booster.set_protected_extras(payload.protected_extras)
    return {"success": True, "protected_extras": items}
