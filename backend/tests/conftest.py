"""Test fixtures. Tests run against a real PostgreSQL database (TEST_DATABASE_URL) and never call paid AI
APIs: models are replaced with scripted fakes (``fake_models``) and HTTP goes through httpx.MockTransport."""

from __future__ import annotations

import itertools
import os
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://agentforge:agentforge@127.0.0.1:5452/agentforge_test"
)
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DB,
        "EMBEDDED_WORKER": "false",
        "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256-0123456789",
        "PLATFORM_AI_KEYS_ENABLED": "false",
        "OPENAI_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "GEMINI_API_KEY": "",
        "SIMULATED_PROVIDER_ENABLED": "true",
        "SMTP_HOST": "",
        "FRONTEND_DIST": "",
    }
)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ratelimit import limiter  # noqa: E402
from app.services.ai_providers import LLMRequest, LLMResponse, ToolCall  # noqa: E402


def _ensure_database() -> None:
    url = make_url(TEST_DB)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    get_settings.cache_clear()
    _ensure_database()
    from alembic import command
    from alembic.config import Config

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "alembic"))
    cfg.attributes["skip_logging"] = True
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def clean_db() -> Iterator[None]:
    from app import models
    from app.db import get_engine
    from app.engine import runner
    from app.services import ai_providers
    from app.tools import http_client

    tables = ", ".join(t.name for t in models.Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    limiter.reset()
    get_settings.cache_clear()
    ai_providers.set_transport(None)
    ai_providers._sleep = lambda _s: None
    runner._sleep = lambda _s: None
    original_factory = ai_providers.model_factory
    http_client.set_test_hooks(None, None)
    yield
    ai_providers.model_factory = original_factory
    ai_providers.set_transport(None)
    http_client.set_test_hooks(None, None)
    get_settings.cache_clear()


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


# --------------------------------------------------------------------------- scripted fake models


class FakeModel:
    """A scripted ChatModel. ``script`` items are LLMResponse objects, callables(request) -> LLMResponse,
    or exceptions to raise. The last item repeats. Every request is recorded for assertions."""

    def __init__(self, provider: str, model: str, script: list[Any], calls: list[LLMRequest]) -> None:
        self.provider, self.model, self.script, self.calls = provider, model, script, calls

    def complete(self, request: LLMRequest, timeout: float | None = None) -> LLMResponse:
        self.calls.append(request)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)] if self.script else "ok"
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(request)
        if isinstance(item, str):
            item = LLMResponse(
                text=item,
                tool_calls=[],
                provider=self.provider,
                model=self.model,
                input_tokens=100,
                output_tokens=50,
            )
        return item


def reply(
    text: str = "",
    *,
    tool_calls: list[ToolCall] | None = None,
    tokens: tuple[int, int] = (100, 50),
    provider: str = "openai",
    model: str = "gpt-5-mini",
) -> LLMResponse:
    return LLMResponse(
        text=text,
        tool_calls=tool_calls or [],
        provider=provider,
        model=model,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
    )


class FakeModels:
    def __init__(self) -> None:
        self.script: list[Any] = ["fake answer"]
        self.calls: list[LLMRequest] = []
        self.keys: list[str | None] = []

    def set(self, *items: Any) -> None:
        self.script = list(items)

    def factory(self, provider: str, model: str, key: str | None) -> FakeModel:
        self.keys.append(key)
        return FakeModel(provider, model, self.script, self.calls)


@pytest.fixture
def fake_models() -> FakeModels:
    from app.services import ai_providers

    fakes = FakeModels()
    ai_providers.model_factory = fakes.factory
    return fakes


# --------------------------------------------------------------------------- accounts


class Account:
    def __init__(self, client: TestClient, email: str, token: str, workspace_id: str) -> None:
        self.client = client
        self.email = email
        self.token = token
        self.workspace_id = workspace_id

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def url(self, path: str) -> str:
        return f"/api/workspaces/{self.workspace_id}{path}"

    def get(self, path: str, **kw: Any) -> Any:
        return self.client.get(self.url(path), headers=self.headers, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.client.post(self.url(path), headers=self.headers, **kw)

    def put(self, path: str, **kw: Any) -> Any:
        return self.client.put(self.url(path), headers=self.headers, **kw)

    def patch(self, path: str, **kw: Any) -> Any:
        return self.client.patch(self.url(path), headers=self.headers, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self.client.request("DELETE", self.url(path), headers=self.headers, **kw)

    # helpers -------------------------------------------------------------
    def add_credential(
        self,
        kind: str = "openai",
        value: str = "sk-test-FAKEKEY1234567890",
        name: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        r = self.post(
            "/credentials", json={"name": name or f"{kind} key", "kind": kind, "value": value, **extra}
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    def create_agent(self, **overrides: Any) -> dict[str, Any]:
        body = {
            "name": f"Agent {uuid.uuid4().hex[:6]}",
            "role": "Tester",
            "instructions": "Be brief.",
            "provider": "openai",
            "model": "gpt-5-mini",
            "tools": [],
            **overrides,
        }
        r = self.post("/agents", json=body)
        assert r.status_code == 201, r.text
        return dict(r.json())

    def create_workflow(
        self, graph: dict[str, Any], settings: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        r = self.post(
            "/workflows",
            json={"name": f"WF {uuid.uuid4().hex[:6]}", "graph": graph, "settings": settings or {}},
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    def start(self, workflow_id: str, run_input: dict[str, Any] | None = None) -> Any:
        return self.post(f"/workflows/{workflow_id}/executions", json={"input": run_input or {}})

    def run(
        self,
        graph: dict[str, Any],
        run_input: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        wf = self.create_workflow(graph, settings)
        r = self.start(wf["id"], run_input)
        assert r.status_code == 201, r.text
        run_jobs()
        return self.execution(r.json()["id"])

    def execution(self, execution_id: str) -> dict[str, Any]:
        r = self.get(f"/executions/{execution_id}")
        assert r.status_code == 200, r.text
        return dict(r.json())

    def logs(self, execution_id: str) -> list[dict[str, Any]]:
        return list(self.get(f"/executions/{execution_id}/logs").json()["items"])

    def approvals(self, status: str = "pending") -> list[dict[str, Any]]:
        r = self.get("/approvals", params={"status": status})
        assert r.status_code == 200, r.text
        return list(r.json()["items"])

    def decide(self, approval_id: str, decision: str = "approve", **extra: Any) -> Any:
        return self.post(f"/approvals/{approval_id}/decision", json={"decision": decision, **extra})


STRONG_PASSWORD = "Correct-Horse-42"


@pytest.fixture
def make_account(client: TestClient) -> Callable[..., Account]:
    def factory(email: str | None = None, password: str = STRONG_PASSWORD) -> Account:
        email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        response = client.post(
            "/api/auth/register", json={"email": email, "password": password, "full_name": "Test User"}
        )
        assert response.status_code == 201, response.text
        token = response.json()["access_token"]
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
        return Account(client, email, token, me["workspaces"][0]["id"])

    return factory


@pytest.fixture
def account(make_account: Callable[..., Account]) -> Account:
    return make_account()


def run_jobs() -> int:
    from app.services.jobs import run_pending_jobs

    return run_pending_jobs()


def add_member(owner: Account, member: Account, role: str) -> str:
    response = owner.post("/members", json={"email": member.email, "role": role})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def as_member(owner: Account, member: Account) -> Account:
    """The member acting inside the owner's workspace."""
    return Account(member.client, member.email, member.token, owner.workspace_id)


# --------------------------------------------------------------------------- graph builders


def node(nid: str, ntype: str, y: float = 0, **config: Any) -> dict[str, Any]:
    return {"id": nid, "type": ntype, "label": nid, "position": {"x": 0, "y": y}, "config": config}


def edge(src: str, dst: str, handle: str | None = None) -> dict[str, Any]:
    e: dict[str, Any] = {"id": f"{src}-{dst}-{handle or ''}", "source": src, "target": dst}
    if handle:
        e["sourceHandle"] = handle
    return e


def chain(*nodes: dict[str, Any]) -> dict[str, Any]:
    """A linear graph through the given nodes, in order."""
    return {
        "nodes": list(nodes),
        "edges": [edge(a["id"], b["id"]) for a, b in itertools.pairwise(nodes)],
    }


START = node("start", "start", 0, fields=[{"name": "text", "type": "string", "required": True}])
END = node("end", "end", 1000)
