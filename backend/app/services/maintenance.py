"""Periodic housekeeping run by the worker (every ~30 seconds, from one thread)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select

from app.db import session_scope
from app.models import ApprovalRequest, Execution, ExecutionStatus
from app.services import jobs
from app.services.memory import purge_expired

log = logging.getLogger(__name__)


def expire_approvals() -> int:
    """Mark overdue pending approvals/inputs as expired and resume their executions so they fail cleanly."""
    now = datetime.now(UTC)
    with session_scope() as db:
        overdue = db.scalars(
            select(ApprovalRequest)
            .where(ApprovalRequest.status == "pending", ApprovalRequest.expires_at < now)
            .with_for_update(skip_locked=True)
        ).all()
        for req in overdue:
            req.status = "expired"
            req.decided_at = now
            execution = db.get(Execution, req.execution_id)
            if execution is not None and execution.status == ExecutionStatus.WAITING.value:
                jobs.enqueue(
                    db,
                    "run_execution",
                    {"execution_id": str(execution.id)},
                    workspace_id=execution.workspace_id,
                    dedupe_key=f"exec:{execution.id}",
                )
        return len(overdue)


def run_maintenance() -> None:
    try:
        expired = expire_approvals()
        with session_scope() as db:
            purged = purge_expired(db)
        if expired or purged:
            log.info("maintenance: %d approvals expired, %d memory records purged", expired, purged)
    except Exception:  # pragma: no cover - best effort
        log.exception("maintenance failed")
