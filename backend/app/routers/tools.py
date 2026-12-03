"""Tool permissions, encrypted credentials and AI provider status."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import WorkspaceContext, get_scoped, require_role, workspace_context
from app.models import Credential, Role, ToolPermission
from app.ratelimit import enforce
from app.security import decrypt_secret, encrypt_secret, secret_hint
from app.services import audit
from app.services.ai_providers import provider_status
from app.tools import http_client
from app.tools.registry import TOOLS, sync_tool_definitions, workspace_tool_state

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["tools"])

CREDENTIAL_KINDS = {
    "openai": "OpenAI API key",
    "anthropic": "Anthropic API key",
    "gemini": "Google Gemini API key",
    "brave_search": "Brave Search API key (web_search tool)",
    "tavily": "Tavily API key (web_search tool)",
    "knowledgeflow": "KnowledgeFlow AI bearer token (knowledge_search tool)",
    "http_bearer": "Bearer token for HTTP Request nodes",
    "http_header": "Custom header value for HTTP Request nodes",
}


class ToolPermissionIn(BaseModel):
    enabled: bool
    config: dict[str, Any] = Field(default_factory=dict)


class CredentialIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal[
        "openai",
        "anthropic",
        "gemini",
        "brave_search",
        "tavily",
        "knowledgeflow",
        "http_bearer",
        "http_header",
    ]
    value: str = Field(min_length=8, max_length=4000)
    header_name: str | None = Field(default=None, max_length=80)
    # Required for HTTP credentials: the only hosts the secret may be sent to.
    allowed_hosts: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("value")
    @classmethod
    def _value(cls, v: str) -> str:
        v = v.strip()
        if any(c.isspace() for c in v):
            raise ValueError("Secret values cannot contain whitespace.")
        return v

    @field_validator("header_name")
    @classmethod
    def _header(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not re.match(r"^[A-Za-z][A-Za-z0-9-]{1,79}$", v) or v.lower() in (
            "host",
            "cookie",
            "content-length",
        ):
            raise ValueError("Invalid header name.")
        return v


HTTP_CREDENTIAL_KINDS = ("http_bearer", "http_header")
_DOMAIN = re.compile(r"^(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


def _clean_domains(domains: Any) -> list[str]:
    if not isinstance(domains, list) or len(domains) > 100:
        raise HTTPException(status_code=422, detail="Domains must be a list of up to 100 entries.")
    clean: list[str] = []
    for d in domains:
        d = str(d).strip().lower().rstrip(".")
        if not d:
            continue
        if not _DOMAIN.match(d) or len(d) > 253:
            raise HTTPException(status_code=422, detail=f"Invalid domain '{d[:80]}'.")
        if d not in clean:
            clean.append(d)
    return clean


def _validate_tool_config(key: str, config: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    if key == "http_get":
        clean_domains = _clean_domains(config.get("allowed_domains") or [])
        clean["allowed_domains"] = clean_domains
    elif key == "knowledge_search":
        source = config.get("source") or "workspace"
        if source not in ("workspace", "knowledgeflow"):
            raise HTTPException(status_code=422, detail="source must be workspace or knowledgeflow.")
        clean["source"] = source
        if source == "knowledgeflow":
            url = str(config.get("knowledgeflow_url") or "").strip().rstrip("/")
            ws = str(config.get("knowledgeflow_workspace_id") or "").strip()
            try:
                http_client.validate_url(url)
                uuid.UUID(ws)
            except (http_client.HttpToolError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=f"Invalid KnowledgeFlow settings: {exc}") from exc
            clean.update({"knowledgeflow_url": url, "knowledgeflow_workspace_id": ws})
    elif config:
        raise HTTPException(status_code=422, detail="This tool has no settings.")
    return clean


@router.get("/tools")
def list_tools(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    state = workspace_tool_state(db, ctx.workspace_id)
    kinds = set(db.scalars(select(Credential.kind).where(Credential.workspace_id == ctx.workspace_id)).all())
    return [
        {
            "key": t.key,
            "name": t.name,
            "description": t.description,
            "category": t.category,
            "risk_level": t.risk_level,
            "parameters": t.parameters,
            "credential_kinds": t.credential_kinds,
            "credential_configured": (not t.credential_kinds) or bool(kinds & set(t.credential_kinds)),
            "enabled": bool(state.get(t.key) and state[t.key].enabled),
            "config": state[t.key].config if t.key in state else {},
        }
        for t in TOOLS.values()
    ]


@router.put("/tools/{tool_key}")
def update_tool(
    tool_key: str,
    body: ToolPermissionIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if tool_key not in TOOLS:
        raise HTTPException(status_code=404, detail="Tool not found")
    config = _validate_tool_config(tool_key, body.config)
    sync_tool_definitions(db)
    perm = db.scalar(
        select(ToolPermission).where(
            ToolPermission.workspace_id == ctx.workspace_id, ToolPermission.tool_key == tool_key
        )
    )
    if perm is None:
        perm = ToolPermission(workspace_id=ctx.workspace_id, tool_key=tool_key, enabled=False, config={})
        db.add(perm)
    perm.enabled, perm.config, perm.updated_by = body.enabled, config, ctx.user.id
    audit.record(
        db,
        "tool.permission_changed",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="tool",
        target_id=tool_key,
        details={"enabled": body.enabled, "config": config},
        ip_address=ctx.ip,
    )
    db.commit()
    return {"key": tool_key, "enabled": perm.enabled, "config": perm.config}


# --------------------------------------------------------------------------- credentials


def _cred_out(c: Credential) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "name": c.name,
        "kind": c.kind,
        "kind_label": CREDENTIAL_KINDS.get(c.kind, c.kind),
        "hint": c.hint,
        "header_name": c.header_name,
        "allowed_hosts": list(c.allowed_hosts or []),
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
        "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None,
    }


@router.get("/credentials")
def list_credentials(
    ctx: WorkspaceContext = Depends(require_role(Role.BUILDER)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Builders can see names (to reference them in HTTP nodes); values are never returned to anyone."""
    rows = db.scalars(
        select(Credential).where(Credential.workspace_id == ctx.workspace_id).order_by(Credential.name)
    ).all()
    return {"kinds": CREDENTIAL_KINDS, "items": [_cred_out(c) for c in rows]}


@router.post("/credentials", status_code=status.HTTP_201_CREATED)
def create_credential(
    body: CredentialIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "credentials", limit=30, window_seconds=3600, subject=str(ctx.user.id))
    if body.kind == "http_header" and not body.header_name:
        raise HTTPException(
            status_code=422, detail="A header name is required for custom header credentials."
        )
    hosts = _clean_domains(body.allowed_hosts) if body.kind in HTTP_CREDENTIAL_KINDS else []
    if body.kind in HTTP_CREDENTIAL_KINDS and not hosts:
        raise HTTPException(
            status_code=422,
            detail="Add at least one allowed host. HTTP credentials are only sent to the hosts you list.",
        )
    existing = db.scalar(
        select(Credential).where(
            Credential.workspace_id == ctx.workspace_id, Credential.name == body.name.strip()
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=409, detail="A credential with this name already exists. Delete or rotate it."
        )
    cred = Credential(
        workspace_id=ctx.workspace_id,
        name=body.name.strip(),
        kind=body.kind,
        encrypted_value=encrypt_secret(body.value),
        hint=secret_hint(body.value),
        header_name=body.header_name if body.kind == "http_header" else None,
        allowed_hosts=hosts,
        created_by=ctx.user.id,
    )
    db.add(cred)
    audit.record(
        db,
        "credential.created",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="credential",
        target_id=cred.name,
        details={"kind": body.kind, "allowed_hosts": hosts},
        ip_address=ctx.ip,
    )
    db.commit()
    return _cred_out(cred)


class RotateIn(BaseModel):
    """Replace the secret, change the allowed hosts of an HTTP credential, or both."""

    value: str | None = Field(default=None, min_length=8, max_length=4000)
    allowed_hosts: list[str] | None = Field(default=None, max_length=100)


@router.put("/credentials/{credential_id}")
def rotate_credential(
    credential_id: uuid.UUID,
    body: RotateIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cred = get_scoped(db, Credential, credential_id, ctx, "Credential")
    if body.value is None and body.allowed_hosts is None:
        raise HTTPException(status_code=422, detail="Nothing to change.")
    changed: dict[str, Any] = {}
    if body.value is not None:
        value = body.value.strip()
        if any(c.isspace() for c in value):
            raise HTTPException(status_code=422, detail="Secret values cannot contain whitespace.")
        cred.encrypted_value, cred.hint = encrypt_secret(value), secret_hint(value)
        changed["secret"] = True
    if body.allowed_hosts is not None:
        if cred.kind not in HTTP_CREDENTIAL_KINDS:
            raise HTTPException(status_code=422, detail="Only HTTP credentials have allowed hosts.")
        hosts = _clean_domains(body.allowed_hosts)
        if not hosts:
            raise HTTPException(status_code=422, detail="Add at least one allowed host.")
        cred.allowed_hosts = hosts
        changed["allowed_hosts"] = hosts
    audit.record(
        db,
        "credential.rotated",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="credential",
        target_id=cred.id,
        details=changed,
        ip_address=ctx.ip,
    )
    db.commit()
    return _cred_out(cred)


@router.delete("/credentials/{credential_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential(
    credential_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> Response:
    cred = get_scoped(db, Credential, credential_id, ctx, "Credential")
    audit.record(
        db,
        "credential.deleted",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="credential",
        target_id=cred.id,
        details={"name": cred.name, "kind": cred.kind},
        ip_address=ctx.ip,
    )
    db.delete(cred)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- AI providers


@router.get("/ai-providers")
def ai_providers(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    providers = provider_status(db, ctx.workspace_id)
    real = [p for p in providers if p["provider"] != "simulated" and p["available"]]
    return {
        "providers": providers,
        "ai_available": bool(real),
        "message": None
        if real
        else "No AI provider key is configured. Agents can run with the simulated provider "
        "(deterministic placeholder output) until an administrator adds an OpenAI, Anthropic or Gemini key.",
        "pricing_note": "Costs shown in AgentForge are estimates from list prices, not provider billing data.",
    }


_TEST_ENDPOINTS = {
    "openai": ("https://api.openai.com/v1/models", lambda k: {"Authorization": f"Bearer {k}"}),
    "anthropic": (
        "https://api.anthropic.com/v1/models",
        lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"},
    ),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/models", lambda k: {"x-goog-api-key": k}),
}


@router.post("/credentials/{credential_id}/test")
def test_credential(
    credential_id: uuid.UUID,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Checks an AI key with the provider's free model-list endpoint (no tokens are generated or billed)."""
    enforce(request, "credential-test", limit=10, window_seconds=300, subject=str(ctx.user.id))
    cred = get_scoped(db, Credential, credential_id, ctx, "Credential")
    if cred.kind not in _TEST_ENDPOINTS:
        raise HTTPException(status_code=422, detail="Only AI provider keys can be tested.")
    key = decrypt_secret(cred.encrypted_value)
    if not key:
        raise HTTPException(status_code=409, detail="This credential cannot be decrypted; save it again.")
    url, headers = _TEST_ENDPOINTS[cred.kind]
    from app.services import ai_providers

    try:
        with httpx.Client(timeout=15, transport=ai_providers._transport) as client:
            res = client.get(url, headers=headers(key))
    except httpx.HTTPError:
        return {"ok": False, "message": "Could not reach the provider."}
    ok = res.status_code < 400
    audit.record(
        db,
        "credential.tested",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        target_type="credential",
        target_id=cred.id,
        details={"ok": ok},
        ip_address=ctx.ip,
    )
    db.commit()
    return {
        "ok": ok,
        "message": "Key accepted by the provider."
        if ok
        else f"Provider rejected the key (HTTP {res.status_code}).",
    }
