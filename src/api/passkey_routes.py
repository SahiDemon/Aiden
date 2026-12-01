"""HTTP routes for phone passkey enrolment and approval. See src/api/passkeys.py."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from src.api.passkeys import GRANT_COOKIE, PasskeyError, get_passkey_service
from src.execution.remote_confirmation import is_local_origin
from src.utils.audit import audit
from src.utils.logger import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1/passkeys", tags=["passkeys"])


def request_is_local(request: Request) -> bool:
    return is_local_origin(request.scope.get("state", {}).get("access_origin"))


def require_local(request: Request) -> None:
    if not request_is_local(request):
        raise HTTPException(status_code=403, detail="Do this from the PC itself.")


def set_grant_cookie(response: Response, request: Request, token: str, seconds: float) -> None:
    response.set_cookie(
        GRANT_COOKIE, token, max_age=int(seconds), path="/api", httponly=True, samesite="strict",
        secure=not request_is_local(request),
    )


def grant_seconds_left(request: Request) -> float:
    service = get_passkey_service()
    return service.grant_remaining(request.cookies.get(GRANT_COOKIE)) if service.enrolled else 0.0


class RegisterBegin(BaseModel):
    code: str


class RegisterFinish(BaseModel):
    session: str
    credential: Dict[str, Any]
    name: Optional[str] = ""


@router.get("/status")
async def passkey_status(request: Request):
    service = get_passkey_service()
    local = request_is_local(request)
    return {
        "success": True,
        "configured": service.configured,
        "enrolled": service.enrolled,
        "rp_id": service.rp_id,
        "local": local,
        "grant_seconds_left": int(grant_seconds_left(request)),
        "credentials": service.public_credentials() if local else [],
        "count": len(service.credentials()),
    }


@router.get("/activity")
async def remote_activity(request: Request, limit: int = 30):
    """Recent remote activity for the PC owner: who reached Aiden from outside and what happened."""
    require_local(request)
    from src.utils.audit import recent

    return {
        "success": True,
        "events": recent(max(1, min(limit, 100))),
        "active_approvals": get_passkey_service().active_grants(),
    }


@router.delete("/activity")
async def clear_remote_activity(request: Request):
    """Wipe the activity list. The PC owner only; the wipe itself is the first new entry."""
    require_local(request)
    from src.utils.audit import audit as write_audit, clear

    clear()
    write_audit("activity_cleared")
    return {"success": True}


@router.post("/pairing-code")
async def pairing_code(request: Request):
    """Only the PC can mint a code, so a stolen login cannot add its own passkey."""
    require_local(request)
    audit("pairing_code_created")
    try:
        return {"success": True, **get_passkey_service().create_pairing_code()}
    except PasskeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/register/begin")
async def register_begin(body: RegisterBegin):
    try:
        return {"success": True, **get_passkey_service().begin_registration(body.code)}
    except PasskeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/register/finish")
async def register_finish(body: RegisterFinish):
    audit("passkey_register_finish")
    try:
        return {"success": True, **get_passkey_service().finish_registration(body.session, body.credential, body.name or "")}
    except PasskeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/{credential_id}")
async def remove_passkey(credential_id: str, request: Request):
    require_local(request)
    audit("passkey_removed", credential=credential_id[:8])
    if not get_passkey_service().remove(credential_id):
        raise HTTPException(status_code=404, detail="No such passkey.")
    return {"success": True}


@router.post("/revoke-grants")
async def revoke_grants():
    """Ends every standing approval window (e.g. a phone was lost)."""
    get_passkey_service().revoke_grants()
    return {"success": True}
