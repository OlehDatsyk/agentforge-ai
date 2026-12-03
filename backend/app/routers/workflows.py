"""Workflows: CRUD, immutable versions, validation, duplication and example templates."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, get_scoped, require_role, workspace_context
from app.engine.graph import (
    APPROVAL_ACTIONS,
    CONDITION_OPERATORS,
    HTTP_METHODS,
    NODE_TYPES,
    TRANSFORM_OPERATIONS,
    parse_graph,
    validate_graph,
)
from app.models import Agent, Execution, Role, Workflow, WorkflowEdge, WorkflowNode, WorkflowVersion
from app.ratelimit import enforce
from app.schemas import NameDescription
from app.services import audit
from app.services.ai_providers import MODEL_CATALOG
from app.services.memory import MEMORY_MODES
from app.services.templates import (
    DEFAULT_MODELS,
    WORKFLOW_TEMPLATES,
    agent_template_payload,
    materialise_graph,
)
from app.services.usage import WORKFLOW_LIMIT_KEYS
from app.tools.registry import TOOLS

router = APIRouter(prefix="/api/workspaces/{workspace_id}/workflows", tags=["workflows"])
meta_router = APIRouter(prefix="/api", tags=["meta"])

DEFAULT_GRAPH = {
    "nodes": [
        {
            "id": "start",
            "type": "start",
            "label": "Start",
            "position": {"x": 250, "y": 0},
            "config": {"fields": [{"name": "text", "type": "string", "required": True}]},
        },
        {"id": "end", "type": "end", "label": "End", "position": {"x": 250, "y": 200}, "config": {}},
    ],
    "edges": [{"id": "start-end", "source": "start", "target": "end"}],
}


def _clean_settings(v: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (v or {}).items():
        if key not in WORKFLOW_LIMIT_KEYS:
            raise ValueError(f"Unknown setting '{key}'")
        if value in (None, ""):
            continue
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 1_000_000_000:
            raise ValueError(f"{key} must be a positive integer")
        out[key] = value
    return out


class WorkflowCreate(NameDescription):
    graph: dict[str, Any] | None = None
    settings: dict[str, Any] = Field(default_factory=dict)

    @field_validator("settings")
    @classmethod
    def _settings(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _clean_settings(v)


class WorkflowSave(WorkflowCreate):
    note: str = Field(default="", max_length=300)


class ValidateIn(BaseModel):
    graph: dict[str, Any] | None = None


class FromTemplateIn(BaseModel):
    template_key: str
    name: str | None = Field(default=None, max_length=120)
    provider: str | None = None


def _hash(graph: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(graph, sort_keys=True, default=str).encode()).hexdigest()


def _normalise(graph: dict[str, Any]) -> dict[str, Any]:
    """Store a clean, canonical graph (unknown keys dropped)."""
    parsed, errors = parse_graph(graph)
    if parsed is None:
        raise HTTPException(status_code=422, detail=errors[0]["message"] if errors else "Invalid graph")
    if len(json.dumps(graph, default=str)) > 900_000:
        raise HTTPException(status_code=413, detail="Workflow graph is too large.")
    return {
        "nodes": list(parsed.nodes.values()),
        "edges": [
            {
                "id": e.id,
                "source": e.source,
                "target": e.target,
                **({"sourceHandle": e.handle} if e.handle else {}),
            }
            for e in parsed.edges
        ],
    }


def create_version(
    db: Session, wf: Workflow, graph: dict[str, Any], user_id: uuid.UUID, note: str = ""
) -> WorkflowVersion:
    number = (
        db.scalar(select(func.max(WorkflowVersion.version)).where(WorkflowVersion.workflow_id == wf.id)) or 0
    ) + 1
    version = WorkflowVersion(
        workflow_id=wf.id,
        workspace_id=wf.workspace_id,
        version=number,
        graph=graph,
        graph_hash=_hash(graph),
        note=note,
        created_by=user_id,
    )
    db.add(version)
    db.flush()
    for n in graph["nodes"]:
        db.add(
            WorkflowNode(
                version_id=version.id,
                workspace_id=wf.workspace_id,
                node_key=n["id"],
                type=n["type"],
                label=n["label"],
                config=n["config"],
                position_x=n["position"]["x"],
                position_y=n["position"]["y"],
            )
        )
    for e in graph["edges"]:
        db.add(
            WorkflowEdge(
                version_id=version.id,
                workspace_id=wf.workspace_id,
                edge_key=e["id"],
                source_key=e["source"],
                target_key=e["target"],
                source_handle=e.get("sourceHandle"),
            )
        )
    wf.current_version_id = version.id
    return version


def _wf_out(
    db: Session, wf: Workflow, version: WorkflowVersion | None, *, with_graph: bool, ctx: WorkspaceContext
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(wf.id),
        "name": wf.name,
        "description": wf.description,
        "template_key": wf.template_key,
        "settings": wf.settings,
        "created_at": wf.created_at.isoformat(),
        "updated_at": wf.updated_at.isoformat(),
        "version": version.version if version else None,
        "version_id": str(version.id) if version else None,
        "node_count": len(version.graph.get("nodes", [])) if version else 0,
    }
    if with_graph and version is not None:
        out["graph"] = version.graph
        _, errors, warnings = validate_graph(version.graph, db, ctx.workspace_id)
        out["validation"] = {"valid": not errors, "errors": errors, "warnings": warnings}
    return out


@router.get("")
def list_workflows(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Workflow, WorkflowVersion)
        .outerjoin(WorkflowVersion, WorkflowVersion.id == Workflow.current_version_id)
        .where(Workflow.workspace_id == ctx.workspace_id)
        .order_by(Workflow.updated_at.desc())
    ).all()
    last = {
        str(wid): (status_, created)
        for wid, status_, created in db.execute(
            select(Execution.workflow_id, Execution.status, Execution.created_at)
            .distinct(Execution.workflow_id)
            .where(Execution.workspace_id == ctx.workspace_id)
            .order_by(Execution.workflow_id, Execution.created_at.desc())
        ).all()
    }
    out = []
    for wf, ver in rows:
        item = _wf_out(db, wf, ver, with_graph=False, ctx=ctx)
        status_created = last.get(str(wf.id))
        item["last_execution"] = (
            {"status": status_created[0], "created_at": status_created[1].isoformat()}
            if status_created
            else None
        )
        out.append(item)
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_workflow(
    body: WorkflowCreate,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "create-workflow", limit=60, window_seconds=3600, subject=str(ctx.user.id))
    count = db.scalar(select(func.count()).where(Workflow.workspace_id == ctx.workspace_id)) or 0
    if count >= 300:
        raise HTTPException(status_code=409, detail="A workspace can have at most 300 workflows.")
    graph = _normalise(body.graph or DEFAULT_GRAPH)
    wf = Workflow(
        workspace_id=ctx.workspace_id,
        name=body.name,
        description=body.description,
        settings=body.settings,
        created_by=ctx.user.id,
    )
    db.add(wf)
    db.flush()
    version = create_version(db, wf, graph, ctx.user.id, "Created")
    audit.record(
        db,
        "workflow.created",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="workflow",
        target_id=wf.id,
        ip_address=ctx.ip,
    )
    db.commit()
    return _wf_out(db, wf, version, with_graph=True, ctx=ctx)


@router.get("/{workflow_id}")
def get_workflow(
    workflow_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    version = db.get(WorkflowVersion, wf.current_version_id) if wf.current_version_id else None
    return _wf_out(db, wf, version, with_graph=True, ctx=ctx)


@router.put("/{workflow_id}")
def save_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowSave,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Save name/settings and, if the graph changed, a new immutable version. Drafts may be invalid;
    only valid versions can be executed."""
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    wf.name, wf.description, wf.settings = body.name, body.description, body.settings
    version = db.get(WorkflowVersion, wf.current_version_id) if wf.current_version_id else None
    if body.graph is not None:
        graph = _normalise(body.graph)
        if version is None or version.graph_hash != _hash(graph):
            version = create_version(db, wf, graph, ctx.user.id, body.note)
            audit.record(
                db,
                "workflow.version_saved",
                workspace_id=ctx.workspace_id,
                user_id=ctx.user.id,
                target_type="workflow",
                target_id=wf.id,
                details={"version": version.version},
                ip_address=ctx.ip,
            )
    db.commit()
    return _wf_out(db, wf, version, with_graph=True, ctx=ctx)


@router.post("/{workflow_id}/validate")
def validate_workflow(
    workflow_id: uuid.UUID,
    body: ValidateIn,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    graph = body.graph
    if graph is None:
        version = db.get(WorkflowVersion, wf.current_version_id) if wf.current_version_id else None
        graph = version.graph if version else {}
    parsed, errors, warnings = validate_graph(graph, db, ctx.workspace_id)
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "order": parsed.order if parsed is not None and not errors else [],
    }


@router.get("/{workflow_id}/versions")
def list_versions(
    workflow_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    rows = db.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.workflow_id == wf.id, WorkflowVersion.workspace_id == ctx.workspace_id)
        .order_by(WorkflowVersion.version.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": str(v.id),
            "version": v.version,
            "note": v.note,
            "created_at": v.created_at.isoformat(),
            "node_count": len(v.graph.get("nodes", [])),
            "current": v.id == wf.current_version_id,
        }
        for v in rows
    ]


@router.get("/{workflow_id}/versions/{version_id}")
def get_version(
    workflow_id: uuid.UUID,
    version_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    v = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.id == version_id,
            WorkflowVersion.workflow_id == workflow_id,
            WorkflowVersion.workspace_id == ctx.workspace_id,
        )
    )
    if v is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return {
        "id": str(v.id),
        "version": v.version,
        "note": v.note,
        "graph": v.graph,
        "created_at": v.created_at.isoformat(),
    }


@router.post("/{workflow_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_workflow(
    workflow_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    version = db.get(WorkflowVersion, wf.current_version_id) if wf.current_version_id else None
    copy_wf = Workflow(
        workspace_id=ctx.workspace_id,
        name=f"{wf.name} (copy)"[:120],
        description=wf.description,
        settings=dict(wf.settings),
        template_key=wf.template_key,
        created_by=ctx.user.id,
    )
    db.add(copy_wf)
    db.flush()
    new_version = create_version(
        db,
        copy_wf,
        version.graph if version else DEFAULT_GRAPH,
        ctx.user.id,
        f"Duplicated from {wf.name}"[:300],
    )
    audit.record(
        db,
        "workflow.duplicated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="workflow",
        target_id=copy_wf.id,
        details={"from": str(wf.id)},
        ip_address=ctx.ip,
    )
    db.commit()
    return _wf_out(db, copy_wf, new_version, with_graph=True, ctx=ctx)


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(
    workflow_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> Response:
    wf = get_scoped(db, Workflow, workflow_id, ctx, "Workflow")
    active = (
        db.scalar(
            select(func.count()).where(
                Execution.workflow_id == wf.id, Execution.status.in_(["queued", "running", "waiting"])
            )
        )
        or 0
    )
    if active:
        raise HTTPException(
            status_code=409, detail="Cancel this workflow's active executions before deleting it."
        )
    audit.record(
        db,
        "workflow.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="workflow",
        target_id=wf.id,
        details={"name": wf.name},
        ip_address=ctx.ip,
    )
    db.delete(wf)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/from-template", status_code=status.HTTP_201_CREATED)
def from_template(
    body: FromTemplateIn,
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.routers.agents import AgentIn, create_agent_record

    template = WORKFLOW_TEMPLATES.get(body.template_key)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    provider = body.provider or get_settings().default_ai_provider
    if provider not in DEFAULT_MODELS or (
        provider == "simulated" and not get_settings().simulated_provider_enabled
    ):
        raise HTTPException(status_code=422, detail="Unknown or disabled provider")
    agent_ids: dict[str, str] = {}
    for key in template["agents"]:
        existing = db.scalar(
            select(Agent)
            .where(Agent.workspace_id == ctx.workspace_id, Agent.template_key == key)
            .order_by(Agent.created_at)
            .limit(1)
        )
        if existing is None:
            payload = agent_template_payload(key, provider)
            name, n = payload["name"], 2
            while db.scalar(
                select(Agent.id).where(
                    Agent.workspace_id == ctx.workspace_id, func.lower(Agent.name) == name.lower()
                )
            ):
                name, n = f"{payload['name']} {n}", n + 1
            payload["name"] = name
            existing, _ = create_agent_record(db, ctx, AgentIn(**payload))
        agent_ids[key] = str(existing.id)
    graph = _normalise(materialise_graph(body.template_key, agent_ids, provider))
    wf = Workflow(
        workspace_id=ctx.workspace_id,
        name=(body.name or template["name"])[:120],
        description=f"[Example] {template['description']}",
        template_key=body.template_key,
        settings={},
        created_by=ctx.user.id,
    )
    db.add(wf)
    db.flush()
    version = create_version(db, wf, graph, ctx.user.id, f"From example template '{template['name']}'")
    audit.record(
        db,
        "workflow.created_from_template",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="workflow",
        target_id=wf.id,
        details={"template": body.template_key},
        ip_address=ctx.ip,
    )
    db.commit()
    return _wf_out(db, wf, version, with_graph=True, ctx=ctx)


# --------------------------------------------------------------------------- metadata


@meta_router.get("/workflow-templates")
def list_workflow_templates() -> list[dict[str, Any]]:
    return [
        {
            "key": k,
            "name": t["name"],
            "description": t["description"],
            "agents": t["agents"],
            "node_count": len(t["graph"]["nodes"]),
            "node_types": sorted({n["type"] for n in t["graph"]["nodes"]}),
            "input_fields": next(
                (n["config"].get("fields", []) for n in t["graph"]["nodes"] if n["type"] == "start"), []
            ),
            "sample_input": t.get("sample_input", {}),
            "example": True,
        }
        for k, t in WORKFLOW_TEMPLATES.items()
    ]


@meta_router.get("/meta")
def metadata() -> dict[str, Any]:
    s = get_settings()
    return {
        "node_types": [{"type": k, **v} for k, v in NODE_TYPES.items()],
        "tools": [
            {
                "key": t.key,
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "risk_level": t.risk_level,
                "credential_kinds": t.credential_kinds,
            }
            for t in TOOLS.values()
        ],
        "providers": [
            {"provider": k, "label": v["label"], "models": list(v["models"]), "temperature": v["temperature"]}
            for k, v in MODEL_CATALOG.items()
            if k != "simulated" or s.simulated_provider_enabled
        ],
        "memory_modes": list(MEMORY_MODES),
        "condition_operators": list(CONDITION_OPERATORS),
        "approval_actions": list(APPROVAL_ACTIONS),
        "http_methods": list(HTTP_METHODS),
        "transform_operations": list(TRANSFORM_OPERATIONS),
        "limits": {
            "max_steps": s.max_steps_ceiling,
            "max_duration_seconds": s.max_duration_ceiling_seconds,
            "max_ai_requests": s.max_ai_requests_ceiling,
            "max_tokens": s.max_tokens_per_execution_ceiling,
            "max_agent_iterations": s.max_agent_iterations_ceiling,
            "max_node_retries": s.max_node_retries,
            "max_nodes": s.max_nodes_per_workflow,
        },
        "default_provider": s.default_ai_provider,
    }
