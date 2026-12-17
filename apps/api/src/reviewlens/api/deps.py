from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.api.errors import APIError
from reviewlens.application.principal import Principal
from reviewlens.config import Settings
from reviewlens.domain.enums import Role
from reviewlens.domain.policies import can_manage_policy, can_publish, can_review
from reviewlens.infrastructure import models
from reviewlens.infrastructure.db import get_db
from reviewlens.infrastructure.ratelimit import limiter
from reviewlens.infrastructure.security import hash_token


def check_login_rate(settings: Settings, key: str) -> None:
    limiter.check(
        "login",
        key,
        settings.login_rate_limit_per_minute,
        message="Too many login attempts; try again shortly.",
    )


def reset_login_rate_limits() -> None:
    limiter.reset()


def get_app_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if isinstance(settings, Settings):
        return settings
    raise APIError(500, "internal_error", "Application settings are unavailable.")


async def get_session() -> AsyncIterator[AsyncSession]:
    db = get_db()
    async with db.session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


async def _session_principal(
    session: AsyncSession, token: str, settings: Settings
) -> Principal | None:
    token_hash = hash_token(token)
    db_session = await session.scalar(
        select(models.Session).where(models.Session.token_hash == token_hash)
    )
    now = datetime.now(UTC)
    if db_session is None or db_session.revoked_at is not None or db_session.expires_at <= now:
        return None
    if db_session.workspace_id is None:
        return None
    user = await session.scalar(select(models.User).where(models.User.id == db_session.user_id))
    if user is None or user.status != "active":
        return None
    membership = await session.scalar(
        select(models.Membership).where(
            models.Membership.workspace_id == db_session.workspace_id,
            models.Membership.user_id == user.id,
        )
    )
    if membership is None:
        return None
    try:
        role = Role(membership.role)
    except ValueError:
        return None
    return Principal(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        workspace_id=db_session.workspace_id,
        role=role,
        auth_type="session",
        session_id=db_session.id,
        csrf_token=db_session.csrf_token,
    )


async def _token_principal(
    session: AsyncSession, token: str, settings: Settings
) -> Principal | None:
    del settings
    token_hash = hash_token(token)
    api_token = await session.scalar(
        select(models.ApiToken).where(models.ApiToken.token_hash == token_hash)
    )
    if api_token is None or api_token.revoked_at is not None:
        return None
    if api_token.scope != "read":
        return None
    workspace = await session.scalar(
        select(models.Workspace).where(models.Workspace.id == api_token.workspace_id)
    )
    if workspace is None:
        return None
    return Principal(
        user_id=api_token.id,
        email=f"token:{api_token.name}",
        display_name=f"Read token: {api_token.name}",
        workspace_id=workspace.id,
        role=Role.VIEWER,
        auth_type="token",
        token_scope=api_token.scope,
    )


async def get_principal(
    request: Request, session: SessionDep, settings: SettingsDep
) -> Principal:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        if not token:
            raise APIError(401, "unauthorized", "Missing bearer token.")
        principal = await _token_principal(session, token, settings)
        if principal is None:
            raise APIError(401, "unauthorized", "Invalid or expired credentials.")
        limiter.check(
            "read_token",
            str(principal.user_id),
            settings.read_token_rate_limit_per_minute,
            message="Read-only token rate limit exceeded.",
        )
        return principal
    cookie_token = request.cookies.get("rl_session")
    if not cookie_token:
        raise APIError(401, "unauthorized", "Authentication required.")
    principal = await _session_principal(session, cookie_token, settings)
    if principal is None:
        raise APIError(401, "unauthorized", "Invalid or expired session.")
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require_reviewer(principal: PrincipalDep) -> Principal:
    if not can_review(principal.role):
        raise APIError(403, "forbidden", "Maintainer or owner role required.")
    return principal


def require_policy_owner(principal: PrincipalDep) -> Principal:
    if not can_manage_policy(principal.role):
        raise APIError(403, "forbidden", "Owner role required for policy changes.")
    return principal


def require_publisher(principal: PrincipalDep) -> Principal:
    if not can_publish(principal.role):
        raise APIError(403, "forbidden", "Maintainer or owner role required to publish.")
    return principal


ReviewerDep = Annotated[Principal, Depends(require_reviewer)]
PolicyOwnerDep = Annotated[Principal, Depends(require_policy_owner)]
PublisherDep = Annotated[Principal, Depends(require_publisher)]


def pagination(page: int = 1, limit: int = 25) -> tuple[int, int]:
    if page < 1:
        raise APIError(400, "validation_error", "page must be >= 1")
    if limit < 1 or limit > 100:
        raise APIError(400, "validation_error", "limit must be between 1 and 100")
    return page, limit
