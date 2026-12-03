"""Backend implementation of every node type. Each visual node maps to exactly one executor here."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.engine.agent import build_agent_system, run_model_loop
from app.engine.context import NodeFailure, NodeResult, RunContext, WaitForHuman
from app.engine.templating import render, to_text, wrap_untrusted
from app.models import Agent, AgentConfig, ApprovalRequest, Credential
from app.security import decrypt_secret
from app.services import memory as memory_svc
from app.services.ai_providers import Message
from app.tools import http_client
from app.tools.builtin import (
    TYPE_CHECKS,
    ToolInputError,
    parse_data,
    safe_compile,
    text_operation,
    validate_fields,
)
from app.tools.registry import TOOLS, ToolContext, enabled_tools, workspace_tool_state

Executor = Callable[[RunContext, dict[str, Any]], NodeResult]


def _cfg(node: dict[str, Any]) -> dict[str, Any]:
    return node.get("config") or {}


# --------------------------------------------------------------------------- flow nodes


def run_start(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    data = ctx.execution.input or {}
    errors = []
    for f in _cfg(node).get("fields", []) or []:
        name = str(f.get("name", ""))
        value = data.get(name)
        if value in (None, "") and f.get("required"):
            errors.append(f"'{name}' is required")
        elif value not in (None, ""):
            ftype = str(f.get("type") or "string")
            check = TYPE_CHECKS.get(ftype, TYPE_CHECKS["any"])
            if not check(value):
                errors.append(f"'{name}' must be {ftype}")
    if errors:
        raise NodeFailure("Invalid run input: " + "; ".join(errors))
    return NodeResult(output=data)


def run_end(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    template = _cfg(node).get("output")
    tctx = ctx.template_context(node["id"])
    value = render(template, tctx) if template else tctx["upstream"]
    out = dict(ctx.execution.output or {})
    out["result"] = value
    ctx.execution.output = out
    return NodeResult(output=value)


def run_output(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    value = render(c.get("value") or "{{ upstream }}", ctx.template_context(node["id"]))
    if c.get("format") == "json" and isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise NodeFailure(f"Output '{c.get('key')}' is not valid JSON.") from exc
    out = dict(ctx.execution.output or {})
    outputs = dict(out.get("outputs") or {})
    outputs[str(c["key"])] = value
    out["outputs"] = outputs
    ctx.execution.output = out
    return NodeResult(output=value)


def _compare(op: str, left: Any, right: Any) -> bool:
    def num(v: Any) -> float:
        try:
            return float(v)
        except (TypeError, ValueError) as exc:
            raise NodeFailure(f"Cannot compare {to_text(v)[:40]!r} as a number.") from exc

    ls, rs = to_text(left), to_text(right)
    if op == "equals":
        return ls.strip() == rs.strip()
    if op == "not_equals":
        return ls.strip() != rs.strip()
    if op == "contains":
        return rs.lower() in ls.lower()
    if op == "not_contains":
        return rs.lower() not in ls.lower()
    if op == "starts_with":
        return ls.lower().startswith(rs.lower())
    if op == "ends_with":
        return ls.lower().endswith(rs.lower())
    if op == "greater_than":
        return num(left) > num(right)
    if op == "less_than":
        return num(left) < num(right)
    if op == "greater_or_equal":
        return num(left) >= num(right)
    if op == "less_or_equal":
        return num(left) <= num(right)
    if op == "is_empty":
        return left in (None, "", [], {}) or (isinstance(left, str) and not left.strip())
    if op == "is_not_empty":
        return not _compare("is_empty", left, right)
    if op == "is_true":
        return left is True or ls.strip().lower() in ("true", "yes", "1")
    if op == "is_false":
        return left is False or ls.strip().lower() in ("false", "no", "0", "")
    if op == "matches_regex":
        try:
            return bool(safe_compile(rs).search(ls[:100_000]))
        except ToolInputError as exc:
            raise NodeFailure(str(exc)) from exc
    raise NodeFailure(f"Unknown operator '{op}'.")


def run_condition(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    tctx = ctx.template_context(node["id"])
    results = []
    for rule in c.get("rules", []):
        left = render(rule.get("left"), tctx)
        right = render(rule.get("right", ""), tctx)
        results.append(
            {
                "left": to_text(left)[:200],
                "operator": rule.get("operator"),
                "right": to_text(right)[:200],
                "result": _compare(str(rule.get("operator")), left, right),
            }
        )
    passed = (
        any(r["result"] for r in results) if c.get("mode") == "any" else all(r["result"] for r in results)
    )
    return NodeResult(output={"result": passed, "rules": results}, branch="true" if passed else "false")


# --------------------------------------------------------------------------- data nodes


def run_transform(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    op = c.get("operation", "template")
    tctx = ctx.template_context(node["id"])
    value = render(c.get("input", ""), tctx)
    if op == "template":
        return NodeResult(output=value if isinstance(value, dict | list) else to_text(value))
    try:
        if op == "json_stringify":
            return NodeResult(output=json.dumps(value, ensure_ascii=False, default=str))
        if op == "json_parse":
            return NodeResult(output=parse_data("json", value))
        opts = {
            k: c[k]
            for k in ("pattern", "find", "replacement", "separator", "length", "collapse_whitespace")
            if k in c
        }
        return NodeResult(output=text_operation(op, value, **opts))
    except ToolInputError as exc:
        raise NodeFailure(str(exc)) from exc


def run_parser(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    value = render(c.get("input", "{{ upstream }}"), ctx.template_context(node["id"]))
    try:
        fields = [str(f) for f in (c.get("extract") or []) if str(f).strip()] or None
        data = parse_data(
            str(c.get("format", "json")), value, fields=fields, delimiter=str(c.get("delimiter") or ",")
        )
    except ToolInputError as exc:
        raise NodeFailure(f"Parse failed: {exc}") from exc
    errors = validate_fields(data, c.get("validate") or [])
    if errors and c.get("fail_on_invalid", True):
        raise NodeFailure("Validation failed: " + "; ".join(errors[:10]))
    return NodeResult(output={"data": data, "valid": not errors, "errors": errors})


def _tool_config(ctx: RunContext, key: str) -> dict[str, Any]:
    perm = workspace_tool_state(ctx.db, ctx.workspace.id).get(key)
    return dict(perm.config) if perm else {}


def run_knowledge_search(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    query = to_text(render(c.get("query", ""), ctx.template_context(node["id"]))).strip()
    if not query:
        raise NodeFailure("The search query is empty.")
    config = _tool_config(ctx, "knowledge_search")
    tctx = ToolContext(
        db=ctx.db, workspace_id=ctx.workspace.id, config=config, register_secret=ctx.redactor.add
    )
    try:
        result = memory_svc.search_knowledge(
            tctx, query[:1000], top_k=int(c.get("top_k") or 5), source=c.get("source")
        )
    except (ToolInputError, http_client.HttpToolError) as exc:
        raise NodeFailure(str(exc), retryable=isinstance(exc, http_client.HttpToolError)) from exc
    return NodeResult(output=result)


# --------------------------------------------------------------------------- human-in-the-loop


def _payload_hash(node_exec_id: uuid.UUID, payload: Any) -> str:
    raw = json.dumps({"n": str(node_exec_id), "p": payload}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _latest_request(ctx: RunContext) -> ApprovalRequest | None:
    assert ctx.node_exec is not None
    return ctx.db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.node_execution_id == ctx.node_exec.id,
            ApprovalRequest.workspace_id == ctx.workspace.id,
        )
        .order_by(ApprovalRequest.requested_at.desc())
        .limit(1)
    )


def _create_request(
    ctx: RunContext,
    node: dict[str, Any],
    *,
    kind: str,
    action_type: str,
    title: str,
    description: str,
    proposed: dict[str, Any],
    expected: str,
    fields: list[dict[str, Any]],
    hours: float,
) -> None:
    assert ctx.node_exec is not None
    tctx = ctx.template_context(node["id"])
    safe_proposed = ctx.redactor.value(proposed)
    req = ApprovalRequest(
        workspace_id=ctx.workspace.id,
        execution_id=ctx.execution.id,
        node_execution_id=ctx.node_exec.id,
        node_key=node["id"],
        kind=kind,
        action_type=action_type,
        title=title[:200],
        description=ctx.redactor.text(description)[:10_000],
        proposed_action=safe_proposed,
        inputs=ctx.redactor.value({"upstream": tctx["upstream"]}),
        expected_effects=expected[:5000],
        context={
            "workflow_id": str(ctx.execution.workflow_id),
            "node_label": node["label"],
            "run_input": ctx.redactor.value(ctx.execution.input),
        },
        fields=fields,
        payload_hash=_payload_hash(ctx.node_exec.id, proposed),
        expires_at=datetime.now(UTC) + timedelta(hours=hours),
    )
    ctx.db.add(req)
    ctx.db.flush()
    ctx.log(
        "approval.requested",
        f"{'Input' if kind == 'input' else 'Approval'} requested: {title}",
        node_key=node["id"],
        data={"approval_id": str(req.id), "action_type": action_type},
    )
    raise WaitForHuman()


def _decision(ctx: RunContext, node: dict[str, Any], payload: Any) -> ApprovalRequest | None:
    """Return the decided request, raise WaitForHuman while pending, or None if a new request is needed."""
    req = _latest_request(ctx)
    if req is None:
        return None
    if req.status == "pending":
        if req.expires_at < datetime.now(UTC):
            req.status = "expired"
            raise NodeFailure("The approval request expired before anyone answered it.")
        raise WaitForHuman()
    if req.status == "expired":
        raise NodeFailure("The approval request expired before anyone answered it.")
    if req.status == "cancelled":
        raise NodeFailure("The approval request was cancelled.")
    if req.status == "approved" and req.consumed_at is not None:
        return None  # single-use: a retry needs a fresh approval
    assert ctx.node_exec is not None
    if req.status == "approved" and req.payload_hash != _payload_hash(ctx.node_exec.id, payload):
        return None  # the proposed action changed; never apply an approval to a different payload
    return req


def run_approval(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    tctx = ctx.template_context(node["id"])
    proposed = render(c.get("proposed_action") or "{{ upstream }}", tctx)
    proposed_obj = proposed if isinstance(proposed, dict) else {"content": proposed}
    req = _decision(ctx, node, proposed_obj)
    if req is None:
        _create_request(
            ctx,
            node,
            kind="approval",
            action_type=str(c.get("action_type", "custom")),
            title=to_text(render(c.get("title", "Approval required"), tctx)),
            description=to_text(render(c.get("description", ""), tctx)),
            proposed=proposed_obj,
            expected=to_text(render(c.get("expected_effects", ""), tctx)),
            fields=[],
            hours=float(c.get("expires_hours") or get_settings().approval_default_hours),
        )
    assert req is not None
    req.consumed_at = datetime.now(UTC)
    approved = req.status == "approved"
    return NodeResult(
        output={
            "approved": approved,
            "proposed_action": req.proposed_action,
            "comment": req.decision_comment,
            "decided_at": req.decided_at.isoformat() if req.decided_at else None,
            "approval_id": str(req.id),
        },
        branch="approved" if approved else "rejected",
    )


def run_user_input(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    tctx = ctx.template_context(node["id"])
    fields = [
        {
            "name": str(f.get("name")),
            "label": str(f.get("label") or f.get("name")),
            "type": str(f.get("type") or "string"),
            "required": bool(f.get("required", True)),
        }
        for f in c.get("fields", [])
    ]
    req = _decision(ctx, node, {"fields": fields})
    if req is None:
        _create_request(
            ctx,
            node,
            kind="input",
            action_type="custom",
            title=to_text(render(c.get("title") or "Input needed", tctx)),
            description=to_text(render(c.get("instructions", ""), tctx)),
            proposed={"fields": fields},
            expected="The run continues with the submitted values.",
            fields=fields,
            hours=float(c.get("expires_hours") or get_settings().approval_default_hours),
        )
    assert req is not None
    if req.status != "approved":
        raise NodeFailure("The input request was declined.")
    req.consumed_at = datetime.now(UTC)
    return NodeResult(output=dict(req.response or {}))


# --------------------------------------------------------------------------- integrations


def run_http(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    tctx = ctx.template_context(node["id"])
    method = str(c.get("method", "GET")).upper()
    url = to_text(render(c.get("url", ""), tctx)).strip()
    headers = {str(k): to_text(v) for k, v in (render(c.get("headers") or {}, tctx) or {}).items()}
    body_value = render(c.get("body"), tctx) if c.get("body") not in (None, "") else None
    body: bytes | None = None
    if body_value is not None and method not in ("GET", "HEAD"):
        if isinstance(body_value, dict | list):
            body = json.dumps(body_value).encode()
            headers.setdefault("content-type", "application/json")
        else:
            body = to_text(body_value).encode()
    auth: dict[str, str] = {}
    cred_label = None
    cred: Credential | None = None
    if c.get("credential_id"):
        try:
            cid = uuid.UUID(str(c["credential_id"]))
        except ValueError as exc:
            raise NodeFailure("Invalid credential reference.") from exc
        cred = ctx.db.scalar(
            select(Credential).where(Credential.id == cid, Credential.workspace_id == ctx.workspace.id)
        )
        if cred is None:
            raise NodeFailure("The selected credential is missing.")
        # Only HTTP credentials may be attached; AI and search keys are used solely by their own adapters.
        if cred.kind not in ("http_bearer", "http_header"):
            raise NodeFailure(f"Credential '{cred.name}' is not an HTTP credential and cannot be used here.")
        secret = decrypt_secret(cred.encrypted_value)
        if not secret:
            raise NodeFailure("The selected credential cannot be decrypted; an admin must save it again.")
        ctx.redactor.add(secret)
        cred_label = cred.name
        if cred.kind == "http_header" and cred.header_name:
            auth[cred.header_name] = secret
        else:
            auth["Authorization"] = f"Bearer {secret}"
    try:
        http_client.sanitize_headers(headers)
        target = http_client.validate_url(url)  # fail fast (and before asking a human) on blocked targets
    except http_client.HttpToolError as exc:
        raise NodeFailure(str(exc)) from exc
    if cred is not None and cred_label is not None:
        # A secret is only ever sent over HTTPS to a host the admin bound it to, so a builder cannot
        # point the step at their own server and receive a credential they are not allowed to read.
        hosts = list(cred.allowed_hosts or [])
        if target.scheme != "https":
            raise NodeFailure(f"Credential '{cred_label}' is only sent over HTTPS.")
        if not hosts or not http_client.host_allowed(target.host, hosts):
            raise NodeFailure(
                f"Credential '{cred_label}' may only be sent to: {', '.join(hosts) or 'no hosts configured'}."
            )
        cred.last_used_at = datetime.now(UTC)

    if method not in http_client.READ_ONLY_METHODS:
        # Any request that can change an external system requires a human approval, always.
        proposed = {
            "method": method,
            "url": url,
            "headers": headers,
            "body": to_text(body_value)[:20_000] if body_value is not None else None,
            "credential": cred_label,
        }
        req = _decision(ctx, node, proposed)
        if req is None:
            _create_request(
                ctx,
                node,
                kind="approval",
                action_type="external_api_change",
                title=f"{method} request to {http_client.validate_url(url).host}",
                description=to_text(render(c.get("approval_note", ""), tctx))
                or "This workflow step will send a request that may change data in an external system.",
                proposed=proposed,
                expected=f"An HTTP {method} request will be sent to {url}.",
                fields=[],
                hours=float(c.get("approval_expires_hours") or get_settings().approval_default_hours),
            )
        assert req is not None
        if req.status != "approved":
            raise NodeFailure("The request was rejected by an approver and was not sent.")
        req.consumed_at = datetime.now(UTC)
        ctx.db.commit()  # consume the approval before sending, so it can never be replayed
    perm_config = _tool_config(ctx, "http_get")
    try:
        res = http_client.request(
            method,
            url,
            headers=headers,
            auth_headers=auth or None,
            body=body,
            timeout=min(
                float(c.get("timeout_seconds") or get_settings().http_tool_timeout_seconds),
                max(1.0, ctx.remaining()),
            ),
            allowed_domains=perm_config.get("allowed_domains") or None,
        )
    except http_client.HttpToolError as exc:
        raise NodeFailure(str(exc), retryable=method in http_client.READ_ONLY_METHODS) from exc
    text = res.text()
    parsed: Any = None
    if "json" in res.headers.get("content-type", "") or c.get("response_format") == "json":
        try:
            parsed = res.json()
        except ValueError:
            parsed = None
    output = {
        "status": res.status_code,
        "url": res.url,
        "content_type": res.headers.get("content-type", ""),
        "body": text[: get_settings().max_output_chars],
        "json": parsed,
        "truncated": res.truncated,
    }
    if res.status_code >= 400 and c.get("fail_on_error", True):
        raise NodeFailure(
            f"HTTP {res.status_code} from {res.url}",
            retryable=res.status_code >= 500 and method in http_client.READ_ONLY_METHODS,
        )
    return NodeResult(output=output)


# --------------------------------------------------------------------------- AI nodes


def run_llm(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    from app.engine.agent import PLATFORM_POLICY

    c = _cfg(node)
    tctx = ctx.template_context(node["id"])
    prompt = to_text(render(c.get("prompt", ""), tctx, untrusted=True))
    system = PLATFORM_POLICY + ("\n\nTask instructions:\n" + str(c["system"]) if c.get("system") else "")
    result = run_model_loop(
        ctx,
        node_key=node["id"],
        agent_id=None,
        provider=str(c["provider"]),
        model_name=str(c["model"]),
        system=system,
        user_message=prompt,
        max_tokens=int(c.get("max_tokens") or 1024),
        temperature=c.get("temperature") if c.get("temperature") not in ("", None) else None,
        output_format=str(c.get("output_format") or "text"),
        output_schema=c.get("output_schema") or None,
        max_iterations=2 if c.get("output_format") == "json" else 1,
        time_budget=_node_timeout(c),
    )
    return NodeResult(output=result.output, meta=_meta(result))


def _node_timeout(c: dict[str, Any]) -> float | None:
    """Optional per-step time limit (seconds) set in the builder."""
    value = c.get("timeout_seconds")
    if value is None or value == "":
        return None
    return float(value)


def _meta(result: Any) -> dict[str, Any]:
    return {
        "provider": result.provider,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost": result.cost,
        "iterations": result.iterations,
        "tool_calls": result.tool_calls,
    }


def run_agent(ctx: RunContext, node: dict[str, Any]) -> NodeResult:
    c = _cfg(node)
    try:
        agent_id = uuid.UUID(str(c.get("agent_id")))
    except ValueError as exc:
        raise NodeFailure("Invalid agent reference.") from exc
    agent = ctx.db.scalar(select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ctx.workspace.id))
    if agent is None:
        raise NodeFailure("The agent no longer exists in this workspace.")
    pinned = (ctx.execution.agent_config_ids or {}).get(node["id"])
    config_id = uuid.UUID(pinned) if pinned else agent.current_config_id
    cfg = ctx.db.scalar(
        select(AgentConfig).where(AgentConfig.id == config_id, AgentConfig.workspace_id == ctx.workspace.id)
    )
    if cfg is None:
        raise NodeFailure("The agent has no saved configuration.")
    tools, refused = enabled_tools(ctx.db, ctx.workspace.id, list(cfg.tools or []))
    if refused:
        ctx.log(
            "tool.disabled",
            "Some agent tools are disabled for this workspace and were not offered: "
            + ", ".join(refused[:10]),
            node_key=node["id"],
            level="warning",
        )
    tool_configs = {t.key: _tool_config(ctx, t.key) for t in tools}
    tctx = ctx.template_context(node["id"])
    prompt = to_text(render(c.get("prompt", ""), tctx, untrusted=True))
    mode = cfg.memory_mode
    settings = cfg.memory_settings or {}
    history: list[Message] = []
    context_blocks: list[str] = []
    conv_key = str((ctx.execution.input or {}).get("conversation_id") or ctx.execution.workflow_id)[:120]
    if mode == "conversation":
        for rec in memory_svc.load_conversation(
            ctx.db, ctx.workspace.id, agent.id, conv_key, int(settings.get("max_turns") or 10)
        ):
            history.append(
                Message(
                    role=rec.role if rec.role in ("user", "assistant") else "user",
                    content=wrap_untrusted(rec.content, "memory:conversation")
                    if rec.role == "user"
                    else rec.content,
                )
            )
    elif mode == "run":
        notes = memory_svc.load_run_notes(ctx.db, ctx.workspace.id, ctx.execution.id)
        if notes:
            context_blocks.append(
                "Notes from earlier agents in this run:\n"
                + wrap_untrusted([{"from": n.title, "note": n.content} for n in notes], "memory:run")
            )
    elif mode == "workspace":
        hits = memory_svc.search_workspace_knowledge(ctx.db, ctx.workspace.id, prompt[:1000], top_k=3)
        if hits:
            context_blocks.append(
                "Possibly relevant saved workspace knowledge:\n"
                + wrap_untrusted(
                    [{"title": h["title"], "content": h["content"]} for h in hits], "memory:workspace"
                )
            )
    user_message = "\n\n".join([*context_blocks, prompt]) if context_blocks else prompt
    max_tokens = min(int(cfg.max_output_tokens), 16000)
    result = run_model_loop(
        ctx,
        node_key=node["id"],
        agent_id=agent.id,
        provider=cfg.provider,
        model_name=cfg.model,
        system=build_agent_system(agent.name, agent.role, cfg.instructions, tools),
        user_message=user_message,
        history=history,
        tools=tools,
        tool_configs=tool_configs,
        max_tokens=max_tokens,
        temperature=cfg.temperature,
        output_format=cfg.output_format,
        output_schema=cfg.output_schema or None,
        max_iterations=int(cfg.max_iterations),
        time_budget=min(float(cfg.max_execution_seconds), _node_timeout(c) or float("inf")),
    )
    if mode == "conversation":
        memory_svc.save_conversation_turn(
            ctx.db, ctx.workspace.id, agent.id, ctx.execution.id, conv_key, prompt, result.text, settings
        )
    elif mode == "run":
        memory_svc.save_run_note(
            ctx.db, ctx.workspace.id, ctx.execution.id, agent.id, agent.name, result.text
        )
    meta = _meta(result)
    meta.update(
        {
            "agent_id": str(agent.id),
            "agent_name": agent.name,
            "agent_config_version": cfg.version,
            "tools_offered": [t.key for t in tools],
        }
    )
    return NodeResult(output=result.output, meta=meta)


EXECUTORS: dict[str, Executor] = {
    "start": run_start,
    "end": run_end,
    "output": run_output,
    "condition": run_condition,
    "transform": run_transform,
    "parser": run_parser,
    "knowledge_search": run_knowledge_search,
    "approval": run_approval,
    "user_input": run_user_input,
    "http": run_http,
    "llm": run_llm,
    "agent": run_agent,
}


def _check_registry() -> None:
    from app.engine.graph import NODE_TYPES

    missing = set(NODE_TYPES) ^ set(EXECUTORS)
    if missing:  # pragma: no cover - guarded by tests
        raise RuntimeError(f"node types without executors: {missing}")
    if not TOOLS:  # pragma: no cover
        raise RuntimeError("tool registry is empty")


_check_registry()
