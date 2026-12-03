"""Shared execution context and control-flow signals for node executors."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.engine.graph import Graph
from app.models import Execution, NodeExecution, Workspace
from app.services.redaction import Redactor


class NodeFailure(Exception):
    """A node failed. ``retryable`` failures are retried up to the node's retry policy."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable


class ExecutionAborted(Exception):
    """Stop the whole execution (cancellation or a hard limit)."""

    def __init__(self, message: str, *, cancelled: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.cancelled = cancelled


class WaitForHuman(Exception):
    """The node created an approval/input request; pause the execution until it is answered."""


@dataclass
class NodeResult:
    output: Any
    branch: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunContext:
    db: Session
    execution: Execution
    workspace: Workspace
    graph: Graph
    redactor: Redactor
    deadline: float  # time.monotonic() value
    log: Callable[..., None]
    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    node_exec: NodeExecution | None = None

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def check(self) -> None:
        """Cancellation and wall-clock checks; call between expensive steps."""
        self.db.refresh(self.execution, attribute_names=["cancel_requested"])
        if self.execution.cancel_requested:
            raise ExecutionAborted("Execution cancelled by a user.", cancelled=True)
        if self.remaining() <= 0:
            raise ExecutionAborted(
                f"Execution exceeded its maximum duration ({self.execution.limits.get('max_duration_seconds')}s)."
            )

    def template_context(self, node_id: str) -> dict[str, Any]:
        preds = [e.source for e in self.graph.incoming.get(node_id, [])]
        active = [p for p in preds if self.outputs.get(p, {}).get("status") == "completed"]
        if len(active) == 1:
            upstream: Any = self.outputs[active[0]].get("output")
        else:
            upstream = {p: self.outputs[p].get("output") for p in active}
        return {
            "input": self.execution.input or {},
            "nodes": {
                k: {"output": v.get("output"), "status": v.get("status")} for k, v in self.outputs.items()
            },
            "upstream": upstream,
            "execution": {"id": str(self.execution.id), "workflow_id": str(self.execution.workflow_id)},
        }
