from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from reviewlens.api.deps import (
    PrincipalDep,
    SessionDep,
    SettingsDep,
    check_login_rate,
)
from reviewlens.api.errors import APIError
from reviewlens.api.schemas import LoginRequest, LoginResponse, MeResponse, WorkspaceSwitchRequest
from reviewlens.application.services import (
    add_audit,
    create_session,
    revoke_session,
    rotate_session,
    switch_session_workspace,
)
from reviewlens.domain.enums import Role
from reviewlens.domain.policies import (
    can_manage_policy,
    can_publish,
    can_review,
)
from reviewlens.infrastructure import models
from reviewlens.infrastructure.security import verify_password

router = APIRouter(prefix="/api/v1", tags=["auth"])

SESSION_COOKIE = "rl_session"
CSRF_COOKIE = "rl_csrf"


def _set_cookies(response: Response, token: str, csrf: str, max_age: int, secure: bool) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=max_age,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


def _clear_cookies(response: Response, secure: bool) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=secure, samesite="lax")


async def _me_payload(session: SessionDep, principal: PrincipalDep, settings: SettingsDep) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(models.Membership, models.Workspace)
            .join(models.Workspace, models.Workspace.id == models.Membership.workspace_id)
            .where(models.Membership.user_id == principal.user_id)
            .order_by(models.Workspace.name.asc())
        )
    ).all()
    workspaces = [
        {"id": workspace.id, "name": workspace.name, "slug": workspace.slug, "role": membership.role}
        for membership, workspace in rows
    ]
    if principal.auth_type == "token":
        workspaces = [
            {
                "id": principal.workspace_id,
                "name": "",
                "slug": "",
                "role": principal.role.value,
            }
        ]
        user = {
            "id": principal.user_id,
            "email": principal.email,
            "display_name": principal.display_name,
        }
    else:
        user_obj = await session.scalar(select(models.User).where(models.User.id == principal.user_id))
        if user_obj is None:
            raise APIError(401, "unauthorized", "User not found.")
        user = {
            "id": user_obj.id,
            "email": user_obj.email,
            "display_name": user_obj.display_name,
        }
    return {
        "user": user,
        "active_workspace_id": principal.workspace_id,
        "workspaces": workspaces,
        "csrf_token": principal.csrf_token,
        "demo_mode": settings.demo_mode,
        "github_mode": settings.github_mode,
        "capabilities": {
            "can_review": can_review(principal.role),
            "can_publish": can_publish(principal.role),
            "can_manage_policy": can_manage_policy(principal.role),
            "read_only_token": principal.auth_type == "token",
        },
    }


@router.post("/auth/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    client_host = request.client.host if request.client else "unknown"
    email = body.email.strip().lower()
    check_login_rate(settings, f"{client_host}:{email}")
    user = await session.scalar(select(models.User).where(models.User.email == email))
    if user is None or user.status != "active" or not verify_password(user.password_hash, body.password):
        add_audit(
            session,
            workspace_id=None,
            action="auth.login_failed",
            actor_type="anonymous",
            metadata={"reason": "invalid_credentials"},
        )
        await session.commit()
        raise APIError(401, "invalid_credentials", "Invalid email or password.")
    membership_rows = (
        await session.execute(
            select(models.Membership, models.Workspace)
            .join(models.Workspace, models.Workspace.id == models.Membership.workspace_id)
            .where(models.Membership.user_id == user.id)
            .order_by(models.Workspace.created_at.asc())
        )
    ).all()
    if not membership_rows:
        raise APIError(403, "forbidden", "User has no workspace membership.")
    first_membership, _first_workspace = membership_rows[0]
    token, db_session = await create_session(
        session,
        user_id=user.id,
        workspace_id=first_membership.workspace_id,
        ttl_minutes=settings.session_ttl_minutes,
    )
    add_audit(
        session,
        workspace_id=first_membership.workspace_id,
        action="auth.login",
        actor_id=user.id,
        metadata={"role": first_membership.role},
    )
    await session.commit()
    _set_cookies(
        response,
        token,
        db_session.csrf_token,
        settings.session_ttl_minutes * 60,
        settings.cookie_secure,
    )
    from reviewlens.application.principal import Principal

    principal = Principal(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        workspace_id=first_membership.workspace_id,
        role=Role(first_membership.role),
        auth_type="session",
        session_id=db_session.id,
        csrf_token=db_session.csrf_token,
    )
    payload = await _me_payload(session, principal, settings)
    return payload


@router.post("/auth/logout")
async def logout(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    if principal.auth_type == "session" and principal.session_id is not None:
        await revoke_session(session, principal.session_id)
        add_audit(
            session,
            workspace_id=principal.workspace_id,
            action="auth.logout",
            actor_id=principal.user_id,
        )
        await session.commit()
    _clear_cookies(response, settings.cookie_secure)
    return {"status": "logged_out"}


@router.post("/auth/refresh", response_model=MeResponse)
async def refresh(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    if principal.auth_type != "session" or principal.session_id is None:
        raise APIError(400, "validation_error", "Session authentication required.")
    existing = await session.scalar(
        select(models.Session).where(models.Session.id == principal.session_id)
    )
    if existing is None or existing.revoked_at is not None:
        raise APIError(401, "unauthorized", "Session is no longer valid.")
    token, new_session = await rotate_session(
        session, existing, ttl_minutes=settings.session_ttl_minutes
    )
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="auth.session_rotated",
        actor_id=principal.user_id,
    )
    await session.commit()
    _set_cookies(
        response,
        token,
        new_session.csrf_token,
        settings.session_ttl_minutes * 60,
        settings.cookie_secure,
    )
    from reviewlens.application.principal import Principal

    new_principal = Principal(
        user_id=principal.user_id,
        email=principal.email,
        display_name=principal.display_name,
        workspace_id=principal.workspace_id,
        role=principal.role,
        auth_type="session",
        session_id=new_session.id,
        csrf_token=new_session.csrf_token,
    )
    return await _me_payload(session, new_principal, settings)


@router.post("/auth/session/workspace", response_model=MeResponse)
async def switch_workspace(
    body: WorkspaceSwitchRequest,
    session: SessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    if principal.auth_type != "session" or principal.session_id is None:
        raise APIError(400, "validation_error", "Session authentication required.")
    switched = await switch_session_workspace(
        session,
        session_id=principal.session_id,
        user_id=principal.user_id,
        workspace_id=body.workspace_id,
    )
    if not switched:
        raise APIError(403, "forbidden", "No membership in the requested workspace.")
    membership = await session.scalar(
        select(models.Membership).where(
            models.Membership.workspace_id == body.workspace_id,
            models.Membership.user_id == principal.user_id,
        )
    )
    if membership is None:
        raise APIError(403, "forbidden", "No membership in the requested workspace.")
    await session.commit()
    from reviewlens.application.principal import Principal

    new_principal = Principal(
        user_id=principal.user_id,
        email=principal.email,
        display_name=principal.display_name,
        workspace_id=body.workspace_id,
        role=Role(membership.role),
        auth_type="session",
        session_id=principal.session_id,
        csrf_token=principal.csrf_token,
    )
    return await _me_payload(session, new_principal, settings)


@router.get("/me", response_model=MeResponse)
async def me(
    session: SessionDep, settings: SettingsDep, principal: PrincipalDep
) -> dict[str, Any]:
    return await _me_payload(session, principal, settings)
