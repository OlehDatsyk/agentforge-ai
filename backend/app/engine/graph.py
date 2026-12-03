"""Workflow graph model and validation.

A graph is ``{"nodes": [{id, type, label, position, config}], "edges": [{id, source, target, sourceHandle}]}``.
Execution semantics are a DAG: cycles are rejected (no loops of any kind), nodes run one at a time in a
deterministic topological order, branch nodes (Condition, Human Approval) activate only the edges of the
chosen handle, and a node whose incoming edges are all inactive is skipped.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.engine.templating import invalid_roots, references
from app.tools.builtin import TEXT_OPERATIONS

NODE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
HTTP_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
CONDITION_OPERATORS = (
    "equals", "not_equals", "contains", "not_contains", "starts_with", "ends_with",
    "greater_than", "less_than", "greater_or_equal", "less_or_equal",
    "is_empty", "is_not_empty", "is_true", "is_false", "matches_regex",
)  # fmt: skip
APPROVAL_ACTIONS = (
    "send_message",
    "publish_content",
    "external_api_change",
    "sensitive_data_access",
    "custom",
)
TRANSFORM_OPERATIONS = ("template", *TEXT_OPERATIONS, "json_stringify", "json_parse")

NODE_TYPES: dict[str, dict[str, Any]] = {
    "start": {"label": "Start", "category": "flow", "handles": [None], "description": "Entry point. Defines the run input fields."},
    "end": {"label": "End", "category": "flow", "handles": [], "description": "Finishes the run and sets the final result."},
    "agent": {"label": "AI Agent", "category": "ai", "handles": [None], "description": "Runs a configured agent with its tools, memory and limits."},
    "llm": {"label": "LLM Call", "category": "ai", "handles": [None], "description": "Single model call without tools."},
    "user_input": {"label": "User Input", "category": "human", "handles": [None], "description": "Pauses the run until a person submits a form."},
    "transform": {"label": "Text Transform", "category": "data", "handles": [None], "description": "Deterministic text operations and templates."},
    "condition": {"label": "Conditional Branch", "category": "flow", "handles": ["true", "false"], "description": "Routes to the true or false branch."},
    "http": {"label": "HTTP Request", "category": "integration", "handles": [None], "description": "SSRF-protected request. Anything except GET/HEAD requires human approval."},
    "parser": {"label": "Data Parser", "category": "data", "handles": [None], "description": "Parses JSON/CSV/key-value data, extracts and validates fields."},
    "knowledge_search": {"label": "Knowledge Base Search", "category": "data", "handles": [None], "description": "Searches saved workspace knowledge or KnowledgeFlow AI."},
    "approval": {"label": "Human Approval", "category": "human", "handles": ["approved", "rejected"], "description": "Pauses until a person approves or rejects the proposed action."},
    "output": {"label": "Output", "category": "flow", "handles": [None], "description": "Records a named output value of the run."},
}  # fmt: skip


@dataclass
class Edge:
    id: str
    source: str
    target: str
    handle: str | None


@dataclass
class Graph:
    nodes: dict[str, dict[str, Any]]
    edges: list[Edge]
    incoming: dict[str, list[Edge]] = field(default_factory=dict)
    outgoing: dict[str, list[Edge]] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    @property
    def start_id(self) -> str:
        return next(k for k, n in self.nodes.items() if n["type"] == "start")


class GraphError(Exception):
    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("; ".join(e["message"] for e in errors[:5]))
        self.errors = errors


def _err(message: str, node: str | None = None, edge: str | None = None) -> dict[str, Any]:
    return {"message": message, "node_id": node, "edge_id": edge}


def parse_graph(raw: Any) -> tuple[Graph | None, list[dict[str, Any]]]:
    """Structural parse. Returns (graph, errors); graph is None when the structure is unusable."""
    errors: list[dict[str, Any]] = []
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("nodes"), list)
        or not isinstance(raw.get("edges", []), list)
    ):
        return None, [_err("Graph must be an object with 'nodes' and 'edges' lists.")]
    max_nodes = get_settings().max_nodes_per_workflow
    if len(raw["nodes"]) > max_nodes:
        return None, [_err(f"A workflow can have at most {max_nodes} nodes.")]
    if len(raw.get("edges", [])) > max_nodes * 4:
        return None, [_err("Too many edges.")]
    nodes: dict[str, dict[str, Any]] = {}
    for n in raw["nodes"]:
        if not isinstance(n, dict):
            errors.append(_err("Every node must be an object."))
            continue
        nid = str(n.get("id", ""))
        ntype = str(n.get("type", ""))
        if not NODE_ID.match(nid):
            errors.append(_err(f"Invalid node id {nid!r} (letters, digits, - and _ only)."))
            continue
        if nid in nodes:
            errors.append(_err(f"Duplicate node id '{nid}'.", nid))
            continue
        if ntype not in NODE_TYPES:
            errors.append(_err(f"Unknown node type '{ntype}'.", nid))
            continue
        config = n.get("config") if isinstance(n.get("config"), dict) else {}
        pos = n.get("position")
        if not isinstance(pos, dict):
            pos = {}
        nodes[nid] = {
            "id": nid,
            "type": ntype,
            "label": str(n.get("label") or NODE_TYPES[ntype]["label"])[:120],
            "config": config,
            "position": {"x": float(pos.get("x") or 0), "y": float(pos.get("y") or 0)},
        }
    edges: list[Edge] = []
    seen: set[tuple[str, str, str | None]] = set()
    for i, e in enumerate(raw.get("edges", [])):
        if not isinstance(e, dict):
            errors.append(_err("Every edge must be an object."))
            continue
        eid = str(e.get("id") or f"e{i}")[:64]
        src, tgt = str(e.get("source", "")), str(e.get("target", ""))
        handle = e.get("sourceHandle") or e.get("source_handle") or None
        handle = str(handle) if handle not in (None, "", "out") else None
        if src not in nodes or tgt not in nodes:
            errors.append(_err(f"Edge '{eid}' references a missing node.", edge=eid))
            continue
        if src == tgt:
            errors.append(_err("A node cannot connect to itself.", src, eid))
            continue
        key = (src, tgt, handle)
        if key in seen:
            errors.append(_err("Duplicate connection.", src, eid))
            continue
        seen.add(key)
        edges.append(Edge(eid, src, tgt, handle))
    graph = Graph(nodes=nodes, edges=edges)
    graph.incoming = defaultdict(list)
    graph.outgoing = defaultdict(list)
    for e in edges:
        graph.incoming[e.target].append(e)
        graph.outgoing[e.source].append(e)
    return graph, errors


def topological_order(graph: Graph) -> list[str] | None:
    """Kahn's algorithm with a deterministic tie-break (canvas position, then id). None if cyclic."""
    indeg = {k: len(graph.incoming.get(k, [])) for k in graph.nodes}

    def key(nid: str) -> tuple[float, float, str]:
        p = graph.nodes[nid]["position"]
        return (p["y"], p["x"], nid)

    ready = sorted([k for k, d in indeg.items() if d == 0], key=key)
    queue = deque(ready)
    order: list[str] = []
    while queue:
        nid = queue.popleft()
        order.append(nid)
        newly = []
        for e in graph.outgoing.get(nid, []):
            indeg[e.target] -= 1
            if indeg[e.target] == 0:
                newly.append(e.target)
        for t in sorted(newly, key=key):
            queue.append(t)
    return order if len(order) == len(graph.nodes) else None


def _ancestors(graph: Graph, nid: str) -> set[str]:
    seen: set[str] = set()
    stack = [e.source for e in graph.incoming.get(nid, [])]
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(e.source for e in graph.incoming.get(cur, []))
    return seen


def _reachable(graph: Graph, start: str, forward: bool = True) -> set[str]:
    seen = {start}
    stack = [start]
    while stack:
        cur = stack.pop()
        nxt = (
            [e.target for e in graph.outgoing.get(cur, [])]
            if forward
            else [e.source for e in graph.incoming.get(cur, [])]
        )
        for n in nxt:
            if n not in seen:
                seen.add(n)
                stack.append(n)
    return seen


def _num(value: Any, lo: float, hi: float) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and lo <= value <= hi


def _validate_config(
    node: dict[str, Any], db: Session | None, workspace_id: uuid.UUID | None
) -> list[dict[str, Any]]:
    from app.services.ai_providers import validate_model

    nid, ntype, c = node["id"], node["type"], node["config"]
    errs: list[dict[str, Any]] = []

    def need(field_name: str, what: str) -> None:
        v = c.get(field_name)
        if v is None or (isinstance(v, str) and not v.strip()):
            errs.append(_err(f"{node['label']}: {what} is required.", nid))

    retries = c.get("retries", 0)
    if retries not in (None, "") and not _num(retries, 0, get_settings().max_node_retries):
        errs.append(_err(f"{node['label']}: retries must be 0-{get_settings().max_node_retries}.", nid))
    timeout = c.get("timeout_seconds")
    if timeout not in (None, "") and not _num(timeout, 1, get_settings().max_duration_ceiling_seconds):
        errs.append(
            _err(
                f"{node['label']}: timeout must be between 1 and {get_settings().max_duration_ceiling_seconds} seconds.",
                nid,
            )
        )
    bad = invalid_roots(c)
    if bad:
        errs.append(_err(f"{node['label']}: unknown template variable(s) {', '.join(sorted(bad))}.", nid))

    if ntype == "start":
        fields = c.get("fields", [])
        if not isinstance(fields, list):
            errs.append(_err("Start: fields must be a list.", nid))
        else:
            names = [str(f.get("name", "")) for f in fields if isinstance(f, dict)]
            if any(not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", n) for n in names):
                errs.append(_err("Start: field names must be identifiers (letters, digits, _).", nid))
            if len(set(names)) != len(names):
                errs.append(_err("Start: field names must be unique.", nid))
    elif ntype == "agent":
        need("agent_id", "an agent")
        need("prompt", "a prompt")
        agent_id = c.get("agent_id")
        if agent_id and db is not None and workspace_id is not None:
            from app.models import Agent

            try:
                aid = uuid.UUID(str(agent_id))
            except ValueError:
                aid = None
            if (
                aid is None
                or db.scalar(select(Agent.id).where(Agent.id == aid, Agent.workspace_id == workspace_id))
                is None
            ):
                errs.append(
                    _err(f"{node['label']}: the selected agent does not exist in this workspace.", nid)
                )
    elif ntype == "llm":
        need("prompt", "a prompt")
        need("provider", "a provider")
        need("model", "a model")
        if c.get("provider") and c.get("model"):
            try:
                validate_model(str(c["provider"]), str(c["model"]))
            except ValueError as exc:
                errs.append(_err(f"{node['label']}: {exc}", nid))
        mt = c.get("max_tokens")
        if mt not in (None, "") and not _num(mt, 16, 16000):
            errs.append(_err(f"{node['label']}: max tokens must be 16-16000.", nid))
        temp = c.get("temperature")
        if temp not in (None, "") and not _num(temp, 0, 2):
            errs.append(_err(f"{node['label']}: temperature must be 0-2.", nid))
        if c.get("output_format", "text") not in ("text", "json"):
            errs.append(_err(f"{node['label']}: output format must be text or json.", nid))
    elif ntype == "user_input":
        fields = c.get("fields")
        if not isinstance(fields, list) or not fields:
            errs.append(_err(f"{node['label']}: add at least one input field.", nid))
        elif any(
            not isinstance(f, dict) or not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", str(f.get("name", "")))
            for f in fields
        ):
            errs.append(_err(f"{node['label']}: field names must be identifiers.", nid))
    elif ntype == "transform":
        op = c.get("operation", "template")
        if op not in TRANSFORM_OPERATIONS:
            errs.append(_err(f"{node['label']}: unknown operation '{op}'.", nid))
        need("input", "an input template")
    elif ntype == "condition":
        rules = c.get("rules")
        if not isinstance(rules, list) or not rules:
            errs.append(_err(f"{node['label']}: add at least one rule.", nid))
        else:
            for r in rules:
                if (
                    not isinstance(r, dict)
                    or r.get("operator") not in CONDITION_OPERATORS
                    or not r.get("left")
                ):
                    errs.append(_err(f"{node['label']}: every rule needs a value and a valid operator.", nid))
                    break
        if c.get("mode", "all") not in ("all", "any"):
            errs.append(_err(f"{node['label']}: mode must be all or any.", nid))
    elif ntype == "http":
        need("url", "a URL")
        if str(c.get("method", "GET")).upper() not in HTTP_METHODS:
            errs.append(_err(f"{node['label']}: unsupported method.", nid))
        if c.get("headers") is not None and not isinstance(c.get("headers"), dict):
            errs.append(_err(f"{node['label']}: headers must be an object.", nid))
        if c.get("credential_id") and db is not None and workspace_id is not None:
            from app.models import Credential

            try:
                cid = uuid.UUID(str(c["credential_id"]))
            except ValueError:
                cid = None
            kind = (
                db.scalar(
                    select(Credential.kind).where(
                        Credential.id == cid, Credential.workspace_id == workspace_id
                    )
                )
                if cid is not None
                else None
            )
            if kind is None:
                errs.append(
                    _err(f"{node['label']}: the selected credential does not exist in this workspace.", nid)
                )
            elif kind not in ("http_bearer", "http_header"):
                errs.append(_err(f"{node['label']}: only HTTP credentials can be used in HTTP steps.", nid))
    elif ntype == "parser":
        if c.get("format", "json") not in ("json", "csv", "key_value"):
            errs.append(_err(f"{node['label']}: format must be json, csv or key_value.", nid))
        need("input", "an input template")
    elif ntype == "knowledge_search":
        need("query", "a query")
        if c.get("source", "workspace") not in ("workspace", "knowledgeflow"):
            errs.append(_err(f"{node['label']}: source must be workspace or knowledgeflow.", nid))
    elif ntype == "approval":
        need("title", "a title")
        if c.get("action_type", "custom") not in APPROVAL_ACTIONS:
            errs.append(_err(f"{node['label']}: unknown action type.", nid))
        hours = c.get("expires_hours")
        if hours not in (None, "") and not _num(hours, 0.05, 168):
            errs.append(_err(f"{node['label']}: expiry must be between 3 minutes and 168 hours.", nid))
    elif ntype == "output":
        need("key", "an output name")
        if c.get("key") and not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", str(c["key"])):
            errs.append(_err(f"{node['label']}: output name must be an identifier.", nid))
    return errs


def validate_graph(
    raw: Any, db: Session | None = None, workspace_id: uuid.UUID | None = None
) -> tuple[Graph | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """Full validation. Returns (graph, errors, warnings). The graph is executable only if errors == []."""
    graph, errors = parse_graph(raw)
    warnings: list[dict[str, Any]] = []
    if graph is None:
        return None, errors, warnings
    starts = [k for k, n in graph.nodes.items() if n["type"] == "start"]
    ends = [k for k, n in graph.nodes.items() if n["type"] == "end"]
    if len(starts) != 1:
        errors.append(_err("A workflow needs exactly one Start node."))
    if not ends:
        errors.append(_err("A workflow needs at least one End node."))
    order = topological_order(graph)
    if order is None:
        errors.append(
            _err("The workflow contains a cycle. Loops are not supported; connect nodes forward only.")
        )
    else:
        graph.order = order
    for nid, node in graph.nodes.items():
        ntype = node["type"]
        ins, outs = graph.incoming.get(nid, []), graph.outgoing.get(nid, [])
        allowed_handles = NODE_TYPES[ntype]["handles"]
        if ntype == "start" and ins:
            errors.append(_err("Start cannot have incoming connections.", nid))
        if ntype != "start" and not ins:
            errors.append(_err(f"{node['label']} has no incoming connection.", nid))
        if ntype == "end" and outs:
            errors.append(_err("End cannot have outgoing connections.", nid))
        if ntype != "end" and not outs:
            errors.append(_err(f"{node['label']} has no outgoing connection.", nid))
        for e in outs:
            if e.handle not in allowed_handles:
                expected = " or ".join(f"'{h}'" for h in allowed_handles if h) or "the default output"
                errors.append(_err(f"Connection from {node['label']} must use {expected}.", nid, e.id))
        if ntype in ("condition", "approval") and outs and len({e.handle for e in outs}) < 2:
            warnings.append(
                _err(f"{node['label']}: only one branch is connected; the other path ends the branch.", nid)
            )
        errors.extend(_validate_config(node, db, workspace_id))
    if len(starts) == 1 and order is not None:
        reach = _reachable(graph, starts[0])
        for nid in graph.nodes:
            if nid not in reach:
                errors.append(_err(f"{graph.nodes[nid]['label']} is not reachable from Start.", nid))
        can_finish: set[str] = set()
        for end in ends:
            can_finish |= _reachable(graph, end, forward=False)
        for nid in graph.nodes:
            if nid in reach and nid not in can_finish:
                errors.append(_err(f"{graph.nodes[nid]['label']} has no path to an End node.", nid))
        for nid, node in graph.nodes.items():
            refs = references(node["config"])
            ancestors = _ancestors(graph, nid)
            for ref in refs:
                if ref not in graph.nodes:
                    errors.append(_err(f"{node['label']} references unknown node '{ref}'.", nid))
                elif ref not in ancestors:
                    errors.append(
                        _err(f"{node['label']} references '{ref}', which does not run before it.", nid)
                    )
    return graph, errors, warnings


def require_valid(raw: Any, db: Session | None = None, workspace_id: uuid.UUID | None = None) -> Graph:
    graph, errors, _ = validate_graph(raw, db, workspace_id)
    if errors or graph is None:
        raise GraphError(errors or [_err("Invalid graph")])
    return graph
