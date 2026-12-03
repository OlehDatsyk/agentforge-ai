"""Secure tool registry.

* Tools are defined in code only. There is no shell, filesystem or code-execution tool.
* A tool is usable by an agent only when (a) the agent's configuration lists it, (b) a workspace
  administrator enabled it under Tools, and (c) it is in this registry. The model cannot widen this set:
  a call to any other tool name is refused and logged.
* Tool inputs are validated; tool outputs are treated as untrusted data by the engine.
* Network tools go through the SSRF-hardened client and use workspace-scoped credentials that are
  injected server-side and never shown to the model.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Credential, ToolDefinition, ToolPermission
from app.security import decrypt_secret
from app.tools import http_client
from app.tools.builtin import (
    TEXT_OPERATIONS,
    ToolInputError,
    calculate,
    date_operation,
    parse_data,
    text_operation,
)

MAX_TOOL_OUTPUT_CHARS = 20_000


@dataclass
class ToolContext:
    db: Session
    workspace_id: uuid.UUID
    config: dict[str, Any] = field(default_factory=dict)
    register_secret: Callable[[str], None] = lambda _s: None

    def credential(self, kinds: list[str], name: str | None = None) -> tuple[Credential, str] | None:
        query = select(Credential).where(
            Credential.workspace_id == self.workspace_id, Credential.kind.in_(kinds)
        )
        if name:
            query = query.where(Credential.name == name)
        cred = self.db.scalar(query.order_by(Credential.updated_at.desc()).limit(1))
        if cred is None:
            return None
        value = decrypt_secret(cred.encrypted_value)
        if not value:
            return None
        self.register_secret(value)
        cred.last_used_at = datetime.now(UTC)
        return cred, value


@dataclass
class ToolDef:
    key: str
    name: str
    description: str
    category: str
    risk_level: str
    parameters: dict[str, Any]
    run: Callable[[dict[str, Any], ToolContext], Any]
    credential_kinds: list[str] = field(default_factory=list)
    default_enabled: bool = True


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


# --------------------------------------------------------------------------- executors


def _http_get(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    method = str(args.get("method") or "GET").upper()
    if method not in http_client.READ_ONLY_METHODS:
        # Agents can only read. Changing external systems requires an HTTP Request node, which is
        # always gated by a human approval.
        raise ToolInputError(
            "Agents may only use GET or HEAD. Write requests need an approved HTTP Request node."
        )
    result = http_client.request(
        method,
        str(args.get("url") or ""),
        headers=args.get("headers") or None,
        allowed_domains=ctx.config.get("allowed_domains") or None,
    )
    content_type = result.headers.get("content-type", "")
    body = result.text()
    return {
        "status": result.status_code,
        "url": result.url,
        "content_type": content_type,
        "body": body[:MAX_TOOL_OUTPUT_CHARS],
        "truncated": result.truncated or len(body) > MAX_TOOL_OUTPUT_CHARS,
    }


def _web_search(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query or len(query) > 400:
        raise ToolInputError("A search query of at most 400 characters is required.")
    count = max(1, min(int(args.get("max_results") or 5), 10))
    found = ctx.credential(["brave_search", "tavily"])
    if found is None:
        raise ToolInputError(
            "Web search is not configured. An administrator must add a Brave Search or Tavily API key "
            "under Tools -> Credentials."
        )
    cred, key = found
    import json
    from urllib.parse import urlencode

    if cred.kind == "brave_search":
        url = "https://api.search.brave.com/res/v1/web/search?" + urlencode({"q": query, "count": count})
        res = http_client.request(
            "GET", url, headers={"accept": "application/json"}, auth_headers={"X-Subscription-Token": key}
        )
        data = res.json() if res.status_code < 400 else {}
        items = [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("description", "")}
            for r in ((data.get("web") or {}).get("results") or [])[:count]
        ]
    else:
        body = json.dumps({"query": query, "max_results": count}).encode()
        res = http_client.request(
            "POST",
            "https://api.tavily.com/search",
            headers={"content-type": "application/json"},
            auth_headers={"Authorization": f"Bearer {key}"},
            body=body,
        )
        data = res.json() if res.status_code < 400 else {}
        items = [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")[:500]}
            for r in (data.get("results") or [])[:count]
        ]
    if res.status_code >= 400:
        raise ToolInputError(f"Search provider returned HTTP {res.status_code}.")
    return {"provider": cred.kind, "query": query, "results": items}


def _knowledge_search(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.memory import search_knowledge

    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolInputError("A query is required.")
    return search_knowledge(ctx, query, top_k=int(args.get("top_k") or 5), source=ctx.config.get("source"))


def _text_tool(args: dict[str, Any], _ctx: ToolContext) -> Any:
    opts = {k: v for k, v in args.items() if k not in ("operation", "text")}
    return {"result": text_operation(str(args.get("operation") or ""), args.get("text"), **opts)}


def _parse_tool(args: dict[str, Any], _ctx: ToolContext) -> Any:
    return {
        "result": parse_data(
            str(args.get("format") or "json"),
            args.get("data"),
            fields=args.get("fields") or None,
            delimiter=str(args.get("delimiter") or ","),
        )
    }


def _date_tool(args: dict[str, Any], _ctx: ToolContext) -> Any:
    opts = {k: v for k, v in args.items() if k != "operation"}
    return {"result": date_operation(str(args.get("operation") or "now"), **opts)}


def _calc_tool(args: dict[str, Any], _ctx: ToolContext) -> Any:
    return {"result": calculate(str(args.get("expression") or ""))}


TOOLS: dict[str, ToolDef] = {
    t.key: t
    for t in [
        ToolDef(
            key="http_get",
            name="HTTP request (read-only)",
            description="Fetch a public web page or API with GET/HEAD. Private networks, localhost and cloud "
            "metadata are blocked. Returns status, content type and up to 20,000 characters of body.",
            category="network",
            risk_level="medium",
            parameters=_obj(
                {
                    "url": {"type": "string", "description": "Absolute http(s) URL"},
                    "method": {"type": "string", "enum": ["GET", "HEAD"]},
                    "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                },
                ["url"],
            ),
            run=_http_get,
        ),
        ToolDef(
            key="web_search",
            name="Web search",
            description="Search the web through the configured provider (Brave Search or Tavily). "
            "Returns titles, URLs and snippets.",
            category="network",
            risk_level="medium",
            parameters=_obj(
                {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                ["query"],
            ),
            run=_web_search,
            credential_kinds=["brave_search", "tavily"],
        ),
        ToolDef(
            key="knowledge_search",
            name="Knowledge search",
            description="Search this workspace's saved knowledge (or a connected KnowledgeFlow AI workspace). "
            "Returns ranked passages with titles and sources.",
            category="knowledge",
            risk_level="low",
            parameters=_obj(
                {"query": {"type": "string"}, "top_k": {"type": "integer", "minimum": 1, "maximum": 10}},
                ["query"],
            ),
            run=_knowledge_search,
            credential_kinds=["knowledgeflow"],
        ),
        ToolDef(
            key="text_tools",
            name="Text processing",
            description="Deterministic text operations: " + ", ".join(TEXT_OPERATIONS) + ".",
            category="data",
            risk_level="low",
            parameters=_obj(
                {
                    "operation": {"type": "string", "enum": list(TEXT_OPERATIONS)},
                    "text": {"type": "string"},
                    "pattern": {"type": "string"},
                    "find": {"type": "string"},
                    "replacement": {"type": "string"},
                    "separator": {"type": "string"},
                    "length": {"type": "integer"},
                },
                ["operation", "text"],
            ),
            run=_text_tool,
        ),
        ToolDef(
            key="data_parser",
            name="Structured data parser",
            description="Parse JSON, CSV or key: value text and optionally extract dotted-path fields.",
            category="data",
            risk_level="low",
            parameters=_obj(
                {
                    "format": {"type": "string", "enum": ["json", "csv", "key_value"]},
                    "data": {"type": "string"},
                    "fields": {"type": "array", "items": {"type": "string"}},
                    "delimiter": {"type": "string"},
                },
                ["format", "data"],
            ),
            run=_parse_tool,
        ),
        ToolDef(
            key="datetime",
            name="Date and time",
            description="Current date/time, add offsets, difference between dates, formatting (ISO 8601).",
            category="utility",
            risk_level="low",
            parameters=_obj(
                {
                    "operation": {"type": "string", "enum": ["now", "add", "diff", "format"]},
                    "date": {"type": "string"},
                    "date2": {"type": "string"},
                    "days": {"type": "number"},
                    "hours": {"type": "number"},
                    "minutes": {"type": "number"},
                    "timezone": {"type": "string"},
                    "format": {"type": "string"},
                },
                ["operation"],
            ),
            run=_date_tool,
        ),
        ToolDef(
            key="calculator",
            name="Calculator",
            description="Evaluate an arithmetic expression (numbers, + - * / // % **, parentheses, "
            "abs/round/min/max/sqrt/log/exp/floor/ceil/sum/avg, pi, e).",
            category="utility",
            risk_level="low",
            parameters=_obj({"expression": {"type": "string"}}, ["expression"]),
            run=_calc_tool,
        ),
    ]
}


def sync_tool_definitions(db: Session) -> None:
    """Mirror the in-code registry into ``tool_definitions`` (idempotent)."""
    for tool in TOOLS.values():
        values = {
            "key": tool.key,
            "name": tool.name,
            "description": tool.description,
            "category": tool.category,
            "risk_level": tool.risk_level,
            "input_schema": tool.parameters,
            "credential_kinds": tool.credential_kinds,
            "updated_at": datetime.now(UTC),
        }
        stmt = pg_insert(ToolDefinition).values(**values)
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["key"], set_={k: v for k, v in values.items() if k != "key"}
            )
        )


def workspace_tool_state(db: Session, workspace_id: uuid.UUID) -> dict[str, ToolPermission]:
    rows = db.scalars(select(ToolPermission).where(ToolPermission.workspace_id == workspace_id)).all()
    return {r.tool_key: r for r in rows}


def enabled_tools(
    db: Session, workspace_id: uuid.UUID, requested: list[str]
) -> tuple[list[ToolDef], list[str]]:
    """Return (usable tools, refused keys) = agent-requested ∩ workspace-enabled ∩ registry."""
    state = workspace_tool_state(db, workspace_id)
    usable: list[ToolDef] = []
    refused: list[str] = []
    for key in dict.fromkeys(requested or []):
        tool = TOOLS.get(key)
        perm = state.get(key)
        if tool is not None and perm is not None and perm.enabled:
            usable.append(tool)
        else:
            refused.append(key)
    return usable, refused


def seed_workspace_permissions(db: Session, workspace_id: uuid.UUID) -> None:
    """New workspaces start with the low-risk, offline tools enabled; network tools are opt-in."""
    sync_tool_definitions(db)
    for tool in TOOLS.values():
        db.add(
            ToolPermission(
                workspace_id=workspace_id,
                tool_key=tool.key,
                enabled=tool.risk_level == "low",
                config={},
            )
        )
