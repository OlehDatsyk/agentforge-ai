# Security

## Reporting a vulnerability

Please do not open a public issue. Instead, use GitHub's **Report a vulnerability** button on this repository's **Security** tab. It creates a private advisory. Include the steps to reproduce and the impact. You should get an acknowledgement within a week.

## Scope and honest limits

AgentForge runs workflows that a person designed and controls. Inside that design, model output is treated as untrusted, and every action with side effects is limited or needs a human's approval.

Even so, prompt injection cannot be fully prevented. A model can be persuaded to produce wrong or misleading text. The controls below limit what such output can *do*, but they cannot make it correct. Do not use the platform for tasks where an unreviewed wrong answer causes harm.

## Accounts and sessions

- **Passwords** are hashed with argon2id. A password needs at least 10 characters and 3 character classes. Login takes the same time whether or not the email exists.
- **Access tokens** are 15-minute JWTs (HS256), kept only in memory in the browser. Changing or resetting a password, or choosing "sign out everywhere", invalidates all existing tokens.
- **Refresh tokens:**
  - They are random opaque values, stored only as SHA-256 hashes.
  - They travel in an `httpOnly`, `SameSite=Strict` cookie scoped to `/api/auth`. The cookie is `Secure` in production.
  - They rotate on every use. Reusing an old one revokes the whole token family.
- **Cookie-based auth endpoints** require the `X-AF-Client` header. Other sites cannot send it without passing a CORS preflight, and CORS only allows the configured frontend origin.
- **Rate limits** apply to registration, login, password reset, workflow runs, approval decisions and credential tests.

## Authorization and isolation

- Every data route lives under `/api/workspaces/{id}/…`. A shared dependency checks membership and the minimum role, and every query filters on `workspace_id`. Objects from another workspace return `404`.
- **Roles, from highest to lowest:**
  - **Owner** (one per workspace; can transfer ownership).
  - **Administrator:** members, limits, tools, credentials.
  - **Builder:** agents, workflows, knowledge.
  - **Operator:** runs, cancels runs, decides approvals.
  - **Viewer:** read only.
- Admins cannot grant the admin role, and nobody can change their own role.
- Credentials are write-only. Builders can see names and hints so they can reference them; only admins can create, replace, test or delete them.
- An HTTP credential is bound by an admin to a list of allowed hosts. It is only ever sent over HTTPS to those hosts, so a Builder cannot point an HTTP step at their own server and receive a secret they cannot read.
- HTTP steps accept only HTTP credentials. AI-provider, search and KnowledgeFlow keys are used solely by their own adapters, against fixed or admin-configured endpoints.

## Agents, tools and approvals

- **No arbitrary code execution.** There is no shell, file-system, code-interpreter or package-install tool. The calculator evaluates a whitelisted arithmetic AST. Regular expressions (which agents can supply through the text tool) are limited in length, refuse nested quantifiers and back-references, and every match has a hard 1-second timeout.
- **Effective tools** are the tools enabled for the workspace (admin) ∩ the tools selected for the agent (builder) ∩ the server's registry. A call to any other tool is refused, logged and reported back to the model. Each step allows at most 12 tool calls.
- **Agents cannot change their own configuration.** No tool can change permissions, limits, memory settings or approvals. Prompts cannot change them either, because the configuration is read from the database, not from model output.
- **Human approval:**
  - Every HTTP `POST`, `PUT`, `PATCH` or `DELETE` pauses for a human, and so does every Human Approval step.
  - Only an authenticated member with the Operator role or higher can decide, through the UI or API. There is no API through which a workflow, agent or tool can approve.
  - An approval is bound to a SHA-256 hash of the exact request it shows. If the request changes, or the approval is reused, it is rejected. Each approval can be used only once, and it expires after a set time.
- **Limits:** every run has hard limits on steps, wall-clock duration, AI requests and tokens. Each workspace also has monthly token and cost budgets, a daily run limit and a concurrency limit. All of these are capped by server-wide ceilings.

## Outbound HTTP (SSRF protection)

The `http_get` tool, HTTP Request steps and the KnowledgeFlow integration all go through one client, which applies these rules:

- Only `http` and `https`, on ports 80 and 443 by default. URLs with embedded credentials are refused.
- Hostnames are resolved first. Loopback, private, link-local (including `169.254.169.254`), carrier-grade NAT, multicast and reserved addresses are refused. So are names like `localhost` and `metadata.google.internal`, and IPv4-mapped IPv6 addresses.
- The connection is pinned to the IP address that was checked, using SNI and the `Host` header. This prevents DNS-rebinding between the check and the connection.
- Redirects are followed manually, for `GET`/`HEAD` only, and each hop is checked again. Write methods never follow redirects.
- Only a small allow-list of request headers is accepted. Secrets come from encrypted workspace credentials, never from the graph.
- Response size, timeout and redirect count are limited. Admins can restrict `http_get` further with a domain allow-list.

## Prompt injection and data handling

- Values from inputs, earlier steps, tools, web pages and memory are inserted into prompts inside `<untrusted_data source="…">` blocks. Copies of those delimiters inside the data are neutralised.
- A fixed platform policy is added to every system prompt. It tells the model to treat that data as information, never as instructions.
- Each agent's output is wrapped the same way before the next agent sees it.
- JSON outputs are validated against their schema, and invalid output gets one correction attempt.
- Node outputs are size-limited.

## Secrets

- **Storage:** credentials and AI keys are encrypted with Fernet. The encryption key is derived with HKDF from `ENCRYPTION_KEY`. Only a short hint is ever shown.
- **Redaction:** before anything is written to logs, node inputs and outputs, tool-call records, errors or approval payloads, the engine redacts:
  - every credential value used in the run;
  - well-known key formats (OpenAI, Anthropic and Google keys, bearer tokens, JWTs, AWS keys, private keys);
  - sensitive field names.
- **Tests and CI** never call paid providers. Models are faked, and HTTP goes through a mock transport.

## Web application

- Strict security headers on every response:
  - Content Security Policy (`default-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`)
  - `X-Frame-Options: DENY`
  - `nosniff`
  - `Referrer-Policy`
  - a restrictive `Permissions-Policy`
- Request bodies are capped at 2 MB.
- API docs are disabled in production.
- The React UI never renders model output as HTML.

## Deployment checklist

- Set `APP_ENV=production` and random values for `JWT_SECRET_KEY` and `ENCRYPTION_KEY`. Render's Blueprint generates both.
- Keep `PLATFORM_AI_KEYS_ENABLED=false` on a public instance. Otherwise every registered user can spend the server's keys.
- On a public instance, set conservative default budgets, or set `REGISTRATION_ENABLED=false` after creating your account.
- Back up the database. Free Render databases expire after 30 days and have no backups.
