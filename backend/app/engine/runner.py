"""Workflow execution engine.

``run_execution`` is resumable and idempotent:
* the execution pins an immutable workflow version (and agent configuration versions) at creation;
* per-node state lives in ``node_executions``; completed/skipped nodes are never re-run, so a run that
  paused for a human, or whose worker died, continues where it stopped;
* a PostgreSQL advisory lock guarantees that only one worker processes an execution at a time;
* limits (steps, active duration, AI requests, tokens, monthly budget) are checked by the backend before
  every node and every model call.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text, update

from app.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.engine.context import ExecutionAborted, NodeFailure, NodeResult, RunContext, WaitForHuman
from app.engine.graph import validate_graph
from app.engine.nodes import EXECUTORS
from app.models import (
    ApprovalRequest,
    Execution,
    ExecutionLog,
    ExecutionStatus,
    NodeExecution,
    NodeStatus,
    WorkflowVersion,
    Workspace,
)
from app.services import jobs
from app.services.redaction import Redactor

log = logging.getLogger(__name__)
FINAL = {ExecutionStatus.COMPLETED.value, ExecutionStatus.FAILED.value, ExecutionStatus.CANCELLED.value}
_sleep = time.sleep


def _lock_key(execution_id: uuid.UUID) -> int:
    return int.from_bytes(execution_id.bytes[:8], "big", signed=True)


class _Logger:
    def __init__(self, db: Any, execution: Execution, redactor: Redactor) -> None:
        self.db, self.execution, self.redactor = db, execution, redactor
        self.count = db.scalar(select(func.count()).where(ExecutionLog.execution_id == execution.id)) or 0
        self.cap = get_settings().max_log_entries_per_execution

    def __call__(
        self,
        event: str,
        message: str,
        *,
        node_key: str | None = None,
        level: str = "info",
        data: dict[str, Any] | None = None,
    ) -> None:
        if self.count >= self.cap:
            return
        self.count += 1
        if self.count == self.cap:
            event, message, level, data = (
                "log.truncated",
                "Log limit reached; further entries are dropped.",
                "warning",
                {},
            )
        self.db.add(
            ExecutionLog(
                execution_id=self.execution.id,
                workspace_id=self.execution.workspace_id,
                node_key=node_key,
                level=level,
                event=event,
                message=self.redactor.text(message)[:4000],
                data=self.redactor.value(data or {}),
            )
        )


def handle_job(job: jobs.ClaimedJob) -> None:
    run_execution(uuid.UUID(str(job.payload["execution_id"])))


jobs.register("run_execution", handle_job)


def enqueue_execution(db: Any, execution: Execution) -> None:
    jobs.enqueue(
        db,
        "run_execution",
        {"execution_id": str(execution.id)},
        workspace_id=execution.workspace_id,
        dedupe_key=f"exec:{execution.id}",
    )


def run_execution(execution_id: uuid.UUID) -> str | None:
    with get_engine().connect() as lock_conn:
        got = lock_conn.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": _lock_key(execution_id)}
        ).scalar()
        lock_conn.commit()
        if not got:
            log.info("execution %s is already being processed by another worker", execution_id)
            return None
        try:
            return _run_locked(execution_id)
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _lock_key(execution_id)})
            lock_conn.commit()


def _cancel_pending_requests(db: Any, execution_id: uuid.UUID) -> None:
    db.execute(
        update(ApprovalRequest)
        .where(ApprovalRequest.execution_id == execution_id, ApprovalRequest.status == "pending")
        .values(status="cancelled")
    )


def _run_locked(execution_id: uuid.UUID) -> str | None:
    db = get_sessionmaker()()
    try:
        execution = db.get(Execution, execution_id)
        if execution is None or execution.status in FINAL:
            return execution.status if execution else None
        workspace = db.get(Workspace, execution.workspace_id)
        version = db.scalar(
            select(WorkflowVersion).where(
                WorkflowVersion.id == execution.version_id,
                WorkflowVersion.workspace_id == execution.workspace_id,
            )
        )
        redactor = Redactor()
        logger = _Logger(db, execution, redactor)
        if workspace is None or version is None:
            execution.status, execution.error = ExecutionStatus.FAILED.value, "Workflow version not found."
            execution.finished_at = datetime.now(UTC)
            db.commit()
            return execution.status
        if execution.cancel_requested:
            return _finish(db, execution, logger, ExecutionStatus.CANCELLED, "Cancelled before it started.")
        graph, errors, _ = validate_graph(version.graph)
        if graph is None or errors:
            msg = "Workflow version is invalid: " + "; ".join(e["message"] for e in errors[:3])
            return _finish(db, execution, logger, ExecutionStatus.FAILED, msg)

        limits = execution.limits or {}
        remaining = float(limits.get("max_duration_seconds", 600)) - float(execution.active_seconds or 0)
        run_started = time.monotonic()
        ctx = RunContext(
            db=db,
            execution=execution,
            workspace=workspace,
            graph=graph,
            redactor=redactor,
            deadline=run_started + remaining,
            log=logger,
        )
        if execution.status != ExecutionStatus.RUNNING.value:
            resumed = execution.started_at is not None
            execution.status = ExecutionStatus.RUNNING.value
            execution.started_at = execution.started_at or datetime.now(UTC)
            logger(
                "execution.resumed" if resumed else "execution.started",
                f"{'Resumed' if resumed else 'Started'} (workflow version {version.version})",
            )
            db.commit()

        node_execs = {
            ne.node_key: ne
            for ne in db.scalars(select(NodeExecution).where(NodeExecution.execution_id == execution.id))
        }
        for key, prev in node_execs.items():
            if prev.status in (NodeStatus.COMPLETED.value, NodeStatus.SKIPPED.value):
                ctx.outputs[key] = {"status": prev.status, "output": prev.output, "branch": prev.branch}
        sequence = max([ne.sequence for ne in node_execs.values()] or [0])

        try:
            for nid in graph.order:
                ne = node_execs.get(nid)
                if ne is not None and ne.status in (NodeStatus.COMPLETED.value, NodeStatus.SKIPPED.value):
                    continue
                node = graph.nodes[nid]
                if ne is None:
                    sequence += 1
                    ne = NodeExecution(
                        execution_id=execution.id,
                        workspace_id=execution.workspace_id,
                        node_key=nid,
                        node_type=node["type"],
                        label=node["label"],
                        status=NodeStatus.PENDING.value,
                        sequence=sequence,
                        attempts=0,
                        input={},
                        retry_history=[],
                        details={},
                    )
                    db.add(ne)
                    node_execs[nid] = ne
                if node["type"] != "start" and not _is_active(graph, nid, ctx.outputs):
                    ne.status = NodeStatus.SKIPPED.value
                    ne.finished_at = datetime.now(UTC)
                    ctx.outputs[nid] = {"status": ne.status, "output": None, "branch": None}
                    logger("node.skipped", f"{node['label']} skipped (branch not taken)", node_key=nid)
                    db.commit()
                    continue
                _run_node(ctx, node, ne)
        except WaitForHuman:
            execution.status = ExecutionStatus.WAITING.value
            logger("execution.waiting", "Waiting for a human response")
            _add_active(execution, run_started)
            db.commit()
            return execution.status
        except ExecutionAborted as exc:
            _add_active(execution, run_started)
            status = ExecutionStatus.CANCELLED if exc.cancelled else ExecutionStatus.FAILED
            for ne in node_execs.values():
                if ne.status in (
                    NodeStatus.RUNNING.value,
                    NodeStatus.WAITING.value,
                    NodeStatus.PENDING.value,
                ):
                    ne.status = NodeStatus.CANCELLED.value if exc.cancelled else NodeStatus.FAILED.value
                    ne.error = ne.error or exc.message
                    ne.finished_at = datetime.now(UTC)
            return _finish(db, execution, logger, status, exc.message)
        except NodeFailure as exc:
            _add_active(execution, run_started)
            return _finish(db, execution, logger, ExecutionStatus.FAILED, exc.message)
        _add_active(execution, run_started)
        return _finish(db, execution, logger, ExecutionStatus.COMPLETED, "")
    except Exception:
        db.rollback()
        log.exception("engine error for execution %s", execution_id)
        execution = db.get(Execution, execution_id)
        if execution is not None and execution.status not in FINAL:
            execution.status = ExecutionStatus.FAILED.value
            execution.error = "Internal engine error. See server logs (request id in the execution log)."
            execution.finished_at = datetime.now(UTC)
            _cancel_pending_requests(db, execution_id)
            db.commit()
        return ExecutionStatus.FAILED.value
    finally:
        db.close()


def _add_active(execution: Execution, run_started: float) -> None:
    execution.active_seconds = float(execution.active_seconds or 0) + (time.monotonic() - run_started)


def _finish(db: Any, execution: Execution, logger: _Logger, status: ExecutionStatus, error: str) -> str:
    execution.status = status.value
    execution.error = logger.redactor.text(error)[:4000]
    execution.finished_at = datetime.now(UTC)
    execution.current_node_key = None
    _cancel_pending_requests(db, execution.id)
    logger(
        f"execution.{status.value}",
        error or "Execution completed",
        level="error" if status == ExecutionStatus.FAILED else "info",
    )
    db.commit()
    return status.value


def _is_active(graph: Any, nid: str, outputs: dict[str, dict[str, Any]]) -> bool:
    for edge in graph.incoming.get(nid, []):
        src = outputs.get(edge.source)
        if (
            src
            and src.get("status") == NodeStatus.COMPLETED.value
            and (edge.handle is None or edge.handle == src.get("branch"))
        ):
            return True
    return False


def _run_node(ctx: RunContext, node: dict[str, Any], ne: NodeExecution) -> None:
    db, execution, settings = ctx.db, ctx.execution, get_settings()
    retries = min(int((node.get("config") or {}).get("retries") or 0), settings.max_node_retries)
    resuming = ne.status == NodeStatus.WAITING.value
    while True:
        ctx.check()
        if not resuming:
            db.refresh(execution, attribute_names=["steps_used"])
            if execution.steps_used >= int(execution.limits.get("max_steps", 50)):
                raise ExecutionAborted(f"Maximum step count ({execution.limits.get('max_steps')}) reached.")
            db.execute(
                update(Execution)
                .where(Execution.id == execution.id)
                .values(steps_used=Execution.steps_used + 1)
            )
            ne.attempts += 1
            ne.started_at = datetime.now(UTC)
            ctx.log("node.started", f"{node['label']} started (attempt {ne.attempts})", node_key=node["id"])
        resuming = False
        ne.status = NodeStatus.RUNNING.value
        execution.current_node_key = node["id"]
        db.commit()
        ctx.node_exec = ne
        try:
            tctx = ctx.template_context(node["id"])
            ne.input = ctx.redactor.value({"upstream": tctx["upstream"]})
            result: NodeResult = EXECUTORS[node["type"]](ctx, node)
        except WaitForHuman:
            ne.status = NodeStatus.WAITING.value
            db.commit()
            raise
        except ExecutionAborted:
            raise
        except NodeFailure as exc:
            message = ctx.redactor.text(exc.message)
            history = list(ne.retry_history or [])
            history.append(
                {"attempt": ne.attempts, "error": message[:500], "at": datetime.now(UTC).isoformat()}
            )
            ne.retry_history = history
            if exc.retryable and ne.attempts <= retries:
                delay = min(2.0 ** (ne.attempts - 1), 10.0, max(0.0, ctx.remaining() - 1))
                ctx.log(
                    "node.retry",
                    f"{node['label']} failed ({message[:200]}); retrying in {delay:.0f}s",
                    node_key=node["id"],
                    level="warning",
                )
                db.commit()
                _sleep(delay)
                continue
            ne.status = NodeStatus.FAILED.value
            ne.error = message[:4000]
            ne.finished_at = datetime.now(UTC)
            ctx.log(
                "node.failed", f"{node['label']} failed: {message[:500]}", node_key=node["id"], level="error"
            )
            db.commit()
            raise NodeFailure(f"{node['label']}: {message}") from exc
        except Exception as exc:
            db.rollback()
            log.exception("node %s crashed", node["id"])
            ne = db.merge(ne)
            ne.status = NodeStatus.FAILED.value
            ne.error = f"Internal error in node: {type(exc).__name__}"
            ne.finished_at = datetime.now(UTC)
            db.commit()
            raise NodeFailure(f"{node['label']}: internal error ({type(exc).__name__})") from exc
        _store_result(ctx, node, ne, result)
        return


def _store_result(ctx: RunContext, node: dict[str, Any], ne: NodeExecution, result: NodeResult) -> None:
    import json

    output = ctx.redactor.value(result.output)
    size = len(json.dumps(output, default=str))
    if size > get_settings().max_output_chars * 4:
        message = f"Node output is too large ({size} characters)."
        ne.status, ne.error, ne.finished_at = NodeStatus.FAILED.value, message, datetime.now(UTC)
        ctx.log("node.failed", f"{node['label']} failed: {message}", node_key=node["id"], level="error")
        ctx.db.commit()
        raise NodeFailure(f"{node['label']}: {message}")
    meta = dict(result.meta or {})
    ne.output = output
    ne.branch = result.branch
    ne.status = NodeStatus.COMPLETED.value
    ne.finished_at = datetime.now(UTC)
    ne.provider = meta.pop("provider", None)
    ne.model = meta.pop("model", None)
    ne.input_tokens = int(meta.pop("input_tokens", 0) or 0)
    ne.output_tokens = int(meta.pop("output_tokens", 0) or 0)
    from decimal import Decimal

    ne.estimated_cost_usd = Decimal(str(meta.pop("cost", 0) or 0))
    ne.details = ctx.redactor.value(meta)
    ctx.outputs[node["id"]] = {"status": ne.status, "output": output, "branch": result.branch}
    suffix = f" -> {result.branch}" if result.branch else ""
    ctx.log("node.completed", f"{node['label']} completed{suffix}", node_key=node["id"])
    ctx.db.commit()
