"""Workspaces, memberships, usage and audit log."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, get_current_user, require_role, workspace_context
from app.models import ROLE_RANK, AuditEvent, Membership, Role, User, Workspace
from app.ratelimit import client_ip, enforce
from app.schemas import NameDescription, WorkspaceOut
from app.security import verify_password
from app.services import audit, usage
from app.services.workspaces import create_workspace

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


class MemberIn(BaseModel):
    email: EmailStr
    role: Role = Role.VIEWER


class RoleIn(BaseModel):
    role: Role


class TransferIn(BaseModel):
    user_id: uuid.UUID


class DeleteWorkspaceIn(BaseModel):
    confirm_name: str = Field(max_length=120)
    password: str = Field(min_length=1, max_length=200)


def _ws_out(workspace: Workspace, role: str) -> WorkspaceOut:
    return WorkspaceOut.of(workspace, role)


@router.get("", response_model=list[WorkspaceOut])
def list_workspaces(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[WorkspaceOut]:
    rows = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user.id)
        .order_by(Workspace.created_at)
    ).all()
    return [_ws_out(w, role) for w, role in rows]


@router.post("", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
def create(
    body: NameDescription,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceOut:
    enforce(request, "create-workspace", limit=10, window_seconds=3600, subject=str(user.id))
    count = (
        db.scalar(
            select(func.count()).where(Membership.user_id == user.id, Membership.role == Role.OWNER.value)
        )
        or 0
    )
    if count >= 20:
        raise HTTPException(status_code=409, detail="You can own at most 20 workspaces.")
    workspace = create_workspace(db, user, body.name, body.description)
    audit.record(
        db, "workspace.created", workspace_id=workspace.id, user_id=user.id, ip_address=client_ip(request)
    )
    db.commit()
    return _ws_out(workspace, Role.OWNER.value)


@router.get("/{workspace_id}", response_model=WorkspaceOut)
def get_workspace(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> WorkspaceOut:
    ctx.user.last_workspace_id = ctx.workspace_id
    db.commit()
    return _ws_out(ctx.workspace, ctx.role.value)


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
def update_workspace(
    body: NameDescription,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> WorkspaceOut:
    workspace = db.merge(ctx.workspace)
    workspace.name, workspace.description = body.name, body.description
    audit.record(
        db, "workspace.updated", workspace_id=ctx.workspace_id, user_id=ctx.user.id, ip_address=ctx.ip
    )
    db.commit()
    return _ws_out(workspace, ctx.role.value)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(
    body: DeleteWorkspaceIn,
    ctx: WorkspaceContext = Depends(require_role(Role.OWNER)),
    db: Session = Depends(get_db),
) -> Response:
    if body.confirm_name != ctx.workspace.name:
        raise HTTPException(status_code=400, detail="Type the workspace name exactly to confirm deletion.")
    if not verify_password(body.password, ctx.user.password_hash):
        raise HTTPException(status_code=400, detail="Password is incorrect.")
    audit.record(
        db,
        "workspace.deleted",
        user_id=ctx.user.id,
        ip_address=ctx.ip,
        details={"workspace_id": str(ctx.workspace_id), "name": ctx.workspace.name},
    )
    db.delete(db.merge(ctx.workspace))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- members


def _member_out(m: Membership, u: User) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "user_id": str(u.id),
        "email": u.email,
        "full_name": u.full_name,
        "role": m.role,
        "created_at": m.created_at.isoformat(),
    }


@router.get("/{workspace_id}/members")
def list_members(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == ctx.workspace_id)
        .order_by(Membership.created_at)
    ).all()
    return [_member_out(m, u) for m, u in rows]


def _can_assign(ctx: WorkspaceContext, role: Role) -> bool:
    if role == Role.OWNER:
        return False  # use transfer-ownership
    if ctx.role == Role.OWNER:
        return True
    return ROLE_RANK[role] < ROLE_RANK[Role.ADMIN]  # admins manage builders, operators and viewers


@router.post("/{workspace_id}/members", status_code=status.HTTP_201_CREATED)
def add_member(
    body: MemberIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "add-member", limit=30, window_seconds=3600, subject=str(ctx.user.id))
    if not _can_assign(ctx, body.role):
        raise HTTPException(status_code=403, detail="You cannot assign that role.")
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is None:
        raise HTTPException(
            status_code=404,
            detail="No account uses that email. Ask the person to register first, then add them.",
        )
    exists = db.scalar(
        select(Membership).where(Membership.workspace_id == ctx.workspace_id, Membership.user_id == user.id)
    )
    if exists:
        raise HTTPException(status_code=409, detail="That user is already a member.")
    membership = Membership(workspace_id=ctx.workspace_id, user_id=user.id, role=body.role.value)
    db.add(membership)
    audit.record(
        db,
        "member.added",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="user",
        target_id=user.id,
        details={"role": body.role.value},
        ip_address=ctx.ip,
    )
    db.commit()
    return _member_out(membership, user)


def _get_membership(db: Session, ctx: WorkspaceContext, membership_id: uuid.UUID) -> Membership:
    m = db.scalar(
        select(Membership).where(Membership.id == membership_id, Membership.workspace_id == ctx.workspace_id)
    )
    if m is None:
        raise HTTPException(status_code=404, detail="Member not found")
    return m


@router.patch("/{workspace_id}/members/{membership_id}")
def change_role(
    membership_id: uuid.UUID,
    body: RoleIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    m = _get_membership(db, ctx, membership_id)
    if m.user_id == ctx.user.id:
        raise HTTPException(status_code=400, detail="You cannot change your own role.")
    if (
        m.role == Role.OWNER.value
        or not _can_assign(ctx, body.role)
        or (ctx.role != Role.OWNER and ROLE_RANK[Role(m.role)] >= ROLE_RANK[Role.ADMIN])
    ):
        raise HTTPException(status_code=403, detail="You cannot change this member's role.")
    old = m.role
    m.role = body.role.value
    audit.record(
        db,
        "member.role_changed",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="user",
        target_id=m.user_id,
        details={"from": old, "to": m.role},
        ip_address=ctx.ip,
    )
    db.commit()
    user = db.get(User, m.user_id)
    assert user is not None
    return _member_out(m, user)


@router.delete("/{workspace_id}/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    membership_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> Response:
    m = _get_membership(db, ctx, membership_id)
    leaving = m.user_id == ctx.user.id
    if m.role == Role.OWNER.value:
        raise HTTPException(status_code=400, detail="The owner cannot be removed. Transfer ownership first.")
    if not leaving:
        if not ctx.at_least(Role.ADMIN) or (
            ctx.role != Role.OWNER and ROLE_RANK[Role(m.role)] >= ROLE_RANK[Role.ADMIN]
        ):
            raise HTTPException(status_code=403, detail="You cannot remove this member.")
    db.delete(m)
    audit.record(
        db,
        "member.left" if leaving else "member.removed",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="user",
        target_id=m.user_id,
        ip_address=ctx.ip,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{workspace_id}/transfer-ownership")
def transfer_ownership(
    body: TransferIn, ctx: WorkspaceContext = Depends(require_role(Role.OWNER)), db: Session = Depends(get_db)
) -> dict[str, str]:
    target = db.scalar(
        select(Membership).where(
            Membership.workspace_id == ctx.workspace_id, Membership.user_id == body.user_id
        )
    )
    if target is None or target.user_id == ctx.user.id:
        raise HTTPException(status_code=404, detail="Member not found")
    target.role = Role.OWNER.value
    mine = db.merge(ctx.membership)
    mine.role = Role.ADMIN.value
    audit.record(
        db,
        "workspace.ownership_transferred",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="user",
        target_id=body.user_id,
        ip_address=ctx.ip,
    )
    db.commit()
    return {"message": "Ownership transferred. You are now an administrator."}


# --------------------------------------------------------------------------- usage & audit


@router.get("/{workspace_id}/usage")
def get_usage(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return usage.usage_summary(db, ctx.workspace)


@router.get("/{workspace_id}/audit-events")
def audit_events(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.execute(
        select(AuditEvent, User.email)
        .outerjoin(User, User.id == AuditEvent.user_id)
        .where(AuditEvent.workspace_id == ctx.workspace_id)
        .order_by(AuditEvent.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).where(AuditEvent.workspace_id == ctx.workspace_id)) or 0
    return {
        "total": total,
        "items": [
            {
                "id": str(e.id),
                "action": e.action,
                "actor_email": email,
                "target_type": e.target_type,
                "target_id": e.target_id,
                "details": e.details,
                "ip_address": e.ip_address,
                "created_at": e.created_at.isoformat(),
            }
            for e, email in rows
        ],
    }


class LimitsIn(BaseModel):
    """Partial update: omitted fields keep their current value."""

    monthly_token_limit: int | None = Field(default=None, ge=1_000, le=1_000_000_000)
    monthly_cost_limit_usd: float | None = Field(default=None, ge=0, le=100_000)
    daily_execution_limit: int | None = Field(default=None, ge=1, le=100_000)
    max_concurrent_executions: int | None = Field(default=None, ge=1, le=50)
    default_max_steps: int | None = Field(default=None, ge=1, le=10_000)
    default_max_duration_seconds: int | None = Field(default=None, ge=10, le=86_400)
    default_max_ai_requests: int | None = Field(default=None, ge=0, le=10_000)
    default_max_tokens_per_execution: int | None = Field(default=None, ge=100, le=100_000_000)
    memory_retention_days: int | None = Field(default=None, ge=1, le=365)


@router.put("/{workspace_id}/limits", response_model=WorkspaceOut)
def update_limits(
    body: LimitsIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> WorkspaceOut:
    """Admins tune workspace limits. Values above the platform ceilings are clamped to them."""
    from app.config import get_settings

    s = get_settings()
    workspace = db.merge(ctx.workspace)
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    ceilings = {
        "default_max_steps": s.max_steps_ceiling,
        "default_max_duration_seconds": s.max_duration_ceiling_seconds,
        "default_max_ai_requests": s.max_ai_requests_ceiling,
        "default_max_tokens_per_execution": s.max_tokens_per_execution_ceiling,
    }
    for key, ceiling in ceilings.items():
        if key in values:
            values[key] = min(values[key], ceiling)
    for key, value in values.items():
        setattr(workspace, key, value)
    audit.record(
        db,
        "workspace.limits_updated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        details=values,
        ip_address=ctx.ip,
    )
    db.commit()
    return _ws_out(workspace, ctx.role.value)
