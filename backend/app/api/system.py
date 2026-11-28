"""API contract section 2: health, system status, reference data, users."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import Conn, User
from app.config import settings
from app.services import system, users, util

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "time": util.now_iso(), "version": settings.app_version}


@router.get("/system/status")
def system_status(conn: Conn) -> dict[str, Any]:
    return system.status(conn)


@router.get("/system/reference")
def system_reference(conn: Conn) -> dict[str, Any]:
    return system.reference(conn)


@router.get("/users")
def list_users(conn: Conn, role: str | None = None) -> list[dict[str, Any]]:
    return users.list_users(conn, role)


@router.get("/users/me")
def me(user: User) -> dict[str, Any]:
    return user
