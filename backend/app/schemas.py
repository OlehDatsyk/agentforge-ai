"""Shared API schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import User, Workspace


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    full_name: str
    last_workspace_id: uuid.UUID | None = None
    created_at: datetime


def user_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user: UserOut


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    role: str
    created_at: datetime
    limits: dict[str, Any]

    @classmethod
    def of(cls, w: Workspace, role: str) -> WorkspaceOut:
        return cls(
            id=w.id,
            name=w.name,
            description=w.description,
            role=role,
            created_at=w.created_at,
            limits={
                "monthly_token_limit": w.monthly_token_limit,
                "monthly_cost_limit_usd": w.monthly_cost_limit_usd,
                "daily_execution_limit": w.daily_execution_limit,
                "max_concurrent_executions": w.max_concurrent_executions,
                "default_max_steps": w.default_max_steps,
                "default_max_duration_seconds": w.default_max_duration_seconds,
                "default_max_ai_requests": w.default_max_ai_requests,
                "default_max_tokens_per_execution": w.default_max_tokens_per_execution,
                "memory_retention_days": w.memory_retention_days,
            },
        )


class NameDescription(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Name cannot be blank")
        return v
