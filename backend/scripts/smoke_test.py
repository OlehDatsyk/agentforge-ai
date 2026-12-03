"""End-to-end smoke test against a running deployment, using synthetic data only.

    python scripts/smoke_test.py https://your-app.onrender.com

It registers a throwaway account and, using ONLY the built-in simulated provider (no AI keys, no paid
model calls), checks: health and worker, security headers, the SPA, a multi-agent template run, a
human-approval pause and resume, that a write HTTP step waits for approval, SSRF blocking of a cloud
metadata address, cross-workspace isolation, unauthenticated access, and finally deletes the
workspace and the accounts it created.
"""

from __future__ import annotations

import secrets
import sys
import time
from typing import Any

import httpx


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def __call__(self, name: str, ok: bool, detail: str = "") -> bool:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail and not ok else ''}")
        if not ok:
            self.failures.append(name)
        return ok


def register(client: httpx.Client, email: str, password: str, workspace: str) -> str:
    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "full_name": "Smoke Test", "workspace_name": workspace},
    )
    r.raise_for_status()
    return str(r.json()["access_token"])


def wait_for(
    c: httpx.Client, url: str, auth: dict[str, str], states: set[str], timeout: float = 120
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    data: dict[str, Any] = {}
    while time.monotonic() < deadline:
        data = c.get(url, headers=auth).json()
        if data.get("status") in states:
            return data
        time.sleep(2)
    return data


def node(nid: str, ntype: str, label: str, y: int, config: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": nid, "type": ntype, "label": label, "position": {"x": 0, "y": y}, "config": config or {}}


def edge(src: str, dst: str) -> dict[str, Any]:
    return {"id": f"e_{src}_{dst}", "source": src, "target": dst, "sourceHandle": None}


def http_workflow(method: str, url: str) -> dict[str, Any]:
    return {
        "nodes": [
            node("start", "start", "Start", 0, {"fields": []}),
            node("call", "http", "Call", 120, {"method": method, "url": url, "body": "{}"}),
            node("end", "end", "End", 240),
        ],
        "edges": [edge("start", "call"), edge("call", "end")],
    }


def main(base: str) -> int:
    check = Check()
    headers = {"X-AF-Client": "web"}
    password = "Sm0ke-" + secrets.token_urlsafe(12)
    email = f"smoke-{secrets.token_hex(4)}@example.com"
    ws_name = f"Smoke {secrets.token_hex(2)}"
    with httpx.Client(base_url=base, headers=headers, timeout=90, follow_redirects=False) as c:
        print(f"Smoke test against {base}")
        r = c.get("/api/health/ready")
        body = (
            r.json().get("checks", {})
            if r.headers.get("content-type", "").startswith("application/json")
            else {}
        )
        check("readiness", r.status_code == 200 and r.json().get("status") == "ok", r.text[:300])
        check("database migrated", bool(body.get("migration")) and body.get("migration") != "missing")
        check("worker alive", body.get("worker", {}).get("alive", 0) >= 1, str(body.get("worker")))
        ai = body.get("ai", {})
        print(
            f"  [INFO] platform AI providers: {ai.get('platform_providers') or 'none'}; simulated: {ai.get('simulated_provider_enabled')}"
        )

        r = c.get("/")
        check("SPA served", r.status_code == 200 and '<div id="root">' in r.text)
        check("CSP header", "default-src 'self'" in r.headers.get("content-security-policy", ""))
        check("nosniff header", r.headers.get("x-content-type-options") == "nosniff")
        check("frame protection", r.headers.get("x-frame-options") == "DENY")
        r = c.get("/app/workflows")
        check("SPA deep link", r.status_code == 200 and '<div id="root">' in r.text)
        check("API docs hidden in production", c.get("/api/docs").status_code == 404)

        token = register(c, email, password, ws_name)
        auth = {"Authorization": f"Bearer {token}"}
        me = c.get("/api/auth/me", headers=auth).json()
        ws = me["workspaces"][0]["id"]
        api = f"/api/workspaces/{ws}"
        check("register + me", me["user"]["email"] == email)
        r = c.post("/api/auth/refresh")
        check("refresh cookie rotation", r.status_code == 200, r.text[:200])
        if base.startswith("https://"):
            refresh = [ck for ck in c.cookies.jar if ck.name == "af_refresh"]
            check("refresh cookie is Secure", bool(refresh) and all(ck.secure for ck in refresh))

        prov = c.get(f"{api}/ai-providers", headers=auth).json()
        real = [p["provider"] for p in prov["providers"] if p["available"] and p["provider"] != "simulated"]
        print(f"  [INFO] AI providers available to a new workspace: {real or 'none (simulated only)'}")
        check("AI availability reported honestly", prov["ai_available"] == bool(real))

        meta = c.get("/api/meta").json()
        check("12 node types", len(meta["node_types"]) == 12, str(len(meta["node_types"])))
        templates = c.get("/api/workflow-templates").json()
        check("6 workflow templates", len(templates) == 6, str(len(templates)))
        samples = {t["key"]: t["sample_input"] for t in templates}

        # 1. Multi-agent template with a human approval (simulated provider only).
        r = c.post(
            f"{api}/workflows/from-template",
            headers=auth,
            json={"template_key": "content_review", "provider": "simulated"},
        )
        check("workflow from template", r.status_code == 201, r.text[:300])
        wf = r.json()["id"]
        r = c.post(
            f"{api}/workflows/{wf}/executions", headers=auth, json={"input": samples["content_review"]}
        )
        check("run started", r.status_code == 201, r.text[:300])
        ex = r.json()["id"]
        data = wait_for(c, f"{api}/executions/{ex}", auth, {"waiting", "completed", "failed", "cancelled"})
        check(
            "run pauses for approval",
            data.get("status") == "waiting",
            f"{data.get('status')} {data.get('error', '')}",
        )
        pending = [a for a in data.get("approvals", []) if a["status"] == "pending"]
        if check("approval request created", len(pending) == 1):
            r = c.post(
                f"{api}/approvals/{pending[0]['id']}/decision",
                headers=auth,
                json={"decision": "approve", "comment": "smoke test"},
            )
            check("approval accepted", r.status_code == 200, r.text[:300])
            data = wait_for(c, f"{api}/executions/{ex}", auth, {"completed", "failed", "cancelled"})
            check(
                "run completes after approval",
                data.get("status") == "completed",
                f"{data.get('status')} {data.get('error', '')}",
            )
            check(
                "multiple agents ran",
                sum(
                    1
                    for n in data.get("nodes", [])
                    if n["node_type"] == "agent" and n["status"] == "completed"
                )
                >= 2,
            )
            check(
                "no paid model used",
                all(n.get("provider") in (None, "simulated") for n in data.get("nodes", [])),
            )
            check(
                "result recorded",
                bool(data.get("output", {}).get("outputs") or data.get("output", {}).get("result")),
            )
            logs = c.get(f"{api}/executions/{ex}/logs", headers=auth).json()["items"]
            check("execution logs written", len(logs) >= 3)

        # 2. Structured extraction template (LLM + parser + condition).
        r = c.post(
            f"{api}/workflows/from-template",
            headers=auth,
            json={"template_key": "data_extraction", "provider": "simulated"},
        )
        wf2 = r.json()["id"]
        ex2 = c.post(
            f"{api}/workflows/{wf2}/executions", headers=auth, json={"input": samples["data_extraction"]}
        ).json()["id"]
        data = wait_for(c, f"{api}/executions/{ex2}", auth, {"completed", "failed", "cancelled", "waiting"})
        check(
            "extraction template completes",
            data.get("status") == "completed",
            f"{data.get('status')} {data.get('error', '')}",
        )

        # 3. SSRF: the cloud metadata address must be refused.
        r = c.post(
            f"{api}/workflows",
            headers=auth,
            json={
                "name": "Smoke SSRF",
                "graph": http_workflow("GET", "http://169.254.169.254/latest/meta-data/"),
            },
        )
        wf3 = r.json()["id"]
        ex3 = c.post(f"{api}/workflows/{wf3}/executions", headers=auth, json={"input": {}}).json()["id"]
        data = wait_for(c, f"{api}/executions/{ex3}", auth, {"completed", "failed", "cancelled", "waiting"})
        check(
            "metadata address blocked (SSRF)",
            data.get("status") == "failed",
            f"{data.get('status')} {data.get('error', '')}",
        )

        # 4. A write request must wait for approval; rejecting it means nothing is sent.
        r = c.post(
            f"{api}/workflows",
            headers=auth,
            json={"name": "Smoke POST", "graph": http_workflow("POST", "https://example.com/")},
        )
        wf4 = r.json()["id"]
        ex4 = c.post(f"{api}/workflows/{wf4}/executions", headers=auth, json={"input": {}}).json()["id"]
        data = wait_for(c, f"{api}/executions/{ex4}", auth, {"completed", "failed", "cancelled", "waiting"})
        check("POST step waits for approval", data.get("status") == "waiting", str(data.get("status")))
        pending = [a for a in data.get("approvals", []) if a["status"] == "pending"]
        if pending:
            c.post(f"{api}/approvals/{pending[0]['id']}/decision", headers=auth, json={"decision": "reject"})
            data = wait_for(c, f"{api}/executions/{ex4}", auth, {"completed", "failed", "cancelled"})
            call = next((n for n in data.get("nodes", []) if n["node_key"] == "call"), {})
            check(
                "rejected request was not sent",
                call.get("status") in ("failed", "skipped", "cancelled"),
                str(call.get("status")),
            )

        # 5. Isolation and authentication.
        with httpx.Client(base_url=base, headers=headers, timeout=60) as other:
            token2 = register(other, f"smoke-{secrets.token_hex(4)}@example.com", password, "Smoke other")
            auth2 = {"Authorization": f"Bearer {token2}"}
            r = other.get(f"{api}/executions/{ex}", headers=auth2)
            check("cross-workspace access blocked", r.status_code in (403, 404), str(r.status_code))
            other.request("DELETE", "/api/auth/me", headers=auth2, json={"password": password})
        check("unauthenticated request rejected", c.get(f"{api}/workflows").status_code == 401)

        # Clean up everything this script created.
        r = c.request("DELETE", api, headers=auth, json={"confirm_name": ws_name, "password": password})
        check("workspace deleted", r.status_code == 204, r.text[:200])
        r = c.request("DELETE", "/api/auth/me", headers=auth, json={"password": password})
        check("account deleted", r.status_code == 204, r.text[:200])

    if check.failures:
        print(f"\n{len(check.failures)} FAILED: " + ", ".join(check.failures))
        return 1
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1].rstrip("/")))
