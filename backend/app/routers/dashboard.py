"""Dashboard and usage analytics. Every number comes from the database; nothing is invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, workspace_context
from app.models import (
    Agent,
    ApprovalRequest,
    Execution,
    ExecutionStatus,
    UsageRecord,
    Workflow,
)
from app.routers.executions import _exec_out
from app.services.ai_providers import provider_status
from app.services.usage import usage_summary

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["dashboard"])


@router.get("/dashboard")
def dashboard(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    ws = ctx.workspace_id
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    status_counts: dict[str, int] = {
        str(st): int(n)
        for st, n in db.execute(
            select(Execution.status, func.count())
            .where(Execution.workspace_id == ws)
            .group_by(Execution.status)
        ).all()
    }
    month_status: dict[str, int] = {
        str(st): int(n)
        for st, n in db.execute(
            select(Execution.status, func.count())
            .where(Execution.workspace_id == ws, Execution.created_at >= month_start)
            .group_by(Execution.status)
        ).all()
    }
    finished = sum(month_status.get(s, 0) for s in (ExecutionStatus.COMPLETED, ExecutionStatus.FAILED))
    success_rate = (month_status.get(ExecutionStatus.COMPLETED, 0) / finished) if finished else None
    avg_seconds = db.scalar(
        select(func.avg(func.extract("epoch", Execution.finished_at - Execution.started_at))).where(
            Execution.workspace_id == ws,
            Execution.status == ExecutionStatus.COMPLETED,
            Execution.started_at.is_not(None),
            Execution.finished_at.is_not(None),
            Execution.created_at >= month_start,
        )
    )
    recent = db.execute(
        select(Execution, Workflow.name)
        .join(Workflow, Workflow.id == Execution.workflow_id)
        .where(Execution.workspace_id == ws)
        .order_by(Execution.created_at.desc())
        .limit(8)
    ).all()
    failed = db.execute(
        select(Execution, Workflow.name)
        .join(Workflow, Workflow.id == Execution.workflow_id)
        .where(Execution.workspace_id == ws, Execution.status == ExecutionStatus.FAILED)
        .order_by(Execution.created_at.desc())
        .limit(5)
    ).all()
    pending_approvals = (
        db.scalar(
            select(func.count()).where(
                ApprovalRequest.workspace_id == ws, ApprovalRequest.status == "pending"
            )
        )
        or 0
    )
    providers = provider_status(db, ws)
    return {
        "counts": {
            "agents": db.scalar(select(func.count()).where(Agent.workspace_id == ws)) or 0,
            "workflows": db.scalar(select(func.count()).where(Workflow.workspace_id == ws)) or 0,
            "executions_total": sum(status_counts.values()),
            "executions_active": sum(status_counts.get(s, 0) for s in ("queued", "running", "waiting")),
            "pending_approvals": int(pending_approvals),
        },
        "executions_by_status": status_counts,
        "this_month": {
            "executions": sum(month_status.values()),
            "completed": month_status.get(ExecutionStatus.COMPLETED, 0),
            "failed": month_status.get(ExecutionStatus.FAILED, 0),
            "success_rate": round(success_rate, 4) if success_rate is not None else None,
            "avg_duration_seconds": round(float(avg_seconds), 2) if avg_seconds is not None else None,
        },
        "usage": usage_summary(db, ctx.workspace),
        "recent_executions": [_exec_out(e, name) for e, name in recent],
        "recent_failures": [_exec_out(e, name) for e, name in failed],
        "ai_available": any(p["available"] and p["provider"] != "simulated" for p in providers),
        "providers": [{"provider": p["provider"], "available": p["available"]} for p in providers],
    }


@router.get("/analytics")
def analytics(
    days: int = Query(30, ge=1, le=180),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ws = ctx.workspace_id
    since = datetime.now(UTC) - timedelta(days=days)
    day = cast(UsageRecord.created_at, Date)
    daily_usage = db.execute(
        select(
            day,
            func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens),
            func.sum(UsageRecord.estimated_cost_usd),
            func.count(),
        )
        .where(UsageRecord.workspace_id == ws, UsageRecord.kind == "ai", UsageRecord.created_at >= since)
        .group_by(day)
        .order_by(day)
    ).all()
    eday = cast(Execution.created_at, Date)
    daily_exec = db.execute(
        select(eday, Execution.status, func.count())
        .where(Execution.workspace_id == ws, Execution.created_at >= since)
        .group_by(eday, Execution.status)
        .order_by(eday)
    ).all()
    exec_map: dict[str, dict[str, int]] = {}
    for d, st, n in daily_exec:
        exec_map.setdefault(d.isoformat(), {})[st] = int(n)
    by_model = db.execute(
        select(
            UsageRecord.provider,
            UsageRecord.model,
            func.sum(UsageRecord.input_tokens),
            func.sum(UsageRecord.output_tokens),
            func.sum(UsageRecord.estimated_cost_usd),
            func.count(),
        )
        .where(UsageRecord.workspace_id == ws, UsageRecord.kind == "ai", UsageRecord.created_at >= since)
        .group_by(UsageRecord.provider, UsageRecord.model)
        .order_by(func.sum(UsageRecord.estimated_cost_usd).desc())
    ).all()
    by_workflow = db.execute(
        select(
            Workflow.id,
            Workflow.name,
            func.count(Execution.id),
            func.sum(Execution.tokens_used),
            func.sum(Execution.estimated_cost_usd),
        )
        .join(Execution, Execution.workflow_id == Workflow.id)
        .where(Workflow.workspace_id == ws, Execution.created_at >= since)
        .group_by(Workflow.id, Workflow.name)
        .order_by(func.count(Execution.id).desc())
        .limit(10)
    ).all()
    by_agent = db.execute(
        select(
            Agent.id,
            Agent.name,
            func.count(UsageRecord.id),
            func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens),
            func.sum(UsageRecord.estimated_cost_usd),
        )
        .join(UsageRecord, UsageRecord.agent_id == Agent.id)
        .where(Agent.workspace_id == ws, UsageRecord.kind == "ai", UsageRecord.created_at >= since)
        .group_by(Agent.id, Agent.name)
        .order_by(func.sum(UsageRecord.estimated_cost_usd).desc())
        .limit(10)
    ).all()
    tools = db.execute(
        select(UsageRecord.tool_key, func.count())
        .where(UsageRecord.workspace_id == ws, UsageRecord.kind == "tool", UsageRecord.created_at >= since)
        .group_by(UsageRecord.tool_key)
        .order_by(func.count().desc())
    ).all()
    return {
        "days": days,
        "cost_is_estimate": True,
        "daily_usage": [
            {"date": d.isoformat(), "tokens": int(t or 0), "cost_usd": float(c or 0), "requests": int(n)}
            for d, t, c, n in daily_usage
        ],
        "daily_executions": [{"date": d, **v} for d, v in sorted(exec_map.items())],
        "by_model": [
            {
                "provider": p,
                "model": m,
                "input_tokens": int(i or 0),
                "output_tokens": int(o or 0),
                "cost_usd": float(c or 0),
                "requests": int(n),
            }
            for p, m, i, o, c, n in by_model
        ],
        "by_workflow": [
            {"id": str(i), "name": n, "executions": int(c), "tokens": int(t or 0), "cost_usd": float(k or 0)}
            for i, n, c, t, k in by_workflow
        ],
        "by_agent": [
            {"id": str(i), "name": n, "requests": int(c), "tokens": int(t or 0), "cost_usd": float(k or 0)}
            for i, n, c, t, k in by_agent
        ],
        "tool_calls": [{"tool": k, "calls": int(n)} for k, n in tools],
    }
