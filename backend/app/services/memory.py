"""Controlled agent memory.

Modes (per agent):
* ``none``          - the agent sees only what the workflow passes to it.
* ``conversation``  - the agent sees its last N turns for the same conversation key
                      (execution input ``conversation_id``, else the workflow id). Retained for
                      ``memory_settings.retention_days`` (default: workspace retention).
* ``run``           - notes shared by agents within one execution; deleted with the execution or at expiry.
* ``workspace``     - read access to explicitly saved workspace knowledge (written only by people via the
                      UI/API, never by agents).

Memory never crosses workspaces: every query filters by ``workspace_id``. Recalled memory and knowledge
are wrapped as untrusted data, never as instructions.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import MemoryRecord, Workspace
from app.tools.builtin import rank_documents

if TYPE_CHECKING:
    from app.tools.registry import ToolContext

MEMORY_MODES = ("none", "conversation", "run", "workspace")
MAX_KNOWLEDGE_SCAN = 2000


def _retention(db: Session, workspace_id: uuid.UUID, settings: dict[str, Any]) -> datetime:
    days = settings.get("retention_days")
    if not isinstance(days, int) or not 1 <= days <= 365:
        ws = db.get(Workspace, workspace_id)
        days = ws.memory_retention_days if ws else 30
    return datetime.now(UTC) + timedelta(days=days)


def load_conversation(
    db: Session, workspace_id: uuid.UUID, agent_id: uuid.UUID, key: str, max_turns: int = 10
) -> list[MemoryRecord]:
    now = datetime.now(UTC)
    rows = db.scalars(
        select(MemoryRecord)
        .where(
            MemoryRecord.workspace_id == workspace_id,
            MemoryRecord.scope == "conversation",
            MemoryRecord.agent_id == agent_id,
            MemoryRecord.conversation_key == key,
            (MemoryRecord.expires_at.is_(None)) | (MemoryRecord.expires_at > now),
        )
        .order_by(MemoryRecord.created_at.desc())
        .limit(max(1, min(max_turns, 50)) * 2)
    ).all()
    return list(reversed(rows))


def save_conversation_turn(
    db: Session,
    workspace_id: uuid.UUID,
    agent_id: uuid.UUID,
    execution_id: uuid.UUID,
    key: str,
    user_text: str,
    assistant_text: str,
    settings: dict[str, Any],
) -> None:
    expires = _retention(db, workspace_id, settings)
    now = datetime.now(UTC)
    for offset, (role, content) in enumerate((("user", user_text), ("assistant", assistant_text))):
        db.add(
            MemoryRecord(
                workspace_id=workspace_id,
                scope="conversation",
                agent_id=agent_id,
                execution_id=None,  # conversation memory outlives a single run
                conversation_key=key[:120],
                role=role,
                content=content[:8000],
                source=f"execution:{execution_id}",
                expires_at=expires,
                created_at=now + timedelta(milliseconds=offset),  # keeps user/assistant order stable
            )
        )


def load_run_notes(db: Session, workspace_id: uuid.UUID, execution_id: uuid.UUID) -> list[MemoryRecord]:
    return list(
        db.scalars(
            select(MemoryRecord)
            .where(
                MemoryRecord.workspace_id == workspace_id,
                MemoryRecord.scope == "run",
                MemoryRecord.execution_id == execution_id,
            )
            .order_by(MemoryRecord.created_at)
            .limit(50)
        ).all()
    )


def save_run_note(
    db: Session,
    workspace_id: uuid.UUID,
    execution_id: uuid.UUID,
    agent_id: uuid.UUID,
    title: str,
    content: str,
) -> None:
    db.add(
        MemoryRecord(
            workspace_id=workspace_id,
            scope="run",
            agent_id=agent_id,
            execution_id=execution_id,
            role="note",
            title=title[:200],
            content=content[:8000],
            source=f"execution:{execution_id}",
            expires_at=_retention(db, workspace_id, {}),
        )
    )


def search_workspace_knowledge(
    db: Session, workspace_id: uuid.UUID, query: str, top_k: int = 5
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    rows = db.scalars(
        select(MemoryRecord)
        .where(
            MemoryRecord.workspace_id == workspace_id,
            MemoryRecord.scope == "workspace",
            (MemoryRecord.expires_at.is_(None)) | (MemoryRecord.expires_at > now),
        )
        .order_by(MemoryRecord.created_at.desc())
        .limit(MAX_KNOWLEDGE_SCAN)
    ).all()
    docs = [
        {"id": str(r.id), "title": r.title, "content": r.content, "source": r.source or "workspace"}
        for r in rows
    ]
    ranked = rank_documents(query, docs, top_k=top_k)
    return [{**d, "content": d["content"][:2000]} for d in ranked]


def search_knowledge(
    ctx: ToolContext, query: str, top_k: int = 5, source: str | None = None
) -> dict[str, Any]:
    """Search workspace knowledge, or a KnowledgeFlow AI workspace when configured (source='knowledgeflow')."""
    top_k = max(1, min(int(top_k), 10))
    if source == "knowledgeflow":
        return _knowledgeflow_search(ctx, query, top_k)
    return {
        "source": "workspace",
        "query": query,
        "results": search_workspace_knowledge(ctx.db, ctx.workspace_id, query, top_k),
    }


def _knowledgeflow_search(ctx: ToolContext, query: str, top_k: int) -> dict[str, Any]:
    """KnowledgeFlow-compatible retrieval adapter: POST {base}/api/workspaces/{id}/search."""
    import json

    from app.tools import http_client
    from app.tools.builtin import ToolInputError

    base = str(ctx.config.get("knowledgeflow_url") or "").rstrip("/")
    kf_ws = str(ctx.config.get("knowledgeflow_workspace_id") or "")
    found = ctx.credential(["knowledgeflow"])
    if not base or not kf_ws or found is None:
        raise ToolInputError(
            "KnowledgeFlow retrieval is not configured: set the base URL and workspace id on the "
            "knowledge_search tool and add a 'knowledgeflow' credential (bearer token)."
        )
    try:
        uuid.UUID(kf_ws)
    except ValueError as exc:
        raise ToolInputError("KnowledgeFlow workspace id must be a UUID.") from exc
    _, token = found
    res = http_client.request(
        "POST",
        f"{base}/api/workspaces/{kf_ws}/search",
        headers={"content-type": "application/json", "x-kf-client": "web"},
        auth_headers={"Authorization": f"Bearer {token}"},
        body=json.dumps({"query": query, "top_k": top_k, "mode": "hybrid"}).encode(),
    )
    if res.status_code >= 400:
        raise ToolInputError(f"KnowledgeFlow returned HTTP {res.status_code}.")
    data = res.json()
    results = []
    for p in (data.get("passages") or [])[:top_k]:
        results.append(
            {
                "title": str(p.get("document_title") or p.get("title") or ""),
                "content": str(p.get("text") or p.get("content") or "")[:2000],
                "source": "knowledgeflow",
                "score": p.get("score"),
            }
        )
    return {"source": "knowledgeflow", "query": query, "results": results}


def purge_expired(db: Session) -> int:
    result = db.execute(
        delete(MemoryRecord).where(
            MemoryRecord.expires_at.is_not(None), MemoryRecord.expires_at < datetime.now(UTC)
        )
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
