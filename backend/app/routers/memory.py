"""Inspect and delete agent memory; manage explicitly saved workspace knowledge."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, get_scoped, require_role, workspace_context
from app.models import Agent, MemoryRecord, Role
from app.services import audit
from app.services.memory import search_workspace_knowledge

router = APIRouter(prefix="/api/workspaces/{workspace_id}/memory", tags=["memory"])


class KnowledgeIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=50_000)
    source: str = Field(default="", max_length=200)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class BulkDeleteIn(BaseModel):
    scope: Literal["conversation", "run", "workspace"]
    agent_id: uuid.UUID | None = None


def _out(r: MemoryRecord, agent_name: str | None) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "scope": r.scope,
        "agent_id": str(r.agent_id) if r.agent_id else None,
        "agent_name": agent_name,
        "execution_id": str(r.execution_id) if r.execution_id else None,
        "conversation_key": r.conversation_key,
        "role": r.role,
        "title": r.title,
        "content": r.content,
        "source": r.source,
        "created_at": r.created_at.isoformat(),
        "expires_at": r.expires_at.isoformat() if r.expires_at else None,
    }


@router.get("")
def list_memory(
    scope: str | None = None,
    agent_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    query = (
        select(MemoryRecord, Agent.name)
        .outerjoin(Agent, Agent.id == MemoryRecord.agent_id)
        .where(MemoryRecord.workspace_id == ctx.workspace_id)
    )
    count = (
        select(func.count()).select_from(MemoryRecord).where(MemoryRecord.workspace_id == ctx.workspace_id)
    )
    if scope:
        query, count = query.where(MemoryRecord.scope == scope), count.where(MemoryRecord.scope == scope)
    if agent_id:
        query, count = (
            query.where(MemoryRecord.agent_id == agent_id),
            count.where(MemoryRecord.agent_id == agent_id),
        )
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        cond = MemoryRecord.content.ilike(like) | MemoryRecord.title.ilike(like)
        query, count = query.where(cond), count.where(cond)
    rows = db.execute(query.order_by(MemoryRecord.created_at.desc()).limit(limit).offset(offset)).all()
    return {"total": db.scalar(count) or 0, "items": [_out(r, n) for r, n in rows]}


@router.post("/knowledge", status_code=status.HTTP_201_CREATED)
def add_knowledge(
    body: KnowledgeIn,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    total = (
        db.scalar(
            select(func.count()).where(
                MemoryRecord.workspace_id == ctx.workspace_id, MemoryRecord.scope == "workspace"
            )
        )
        or 0
    )
    if total >= 2000:
        raise HTTPException(status_code=409, detail="A workspace can hold at most 2,000 knowledge records.")
    rec = MemoryRecord(
        workspace_id=ctx.workspace_id,
        scope="workspace",
        role="note",
        title=body.title.strip(),
        content=body.content,
        source=body.source or "manual",
        created_by=ctx.user.id,
        expires_at=datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
    )
    db.add(rec)
    audit.record(
        db,
        "memory.knowledge_added",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="memory",
        target_id=rec.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return _out(rec, None)


@router.get("/knowledge/search")
def search(
    q: str = Query(min_length=1, max_length=500),
    top_k: int = Query(5, ge=1, le=10),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return search_workspace_knowledge(db, ctx.workspace_id, q, top_k)


@router.delete("/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_record(
    record_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> Response:
    rec = get_scoped(db, MemoryRecord, record_id, ctx, "Memory record")
    audit.record(
        db,
        "memory.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="memory",
        target_id=rec.id,
        details={"scope": rec.scope},
        ip_address=ctx.ip,
    )
    db.delete(rec)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/delete-bulk")
def bulk_delete(
    body: BulkDeleteIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    stmt = delete(MemoryRecord).where(
        MemoryRecord.workspace_id == ctx.workspace_id, MemoryRecord.scope == body.scope
    )
    if body.agent_id:
        stmt = stmt.where(MemoryRecord.agent_id == body.agent_id)
    deleted = int(db.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]
    audit.record(
        db,
        "memory.bulk_deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="memory",
        details={
            "scope": body.scope,
            "agent_id": str(body.agent_id) if body.agent_id else None,
            "deleted": deleted,
        },
        ip_address=ctx.ip,
    )
    db.commit()
    return {"deleted": deleted}
