"""Human-in-the-loop (approvals, user input) and the SSRF-protected HTTP node."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from app.db import session_scope
from app.models import ApprovalRequest
from app.tools import http_client
from tests.conftest import END, START, Account, add_member, as_member, chain, edge, node, run_jobs


def _nodes(ex: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["node_key"]: n for n in ex["nodes"]}


APPROVAL_GRAPH = {
    "nodes": [
        START,
        node(
            "approve",
            "approval",
            100,
            title="Publish post?",
            action_type="publish_content",
            proposed_action={"post": "{{ input.text }}"},
            expected_effects="The post is published.",
        ),
        node(
            "published",
            "output",
            200,
            key="published",
            value="{{ nodes.approve.output.proposed_action.post }}",
        ),
        node("dropped", "output", 200, key="dropped", value="rejected"),
        END,
    ],
    "edges": [
        edge("start", "approve"),
        edge("approve", "published", "approved"),
        edge("approve", "dropped", "rejected"),
        edge("published", "end"),
        edge("dropped", "end"),
    ],
}


def _start_waiting(
    account: Account, graph: dict[str, Any], run_input: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    wf = account.create_workflow(graph)
    started = account.start(wf["id"], run_input).json()
    run_jobs()
    ex = account.execution(started["id"])
    assert ex["status"] == "waiting", ex["error"]
    pending = account.approvals()
    assert len(pending) == 1
    return started["id"], pending[0]


def test_approval_pauses_and_approve_continues(account: Account) -> None:
    exec_id, req = _start_waiting(account, APPROVAL_GRAPH, {"text": "Launch day!"})
    assert req["title"] == "Publish post?"
    assert req["proposed_action"] == {"post": "Launch day!"}
    assert req["expected_effects"] == "The post is published."
    r = account.decide(req["id"], "approve", comment="Looks good")
    assert r.status_code == 200, r.text
    run_jobs()
    ex = account.execution(exec_id)
    assert ex["status"] == "completed"
    assert ex["output"]["outputs"] == {"published": "Launch day!"}
    assert _nodes(ex)["dropped"]["status"] == "skipped"
    assert account.decide(req["id"], "approve").status_code == 409  # single decision


def test_rejection_takes_rejected_branch(account: Account) -> None:
    exec_id, req = _start_waiting(account, APPROVAL_GRAPH, {"text": "Bad idea"})
    account.decide(req["id"], "reject", comment="No")
    run_jobs()
    ex = account.execution(exec_id)
    assert ex["status"] == "completed"
    assert ex["output"]["outputs"] == {"dropped": "rejected"}


def test_viewer_cannot_approve_operator_can(make_account: Any) -> None:
    owner, viewer, operator = make_account(), make_account(), make_account()
    add_member(owner, viewer, "viewer")
    add_member(owner, operator, "operator")
    _exec_id, req = _start_waiting(owner, APPROVAL_GRAPH, {"text": "x"})
    assert as_member(owner, viewer).decide(req["id"]).status_code == 403
    assert as_member(owner, operator).decide(req["id"]).status_code == 200


def test_expired_approval_fails_execution(account: Account) -> None:
    exec_id, req = _start_waiting(account, APPROVAL_GRAPH, {"text": "x"})
    with session_scope() as db:
        db.execute(update(ApprovalRequest).values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    from app.services.maintenance import expire_approvals

    assert expire_approvals() == 1
    run_jobs()
    ex = account.execution(exec_id)
    assert ex["status"] == "failed"
    assert "expired" in ex["error"]
    assert account.decide(req["id"]).status_code == 409


def test_cancel_waiting_execution_cancels_request(account: Account) -> None:
    exec_id, req = _start_waiting(account, APPROVAL_GRAPH, {"text": "x"})
    assert account.post(f"/executions/{exec_id}/cancel").status_code == 200
    assert account.execution(exec_id)["status"] == "cancelled"
    assert account.approvals("cancelled")[0]["id"] == req["id"]
    assert account.decide(req["id"]).status_code == 409


def test_user_input_values_are_validated(account: Account) -> None:
    graph = chain(
        START,
        node(
            "ask",
            "user_input",
            100,
            title="Need details",
            fields=[
                {"name": "budget", "type": "number", "required": True},
                {"name": "note", "type": "string", "required": False},
            ],
        ),
        node("out", "output", 200, key="budget", value="{{ nodes.ask.output.budget }}"),
        END,
    )
    exec_id, req = _start_waiting(account, graph, {"text": "x"})
    assert req["kind"] == "input"
    assert account.decide(req["id"], values={"budget": "lots"}).status_code == 422
    assert account.decide(req["id"], values={}).status_code == 422
    assert account.decide(req["id"], values={"budget": 1200, "extra": "x"}).status_code == 422
    assert account.decide(req["id"], values={"budget": 1200}).status_code == 200
    run_jobs()
    ex = account.execution(exec_id)
    assert ex["status"] == "completed"
    assert ex["output"]["outputs"]["budget"] == 1200


# --------------------------------------------------------------------------- HTTP node


class FakeServer:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[str, httpx.Response] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.headers.get("host", "")
        return self.routes.get(
            f"{host}{request.url.path}", httpx.Response(200, json={"ok": True, "host": host})
        )


@pytest.fixture
def server() -> FakeServer:
    fake = FakeServer()
    public = {
        "api.example.com": ["93.184.216.34"],
        "other.example.org": ["93.184.216.35"],
        "rebind.example.com": ["93.184.216.36", "10.0.0.5"],
        "evil.example.com": ["127.0.0.1"],
    }

    def resolver(host: str, port: int) -> list[str]:
        if host not in public:
            raise OSError("unknown host")
        return public[host]

    http_client.set_test_hooks(resolver, httpx.MockTransport(fake))
    return fake


def test_http_get_runs_without_approval_and_pins_ip(account: Account, server: FakeServer) -> None:
    graph = chain(
        START,
        node("get", "http", 100, method="GET", url="https://api.example.com/items?q={{ input.text }}"),
        END,
    )
    ex = account.run(graph, {"text": "abc"})
    assert ex["status"] == "completed", ex["error"]
    out = _nodes(ex)["get"]["output"]
    assert out["status"] == 200 and out["json"]["ok"] is True
    sent = server.requests[0]
    assert sent.url.host == "93.184.216.34"  # connected to the validated IP...
    assert sent.headers["host"] == "api.example.com"  # ...with the original Host header
    assert sent.extensions.get("sni_hostname") == "api.example.com"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://[::1]/",
        "http://localhost/",
        "http://metadata.google.internal/",
        "http://evil.example.com/",  # resolves to loopback
        "http://rebind.example.com/",  # one of the addresses is private
        "http://api.example.com:8080/",  # port not allowed
        "file:///etc/passwd",
        "http://user:pass@api.example.com/",
        "http://100.64.0.1/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
def test_ssrf_targets_are_blocked(account: Account, server: FakeServer, url: str) -> None:
    graph = chain(START, node("get", "http", 100, method="GET", url=url), END)
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "failed", url
    assert server.requests == []


def test_redirect_to_private_address_is_blocked(account: Account, server: FakeServer) -> None:
    server.routes["api.example.com/start"] = httpx.Response(
        302, headers={"location": "http://127.0.0.1/secret"}
    )
    graph = chain(START, node("get", "http", 100, method="GET", url="https://api.example.com/start"), END)
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "failed"
    assert "private or reserved" in ex["error"]
    assert len(server.requests) == 1


def _http_cred(account: Account, hosts: list[str] | None = None) -> dict[str, Any]:
    return account.add_credential(
        "http_bearer", "tok-SECRET-1234567890", name="api token", allowed_hosts=hosts or ["api.example.com"]
    )


def _get_with_cred(cred_id: str, url: str) -> dict[str, Any]:
    return chain(START, node("get", "http", 100, method="GET", url=url, credential_id=cred_id), END)


def test_http_credential_requires_allowed_hosts(account: Account) -> None:
    r = account.post("/credentials", json={"name": "t", "kind": "http_bearer", "value": "tok-1234567890"})
    assert r.status_code == 422 and "allowed host" in r.text
    r = account.post(
        "/credentials",
        json={"name": "t", "kind": "http_bearer", "value": "tok-1234567890", "allowed_hosts": ["not a host"]},
    )
    assert r.status_code == 422


def test_credential_is_never_sent_to_a_host_it_is_not_bound_to(account: Account, server: FakeServer) -> None:
    """A builder must not be able to point an HTTP step at their own server to read an admin's secret."""
    cred = _http_cred(account)
    ex = account.run(_get_with_cred(cred["id"], "https://other.example.org/collect"), {"text": "x"})
    assert ex["status"] == "failed" and "may only be sent to: api.example.com" in ex["error"]
    assert server.requests == []
    assert "tok-SECRET-1234567890" not in str(ex) + str(account.logs(ex["id"]))


def test_credential_is_only_sent_over_https(account: Account, server: FakeServer) -> None:
    cred = _http_cred(account)
    ex = account.run(_get_with_cred(cred["id"], "http://api.example.com/plain"), {"text": "x"})
    assert ex["status"] == "failed" and "only sent over HTTPS" in ex["error"]
    assert server.requests == []


def test_subdomain_pattern_and_admin_only_host_changes(
    account: Account, make_account: Any, server: FakeServer
) -> None:
    cred = _http_cred(account, ["*.example.com"])
    ex = account.run(_get_with_cred(cred["id"], "https://api.example.com/ok"), {"text": "x"})
    assert ex["status"] == "completed", ex["error"]
    assert server.requests[0].headers["authorization"] == "Bearer tok-SECRET-1234567890"
    member = make_account()
    add_member(account, member, "builder")
    builder = as_member(account, member)
    r = builder.put(f"/credentials/{cred['id']}", json={"allowed_hosts": ["other.example.org"]})
    assert r.status_code == 403
    r = account.put(f"/credentials/{cred['id']}", json={"allowed_hosts": ["other.example.org"]})
    assert r.status_code == 200 and r.json()["allowed_hosts"] == ["other.example.org"]


def test_ai_keys_cannot_be_attached_to_http_steps(account: Account, server: FakeServer) -> None:
    key = account.add_credential("openai", "sk-test-FAKEKEY1234567890")
    wf = account.create_workflow(_get_with_cred(key["id"], "https://api.example.com/x"))
    assert wf["validation"]["valid"] is False
    assert any("only HTTP credentials" in e["message"] for e in wf["validation"]["errors"])
    r = account.start(wf["id"], {"text": "x"})
    assert r.status_code == 422
    assert server.requests == []


def test_credentials_not_forwarded_across_hosts(account: Account, server: FakeServer) -> None:
    cred = _http_cred(account)
    server.routes["api.example.com/start"] = httpx.Response(
        302, headers={"location": "https://other.example.org/next"}
    )
    graph = chain(
        START,
        node("get", "http", 100, method="GET", url="https://api.example.com/start", credential_id=cred["id"]),
        END,
    )
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "completed", ex["error"]
    first, second = server.requests
    assert first.headers["authorization"] == "Bearer tok-SECRET-1234567890"
    assert "authorization" not in second.headers
    assert "tok-SECRET-1234567890" not in str(ex) + str(account.logs(ex["id"]))


def test_disallowed_headers_are_rejected(account: Account, server: FakeServer) -> None:
    graph = chain(
        START,
        node("get", "http", 100, method="GET", url="https://api.example.com/", headers={"Cookie": "a=b"}),
        END,
    )
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "failed" and "not allowed" in ex["error"]


def test_http_write_requires_approval_and_is_single_use(account: Account, server: FakeServer) -> None:
    graph = chain(
        START,
        node(
            "post",
            "http",
            100,
            method="POST",
            url="https://api.example.com/orders",
            body={"item": "{{ input.text }}"},
        ),
        END,
    )
    exec_id, req = _start_waiting(account, graph, {"text": "widget"})
    assert server.requests == []  # nothing was sent before approval
    assert req["action_type"] == "external_api_change"
    assert req["proposed_action"]["method"] == "POST"
    assert account.decide(req["id"]).status_code == 200
    run_jobs()
    ex = account.execution(exec_id)
    assert ex["status"] == "completed", ex["error"]
    assert len(server.requests) == 1
    assert server.requests[0].method == "POST"
    with session_scope() as db:
        consumed = db.get(ApprovalRequest, __import__("uuid").UUID(req["id"]))
        assert consumed is not None and consumed.consumed_at is not None


def test_rejected_http_write_is_never_sent(account: Account, server: FakeServer) -> None:
    graph = chain(
        START, node("del", "http", 100, method="DELETE", url="https://api.example.com/orders/1"), END
    )
    exec_id, req = _start_waiting(account, graph, {"text": "x"})
    account.decide(req["id"], "reject")
    run_jobs()
    ex = account.execution(exec_id)
    assert ex["status"] == "failed"
    assert server.requests == []


def test_http_write_does_not_follow_redirects(account: Account, server: FakeServer) -> None:
    server.routes["api.example.com/orders"] = httpx.Response(
        307, headers={"location": "https://other.example.org/steal"}
    )
    graph = chain(
        START,
        node(
            "post",
            "http",
            100,
            method="POST",
            url="https://api.example.com/orders",
            body="x",
            fail_on_error=False,
        ),
        END,
    )
    exec_id, req = _start_waiting(account, graph, {"text": "x"})
    account.decide(req["id"])
    run_jobs()
    assert len(server.requests) == 1
    assert account.execution(exec_id)["status"] == "completed"


def test_allowed_domain_list_is_enforced(account: Account, server: FakeServer) -> None:
    r = account.put("/tools/http_get", json={"enabled": True, "config": {"allowed_domains": ["example.org"]}})
    assert r.status_code == 200, r.text
    graph = chain(START, node("get", "http", 100, method="GET", url="https://api.example.com/"), END)
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "failed" and "allowed domain" in ex["error"]
    graph = chain(START, node("get", "http", 100, method="GET", url="https://other.example.org/"), END)
    assert account.run(graph, {"text": "x"})["status"] == "completed"


def test_response_size_is_capped(account: Account, server: FakeServer, monkeypatch: Any) -> None:
    from app.config import get_settings

    monkeypatch.setenv("HTTP_TOOL_MAX_RESPONSE_BYTES", "1000")
    get_settings.cache_clear()
    server.routes["api.example.com/big"] = httpx.Response(200, content=b"a" * 50_000)
    graph = chain(START, node("get", "http", 100, method="GET", url="https://api.example.com/big"), END)
    ex = account.run(graph, {"text": "x"})
    out = _nodes(ex)["get"]["output"]
    assert out["truncated"] is True and len(out["body"]) == 1000
