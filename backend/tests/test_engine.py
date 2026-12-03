"""Workflow engine: ordering, data flow, branching, failures, retries, cancellation and limits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import update

from app.db import session_scope
from app.models import Execution
from app.services.ai_providers import ProviderError
from tests.conftest import END, START, Account, FakeModels, chain, edge, node, run_jobs


def _nodes(ex: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["node_key"]: n for n in ex["nodes"]}


def test_linear_workflow_passes_data_between_nodes(account: Account) -> None:
    graph = chain(
        START,
        node("upper", "transform", 100, operation="uppercase", input="{{ input.text }}"),
        node("wrap", "transform", 200, operation="template", input="Result: {{ upstream }}"),
        node("out", "output", 300, key="shout", value="{{ nodes.upper.output }}"),
        END,
    )
    ex = account.run(graph, {"text": "hello world"})
    assert ex["status"] == "completed", ex["error"]
    nodes = _nodes(ex)
    assert nodes["upper"]["output"] == "HELLO WORLD"
    assert nodes["wrap"]["output"] == "Result: HELLO WORLD"
    assert ex["output"]["outputs"]["shout"] == "HELLO WORLD"
    assert ex["output"]["result"] == "HELLO WORLD"
    # deterministic execution order follows the graph
    order = [n["node_key"] for n in sorted(ex["nodes"], key=lambda n: n["sequence"])]
    assert order == ["start", "upper", "wrap", "out", "end"]
    events = [entry["event"] for entry in account.logs(ex["id"])]
    assert events[0] == "execution.started" and events[-1] == "execution.completed"


def test_required_run_input_is_enforced(account: Account) -> None:
    ex = account.run(chain(START, END), {})
    assert ex["status"] == "failed"
    assert "'text' is required" in ex["error"]


def test_condition_branches_and_skips_inactive_path(account: Account) -> None:
    graph = {
        "nodes": [
            START,
            node(
                "check",
                "condition",
                100,
                rules=[{"left": "{{ input.text }}", "operator": "contains", "right": "urgent"}],
            ),
            node("yes", "transform", 200, operation="template", input="escalate"),
            node("no", "transform", 200, operation="template", input="queue"),
            node("end", "end", 300, output="{{ upstream }}"),
        ],
        "edges": [
            edge("start", "check"),
            edge("check", "yes", "true"),
            edge("check", "no", "false"),
            edge("yes", "end"),
            edge("no", "end"),
        ],
    }
    ex = account.run(graph, {"text": "This is URGENT"})
    nodes = _nodes(ex)
    assert ex["status"] == "completed"
    assert nodes["check"]["branch"] == "true"
    assert nodes["yes"]["status"] == "completed" and nodes["no"]["status"] == "skipped"
    assert ex["output"]["result"] == "escalate"

    ex = account.run(graph, {"text": "routine"})
    nodes = _nodes(ex)
    assert nodes["yes"]["status"] == "skipped" and nodes["no"]["status"] == "completed"
    assert ex["output"]["result"] == "queue"


def test_node_failure_fails_the_run_and_records_error(account: Account) -> None:
    graph = chain(START, node("parse", "parser", 100, format="json", input="{{ input.text }}"), END)
    ex = account.run(graph, {"text": "not json"})
    assert ex["status"] == "failed"
    nodes = _nodes(ex)
    assert nodes["parse"]["status"] == "failed"
    assert "Parse failed" in nodes["parse"]["error"]
    assert nodes.get("end") is None or nodes["end"]["status"] != "completed"


def test_parser_extracts_and_validates_fields(account: Account) -> None:
    graph = chain(
        START,
        node(
            "parse",
            "parser",
            100,
            format="json",
            input="{{ input.text }}",
            validate=[{"path": "total", "type": "number", "required": True}],
        ),
        END,
    )
    ex = account.run(graph, {"text": '{"total": 42, "items": [1, 2]}'})
    assert ex["status"] == "completed"
    assert _nodes(ex)["parse"]["output"]["data"]["total"] == 42
    ex = account.run(graph, {"text": '{"total": "lots"}'})
    assert ex["status"] == "failed" and "Validation failed" in ex["error"]


def test_transient_model_errors_are_retried(account: Account, fake_models: FakeModels) -> None:
    account.add_credential()
    fake_models.set(
        ProviderError("rate limited", transient=True), ProviderError("rate limited", transient=True), "ok now"
    )
    graph = chain(
        START,
        node("ask", "llm", 100, provider="openai", model="gpt-5-mini", prompt="{{ input.text }}", retries=2),
        END,
    )
    ex = account.run(graph, {"text": "hi"})
    assert ex["status"] == "completed", ex["error"]
    ask = _nodes(ex)["ask"]
    assert ask["attempts"] == 3
    assert len(ask["retry_history"]) == 2
    assert ask["output"] == "ok now"


def test_retries_are_bounded(account: Account, fake_models: FakeModels) -> None:
    account.add_credential()
    fake_models.set(ProviderError("server error", transient=True))
    graph = chain(
        START, node("ask", "llm", 100, provider="openai", model="gpt-5-mini", prompt="x", retries=1), END
    )
    ex = account.run(graph, {"text": "hi"})
    assert ex["status"] == "failed"
    assert _nodes(ex)["ask"]["attempts"] == 2
    assert len(fake_models.calls) == 2


def test_non_transient_errors_are_not_retried(account: Account, fake_models: FakeModels) -> None:
    account.add_credential()
    fake_models.set(ProviderError("invalid api key", transient=False))
    graph = chain(
        START, node("ask", "llm", 100, provider="openai", model="gpt-5-mini", prompt="x", retries=3), END
    )
    ex = account.run(graph, {"text": "hi"})
    assert ex["status"] == "failed"
    assert len(fake_models.calls) == 1


def test_cancel_queued_execution(account: Account) -> None:
    wf = account.create_workflow(chain(START, END))
    started = account.start(wf["id"], {"text": "x"}).json()
    r = account.post(f"/executions/{started['id']}/cancel")
    assert r.status_code == 200, r.text
    run_jobs()
    ex = account.execution(started["id"])
    assert ex["status"] == "cancelled"
    assert all(n["status"] != "completed" for n in ex["nodes"])


def test_cancel_during_run_stops_before_next_model_call(account: Account, fake_models: FakeModels) -> None:
    account.add_credential()

    def cancel_then_answer(request: Any) -> str:
        with session_scope() as db:
            db.execute(update(Execution).values(cancel_requested=True))
        return "first answer"

    fake_models.set(cancel_then_answer, "should never run")
    graph = chain(
        START,
        node("a", "llm", 100, provider="openai", model="gpt-5-mini", prompt="one"),
        node("b", "llm", 200, provider="openai", model="gpt-5-mini", prompt="two"),
        END,
    )
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "cancelled"
    assert len(fake_models.calls) == 1
    assert _nodes(ex)["a"]["status"] == "completed"


def test_step_limit_stops_the_run(account: Account) -> None:
    steps = [node(f"t{i}", "transform", 100 + i, operation="trim", input="x") for i in range(6)]
    ex = account.run(chain(START, *steps, END), {"text": "x"}, settings={"max_steps": 4})
    assert ex["status"] == "failed"
    assert "Maximum step count" in ex["error"]
    assert ex["steps_used"] == 4


def test_ai_request_limit_aborts_execution(account: Account, fake_models: FakeModels) -> None:
    account.add_credential()
    llms = [
        node(f"l{i}", "llm", 100 + i, provider="openai", model="gpt-5-mini", prompt="x") for i in range(3)
    ]
    ex = account.run(chain(START, *llms, END), {"text": "x"}, settings={"max_ai_requests": 2})
    assert ex["status"] == "failed"
    assert "AI request limit" in ex["error"]
    assert len(fake_models.calls) == 2


def test_token_limit_is_checked_before_calls(account: Account, fake_models: FakeModels) -> None:
    account.add_credential()
    graph = chain(
        START, node("l", "llm", 100, provider="openai", model="gpt-5-mini", prompt="x", max_tokens=4000), END
    )
    ex = account.run(graph, {"text": "x"}, settings={"max_tokens": 1000})
    assert ex["status"] == "failed"
    assert "token limit" in ex["error"]
    assert fake_models.calls == []


def test_missing_provider_key_fails_with_clear_message(account: Account) -> None:
    graph = chain(
        START, node("l", "llm", 100, provider="anthropic", model="claude-opus-5-5", prompt="x"), END
    )
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "failed"
    assert "not configured" in ex["error"]


def test_simulated_provider_runs_without_keys_and_is_labelled(account: Account) -> None:
    graph = chain(
        START,
        node("l", "llm", 100, provider="simulated", model="simulated-echo", prompt="{{ input.text }}"),
        END,
    )
    ex = account.run(graph, {"text": "quarterly revenue grew"})
    assert ex["status"] == "completed"
    assert "no AI model was called" in _nodes(ex)["l"]["output"]
    assert float(ex["estimated_cost_usd"]) == 0


def test_simulated_provider_can_be_disabled(account: Account, monkeypatch: Any) -> None:
    from app.config import get_settings

    monkeypatch.setenv("SIMULATED_PROVIDER_ENABLED", "false")
    get_settings.cache_clear()
    graph = chain(START, node("l", "llm", 100, provider="simulated", model="simulated-echo", prompt="x"), END)
    wf = account.create_workflow(graph)
    r = account.start(wf["id"], {"text": "x"})
    assert r.status_code == 422
    assert "disabled" in r.text


def test_usage_and_estimated_cost_are_recorded(account: Account, fake_models: FakeModels) -> None:
    from tests.conftest import reply

    account.add_credential()
    fake_models.set(reply("answer", tokens=(1000, 500)))
    graph = chain(START, node("l", "llm", 100, provider="openai", model="gpt-5-mini", prompt="x"), END)
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "completed"
    assert ex["tokens_used"] == 1500
    assert ex["ai_requests_used"] == 1
    assert float(ex["estimated_cost_usd"]) > 0
    usage = account.get("/usage").json()
    assert usage["meters"]["monthly_tokens"]["used"] == 1500
    assert usage["cost_is_estimate"] is True
    dash = account.get("/dashboard").json()
    assert dash["counts"]["executions_total"] == 1
    assert dash["this_month"]["completed"] == 1


def test_monthly_budget_blocks_ai_calls(account: Account, fake_models: FakeModels) -> None:
    from tests.conftest import reply

    account.add_credential()
    r = account.put("/limits", json={"monthly_token_limit": 2000})
    assert r.status_code == 200, r.text
    fake_models.set(reply("answer", tokens=(1500, 400)))
    graph = chain(
        START, node("l", "llm", 100, provider="openai", model="gpt-5-mini", prompt="x", max_tokens=200), END
    )
    assert account.run(graph, {"text": "x"})["status"] == "completed"
    ex = account.run(graph, {"text": "x"})
    assert ex["status"] == "failed"
    assert "monthly AI token limit" in ex["error"]


def test_concurrent_execution_limit(account: Account) -> None:
    r = account.put("/limits", json={"max_concurrent_executions": 1})
    assert r.status_code == 200, r.text
    wf = account.create_workflow(chain(START, END))
    assert account.start(wf["id"], {"text": "a"}).status_code == 201
    r = account.start(wf["id"], {"text": "b"})
    assert r.status_code == 429
    run_jobs()
    assert account.start(wf["id"], {"text": "c"}).status_code == 201


def test_invalid_workflow_cannot_run(account: Account) -> None:
    wf = account.create_workflow({"nodes": [START], "edges": []})
    r = account.start(wf["id"], {"text": "x"})
    assert r.status_code == 422
    assert "End" in r.text or "end" in r.text


def test_execution_pins_version(account: Account) -> None:
    wf = account.create_workflow(
        chain(START, node("t", "transform", 100, operation="template", input="v1"), END)
    )
    started = account.start(wf["id"], {"text": "x"}).json()
    graph2 = chain(START, node("t", "transform", 100, operation="template", input="v2"), END)
    r = account.put(f"/workflows/{wf['id']}", json={"name": wf["name"], "graph": graph2})
    assert r.status_code == 200
    run_jobs()
    ex = account.execution(started["id"])
    assert ex["output"]["result"] == "v1"
    assert ex["is_latest_version"] is False


def test_rerun_creates_new_execution(account: Account) -> None:
    ex = account.run(chain(START, END), {"text": "again"})
    r = account.post(f"/executions/{ex['id']}/rerun")
    assert r.status_code == 201, r.text
    run_jobs()
    ex2 = account.execution(r.json()["id"])
    assert ex2["id"] != ex["id"] and ex2["status"] == "completed"
    assert ex2["input"] == {"text": "again"}


def test_every_workflow_template_validates_and_runs_offline(account: Account) -> None:
    templates = account.client.get("/api/workflow-templates").json()
    assert len(templates) >= 6
    for tpl in templates:
        r = account.post(
            "/workflows/from-template", json={"template_key": tpl["key"], "provider": "simulated"}
        )
        assert r.status_code == 201, (tpl["key"], r.text)
        wf = r.json()
        assert wf["validation"]["valid"], (tpl["key"], wf["validation"])
        run_input = tpl["sample_input"]
        assert {f["name"] for f in tpl["input_fields"] if f.get("required")} <= set(run_input), tpl["key"]
        started = account.start(wf["id"], run_input)
        assert started.status_code == 201, (tpl["key"], started.text)
        run_jobs()
        ex = account.execution(started.json()["id"])
        # Templates with human steps pause; everything else must complete with the simulated provider.
        assert ex["status"] in ("completed", "waiting"), (tpl["key"], ex["error"])
