# Project review: AgentForge AI 1.0.0

Review date: 2026-12-03. This document records what was built, how it was verified, what the security, workflow and AI audit found and fixed, and the limitations that remain.

## Summary

AgentForge AI is a working multi-agent workflow builder. It runs workflows that a person designed, with fixed tools, hard limits and human approval in front of high-impact actions.

It is **not** a system that can safely perform arbitrary autonomous tasks. Model output can be wrong, and prompt injection is mitigated, not eliminated. The platform limits what a misled agent can *do*. It cannot make the agent's text correct.

## Verification

All results below come from runs during this review.

| Check | Result |
| --- | --- |
| Backend tests (`pytest`), AI fully mocked, HTTP mocked | **111 passed** |
| Backend lint and format (`ruff check`, `ruff format --check`) | clean |
| Backend types (`mypy app`) | clean (42 files) |
| Migrations: upgrade → downgrade to base → upgrade, then `alembic check` | clean, no drift |
| Frontend lint (`eslint`), types (`tsc -b`) | clean |
| Frontend unit tests (`vitest`) | **13 passed** |
| Frontend production build (`vite build`) | succeeds; the builder canvas is a lazy chunk |
| `pip-audit` (runtime and dev dependencies) | no known vulnerabilities |
| `npm audit` (all and runtime) | 0 vulnerabilities |
| Docker image build | succeeds, 327 MB |
| Live smoke test against the production Docker image (`scripts/smoke_test.py`) | **all 32 checks passed**, with the embedded worker and again with a separate worker container |
| Manual UI check (built-in browser, 1440×900) | builder, run detail, dashboard, usage, AI providers, tools, memory and approvals render with no console errors (one expected 401 from the session probe before sign-in) |

The live smoke test covers:

- health, migration and worker heartbeat;
- security headers, SPA deep links, and API docs hidden in production;
- registration and refresh-cookie rotation;
- honest AI-availability reporting;
- a multi-agent template that pauses for approval and completes after it;
- a structured-extraction template;
- SSRF blocking of `169.254.169.254`;
- a POST step that waits for approval and is not sent after rejection;
- cross-workspace isolation and unauthenticated access;
- clean-up of everything it created.

**No paid AI calls were made** in tests, CI or verification. Every run used the simulated provider or a scripted fake model. The OpenAI, Anthropic and Gemini adapters are verified against mocked HTTP transports only. They have not been exercised against the live provider APIs in this review.

## Audit findings fixed

| # | Area | Finding | Severity | Fix |
| --- | --- | --- | --- | --- |
| 1 | Secrets / RBAC | A Builder could attach an admin-managed HTTP credential to a GET step pointing at their own server. GET needs no approval, so the secret would be sent to them. | High | HTTP credentials must now be bound by an admin to allowed hosts, and are sent only over HTTPS to those hosts. The check runs before any network call. A new migration adds the column. Tests cover it. |
| 2 | Secrets | HTTP steps accepted *any* credential kind, so an OpenAI, Anthropic or Gemini key could be sent as a bearer token to any host. | High | HTTP steps accept only `http_bearer` and `http_header` credentials, enforced at save-time validation and at run time. |
| 3 | Availability | Regular expressions supplied by agents through the text tool or by conditions ran on Python's `re`, which cannot be interrupted. `(a\|aa)*$` passed the static check and could block a worker thread. | Medium | Matching now uses the `regex` engine with a hard 1-second timeout per match. The static checks remain. A test covers it. |
| 4 | Approvals | An approved write request could follow a 30x redirect, and 301–303 were converted to GET. Both could send an approved payload somewhere the approver did not see. | Medium | Write methods never follow redirects. Only GET/HEAD follow them, with every hop checked again. |
| 5 | Limits | The per-step timeout was validated but not enforced for AI steps. | Medium | Agent and LLM steps now honour `timeout_seconds`, capped by the agent's own limit and the run deadline. |
| 6 | Prompt injection | `strip_html` kept the content of `<script>` and `<style>` blocks, which handed hidden page text to agents. | Low | Script and style blocks are removed. |
| 7 | Engine | First attempt of a step crashed (`attempts` was `None` before flush). Oversized outputs left the step in *running*. | Bug | Fixed. Retry and attempt counting is covered by tests; the oversized-output path was fixed by code review and has no dedicated test. |
| 8 | Templates | Two example workflows failed under the simulated provider: the schema was not filled, and a condition compared text with a number. | Bug | The simulated provider is now schema-aware. The feedback template has a dedicated scoring step. All six templates are tested end to end. |
| 9 | API | Agent usage counts raised a PostgreSQL grouping error. The limits update required every field. The approvals list returned a bare array. | Bug | Fixed and tested. |
| 10 | UX | One template's steps overlapped on the canvas, and the builder canvas was cramped below 1280 px. | Low | Template layout spacing fixed; responsive column widths. |

## Security controls in place (verified by tests)

- **Isolation and roles:**
  - Workspace isolation on every route; other workspaces' objects return 404.
  - Five roles. Viewers cannot run workflows, Operators cannot edit them, Builders cannot manage credentials or tools, and nobody can change their own role.
- **Tools and limits:**
  - Effective tools = workspace-enabled ∩ agent-selected ∩ registry. Other tool calls are refused and logged. At most 12 tool calls per step.
  - Hard limits on steps, duration, AI requests, tokens, monthly token and cost budgets, daily runs and concurrent runs. All are capped by server ceilings.
- **Approvals:**
  - Write HTTP methods and approval steps always pause.
  - Approvals are single-use, bound to a payload hash, expire, and can be decided only by Operators or above. There is no approval path for agents.
- **Outbound HTTP:** SSRF protection with DNS-pinned connections, private, metadata and IPv4-mapped address blocking, per-hop redirect checks, a header allow-list, size and time limits, and credentials dropped on cross-host redirects.
- **Untrusted data:** all inserted values are wrapped as `<untrusted_data>`, forged delimiters are neutralised, and a platform policy is added to every system prompt.
- **Secrets:**
  - Encrypted at rest (Fernet with an HKDF-derived key) and never returned.
  - Redacted from logs, step input and output, tool records, errors and approvals, both by exact value and by known key formats.
- **Accounts and the web app:**
  - argon2id passwords, 15-minute access tokens, and rotating refresh tokens with reuse detection.
  - A CSRF header and rate limits.
  - CSP, `X-Frame-Options`, `nosniff`, and a 2 MB request body cap.

## Deployment

The free Render Blueprint (`render.yaml`) runs one Docker web service. It serves the API, the web UI and the embedded worker, backed by one free PostgreSQL database. No Redis is needed because the job queue is in PostgreSQL. `render-external-db.yaml` is the variant for accounts whose free Render database is already used, or for data that should last more than 30 days (Neon or Supabase).

The app starts without AI keys and says clearly that AI execution is not configured. Workflows still run on the labelled simulated provider.

## Known limitations

- **Prompt injection** is mitigated, not solved. A model can still follow injected text when writing its *answer*. It cannot gain tools, skip approvals or exceed limits, but its text can be wrong or misleading. Review outputs before acting on them.
- **Live AI providers were not called** during this review, by design. Adapter behaviour against real APIs (rate limits, new model names, response-format changes) should be checked with a small, budget-limited run once keys are added.
- **Costs are estimates** from a static price table and the token counts providers report. Prices change. Provider billing is the source of truth.
- **Model names** are validated against per-provider patterns. Brand-new model families may need a catalog update.
- **Knowledge search** is lexical (term-based ranking over up to the newest 2,000 records), not semantic. KnowledgeFlow AI can be connected for retrieval-augmented search.
- **Web search** needs a Brave or Tavily key.
- **Regex safety:** a slow pattern can still use up to 1 second of CPU per match before it is stopped.
- **Free-tier hosting:**
  - The service sleeps after 15 minutes. Queued runs and approval expiries wait until it wakes.
  - The free database expires after 30 days and has no backups.
  - The worker shares 512 MB and a shared CPU with the web server.
- **Not load-tested.** The default is two worker threads per process. Scale by adding worker processes or containers.
- **No SSO or MFA.** Password reset needs SMTP.
- **Agent outputs are not sandboxed code.** There is intentionally no code-execution tool. Workflows that need computation beyond the calculator, parser and text tools must call an external service through an approved HTTP step.
