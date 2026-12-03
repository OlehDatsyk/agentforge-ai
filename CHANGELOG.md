# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-03

### Added

- Workspaces with five roles (Owner, Administrator, Builder, Operator, Viewer), JWT access tokens with rotating refresh cookies, password reset and an audit log.
- Agent builder with versioned configurations: instructions, provider and model, limits, tools, memory mode and JSON-schema output. Includes 8 agent templates.
- Visual workflow builder (React Flow) with 12 step types, live server-side validation, immutable versions, version restore and per-workflow run limits.
- Execution engine:
  - topological ordering and cycle detection;
  - condition and approval branches;
  - retries with backoff and per-step timeouts;
  - cancellation, and pause and resume for human input and approvals;
  - step, duration, AI-request and token limits;
  - monthly token and cost budgets, plus daily and concurrent run limits.
- Durable PostgreSQL job queue and an embedded or standalone worker, with heartbeats and recovery after restarts.
- Provider-independent model layer for OpenAI, Anthropic and Gemini, plus a clearly labelled, schema-aware simulated provider for use without keys.
- Tool registry (HTTP GET, web search, knowledge search, text tools, data parser, date/time, calculator) with per-workspace permissions and encrypted credentials.
- SSRF-protected HTTP client: IP pinning, per-hop redirect checks, a header allow-list and size limits.
- Human approvals bound to a payload hash and usable only once. Every write HTTP method requires one.
- Opt-in memory (conversation, run, workspace knowledge) with retention limits and a management page.
- Monitoring:
  - a live run graph;
  - step input and output, tool calls and retry history;
  - streamed logs;
  - a dashboard and usage analytics built from recorded data only.
- Six example workflows: research report, document summary, feedback analysis, content review, data extraction and business analysis.
- HTTP credentials bound to admin-approved hosts and sent only over HTTPS; regular expressions run with a hard per-match timeout.
- 111 backend tests with mocked AI, frontend unit tests, and a live smoke-test script that makes no paid calls.
- Docker image, Docker Compose, a free-tier Render Blueprint (plus a variant for an external database), GitHub Actions CI with read-only permissions, and one-click start scripts for Windows and macOS.
