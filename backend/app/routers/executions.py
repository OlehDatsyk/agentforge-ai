"""Executions (runs), node results, logs, cancellation, re-runs and human approvals."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, get_scoped, require_role, workspace_context
from app.engine.graph import validate_graph
from app.engine.runner import enqueue_execution
from app.models import (
    Agent,
    ApprovalRequest,
    Execution,
    ExecutionLog,
    ExecutionStatus,
    NodeExecution,
    Role,
    User,
    Workflow,
    WorkflowVersion,
)
from app.ratelimit import enforce
from app.services import audit, usage
from app.tools.builtin import TYPE_CHECKS

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["executions"])


class RunIn(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    version_id: uuid.UUID | None = None


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=2000)
    values: dict[str, Any] = Field(default_factory=dict)


def _exec_out(e: Execution, workflow_name: str | None = None, version: int | None = None) -> dict[str, Any]:
    duration = None
    if e.started_at:
        end = e.finished_at or datetime.now(UTC)
        duration = round((end - e.started_at).total_seconds(), 2)
    return {
        "id": str(e.id),
        "workflow_id": str(e.workflow_id),
        "workflow_name": workflow_name,
        "version_id": str(e.version_id),
        "version": version,
        "status": e.status,
        "input": e.input,
        "output": e.output,
        "error": e.error,
        "limits": e.limits,
        "current_node": e.current_node_key,
        "steps_used": e.steps_used,
        "ai_requests_used": e.ai_requests_used,
        "tokens_used": e.tokens_used,
        "estimated_cost_usd": float(e.estimated_cost_usd),
        "active_seconds": round(e.active_seconds, 2),
        "wall_seconds": duration,
        "cancel_requested": e.cancel_requested,
        "created_at": e.created_at.isoformat(),
        "started_at": e.started_at.isoformat() if e.started_at else None,
        "finished_at": e.finished_at.isoformat() if e.finished_at else None,
    }


def _node_out(n: NodeExecution) -> dict[str, Any]:
    duration = (
        round((n.finished_at - n.started_at).total_seconds(), 3) if n.started_at and n.finished_at else None
    )
    return {
        "id": str(n.id),
        "node_key": n.node_key,
        "node_type": n.node_type,
        "label": n.label,
        "status": n.status,
        "sequence": n.sequence,
        "attempts": n.attempts,
        "input": n.input,
        "output": n.output,
        "branch": n.branch,
        "error": n.error,
        "provider": n.provider,
        "model": n.model,
        "input_tokens": n.input_tokens,
        "output_tokens": n.output_tokens,
        "estimated_cost_usd": float(n.estimated_cost_usd),
        "retry_history": n.retry_history,
        "details": n.details,
        "duration_seconds": duration,
        "started_at": n.started_at.isoformat() if n.started_at else None,
        "finished_at": n.finished_at.isoformat() if n.finished_at else None,
    }


def approval_out(a: ApprovalRequest, decided_by_email: str | None = None) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "execution_id": str(a.execution_id),
        "node_key": a.node_key,
        "kind": a.kind,
        "action_type": a.action_type,
        "title": a.title,
        "description": a.description,
        "proposed_action": a.proposed_action,
        "inputs": a.inputs,
        "expected_effects": a.expected_effects,
        "context": a.context,
        "fields": a.fields,
        "status": a.status,
        "response": a.response,
        "decision_comment": a.decision_comment,
        "requested_at": a.requested_at.isoformat(),
        "expires_at": a.expires_at.isoformat(),
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
        "decided_by": decided_by_email,
    }


def start_execution(
    db: Session, ctx: WorkspaceContext, wf: Workflow, version: WorkflowVersion, run_input: dict[str, Any]
) -> Execution:
    graph, errors, _ = validate_graph(version.graph, db, ctx.workspace_id)
    if errors or graph is None:
        raise HTTPException(
            status_code=422,
            detail={"message": "Fix the workflow errors before running it.", "errors": errors},
        )
    import json

    if len(json.dumps(run_input, default=str)) > 200_000:
        raise HTTPException(status_code=413, detail="Run input is too large.")
    try:
        usage.check_can_start(db, ctx.workspace, wf)
    except usage.LimitExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    # Pin the agent configuration versions used by this run.
    pinned: dict[str, str] = {}
    for nid, node in graph.nodes.items():
        if node["type"] == "agent":
            agent = db.scalar(
                select(Agent).where(
                    Agent.id == uuid.UUID(str(node["config"]["agent_id"])),
                    Agent.workspace_id == ctx.workspace_id,
                )
            )
            if agent is None or agent.current_config_id is None:
                raise HTTPException(status_code=422, detail=f"Agent for node '{node['label']}' is missing.")
            pinned[nid] = str(agent.current_config_id)
    execution = Execution(
        workspace_id=ctx.workspace_id,
        workflow_id=wf.id,
        version_id=version.id,
        status=ExecutionStatus.QUEUED.value,
        input=run_input,
        output={},
        limits=usage.effective_limits(ctx.workspace, wf),
        agent_config_ids=pinned,
        triggered_by=ctx.user.id,
    )
    db.add(execution)
    db.flush()
    enqueue_execution(db, execution)
    audit.record(
        db,
        "execution.started",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="execution",
        target_id=execution.id,
        details={"workflow_id": str(wf.id), "version": version.version},
        ip_address=ctx.ip,
    )
    return execution


@router.post("/workflows/{workflow_id}/executions", status_code=status.HTTP_201_CREATED)
def run_workflow(
    workflow_id: uuid.UUID,
    body: RunIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "run-workflow", limit=30, window_seconds=60, subject=str(ctx.user.id))
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    version_id = body.version_id or wf.current_version_id
    version = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.id == version_id,
            WorkflowVersion.workflow_id == wf.id,
            WorkflowVersion.workspace_id == ctx.workspace_id,
        )
    )
    if version is None:
        raise HTTPException(status_code=404, detail="Workflow version not found")
    execution = start_execution(db, ctx, wf, version, body.input)
    db.commit()
    return _exec_out(execution, wf.name, version.version)


@router.get("/executions")
def list_executions(
    workflow_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    q = (
        select(Execution, Workflow.name, WorkflowVersion.version)
        .join(Workflow, Workflow.id == Execution.workflow_id)
        .join(WorkflowVersion, WorkflowVersion.id == Execution.version_id)
        .where(Execution.workspace_id == ctx.workspace_id)
    )
    count_q = select(func.count()).select_from(Execution).where(Execution.workspace_id == ctx.workspace_id)
    if workflow_id:
        q = q.where(Execution.workflow_id == workflow_id)
        count_q = count_q.where(Execution.workflow_id == workflow_id)
    if status_filter:
        q = q.where(Execution.status == status_filter)
        count_q = count_q.where(Execution.status == status_filter)
    rows = db.execute(q.order_by(Execution.created_at.desc()).limit(limit).offset(offset)).all()
    return {"total": db.scalar(count_q) or 0, "items": [_exec_out(e, name, ver) for e, name, ver in rows]}


def _get_execution(db: Session, ctx: WorkspaceContext, execution_id: uuid.UUID) -> Execution:
    return get_scoped(db, Execution, execution_id, ctx, "Execution")


@router.get("/executions/{execution_id}")
def get_execution(
    execution_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    e = _get_execution(db, ctx, execution_id)
    wf = db.get(Workflow, e.workflow_id)
    version = db.get(WorkflowVersion, e.version_id)
    nodes = db.scalars(
        select(NodeExecution)
        .where(NodeExecution.execution_id == e.id, NodeExecution.workspace_id == ctx.workspace_id)
        .order_by(NodeExecution.sequence)
    ).all()
    approvals = db.execute(
        select(ApprovalRequest, User.email)
        .outerjoin(User, User.id == ApprovalRequest.decided_by)
        .where(ApprovalRequest.execution_id == e.id, ApprovalRequest.workspace_id == ctx.workspace_id)
        .order_by(ApprovalRequest.requested_at)
    ).all()
    current_version = wf.current_version_id if wf else None
    out = _exec_out(e, wf.name if wf else None, version.version if version else None)
    out.update(
        {
            "graph": version.graph if version else None,
            "is_latest_version": e.version_id == current_version,
            "nodes": [_node_out(n) for n in nodes],
            "approvals": [approval_out(a, email) for a, email in approvals],
            "cost_is_estimate": True,
        }
    )
    return out


@router.get("/executions/{execution_id}/logs")
def execution_logs(
    execution_id: uuid.UUID,
    after_id: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    e = _get_execution(db, ctx, execution_id)
    rows = db.scalars(
        select(ExecutionLog)
        .where(
            ExecutionLog.execution_id == e.id,
            ExecutionLog.workspace_id == ctx.workspace_id,
            ExecutionLog.id > after_id,
        )
        .order_by(ExecutionLog.id)
        .limit(limit)
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "node_key": r.node_key,
                "level": r.level,
                "event": r.event,
                "message": r.message,
                "data": r.data,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/executions/{execution_id}/cancel")
def cancel_execution(
    execution_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    e = db.scalar(
        select(Execution)
        .where(Execution.id == execution_id, Execution.workspace_id == ctx.workspace_id)
        .with_for_update()
    )
    if e is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    if e.status in ("completed", "failed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"Execution already {e.status}.")
    e.cancel_requested = True
    if e.status in ("queued", "waiting"):
        # No worker is processing it right now: cancel immediately. A worker that later claims the queued
        # job sees the final status and does nothing.
        e.status = ExecutionStatus.CANCELLED.value
        e.error = "Cancelled by a user."
        e.finished_at = datetime.now(UTC)
        db.execute(
            update(ApprovalRequest)
            .where(ApprovalRequest.execution_id == e.id, ApprovalRequest.status == "pending")
            .values(status="cancelled")
        )
        for ne in db.scalars(
            select(NodeExecution).where(
                NodeExecution.execution_id == e.id,
                NodeExecution.status.in_(["pending", "waiting", "running"]),
            )
        ):
            ne.status = "cancelled"
            ne.finished_at = datetime.now(UTC)
        db.add(
            ExecutionLog(
                execution_id=e.id,
                workspace_id=e.workspace_id,
                event="execution.cancelled",
                message="Cancelled by a user.",
                level="info",
                data={},
            )
        )
    audit.record(
        db,
        "execution.cancel_requested",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="execution",
        target_id=e.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return _exec_out(e)


@router.post("/executions/{execution_id}/rerun", status_code=status.HTTP_201_CREATED)
def rerun_execution(
    execution_id: uuid.UUID,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Retry a run: a new execution with the same input on the same workflow version."""
    enforce(request, "run-workflow", limit=30, window_seconds=60, subject=str(ctx.user.id))
    e = _get_execution(db, ctx, execution_id)
    wf = get_scoped(db, Workflow, e.workflow_id, ctx, "Workflow")
    version = db.get(WorkflowVersion, e.version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Workflow version not found")
    new = start_execution(db, ctx, wf, version, dict(e.input))
    db.commit()
    return _exec_out(new, wf.name, version.version)


@router.delete("/executions/{execution_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_execution(
    execution_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> Response:
    e = _get_execution(db, ctx, execution_id)
    if e.status in ("queued", "running", "waiting"):
        raise HTTPException(status_code=409, detail="Cancel the execution before deleting it.")
    audit.record(
        db,
        "execution.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="execution",
        target_id=e.id,
        ip_address=ctx.ip,
    )
    db.delete(e)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- approvals


@router.get("/approvals")
def list_approvals(
    status_filter: str | None = Query(default="pending", alias="status"),
    limit: int = Query(50, ge=1, le=200),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    q = (
        select(ApprovalRequest, User.email)
        .outerjoin(User, User.id == ApprovalRequest.decided_by)
        .where(ApprovalRequest.workspace_id == ctx.workspace_id)
    )
    count = select(func.count()).where(ApprovalRequest.workspace_id == ctx.workspace_id)
    if status_filter and status_filter != "all":
        q = q.where(ApprovalRequest.status == status_filter)
        count = count.where(ApprovalRequest.status == status_filter)
    rows = db.execute(q.order_by(ApprovalRequest.requested_at.desc()).limit(limit)).all()
    return {"total": db.scalar(count) or 0, "items": [approval_out(a, email) for a, email in rows]}


@router.get("/approvals/{approval_id}")
def get_approval(
    approval_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    a = get_scoped(db, ApprovalRequest, approval_id, ctx, "Approval request")
    email = db.scalar(select(User.email).where(User.id == a.decided_by)) if a.decided_by else None
    return approval_out(a, email)


def _validate_values(fields: list[dict[str, Any]], values: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    errors = []
    names = {f["name"] for f in fields}
    for key in values:
        if key not in names:
            errors.append(f"unknown field '{key}'")
    for f in fields:
        v = values.get(f["name"])
        if v in (None, ""):
            if f.get("required", True):
                errors.append(f"'{f.get('label') or f['name']}' is required")
            continue
        ftype = f.get("type", "string")
        if ftype == "number" and isinstance(v, str):
            with contextlib.suppress(ValueError):
                v = float(v)
        if ftype == "boolean" and isinstance(v, str):
            v = v.lower() in ("true", "yes", "1", "on")
        if not TYPE_CHECKS.get(ftype, TYPE_CHECKS["any"])(v):
            errors.append(f"'{f.get('label') or f['name']}' must be {ftype}")
        if isinstance(v, str) and len(v) > 20_000:
            errors.append(f"'{f['name']}' is too long")
        clean[f["name"]] = v
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    return clean


@router.post("/approvals/{approval_id}/decision")
def decide(
    approval_id: uuid.UUID,
    body: DecisionIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.OPERATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Only an authenticated workspace member with the Operator role or higher can decide. There is no
    API through which an agent, tool or workflow can approve its own request."""
    enforce(request, "approval-decision", limit=60, window_seconds=60, subject=str(ctx.user.id))
    a = db.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval_id, ApprovalRequest.workspace_id == ctx.workspace_id)
        .with_for_update()
    )
    if a is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    execution = db.scalar(
        select(Execution).where(Execution.id == a.execution_id, Execution.workspace_id == ctx.workspace_id)
    )
    if execution is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    now = datetime.now(UTC)
    if a.status != "pending":
        raise HTTPException(status_code=409, detail=f"This request is already {a.status}.")
    if a.expires_at < now:
        a.status, a.decided_at = "expired", now
        enqueue_execution(db, execution)
        db.commit()
        raise HTTPException(status_code=409, detail="This request has expired and can no longer be answered.")
    if execution.status != ExecutionStatus.WAITING.value:
        raise HTTPException(status_code=409, detail="The execution is not waiting for this request.")
    if a.kind == "input" and body.decision == "approve":
        a.response = _validate_values(a.fields, body.values)
    a.status = "approved" if body.decision == "approve" else "rejected"
    a.decided_by, a.decided_at, a.decision_comment = ctx.user.id, now, body.comment
    db.add(
        ExecutionLog(
            execution_id=execution.id,
            workspace_id=execution.workspace_id,
            node_key=a.node_key,
            level="info",
            event=f"approval.{a.status}",
            message=f"{'Input submitted' if a.kind == 'input' and a.status == 'approved' else a.status.capitalize()} "
            f"by {ctx.user.email}",
            data={"approval_id": str(a.id)},
        )
    )
    enqueue_execution(db, execution)
    audit.record(
        db,
        f"approval.{a.status}",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="approval",
        target_id=a.id,
        details={"execution_id": str(execution.id), "action_type": a.action_type},
        ip_address=ctx.ip,
    )
    db.commit()
    return approval_out(a, ctx.user.email)
