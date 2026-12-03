"""Workspace lifecycle helpers."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Membership, Role, User, Workspace
from app.tools.registry import seed_workspace_permissions


def create_workspace(db: Session, user: User, name: str, description: str = "") -> Workspace:
    s = get_settings()
    workspace = Workspace(
        name=name,
        description=description,
        created_by=user.id,
        monthly_token_limit=s.default_monthly_token_limit,
        monthly_cost_limit_usd=s.default_monthly_cost_limit_usd,
        daily_execution_limit=s.default_daily_execution_limit,
        max_concurrent_executions=s.default_max_concurrent_executions,
        default_max_steps=min(50, s.max_steps_ceiling),
        default_max_duration_seconds=min(600, s.max_duration_ceiling_seconds),
        default_max_ai_requests=min(25, s.max_ai_requests_ceiling),
        default_max_tokens_per_execution=min(100_000, s.max_tokens_per_execution_ceiling),
        memory_retention_days=30,
    )
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER.value))
    seed_workspace_permissions(db, workspace.id)
    user.last_workspace_id = workspace.id
    return workspace
