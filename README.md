# AgentForge AI

A visual builder for multi-agent AI workflows. You design agents, connect them on a canvas with model calls, data steps, HTTP requests and human checkpoints, and run the result on a controlled engine. The engine enforces limits, keeps secrets out of logs, and stops for a person before anything high-impact happens.

[![CI](https://github.com/OlehDatsyk/agentforge-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/OlehDatsyk/agentforge-ai/actions/workflows/ci.yml)

**Stack:** FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · PostgreSQL · React 19 · TypeScript · Vite · Tailwind CSS v4 · Radix UI (shadcn-style components) · Lucide icons · React Flow (`@xyflow/react`).

## What it is — and what it is not

AgentForge runs **workflows you designed**: a fixed graph of steps with fixed tools, limits and approval points. Agents inside a step can choose which of their permitted tools to call, but they cannot add tools, change limits, skip steps or approve their own actions.

It is **not** an autonomous agent that can safely be given open-ended goals. Model output can be wrong, and prompt injection can be mitigated but not eliminated. Review results before you rely on them, and keep human approval in front of anything that sends, publishes or changes data.

## Features

- **Workspaces and roles.** Owner, Administrator, Builder, Operator and Viewer. Every API route is scoped to a workspace and checks the caller's role.
- **Agents.** Instructions, provider and model, temperature, output tokens, max execution time and iterations, tools, memory mode, and text or JSON-schema output. Every edit is a new version. There are 8 templates: researcher, data analyst, writer, code reviewer, support agent, planner, summariser and quality reviewer.
- **Visual workflow builder.** Drag and drop, live server-side validation, per-step settings and immutable versions. Twelve step types, each with a real executor:
  - Start, End, AI Agent, LLM Call
  - User Input, Human Approval
  - Text Transform, Data Parser, Conditional Branch
  - HTTP Request, Knowledge Base Search, Output
- **Execution engine.**
  - Validation, cycle detection and topological ordering.
  - Branch skipping, retries with backoff, and per-step timeouts.
  - Cancellation, and pause and resume for human steps.
  - Run limits: steps, duration, AI requests and tokens.
  - Workspace budgets: monthly tokens and cost, and runs per day.
  - Work runs on a durable PostgreSQL job queue, so it survives restarts.
- **Multi-agent orchestration.** Agents pass results to each other through the graph, with each value wrapped and labelled as untrusted data.
- **Tool registry.** Seven tools:
  - HTTP GET (SSRF-protected)
  - web search (Brave or Tavily)
  - knowledge search
  - text tools, data parser, date/time, calculator (safe AST)

  An agent only gets the tools that are enabled for the workspace **and** selected for that agent. There is no shell, file-system or code-execution tool.
- **Human approvals.** Write HTTP methods always require approval. The approval page shows the exact request, and each approval is single-use and bound to that request.
- **Memory.** Per-agent opt-in: conversation, single run, or read-only workspace knowledge, with retention limits.
- **Monitoring.** A live run graph, each step's input and output, tool calls, retry history and streamed logs. Usage analytics are built only from recorded data. Costs are marked as estimates.
- **Works without AI keys.** A clearly labelled *simulated* provider returns deterministic placeholder output so you can try every workflow for free. Add OpenAI, Anthropic or Gemini keys per workspace (encrypted at rest) when you want real models.
- **Six example workflows:**
  - multi-agent research report
  - document summary
  - customer-feedback analysis with approval
  - content review and approval
  - structured data extraction
  - business analysis

## Quick start

**Easiest (Docker Desktop required):** double-click **`Start App.bat`** (Windows) or **`Start App (Mac).command`** (macOS). The script creates a `.env` with random secrets, starts PostgreSQL and the app, and opens <http://localhost:8095>.

**Manual (Docker):**

```bash
cp .env.example .env          # then set JWT_SECRET_KEY and ENCRYPTION_KEY to random values
docker compose up --build     # http://localhost:8095
```

**Development setup** (hot reload, separate API and UI): see [INSTRUCTION.md](INSTRUCTION.md).

## Deploy to Render for free

`render.yaml` is a free-tier Blueprint: one Docker web service (API, web UI and embedded workflow worker) plus one free Render PostgreSQL database. Redis is not needed.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/OlehDatsyk/agentforge-ai)

1. Click the button above, or in Render choose **New → Blueprint** and select this repository.
2. Click **Apply** and wait for the deploy (about 5–10 minutes the first time).
3. Open `https://<service>.onrender.com/api/health/ready` and confirm `"status": "ok"`. Then register.

Free-tier caveats:

- The service sleeps after 15 minutes idle, and the next request takes about a minute. Queued runs continue when it wakes.
- The free database **expires after 30 days** and is limited to 1 GB.
- A Render account can have only one free database. If yours is already used, use `render-external-db.yaml` with a free Neon or Supabase database.

Details are in [INSTRUCTION.md](INSTRUCTION.md#deploy-to-render-free).

## Costs

Running the app costs nothing locally or on Render's free tier. Real model calls are billed by the provider you configure (OpenAI, Anthropic or Gemini). Web search providers (Brave, Tavily) may also charge. Costs shown in the app are **estimates** from list prices and the token counts providers report, not billing data. Workspace admins can set monthly token and cost limits and a daily run limit. Runs stop making AI requests once a limit is reached.

## Project layout

```
backend/   FastAPI app (app/), engine (app/engine), tools (app/tools), Alembic migrations, tests, scripts
frontend/  React + Vite single-page app (src/pages, src/components/builder for the canvas)
docker/    container entrypoint
render.yaml, render-external-db.yaml, docker-compose.yml, Dockerfile
```

## Quality checks

```bash
cd backend  && ruff check . && ruff format --check . && mypy app && pytest -q   # 111 tests, AI fully mocked
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
python backend/scripts/smoke_test.py http://localhost:8095                      # live end-to-end check, no paid calls
```

CI runs the same checks, plus a migration round trip, `pip-audit`, `npm audit` and a Docker build.

## Documentation

- [INSTRUCTION.md](INSTRUCTION.md): setup, configuration, deployment and operations
- [SECURITY.md](SECURITY.md): security model and how to report a vulnerability
- [PROJECT_REVIEW.md](PROJECT_REVIEW.md): audit results, verified behaviour and known limitations
- [CHANGELOG.md](CHANGELOG.md)

## License

[MIT](LICENSE)
