"""Agents: CRUD, versioned configuration, templates and duplication."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, get_scoped, require_role, workspace_context
from app.models import Agent, AgentConfig, Role, WorkflowNode
from app.ratelimit import enforce
from app.services import audit
from app.services.ai_providers import validate_model
from app.services.memory import MEMORY_MODES
from app.services.templates import AGENT_TEMPLATES, PUBLIC_AGENT_TEMPLATES, agent_template_payload
from app.tools.registry import TOOLS

router = APIRouter(prefix="/api/workspaces/{workspace_id}/agents", tags=["agents"])
templates_router = APIRouter(prefix="/api/agent-templates", tags=["agents"])


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    role: str = Field(default="", max_length=200)
    instructions: str = Field(default="", max_length=20_000)
    provider: Literal["openai", "anthropic", "gemini", "simulated"]
    model: str = Field(min_length=2, max_length=120)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int = Field(default=1024, ge=16, le=16_000)
    max_execution_seconds: int = Field(default=120, ge=5, le=1800)
    max_iterations: int = Field(default=4, ge=1, le=50)
    tools: list[str] = Field(default_factory=list, max_length=20)
    memory_mode: str = "none"
    memory_settings: dict[str, Any] = Field(default_factory=dict)
    output_format: Literal["text", "json"] = "text"
    output_schema: dict[str, Any] = Field(default_factory=dict)
    template_key: str | None = Field(default=None, max_length=60)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Name cannot be blank")
        return v

    @field_validator("tools")
    @classmethod
    def _tools(cls, v: list[str]) -> list[str]:
        unknown = [t for t in v if t not in TOOLS]
        if unknown:
            raise ValueError(f"Unknown tools: {', '.join(unknown[:5])}")
        return list(dict.fromkeys(v))

    @field_validator("memory_mode")
    @classmethod
    def _memory(cls, v: str) -> str:
        if v not in MEMORY_MODES:
            raise ValueError(f"memory_mode must be one of {', '.join(MEMORY_MODES)}")
        return v

    @field_validator("memory_settings")
    @classmethod
    def _memory_settings(cls, v: dict[str, Any]) -> dict[str, Any]:
        allowed = {"max_turns", "retention_days"}
        if set(v) - allowed:
            raise ValueError("memory_settings supports only max_turns and retention_days")
        for key in v:
            if not isinstance(v[key], int) or not 1 <= v[key] <= 365:
                raise ValueError(f"{key} must be an integer between 1 and 365")
        return v

    @field_validator("output_schema")
    @classmethod
    def _schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        import json

        if len(json.dumps(v)) > 8000:
            raise ValueError("Output schema is too large")
        return v


def _config_out(cfg: AgentConfig) -> dict[str, Any]:
    return {
        "id": str(cfg.id),
        "version": cfg.version,
        "instructions": cfg.instructions,
        "provider": cfg.provider,
        "model": cfg.model,
        "temperature": cfg.temperature,
        "max_output_tokens": cfg.max_output_tokens,
        "max_execution_seconds": cfg.max_execution_seconds,
        "max_iterations": cfg.max_iterations,
        "tools": cfg.tools,
        "memory_mode": cfg.memory_mode,
        "memory_settings": cfg.memory_settings,
        "output_format": cfg.output_format,
        "output_schema": cfg.output_schema,
        "created_at": cfg.created_at.isoformat(),
    }


def agent_out(agent: Agent, cfg: AgentConfig | None, usage_count: int = 0) -> dict[str, Any]:
    return {
        "id": str(agent.id),
        "name": agent.name,
        "description": agent.description,
        "role": agent.role,
        "template_key": agent.template_key,
        "created_at": agent.created_at.isoformat(),
        "updated_at": agent.updated_at.isoformat(),
        "config": _config_out(cfg) if cfg else None,
        "workflow_count": usage_count,
    }


def _check_model(body: AgentIn) -> None:
    try:
        validate_model(body.provider, body.model)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.max_iterations > get_settings().max_agent_iterations_ceiling:
        raise HTTPException(
            status_code=422,
            detail=f"max_iterations cannot exceed the platform limit of {get_settings().max_agent_iterations_ceiling}.",
        )


def _new_config(db: Session, agent: Agent, body: AgentIn, user_id: uuid.UUID) -> AgentConfig:
    version = (
        db.scalar(select(func.max(AgentConfig.version)).where(AgentConfig.agent_id == agent.id)) or 0
    ) + 1
    cfg = AgentConfig(
        agent_id=agent.id,
        workspace_id=agent.workspace_id,
        version=version,
        instructions=body.instructions,
        provider=body.provider,
        model=body.model,
        temperature=body.temperature,
        max_output_tokens=body.max_output_tokens,
        max_execution_seconds=body.max_execution_seconds,
        max_iterations=body.max_iterations,
        tools=body.tools,
        memory_mode=body.memory_mode,
        memory_settings=body.memory_settings,
        output_format=body.output_format,
        output_schema=body.output_schema,
        created_by=user_id,
    )
    db.add(cfg)
    db.flush()
    agent.current_config_id = cfg.id
    return cfg


def _name_taken(db: Session, ctx: WorkspaceContext, name: str, exclude: uuid.UUID | None = None) -> bool:
    q = select(Agent.id).where(Agent.workspace_id == ctx.workspace_id, func.lower(Agent.name) == name.lower())
    if exclude:
        q = q.where(Agent.id != exclude)
    return db.scalar(q) is not None


def create_agent_record(db: Session, ctx: WorkspaceContext, body: AgentIn) -> tuple[Agent, AgentConfig]:
    agent = Agent(
        workspace_id=ctx.workspace_id,
        name=body.name,
        description=body.description,
        role=body.role,
        template_key=body.template_key if body.template_key in AGENT_TEMPLATES else None,
        created_by=ctx.user.id,
    )
    db.add(agent)
    db.flush()
    cfg = _new_config(db, agent, body, ctx.user.id)
    return agent, cfg


@templates_router.get("")
def list_agent_templates() -> list[dict[str, Any]]:
    return [{"key": k, **agent_template_payload(k)} for k in PUBLIC_AGENT_TEMPLATES]


def _usage_counts(db: Session, ctx: WorkspaceContext) -> dict[str, int]:
    from app.models import Workflow

    # A literal key (not a bind parameter) so SELECT and GROUP BY are the same expression.
    agent_ref = WorkflowNode.config.op("->>")(literal_column("'agent_id'"))
    rows = db.execute(
        select(agent_ref, func.count(func.distinct(Workflow.id)))
        .join(Workflow, Workflow.current_version_id == WorkflowNode.version_id)
        .where(WorkflowNode.workspace_id == ctx.workspace_id, WorkflowNode.type == "agent")
        .group_by(agent_ref)
    ).all()
    return {str(a): int(c) for a, c in rows if a}


@router.get("")
def list_agents(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Agent, AgentConfig)
        .outerjoin(AgentConfig, AgentConfig.id == Agent.current_config_id)
        .where(Agent.workspace_id == ctx.workspace_id)
        .order_by(Agent.name)
    ).all()
    counts = _usage_counts(db, ctx)
    return [agent_out(a, c, counts.get(str(a.id), 0)) for a, c in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_agent(
    body: AgentIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "create-agent", limit=60, window_seconds=3600, subject=str(ctx.user.id))
    _check_model(body)
    if _name_taken(db, ctx, body.name):
        raise HTTPException(status_code=409, detail="An agent with this name already exists.")
    count = db.scalar(select(func.count()).where(Agent.workspace_id == ctx.workspace_id)) or 0
    if count >= 200:
        raise HTTPException(status_code=409, detail="A workspace can have at most 200 agents.")
    agent, cfg = create_agent_record(db, ctx, body)
    audit.record(
        db,
        "agent.created",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="agent",
        target_id=agent.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return agent_out(agent, cfg)


@router.get("/{agent_id}")
def get_agent(
    agent_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    agent = get_scoped(db, Agent, agent_id, ctx, "Agent")
    cfg = db.get(AgentConfig, agent.current_config_id) if agent.current_config_id else None
    return agent_out(agent, cfg, _usage_counts(db, ctx).get(str(agent.id), 0))


@router.put("/{agent_id}")
def update_agent(
    agent_id: uuid.UUID,
    body: AgentIn,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    agent = get_scoped(db, Agent, agent_id, ctx, "Agent")
    _check_model(body)
    if _name_taken(db, ctx, body.name, exclude=agent.id):
        raise HTTPException(status_code=409, detail="An agent with this name already exists.")
    agent.name, agent.description, agent.role = body.name, body.description, body.role
    cfg = _new_config(db, agent, body, ctx.user.id)
    audit.record(
        db,
        "agent.updated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="agent",
        target_id=agent.id,
        details={"config_version": cfg.version},
        ip_address=ctx.ip,
    )
    db.commit()
    return agent_out(agent, cfg)


@router.get("/{agent_id}/versions")
def agent_versions(
    agent_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    agent = get_scoped(db, Agent, agent_id, ctx, "Agent")
    rows = db.scalars(
        select(AgentConfig)
        .where(AgentConfig.agent_id == agent.id, AgentConfig.workspace_id == ctx.workspace_id)
        .order_by(AgentConfig.version.desc())
        .limit(50)
    ).all()
    return [_config_out(c) for c in rows]


@router.post("/{agent_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_agent(
    agent_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    agent = get_scoped(db, Agent, agent_id, ctx, "Agent")
    cfg = db.get(AgentConfig, agent.current_config_id) if agent.current_config_id else None
    if cfg is None:
        raise HTTPException(status_code=409, detail="This agent has no configuration to copy.")
    base = f"{agent.name} (copy)"[:110]
    name, n = base, 2
    while _name_taken(db, ctx, name):
        name, n = f"{base} {n}", n + 1
    body = AgentIn(
        name=name,
        description=agent.description,
        role=agent.role,
        instructions=cfg.instructions,
        provider=cfg.provider,
        model=cfg.model,
        temperature=cfg.temperature,
        max_output_tokens=cfg.max_output_tokens,
        max_execution_seconds=cfg.max_execution_seconds,
        max_iterations=cfg.max_iterations,
        tools=list(cfg.tools),
        memory_mode=cfg.memory_mode,
        memory_settings=dict(cfg.memory_settings),
        output_format=cfg.output_format,
        output_schema=dict(cfg.output_schema),
        template_key=agent.template_key,
    )
    new, new_cfg = create_agent_record(db, ctx, body)
    audit.record(
        db,
        "agent.duplicated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="agent",
        target_id=new.id,
        details={"from": str(agent.id)},
        ip_address=ctx.ip,
    )
    db.commit()
    return agent_out(new, new_cfg)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent(
    agent_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> Response:
    agent = get_scoped(db, Agent, agent_id, ctx, "Agent")
    used = _usage_counts(db, ctx).get(str(agent.id), 0)
    if used:
        raise HTTPException(
            status_code=409, detail=f"This agent is used by {used} workflow(s). Remove it from them first."
        )
    audit.record(
        db,
        "agent.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="agent",
        target_id=agent.id,
        details={"name": agent.name},
        ip_address=ctx.ip,
    )
    db.delete(agent)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
