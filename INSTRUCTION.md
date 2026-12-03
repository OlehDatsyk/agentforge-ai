# AgentForge AI: setup and operations

## 1. Run with Docker (recommended)

You need Docker Desktop.

- **Windows:** double-click `Start App.bat`.
- **macOS:** double-click `Start App (Mac).command`. If macOS blocks it, right-click it and choose **Open**.

The script does three things:

1. If `.env` does not exist yet, it creates one with a random `JWT_SECRET_KEY`, `ENCRYPTION_KEY` and `POSTGRES_PASSWORD`.
2. It runs `docker compose up -d --build`. This starts PostgreSQL 17 and the app container, and the app applies database migrations as it starts.
3. It waits for `/api/health/ready` to respond, then opens <http://localhost:8095>.

Register an account and you get your own workspace. To try something quickly, open **Templates** and create a workflow with the *Simulated* provider. Then click **Run** in the builder.

To stop the app, run `docker compose down`. Your data stays in the `pgdata` volume. `docker compose down -v` deletes all data.

Workflows normally run inside the app container. To run the worker as a separate container instead:

```bash
EMBEDDED_WORKER=false docker compose --profile worker up -d
```

## 2. Development setup

You need Python 3.12, Node 22 or newer, and Docker (for PostgreSQL).

```bash
# PostgreSQL on 127.0.0.1:5452 (matches the default DATABASE_URL)
docker run -d --name agentforge-db -p 127.0.0.1:5452:5432 \
  -e POSTGRES_USER=agentforge -e POSTGRES_PASSWORD=agentforge -e POSTGRES_DB=agentforge \
  postgres:17-alpine

# Backend
cd backend
python -m venv .venv
.venv/Scripts/activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:get_app --factory --reload --port 8000

# Frontend (second terminal)
cd frontend
npm ci
npm run dev                       # http://localhost:5173, proxies /api to :8000
```

In `DATABASE_URL`, use `127.0.0.1` rather than `localhost`. On some Windows setups `localhost` resolves to IPv6 first and the connection hangs.

### Checks

```bash
# backend
ruff check . && ruff format --check . && mypy app && pytest -q

# frontend
npm run lint && npm run typecheck && npm test && npm run build

# live end-to-end check against a running instance (simulated provider only; cleans up after itself)
python backend/scripts/smoke_test.py http://localhost:8095
```

The backend tests need the PostgreSQL container. They create and reset a separate `agentforge_test` database; set `TEST_DATABASE_URL` to use a different one. Tests never call real AI providers. Every model is replaced by a scripted fake, and HTTP tools use a mock transport with a fake DNS resolver.

## 3. Configuration

All settings are environment variables. `.env.example` lists every one with a comment, and empty values are ignored. These are the ones that matter most:

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | Set to `production` for deployments. Production requires a strong `JWT_SECRET_KEY`, uses Secure cookies and hides the API docs. |
| `JWT_SECRET_KEY` | Signs access tokens. Use a random value of at least 32 characters. |
| `ENCRYPTION_KEY` | Encrypts stored credentials. If you change it, every saved key becomes unreadable and must be entered again. |
| `DATABASE_URL` | PostgreSQL 14 or newer. `postgres://` URLs are accepted. |
| `EMBEDDED_WORKER` | `true` runs workflows inside the web process. `false` means you run `python -m app.worker` separately. |
| `MAX_*_CEILING`, `MAX_NODE_RETRIES`, `MAX_NODES_PER_WORKFLOW` | Hard limits for the whole platform. Workspace and workflow settings can only be lower. |
| `DEFAULT_MONTHLY_*`, `DEFAULT_DAILY_EXECUTION_LIMIT` | Starting budgets for new workspaces. Admins can change them in the app. |
| `PLATFORM_AI_KEYS_ENABLED` | When `true`, the server's `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` are shared with every workspace. The default is `false`. |
| `SIMULATED_PROVIDER_ENABLED` | Enables the free, deterministic placeholder provider. It is labelled everywhere it appears. |
| `HTTP_TOOL_*` | Timeout, response-size limit, redirect limit and allowed ports for the HTTP tool and HTTP Request steps. |
| `SMTP_*` | Needed to send password-reset emails. Without SMTP, reset links are printed to the console in development and never sent in production. |

### AI providers

AI providers are optional. An admin adds keys under **AI providers** in the app. Keys are stored encrypted, and only a short hint is ever shown.

- **Test** checks a key against the provider's free model-list endpoint. No tokens are generated.
- Agents and LLM steps use any model whose name matches the provider's pattern. The UI suggests current models.
- **Costs:** real model calls are billed by the provider. The usage page shows *estimates* based on list prices. Set workspace budgets under **Workspace → Limits**.

## 4. Deploy to Render (free)

The free Blueprint in `render.yaml` creates two resources:

- **`agentforge-ai`:** a Docker web service on the free plan. It builds the UI, applies migrations on start, serves the API and the web app, and runs the workflow worker in-process (`EMBEDDED_WORKER=true`).
- **`agentforge-db`:** a free Render PostgreSQL 17 database. `ipAllowList: []` blocks access from outside Render.

Render also generates a random `JWT_SECRET_KEY` and `ENCRYPTION_KEY`. `FRONTEND_URL` and `BACKEND_URL` are derived from Render's `RENDER_EXTERNAL_URL`.

There is no separate frontend service, background worker or Redis. Render's free plan offers web services and one database, but no background workers. The job queue lives in PostgreSQL, so it needs nothing else and survives restarts and sleep.

Steps:

1. Push the repository to GitHub.
2. Open <https://dashboard.render.com> and choose **New → Blueprint**. Connect the repository and click **Apply**. Leave the optional AI key and SMTP fields empty.
3. The first build takes about 5–10 minutes.
4. Open `https://<service>.onrender.com/api/health/ready`. It should show `"status": "ok"`, a migration version and `"worker": {"alive": 1}`.
5. Optionally, run the end-to-end smoke test. It uses synthetic data and the simulated provider, makes no paid calls, and deletes what it creates:
   ```bash
   cd backend && python scripts/smoke_test.py https://<service>.onrender.com
   ```

Without AI keys the app is fully usable with the simulated provider. Every page that runs AI says that AI execution is not configured. To use real models, an admin adds a key under **AI providers**. The provider bills that usage.

### Free-tier limits

- **Sleep:** the web service sleeps after 15 minutes without traffic, and the first request after that takes about a minute. While it sleeps, nothing runs: queued runs and approval expiries wait until the next request wakes it.
- **Memory and CPU:** 512 MB RAM and a shared CPU. Long multi-agent runs are limited mostly by provider latency.
- **Database lifetime:** the free Render PostgreSQL **expires 30 days after creation**. There is a 14-day grace period to upgrade, then the database is deleted. It is capped at 1 GB and has no backups.

### Keeping data longer than 30 days, still free

Use an external PostgreSQL, such as the free tier of Neon or Supabase. Do the same if your Render account already has its one free database: a second one fails with "cannot have more than one active free tier database".

`render-external-db.yaml` is the same free web service without a Render database:

1. Create the database and copy its connection string. On Neon (free plan, no card), create a project and copy the string from **Connect**. Keep `sslmode=require` if the URL includes it.
2. In Render, choose **New → Blueprint**, select the repository, and set **Blueprint Path** to `render-external-db.yaml`.
3. Paste the connection string into the `DATABASE_URL` field (Render stores it as a secret). Click **Deploy Blueprint**.

### Upgrading later (paid)

These are not needed for the free deployment; they are listed so you know what costs money.

- **Paid Render PostgreSQL:** no expiry, and backups are included. Change `plan` in the database block.
- **Starter web service:** the service no longer sleeps.
- **Separate worker:** add a background-worker service from the same image with `dockerCommand: /app/start.sh worker`, and set `EMBEDDED_WORKER=false` on the web service. Render charges for background workers.

## 5. Operations

- **Health:**
  - `/api/health` is liveness only; Render uses it as its health check.
  - `/api/health/ready` checks the database, the migration version, the worker heartbeat and queue sizes, and which AI providers the platform has.
- **Migrations:** `alembic upgrade head`. The container runs this on start; set `SKIP_MIGRATIONS=true` to skip it.
- **Backups:** back up PostgreSQL. All state lives there, including the job queue, logs, memory and encrypted credentials. Free Render databases have no backups.
- **Stuck runs:** a run whose worker died is picked up again after `JOB_VISIBILITY_TIMEOUT_SECONDS`. Steps that already finished are not repeated. Operators can cancel any run from its page.
- **Rotating keys:** rotating `JWT_SECRET_KEY` signs everyone out. Rotating `ENCRYPTION_KEY` makes stored credentials unreadable, so they must be entered again.
- **Audit log:** admins can open **Workspace → Audit log**. It records role changes, credential and tool changes, workflow versions, runs, cancellations and approval decisions.

## 6. Troubleshooting

| Symptom | Fix |
| --- | --- |
| Runs stay *Queued* | Check that `/api/health/ready` shows `worker.alive ≥ 1`. On Render's free plan the service may have been asleep; the run continues after it wakes. |
| *AI provider 'OpenAI' is not configured for this workspace* | The agent uses a provider that has no key. Add one under **AI providers**, or switch the agent to *Simulated*. |
| *The workspace's monthly AI token limit has been reached* | An admin can raise the limit under **Workspace → Limits**. Otherwise wait for the next month. |
| HTTP step fails with *…resolves to a private or reserved address; request blocked* | The URL resolves to a private, loopback, link-local or metadata address. These addresses are always refused, by design. |
| A POST/PUT/PATCH/DELETE step is *Waiting for human* | Write requests always need approval. Decide on it under **Approvals**. |
| Signed out after a few minutes | The refresh cookie was blocked. Over plain `http://` on a host other than localhost, set `COOKIE_SECURE=false`, or serve the app over HTTPS. |
