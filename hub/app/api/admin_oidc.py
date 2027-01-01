"""Admin OIDC providers API: list, upsert, delete and append-only history (only `is_admin`)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import oidc_providers
from app.api.admin_settings import _guard_state_change, _no_store
from app.api.schemas import (
    AdminOidcProviderDeleteIn,
    AdminOidcProviderHistoryOut,
    AdminOidcProviderIn,
    AdminOidcProviderOut,
    AdminSettingsActorOut,
    OidcProvidersOut,
)
from app.auth import admin_user
from app.db import get_session
from app.models import User


def _raise_http(exc: oidc_providers.OidcProviderError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def _providers_out(snapshot: oidc_providers.ProvidersSnapshot) -> OidcProvidersOut:
    return OidcProvidersOut(
        revision=snapshot.revision,
        providers=[
            AdminOidcProviderOut(
                name=item.name,
                title=item.title,
                issuer=item.issuer,
                client_id=item.client_id,
                scopes=item.scopes,
                enabled=item.enabled,
                discovery_url=item.discovery_url,
                has_secret=item.has_secret,
                source=item.source,
                valid=item.valid,
                error=item.error,
                updated_at=item.updated_at,
                updated_by=item.updated_by,
            )
            for item in snapshot.providers
        ],
    )


def _history_out(row: oidc_providers.ProviderHistoryView) -> AdminOidcProviderHistoryOut:
    return AdminOidcProviderHistoryOut(
        revision=row.revision,
        created_at=row.created_at,
        action=row.action,
        provider_name=row.provider_name,
        changes=row.changes,
        secret_action=row.secret_action,
        actor=AdminSettingsActorOut(id=row.actor_id, username=row.actor_username),
        comment=row.comment,
    )


router = APIRouter(prefix="/api/admin/oidc", tags=["admin oidc"], dependencies=[Depends(_no_store)])


@router.get("/providers", response_model=OidcProvidersOut)
async def get_oidc_providers(_: User = Depends(admin_user), s: AsyncSession = Depends(get_session, scope="function")):
    try:
        snapshot = await oidc_providers.get_providers_snapshot(s)
    except oidc_providers.OidcProviderError as exc:
        raise _raise_http(exc) from None
    return _providers_out(snapshot)


@router.put(
    "/providers/{name}",
    response_model=OidcProvidersOut,
    dependencies=[Depends(admin_user), Depends(_guard_state_change)],
)
async def put_oidc_provider(
    name: str,
    body: AdminOidcProviderIn,
    admin: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    try:
        snapshot = await oidc_providers.upsert_provider(
            s,
            name=name,
            expected_revision=body.revision,
            title=body.title,
            issuer=body.issuer,
            client_id=body.client_id,
            scopes=body.scopes,
            enabled=body.enabled,
            discovery_url=body.discovery_url,
            client_secret=body.client_secret,
            clear_secret=body.clear_secret,
            comment=body.comment,
            actor=admin,
        )
    except oidc_providers.OidcProviderError as exc:
        raise _raise_http(exc) from None
    return _providers_out(snapshot)


@router.delete(
    "/providers/{name}",
    response_model=OidcProvidersOut,
    dependencies=[Depends(admin_user), Depends(_guard_state_change)],
)
async def delete_oidc_provider(
    name: str,
    body: AdminOidcProviderDeleteIn,
    admin: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    try:
        snapshot = await oidc_providers.delete_provider(
            s,
            name=name,
            expected_revision=body.revision,
            comment=body.comment,
            actor=admin,
        )
    except oidc_providers.OidcProviderError as exc:
        raise _raise_http(exc) from None
    return _providers_out(snapshot)


@router.get("/providers/history", response_model=list[AdminOidcProviderHistoryOut])
async def get_oidc_providers_history(
    limit: int = 50,
    before: int | None = None,
    _: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    if limit < 1 or limit > 200:
        raise HTTPException(422, "Некорректный параметр limit")
    if before is not None and before < 0:
        raise HTTPException(422, "Некорректный параметр before")
    rows = await oidc_providers.get_history(s, limit=limit, before=before)
    return [_history_out(row) for row in rows]
