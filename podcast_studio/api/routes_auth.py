"""Authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from podcast_studio.api.deps import StudioContainer, get_container, require_auth
from podcast_studio.core.security import create_session_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


@router.get("/status")
async def auth_status(studio: StudioContainer = Depends(get_container)) -> dict[str, bool | str]:
    return {
        "auth_enabled": studio.settings.auth_enabled,
        "username": studio.settings.auth_username,
    }


@router.post("/login")
async def login(
    body: LoginRequest,
    response: Response,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, str]:
    stored_hash = studio.repo.get_setting("auth_password_hash")
    valid_user = body.username == studio.settings.auth_username
    valid_pw = (
        verify_password(body.password, stored_hash)
        if stored_hash
        else (body.password == studio.settings.auth_password)
    )
    if not (valid_user and valid_pw):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    token = create_session_token(body.username, studio.settings.session_secret, studio.settings.session_ttl_hours)
    response.set_cookie(
        key="podcast_session",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=studio.settings.session_ttl_hours * 3600,
    )
    return {"status": "ok", "username": body.username, "token": token}


@router.post("/logout")
async def logout(response: Response) -> dict[str, str]:
    response.delete_cookie("podcast_session")
    return {"status": "logged_out"}


@router.get("/me")
async def me(username: str = Depends(require_auth)) -> dict[str, str]:
    return {"username": username}


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    username: str = Depends(require_auth),
    studio: StudioContainer = Depends(get_container),
) -> dict[str, str]:
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")
    stored_hash = studio.repo.get_setting("auth_password_hash")
    ok = (
        verify_password(body.current_password, stored_hash)
        if stored_hash
        else (body.current_password == studio.settings.auth_password)
    )
    if not ok:
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    studio.repo.set_setting("auth_password_hash", hash_password(body.new_password))
    return {"status": "updated", "username": username}
