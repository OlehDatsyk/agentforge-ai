"""Usage accounting and limits. All limits are enforced here, in the backend.

Hierarchy (the smallest applies): platform ceilings (env) >= workspace settings >= workflow settings.
Costs are ESTIMATES computed from a static price table, never provider billing data.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    ACTIVE_EXECUTION_STATUSES,
    Execution,
    UsageRecord,
    Workflow,
    Workspace,
)
from app.services.ai_providers import estimate_cost


class LimitExceededError(Exception):
    """A usage or execution limit was reached. The message is safe to show to users."""


WORKFLOW_LIMIT_KEYS = (
    "max_steps",
    "max_duration_seconds",
    "max_ai_requests",
    "max_tokens",
    "max_executions_per_day",
)


def month_start() -> datetime:
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _bounded(value: Any, ceiling: int, fallback: int) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return min(value, ceiling)
    return min(fallback, ceiling)


def effective_limits(ws: Workspace, workflow: Workflow) -> dict[str, int]:
    s = get_settings()
    wf = workflow.settings or {}
    ws_steps = min(ws.default_max_steps, s.max_steps_ceiling)
    ws_duration = min(ws.default_max_duration_seconds, s.max_duration_ceiling_seconds)
    ws_ai = min(ws.default_max_ai_requests, s.max_ai_requests_ceiling)
    ws_tokens = min(ws.default_max_tokens_per_execution, s.max_tokens_per_execution_ceiling)
    return {
        "max_steps": _bounded(wf.get("max_steps"), ws_steps, ws_steps),
        "max_duration_seconds": _bounded(wf.get("max_duration_seconds"), ws_duration, ws_duration),
        "max_ai_requests": _bounded(wf.get("max_ai_requests"), ws_ai, ws_ai),
        "max_tokens": _bounded(wf.get("max_tokens"), ws_tokens, ws_tokens),
        "max_agent_iterations": s.max_agent_iterations_ceiling,
    }


def month_totals(db: Session, workspace_id: uuid.UUID) -> tuple[int, float]:
    row = db.execute(
        select(
            func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0),
            func.coalesce(func.sum(UsageRecord.estimated_cost_usd), 0),
        ).where(UsageRecord.workspace_id == workspace_id, UsageRecord.created_at >= month_start())
    ).one()
    return int(row[0]), float(row[1])


def check_can_start(db: Session, ws: Workspace, workflow: Workflow) -> None:
    since = datetime.now(UTC) - timedelta(days=1)
    today = (
        db.scalar(select(func.count()).where(Execution.workspace_id == ws.id, Execution.created_at >= since))
        or 0
    )
    if today >= ws.daily_execution_limit:
        raise LimitExceededError(
            f"Workspace limit of {ws.daily_execution_limit} executions per 24 hours reached."
        )
    per_workflow = (workflow.settings or {}).get("max_executions_per_day")
    if isinstance(per_workflow, int) and per_workflow > 0:
        wf_today = (
            db.scalar(
                select(func.count()).where(
                    Execution.workflow_id == workflow.id, Execution.created_at >= since
                )
            )
            or 0
        )
        if wf_today >= per_workflow:
            raise LimitExceededError(
                f"This workflow's limit of {per_workflow} executions per 24 hours is reached."
            )
    active = (
        db.scalar(
            select(func.count()).where(
                Execution.workspace_id == ws.id,
                Execution.status.in_([s.value for s in ACTIVE_EXECUTION_STATUSES]),
            )
        )
        or 0
    )
    if active >= ws.max_concurrent_executions:
        raise LimitExceededError(
            f"{active} executions are already active (limit {ws.max_concurrent_executions}). "
            "Wait for one to finish or cancel it."
        )
    tokens, cost = month_totals(db, ws.id)
    if tokens >= ws.monthly_token_limit:
        raise LimitExceededError("The workspace's monthly AI token limit has been reached.")
    if cost >= ws.monthly_cost_limit_usd:
        raise LimitExceededError("The workspace's monthly estimated AI cost limit has been reached.")


def check_ai_call(db: Session, execution: Execution, ws: Workspace, planned_tokens: int) -> None:
    """Called before every model request. Reads fresh counters from the database."""
    limits = execution.limits or {}
    db.refresh(execution, attribute_names=["ai_requests_used", "tokens_used", "cancel_requested"])
    if execution.ai_requests_used >= int(limits.get("max_ai_requests", 0)):
        raise LimitExceededError(f"Execution AI request limit ({limits.get('max_ai_requests')}) reached.")
    if execution.tokens_used + planned_tokens > int(limits.get("max_tokens", 0)):
        raise LimitExceededError(f"Execution token limit ({limits.get('max_tokens')}) would be exceeded.")
    tokens, cost = month_totals(db, ws.id)
    if tokens + planned_tokens > ws.monthly_token_limit:
        raise LimitExceededError("The workspace's monthly AI token limit would be exceeded.")
    if cost >= ws.monthly_cost_limit_usd:
        raise LimitExceededError("The workspace's monthly estimated AI cost limit has been reached.")


def record_ai_usage(
    db: Session,
    *,
    execution: Execution,
    node_key: str,
    agent_id: uuid.UUID | None,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    cost, _known = estimate_cost(provider, model, input_tokens, output_tokens)
    db.add(
        UsageRecord(
            workspace_id=execution.workspace_id,
            execution_id=execution.id,
            workflow_id=execution.workflow_id,
            agent_id=agent_id,
            node_key=node_key,
            kind="ai",
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=Decimal(str(cost)),
        )
    )
    db.execute(
        update(Execution)
        .where(Execution.id == execution.id)
        .values(
            ai_requests_used=Execution.ai_requests_used + 1,
            tokens_used=Execution.tokens_used + input_tokens + output_tokens,
            estimated_cost_usd=Execution.estimated_cost_usd + Decimal(str(cost)),
        )
    )
    db.flush()
    return cost


def record_tool_usage(
    db: Session, execution: Execution, node_key: str, agent_id: uuid.UUID | None, tool_key: str
) -> None:
    db.add(
        UsageRecord(
            workspace_id=execution.workspace_id,
            execution_id=execution.id,
            workflow_id=execution.workflow_id,
            agent_id=agent_id,
            node_key=node_key,
            kind="tool",
            tool_key=tool_key,
        )
    )


def usage_summary(db: Session, ws: Workspace) -> dict[str, Any]:
    s = get_settings()
    tokens, cost = month_totals(db, ws.id)
    since = datetime.now(UTC) - timedelta(days=1)
    today = (
        db.scalar(select(func.count()).where(Execution.workspace_id == ws.id, Execution.created_at >= since))
        or 0
    )
    meters: dict[str, dict[str, Any]] = {
        "monthly_tokens": {"used": tokens, "limit": ws.monthly_token_limit},
        "monthly_cost_usd": {"used": round(cost, 4), "limit": ws.monthly_cost_limit_usd},
        "executions_24h": {"used": int(today), "limit": ws.daily_execution_limit},
    }
    warnings = []
    for name, meter in meters.items():
        ratio = (meter["used"] / meter["limit"]) if meter["limit"] else 0
        meter["ratio"] = round(ratio, 4)
        if ratio >= 1:
            warnings.append(f"{name.replace('_', ' ')} limit reached")
        elif ratio >= s.usage_warning_ratio:
            warnings.append(f"{name.replace('_', ' ')} at {round(ratio * 100)}% of the limit")
    return {"meters": meters, "warnings": warnings, "cost_is_estimate": True}
