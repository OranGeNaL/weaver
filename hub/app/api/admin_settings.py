"""Admin instance settings API: read, atomic change, history and rollback (only `is_admin`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app import instance_settings
from app.api.schemas import (
    AdminSectionOut,
    AdminSettingOut,
    AdminSettingsActorOut,
    AdminSettingsChangeOut,
    AdminSettingsHistoryOut,
    AdminSettingsOut,
    AdminSettingsRollbackIn,
    AdminSettingsUpdateIn,
)
from app.auth import admin_user
from app.config import get_settings
from app.db import get_session
from app.models import User


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/admin", tags=["admin settings"], dependencies=[Depends(_no_store)])


def _check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is None:
        return
    allowed = {f"{request.url.scheme}://{request.url.netloc}".lower()}
    public = get_settings().public_hub_url.strip().rstrip("/")
    if public:
        allowed.add(public.lower())
    if origin.strip().rstrip("/").lower() not in allowed:
        raise HTTPException(403, "Запрос с чужого Origin запрещён")


def _guard_state_change(request: Request) -> None:
    """JSON-only state changes; a present foreign `Origin` is refused (cookie-authenticated API)."""
    _check_origin(request)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "Ожидается Content-Type: application/json")


def _settings_out(snapshot: instance_settings.SettingsSnapshot) -> AdminSettingsOut:
    return AdminSettingsOut(
        revision=snapshot.revision,
        sections=[AdminSectionOut(id=section.id, title=section.title) for section in snapshot.sections],
        settings=[
            AdminSettingOut(
                key=item.key,
                group=item.group,
                section=item.section,
                title=item.title,
                description=item.description,
                value=item.value,
                default_value=item.default_value,
                config_value=item.config_value,
                source=item.source,
                applies=item.applies,
                updated_at=item.updated_at,
                updated_by=item.updated_by,
            )
            for item in snapshot.settings
        ],
    )


def _history_out(row: instance_settings.HistoryView) -> AdminSettingsHistoryOut:
    return AdminSettingsHistoryOut(
        revision=row.revision,
        created_at=row.created_at,
        action=row.action,
        changes=[
            AdminSettingsChangeOut(
                key=str(change.get("key", "")),
                old_value=change.get("old_value"),
                new_value=change.get("new_value"),
            )
            for change in row.changes
        ],
        actor=AdminSettingsActorOut(id=row.actor_id, username=row.actor_username),
        comment=row.comment,
    )


def _raise_http(exc: instance_settings.SettingsError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


@router.get("/settings", response_model=AdminSettingsOut)
async def get_admin_settings(_: User = Depends(admin_user), s: AsyncSession = Depends(get_session, scope="function")):
    try:
        snapshot = await instance_settings.get_settings_snapshot(s)
    except instance_settings.SettingsError as exc:
        raise _raise_http(exc) from None
    return _settings_out(snapshot)


@router.put(
    "/settings", response_model=AdminSettingsOut, dependencies=[Depends(admin_user), Depends(_guard_state_change)]
)
async def update_admin_settings(
    body: AdminSettingsUpdateIn,
    admin: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    changes: dict[str, Any] = dict(body.changes)
    try:
        snapshot = await instance_settings.update_settings(
            s,
            expected_revision=body.revision,
            changes=changes,
            comment=body.comment,
            actor=admin,
        )
    except instance_settings.SettingsError as exc:
        raise _raise_http(exc) from None
    return _settings_out(snapshot)


@router.get("/settings/history", response_model=list[AdminSettingsHistoryOut])
async def get_admin_settings_history(
    limit: int = 50,
    before: int | None = None,
    _: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    if limit < 1 or limit > 200:
        raise HTTPException(422, "Некорректный параметр limit")
    if before is not None and before < 0:
        raise HTTPException(422, "Некорректный параметр before")
    rows = await instance_settings.get_history(s, limit=limit, before=before)
    return [_history_out(row) for row in rows]


@router.post(
    "/settings/rollback",
    response_model=AdminSettingsOut,
    dependencies=[Depends(admin_user), Depends(_guard_state_change)],
)
async def rollback_admin_settings(
    body: AdminSettingsRollbackIn,
    admin: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    try:
        snapshot = await instance_settings.rollback_settings(
            s,
            expected_revision=body.revision,
            to_revision=body.to_revision,
            comment=body.comment,
            actor=admin,
        )
    except instance_settings.SettingsError as exc:
        raise _raise_http(exc) from None
    return _settings_out(snapshot)
