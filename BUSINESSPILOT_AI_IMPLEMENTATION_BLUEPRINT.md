# BusinessPilot AI — Implementation Blueprint

**Document purpose:** Engineering handoff for an AI coding agent.  
**Project type:** Multi-tenant B2B sales, marketing and business-automation SaaS.  
**Initial tenant:** Owner's wholesale packaged-drinking-water business in India.  
**Hosting target:** One small Ubuntu VPS using Docker Compose.  
**Document status:** Architecture and implementation specification; nothing in this document means the application has already been deployed.

---

## 0. Locked product decisions

These are product requirements. Do not change them without an explicit product-owner decision.

| Decision | Selected approach |
|---|---|
| Business model | Start with the owner's business; design for multiple customer businesses (multi-tenant SaaS) |
| Hosting | VPS, Ubuntu 24.04 LTS, Docker Compose |
| Initial infrastructure budget | Minimal; prefer self-hosted open-source components and usage-based external APIs |
| Initial region | India-wide lead discovery; each tenant configures its serviceable territories |
| Automation | Maximum practical automation with tenant permissions, consent controls, approvals, spend limits and audit logs |
| External AI connectivity | Remote MCP server **and** REST API with user-generated API keys |
| MCP transport | Streamable HTTP at `https://mcp.<domain>/mcp` |
| MCP auth | OAuth 2.1 Authorization Code + PKCE preferred; scoped bearer API-key compatibility as an optional fallback for clients that support custom Authorization headers |
| Social platforms in MVP | Instagram Professional accounts and Facebook Pages |
| Social content workflow | AI generates content; a human must approve it; only then may it be scheduled/published |
| Comment strategy | Auto-reply to supported comments on the tenant's own managed posts; prepare suggested replies for other eligible contexts and require approval. Never mass-comment or spam unrelated accounts |
| Social account ownership | Each tenant connects and authorises its own Meta assets |
| AI model | Provider-agnostic adapter; no AI vendor is the source of truth for business data |
| Workflow architecture | FastAPI modular monolith + Celery workers + Redis; do not start with Kubernetes or microservices |

## 1. Product requirements and non-goals

### 1.1 Product modules

1. **Workspace and identity:** tenant registration, users, roles, business profiles, API credentials and connected accounts.
2. **CRM:** products, pricing, companies, contacts, customers, leads, activities and sales pipeline.
3. **Lead acquisition:** CSV import, first-party enquiry forms, official marketplace integrations (e.g. IndiaMART only when authorised), deduplication and source provenance.
4. **AI sales assistant:** lead qualification, message drafting, enquiry classification, approved FAQ responses and quotation preparation.
5. **Communication:** WhatsApp Cloud API and email integrations. Enforce channel consent and platform policies.
6. **Calendar:** Google Calendar connection, availability checks, confirmed events and reminders.
7. **Social Growth Agent:** content calendar, product posts, Reel/video generation, human approval, scheduled publishing, comment ingestion and response rules for Instagram/Facebook.
8. **Developer platform:** REST API, OpenAPI schema, MCP server, OAuth client access, personal API keys, scopes and usage/audit logs.
9. **SaaS operations:** tenant usage limits, billing hooks, support/admin controls and system health.

### 1.2 Do not build in MVP

- Kubernetes, service mesh or multiple independently deployed microservices.
- A self-hosted large language model on the small VPS.
- An unrestricted autonomous browser or web-scraping agent.
- Unofficial WhatsApp Web automation.
- Automated mass commenting, unsolicited messaging or spam.
- A customer-facing n8n workflow editor. n8n licensing is not assumed to permit resale of customer-configurable automation; keep the product's workflow logic in owned Python services unless a commercial licence is reviewed.
- A separate PostgreSQL database for every tenant. Use tenant-scoped rows and PostgreSQL RLS first.

## 2. System architecture

```mermaid
flowchart TB
    OWNER[Business Owner / Tenant Users]
    AI_CLIENTS[External MCP Hosts and API Clients]
    WEB[Next.js Web App]
    EDGE[Caddy HTTPS Reverse Proxy]
    API[FastAPI Modular Backend]
    MCP[Remote MCP Server]
    AUTH[OAuth 2.1 / API Key Verification]
    PG[(PostgreSQL)]
    REDIS[(Redis)]
    WORKER[Celery Workers]
    BEAT[Celery Beat]
    AI[LLM Provider Adapter]
    MEDIA[Media Worker: FFmpeg]
    STORE[S3-Compatible Object Storage]
    META[Meta Instagram / Facebook APIs]
    GOOGLE[Google Calendar / Gmail APIs]
    WHATSAPP[WhatsApp Cloud API]
    SOURCES[Authorised Lead Sources]

    OWNER --> EDGE
    AI_CLIENTS --> EDGE
    EDGE --> WEB
    EDGE --> API
    EDGE --> MCP
    API --> AUTH
    MCP --> AUTH
    API --> PG
    API --> REDIS
    BEAT --> REDIS
    REDIS --> WORKER
    WORKER --> PG
    WORKER --> AI
    WORKER --> MEDIA
    MEDIA --> STORE
    WORKER --> META
    WORKER --> GOOGLE
    WORKER --> WHATSAPP
    SOURCES --> API
    META --> API
    WHATSAPP --> API
```

### 2.1 Runtime services

| Service | Responsibility | Deployment |
|---|---|---|
| `web` | Next.js dashboard | Docker container |
| `api` | FastAPI REST API, business rules, OAuth endpoints, webhooks | Docker container |
| `mcp` | MCP Streamable HTTP resource server; calls the same application service layer as REST | Separate process/container from `api` |
| `worker` | Celery background jobs: leads, AI, publishing, comments, calendar and messaging | Docker container |
| `scheduler` | One Celery Beat process | Docker container; exactly one active replica |
| `postgres` | System of record | Docker volume; no public port |
| `redis` | Celery broker/cache | Docker volume; no public port |
| `caddy` | TLS termination and reverse proxy | Docker container; public ports 80/443 |
| `uptime-kuma` | Optional health monitoring | Optional/private access only |
| `backup` | Daily encrypted off-server database backup | Scheduled container or host timer |

**Deployment decision:** `api` and `mcp` use the same backend image and shared Python service package, but run as separate processes. This keeps MCP session/transport lifecycle independent while preventing duplicated business logic.

### 2.2 Domain layout

Replace `example.in` with the registered domain.

| Host | Purpose |
|---|---|
| `app.example.in` | User dashboard |
| `api.example.in` | REST API, OpenAPI, OAuth and webhooks |
| `mcp.example.in` | MCP Streamable HTTP endpoint |
| `status.example.in` | Optional status page; protect it or keep private |

### 2.3 Multi-tenancy rules

- Every tenant-owned database row MUST have a non-null `tenant_id` (except global reference tables).
- Tenant ID MUST be derived from the authenticated identity/membership, never trusted from a request body or MCP argument.
- Every request and worker task must establish tenant context before querying tenant data.
- Apply PostgreSQL Row-Level Security (RLS) on all tenant-owned tables. Use `SET LOCAL app.tenant_id = '<uuid>'` inside each transaction.
- Application database role must not be a superuser and must not have `BYPASSRLS`.
- Use `FORCE ROW LEVEL SECURITY` for tenant-owned tables.
- A super-admin must use a separate, explicitly audited cross-tenant service path; do not bypass tenant filters by default.
- Add automated cross-tenant isolation tests for REST, MCP and background tasks.

## 3. Exact technology baseline

Use current security-patched releases compatible with these major lines; generate and commit lockfiles. Do not use floating `latest` tags in production.

| Area | Technology / baseline |
|---|---|
| OS | Ubuntu Server 24.04 LTS |
| Containers | Docker Engine + Docker Compose v2 |
| Frontend | Next.js + TypeScript, Node.js 22 LTS |
| Backend | Python 3.12 + FastAPI + Uvicorn |
| API validation | Pydantic v2 |
| ORM | SQLAlchemy 2.x async |
| Migrations | Alembic |
| Database | PostgreSQL 16 (or a newer supported major only after testing/migration review) |
| Queue/cache | Redis 7 + Celery 5.x |
| AI | Provider adapter using provider SDKs or an OpenAI-compatible HTTP interface |
| MCP | Official MCP Python SDK v2 (`mcp[cli]`, lock exact tested version), Streamable HTTP |
| HTTP client | `httpx` |
| Media | FFmpeg in a dedicated worker image/process |
| Reverse proxy | Caddy 2 |
| Monitoring | Uptime Kuma or equivalent; private access |
| Object storage | S3-compatible bucket (Cloudflare R2, AWS S3, or another compatible service); local storage only for development |
| Secrets | Environment/secrets injection; encrypted integration tokens at rest |

### 3.1 Suggested backend dependencies

Put exact tested versions in `backend/requirements.txt` or, preferably, use `pyproject.toml` + `uv.lock`.

```text
fastapi
uvicorn[standard]
pydantic>=2
pydantic-settings
sqlalchemy[asyncio]>=2
asyncpg
alembic
redis
celery[redis]
mcp[cli]>=2,<3
httpx
authlib
cryptography
argon2-cffi
email-validator
python-multipart
orjson
structlog
sentry-sdk[fastapi]
```

The MCP Python SDK v2 is the current documented stable line at the time this blueprint was prepared. Pin an exact release in the lockfile after running MCP Inspector and compatibility tests. Python 3.11+ is required; this project uses Python 3.12.

## 4. Backend code layout

```text
businesspilot/
├── frontend/
│   ├── app/
│   ├── components/
│   ├── features/
│   │   ├── crm/
│   │   ├── leads/
│   │   ├── social/
│   │   ├── developer/
│   │   └── calendar/
│   ├── lib/
│   └── Dockerfile
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── db/
│   │   │   ├── session.py
│   │   │   ├── tenant_context.py
│   │   │   └── models/
│   │   ├── auth/
│   │   ├── tenants/
│   │   ├── crm/
│   │   ├── leads/
│   │   ├── ai/
│   │   │   ├── providers/
│   │   │   ├── prompts/
│   │   │   └── orchestrator.py
│   │   ├── policy/
│   │   ├── integrations/
│   │   │   ├── meta/
│   │   │   ├── whatsapp/
│   │   │   ├── google/
│   │   │   └── lead_sources/
│   │   ├── social/
│   │   │   ├── service.py
│   │   │   ├── approval.py
│   │   │   ├── publishing.py
│   │   │   ├── comments.py
│   │   │   └── providers/
│   │   │       ├── instagram.py
│   │   │       └── facebook.py
│   │   ├── mcp/
│   │   │   ├── server.py
│   │   │   ├── auth.py
│   │   │   ├── tools/
│   │   │   ├── resources/
│   │   │   └── prompts/
│   │   ├── developer/
│   │   ├── webhooks/
│   │   ├── analytics/
│   │   └── worker/
│   │       ├── celery_app.py
│   │       └── tasks/
│   ├── alembic/
│   │   └── versions/
│   ├── scripts/
│   ├── tests/
│   ├── Dockerfile
│   └── pyproject.toml
├── infrastructure/
│   ├── compose.yaml
│   ├── Caddyfile
│   └── postgres-init/
│       └── 01-create-app-role.sql
├── .env.example
├── .gitignore
└── README.md
```

Keep domain/business logic in service modules. REST route handlers and MCP tool handlers must call the same services. Neither REST nor MCP handlers should directly implement complex SQL or provider-specific API calls.

## 5. Environment variables

Create `.env.example` with placeholders only. Never commit `.env`, tokens, private keys or production secrets.

```dotenv
# ---------- App / domains ----------
APP_ENV=production
APP_NAME=BusinessPilot AI
APP_VERSION=0.1.0
TZ=Asia/Kolkata
LOG_LEVEL=INFO
BASE_DOMAIN=example.in
APP_DOMAIN=app.example.in
API_DOMAIN=api.example.in
MCP_DOMAIN=mcp.example.in
APP_PUBLIC_URL=https://app.example.in
API_PUBLIC_URL=https://api.example.in
MCP_PUBLIC_URL=https://mcp.example.in/mcp
CORS_ALLOWED_ORIGINS=https://app.example.in

# ---------- Bootstrap PostgreSQL superuser (container initialization only) ----------
POSTGRES_DB=businesspilot
POSTGRES_USER=bp_bootstrap
POSTGRES_PASSWORD=REPLACE_WITH_LONG_RANDOM_SECRET
APP_DB_USER=businesspilot_app
APP_DB_PASSWORD=REPLACE_WITH_DIFFERENT_LONG_RANDOM_SECRET
DATABASE_URL=postgresql+asyncpg://businesspilot_app:REPLACE_WITH_DIFFERENT_LONG_RANDOM_SECRET@postgres:5432/businesspilot
ALEMBIC_DATABASE_URL=postgresql+psycopg://businesspilot_app:REPLACE_WITH_DIFFERENT_LONG_RANDOM_SECRET@postgres:5432/businesspilot

# ---------- Redis / Celery ----------
REDIS_PASSWORD=REPLACE_WITH_LONG_RANDOM_SECRET
REDIS_URL=redis://:REPLACE_WITH_LONG_RANDOM_SECRET@redis:6379/2
CELERY_BROKER_URL=redis://:REPLACE_WITH_LONG_RANDOM_SECRET@redis:6379/0
CELERY_RESULT_BACKEND=redis://:REPLACE_WITH_LONG_RANDOM_SECRET@redis:6379/1
CELERY_TASK_ALWAYS_EAGER=false
CELERY_WORKER_CONCURRENCY=2

# ---------- Application security ----------
APP_SECRET_KEY=REPLACE_WITH_32_BYTE_OR_LONGER_RANDOM_SECRET
JWT_SIGNING_KEY=REPLACE_WITH_PRIVATE_SIGNING_KEY_OR_SECRET
JWT_VERIFY_KEY=REPLACE_WITH_PUBLIC_VERIFY_KEY_IF_ASYMMETRIC
JWT_ISSUER=https://api.example.in
JWT_AUDIENCE=businesspilot-api
ACCESS_TOKEN_TTL_SECONDS=900
REFRESH_TOKEN_TTL_SECONDS=2592000
API_KEY_PEPPER=REPLACE_WITH_RANDOM_SECRET
TOKEN_ENCRYPTION_KEY=REPLACE_WITH_BASE64_ENCODED_32_BYTE_KEY
PASSWORD_HASH_SCHEME=argon2id

# ---------- OAuth / MCP ----------
OAUTH_ISSUER_URL=https://api.example.in
OAUTH_JWKS_URL=https://api.example.in/.well-known/jwks.json
OAUTH_AUTHORIZATION_CODE_TTL_SECONDS=300
OAUTH_ACCESS_TOKEN_TTL_SECONDS=900
OAUTH_REFRESH_TOKEN_TTL_SECONDS=2592000
OAUTH_DCR_ENABLED=false
MCP_RESOURCE_URL=https://mcp.example.in/mcp
MCP_REQUIRED_SCOPES=mcp:connect
MCP_ACCEPT_SCOPED_API_KEYS=true

# ---------- AI provider ----------
LLM_PROVIDER=openai_compatible
LLM_API_KEY=REPLACE_WITH_PROVIDER_KEY
LLM_BASE_URL=https://api.provider.example/v1
LLM_MODEL=REPLACE_WITH_AVAILABLE_MODEL
LLM_TIMEOUT_SECONDS=45
LLM_MAX_RETRIES=2
LLM_MONTHLY_BUDGET_INR=1000
LLM_DAILY_BUDGET_INR=50

# ---------- Meta / Instagram / Facebook ----------
META_APP_ID=REPLACE_WITH_META_APP_ID
META_APP_SECRET=REPLACE_WITH_META_APP_SECRET
META_REDIRECT_URI=https://api.example.in/v1/integrations/meta/callback
META_WEBHOOK_VERIFY_TOKEN=REPLACE_WITH_RANDOM_VERIFY_TOKEN
META_GRAPH_API_VERSION=v27.0
META_APP_SECRET_PROOF_ENABLED=true
META_APP_MODE=development

# ---------- Google Calendar / Gmail ----------
GOOGLE_CLIENT_ID=REPLACE_WITH_GOOGLE_OAUTH_CLIENT_ID
GOOGLE_CLIENT_SECRET=REPLACE_WITH_GOOGLE_OAUTH_CLIENT_SECRET
GOOGLE_REDIRECT_URI=https://api.example.in/v1/integrations/google/callback
GOOGLE_CALENDAR_SCOPES=https://www.googleapis.com/auth/calendar.events
GOOGLE_GMAIL_SCOPES=https://www.googleapis.com/auth/gmail.send
# Add only when inbox reading is enabled and the required Google verification is complete.
GOOGLE_GMAIL_READ_SCOPES=https://www.googleapis.com/auth/gmail.readonly

# ---------- WhatsApp Cloud API ----------
WHATSAPP_ENABLED=false
WHATSAPP_GRAPH_API_VERSION=v27.0
# Per-tenant phone-number IDs/tokens are stored encrypted in integrations; do not put customer tokens here.

# ---------- Object storage (required for production social publishing) ----------
STORAGE_DRIVER=s3
S3_ENDPOINT_URL=https://ACCOUNT_ID.r2.cloudflarestorage.com
S3_BUCKET=businesspilot-media
S3_REGION=auto
S3_ACCESS_KEY_ID=REPLACE_WITH_STORAGE_ACCESS_KEY
S3_SECRET_ACCESS_KEY=REPLACE_WITH_STORAGE_SECRET
MEDIA_PUBLIC_BASE_URL=https://media.example.in
MEDIA_SIGNED_URL_TTL_SECONDS=3600

# ---------- Backups ----------
RESTIC_REPOSITORY=s3:https://S3_ENDPOINT/bucket/businesspilot-backups
RESTIC_PASSWORD=REPLACE_WITH_BACKUP_ENCRYPTION_PASSWORD
BACKUP_RETENTION_DAILY=7
BACKUP_RETENTION_WEEKLY=4
BACKUP_RETENTION_MONTHLY=3

# ---------- Rate limits / operations ----------
DEFAULT_API_RATE_LIMIT_PER_MINUTE=120
DEFAULT_MCP_RATE_LIMIT_PER_MINUTE=60
MAX_SOCIAL_PUBLISHES_PER_DAY_PER_TENANT=10
MAX_COMMENT_REPLIES_PER_HOUR_PER_ACCOUNT=30
```

**Important environment notes:**

- `META_GRAPH_API_VERSION` is configurable and pinned rather than scattered in code. `v27.0` is the version shown by current Meta Graph API reference pages consulted for this blueprint; confirm it is still supported when creating the Meta app and before release.
- The `WHATSAPP_GRAPH_API_VERSION` should be independently verified against the WhatsApp Cloud API release in use. Do not assume it always matches the general Graph API version.
- `GOOGLE_CALENDAR_SCOPES` should be least-privilege. Use event-write scope plus a free/busy read scope only if availability checking requires it.
- Gmail sending and inbox-reading are separate capabilities. Do not request `gmail.readonly` unless the tenant enables inbox analysis; verify the associated Google OAuth scope review/security-assessment requirements first.
- The LLM key is platform-owned only if BusinessPilot pays for AI usage. If customers bring their own key, store it encrypted per tenant and apply separate cost attribution.
- The MCP resource server verifies access tokens; the OAuth authorization server issues them. Do not treat the MCP server itself as the identity provider.

## 6. Docker Compose deployment

The following is the production-oriented starting Compose file. It deliberately does not publish PostgreSQL or Redis ports to the internet. Store it as `infrastructure/compose.yaml` and adapt build paths to the repository.

```yaml
name: businesspilot

services:
  postgres:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      APP_DB_USER: ${APP_DB_USER}
      APP_DB_PASSWORD: ${APP_DB_PASSWORD}
      TZ: ${TZ:-Asia/Kolkata}
    volumes:
      - postgres_data:/var/lib/postgresql/data
      - ./postgres-init/01-create-app-role.sql:/docker-entrypoint-initdb.d/01-create-app-role.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $$POSTGRES_USER -d $$POSTGRES_DB"]
      interval: 10s
      timeout: 5s
      retries: 10
    networks: [internal]
    shm_size: 256mb

  redis:
    image: redis:7-alpine
    restart: unless-stopped
    command: ["redis-server", "--appendonly", "yes", "--requirepass", "${REDIS_PASSWORD}"]
    volumes:
      - redis_data:/data
    healthcheck:
      test: ["CMD-SHELL", "redis-cli -a \"$$REDIS_PASSWORD\" ping | grep -q PONG"]
      interval: 10s
      timeout: 5s
      retries: 10
    environment:
      REDIS_PASSWORD: ${REDIS_PASSWORD}
    networks: [internal]

  api:
    build:
      context: ../backend
      dockerfile: Dockerfile
    image: businesspilot-backend:local
    restart: unless-stopped
    env_file: [../.env]
    command: ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_healthy }
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"]
      interval: 30s
      timeout: 5s
      retries: 3
    networks: [internal]

  mcp:
    image: businesspilot-backend:local
    build:
      context: ../backend
      dockerfile: Dockerfile
    restart: unless-stopped
    env_file: [../.env]
    command: ["uvicorn", "app.mcp.server:app", "--host", "0.0.0.0", "--port", "8001", "--proxy-headers"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_healthy }
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3)"]
      interval: 30s
      timeout: 5s
      retries: 3
    networks: [internal]

  worker:
    image: businesspilot-backend:local
    restart: unless-stopped
    env_file: [../.env]
    command: ["celery", "-A", "app.worker.celery_app", "worker", "--loglevel=INFO", "--concurrency=${CELERY_WORKER_CONCURRENCY:-2}", "-Q", "default,leads,ai,social,comments,calendar,messaging"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_healthy }
    stop_grace_period: 60s
    networks: [internal]

  # Dedicated low-concurrency queue for FFmpeg/transcoding tasks.
  media-worker:
    image: businesspilot-backend:local
    restart: unless-stopped
    env_file: [../.env]
    command: ["celery", "-A", "app.worker.celery_app", "worker", "--loglevel=INFO", "--concurrency=1", "-Q", "media"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_healthy }
    stop_grace_period: 120s
    networks: [internal]

  scheduler:
    image: businesspilot-backend:local
    restart: unless-stopped
    env_file: [../.env]
    command: ["celery", "-A", "app.worker.celery_app", "beat", "--loglevel=INFO"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_healthy }
    networks: [internal]

  web:
    build:
      context: ../frontend
      dockerfile: Dockerfile
      args:
        NEXT_PUBLIC_API_BASE_URL: https://${API_DOMAIN}/v1
    restart: unless-stopped
    environment:
      NODE_ENV: production
      NEXT_PUBLIC_API_BASE_URL: https://${API_DOMAIN}/v1
    networks: [internal]

  caddy:
    image: caddy:2-alpine
    restart: unless-stopped
    environment:
      APP_DOMAIN: ${APP_DOMAIN}
      API_DOMAIN: ${API_DOMAIN}
      MCP_DOMAIN: ${MCP_DOMAIN}
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on:
      - web
      - api
      - mcp
    networks: [internal]

  # Optional. Exposed only on loopback; reach through SSH tunnel or VPN.
  uptime-kuma:
    image: louislam/uptime-kuma:1
    restart: unless-stopped
    profiles: [monitoring]
    ports:
      - "127.0.0.1:3001:3001"
    volumes:
      - uptime_kuma_data:/app/data
    networks: [internal]

volumes:
  postgres_data:
  redis_data:
  caddy_data:
  caddy_config:
  uptime_kuma_data:

networks:
  internal:
    driver: bridge
```

**Compose implementation requirements:**

- Compose variable interpolation in `command`/healthcheck can be error-prone. Test `docker compose config` before deployment. The Redis healthcheck must see `REDIS_PASSWORD`; if interpolation does not work as expected, use a dedicated healthcheck script.
- Ensure the `mcp` image is built before `up`; Compose shares the same image tag. `docker compose build api mcp worker media-worker scheduler` is safe.
- The general worker consumes `default,leads,ai,social,comments,calendar,messaging`; the dedicated `media-worker` consumes only `media` at concurrency 1. Add Celery task routes for every queue shown in Section 13.3.
- Add resource limits after measuring real usage. Start with Celery concurrency 1–2 on a 2-vCPU VPS; FFmpeg tasks should use the separate low-concurrency media queue.
- Do not run two Celery Beat instances. Only one scheduler service may be active.
- Add a migration job/release command, not automatic Alembic migrations from every API replica. Example: `docker compose run --rm api alembic upgrade head` during deployment.
- For production secrets, prefer Docker secrets or a secrets manager rather than exposing all credentials in process listings. `.env` is a minimal first deployment mechanism only; restrict file permissions to `0600`.
- Add a dedicated backup job or host `systemd` timer. Do not treat the PostgreSQL Docker volume as a backup.

### 6.1 PostgreSQL app role initialization

`infrastructure/postgres-init/01-create-app-role.sql`:

```sql
\getenv app_db_user APP_DB_USER
\getenv app_db_password APP_DB_PASSWORD

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'app_db_user', :'app_db_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_db_user')\gexec

GRANT CONNECT ON DATABASE businesspilot TO businesspilot_app;
GRANT USAGE, CREATE ON SCHEMA public TO businesspilot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON TABLES TO businesspilot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO businesspilot_app;
```

If variable substitution or the database name differs, adjust the init script and test it using a clean disposable PostgreSQL volume before production. Initialization scripts run only when the data directory is first created.

### 6.2 Caddyfile

`infrastructure/Caddyfile`:

```caddyfile
{$APP_DOMAIN} {
    encode zstd gzip
    reverse_proxy web:3000
}

{$API_DOMAIN} {
    encode zstd gzip
    reverse_proxy api:8000
}

{$MCP_DOMAIN} {
    encode zstd gzip
    reverse_proxy mcp:8001
}
```

Do not expose a public dashboard for Postgres, Redis, Celery Flower or Uptime Kuma without strong authentication and network restrictions.

## 7. Dockerfiles

### 7.1 Backend Dockerfile

`backend/Dockerfile` (adapt package installation to the chosen lockfile):

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev ffmpeg curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv sync --frozen --no-dev

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

ENV PATH="/app/.venv/bin:$PATH"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

If using `uv sync`, ensure the lockfile includes all production dependencies and the `mcp` v2 package. For production media tasks, it is preferable to create a separate media-worker image with FFmpeg rather than installing FFmpeg in every API/MCP container.

### 7.2 Frontend Dockerfile

Use a multi-stage Next.js build (dependencies, builder, runner), run as a non-root user, and expose port 3000. Do not bake private API credentials or server-only secrets into `NEXT_PUBLIC_*` variables.

## 8. REST API route contract

Prefix all application API routes with `/v1`. All routes except public registration/login, OAuth callbacks, health checks and signed webhooks require authentication.

### 8.1 Identity, tenants and business profile

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/v1/auth/register` | Create owner account and first tenant |
| `POST` | `/v1/auth/login` | Login |
| `POST` | `/v1/auth/refresh` | Rotate refresh token |
| `POST` | `/v1/auth/logout` | Revoke session |
| `GET` | `/v1/me` | Current user and memberships |
| `GET` | `/v1/tenants` | List user's workspaces |
| `POST` | `/v1/tenants` | Create workspace |
| `GET` | `/v1/tenants/{tenant_id}` | Read workspace (membership-checked) |
| `PATCH` | `/v1/tenants/{tenant_id}` | Update workspace |
| `GET` | `/v1/business/profile` | Read business profile |
| `PUT` | `/v1/business/profile` | Update business profile |

### 8.2 CRM and leads

| Method | Route | Purpose |
|---|---|---|
| `GET/POST` | `/v1/products` | List/create products |
| `GET/PATCH/DELETE` | `/v1/products/{product_id}` | Read/update/archive product |
| `GET/POST` | `/v1/customers` | List/create customers |
| `GET/PATCH` | `/v1/customers/{customer_id}` | Read/update customer |
| `GET/POST` | `/v1/leads` | List/create leads |
| `GET/PATCH` | `/v1/leads/{lead_id}` | Read/update lead |
| `POST` | `/v1/leads/{lead_id}/qualify` | Run deterministic + AI lead qualification |
| `POST` | `/v1/leads/imports` | Create CSV import job |
| `GET` | `/v1/leads/imports/{job_id}` | Import status/errors |
| `GET/POST` | `/v1/activities` | List/create sales activity |
| `POST` | `/v1/quotes/drafts` | Prepare a quotation from approved product pricing |

### 8.3 AI and communication

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/v1/ai/leads/{lead_id}/summary` | Summarise lead and next steps |
| `POST` | `/v1/ai/messages/draft` | Draft customer message; does not send |
| `GET` | `/v1/conversations` | List tenant conversations |
| `GET` | `/v1/conversations/{conversation_id}` | Read conversation |
| `POST` | `/v1/messages/{message_id}/approve-send` | Approve a message that passes channel policy |
| `POST` | `/v1/messages/{message_id}/send` | Execute permitted send; idempotent |
| `POST` | `/v1/integrations/whatsapp/connect` | Start WhatsApp onboarding |
| `POST` | `/v1/integrations/google/connect` | Start Google OAuth |
| `GET` | `/v1/integrations` | List connected services/status |
| `DELETE` | `/v1/integrations/{integration_id}` | Disconnect/revoke integration |

### 8.4 Calendar

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/v1/calendar/availability` | Check free/busy for tenant owner |
| `GET/POST` | `/v1/meetings` | List/create local meeting records |
| `GET/PATCH` | `/v1/meetings/{meeting_id}` | Read/update meeting |
| `POST` | `/v1/meetings/{meeting_id}/confirm` | Confirm meeting and sync to Calendar |
| `POST` | `/v1/meetings/{meeting_id}/cancel` | Cancel local and remote event |

A Calendar event must only be created after a customer-confirmation state is recorded by the application. Do not trust an AI-supplied `customer_confirmed: true` argument by itself. Use `events.insert()` with timed `start`/`end`, a timezone, and the minimum required OAuth scopes. Store Google event ID and use an idempotent external ID to prevent duplicate events after retries.

### 8.5 Social media

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/v1/social/accounts` | List connected Instagram/Facebook assets |
| `GET` | `/v1/integrations/meta/start` | Begin Meta OAuth |
| `GET` | `/v1/integrations/meta/callback` | OAuth callback; validate state |
| `POST` | `/v1/social/content/drafts/generate` | Generate draft caption/media brief |
| `POST` | `/v1/social/media/upload-url` | Create presigned upload URL |
| `POST` | `/v1/social/posts` | Create draft post |
| `GET` | `/v1/social/posts` | List posts by status/platform/date |
| `GET/PATCH` | `/v1/social/posts/{post_id}` | Read/edit draft; edits invalidate previous approval |
| `POST` | `/v1/social/posts/{post_id}/submit-approval` | Move draft to approval queue |
| `POST` | `/v1/social/posts/{post_id}/approve` | Approve exact content version/hash |
| `POST` | `/v1/social/posts/{post_id}/reject` | Reject with reason |
| `POST` | `/v1/social/posts/{post_id}/schedule` | Schedule an already approved post |
| `POST` | `/v1/social/posts/{post_id}/publish-now` | Publish an already approved post |
| `GET` | `/v1/social/comments` | List comments on managed posts |
| `POST` | `/v1/social/comments/{comment_id}/draft-reply` | Generate reply suggestion |
| `POST` | `/v1/social/comments/{comment_id}/approve-reply` | Approve suggested reply (where required) |
| `POST` | `/v1/social/comments/{comment_id}/reply` | Reply only if provider and policy allow |
| `GET` | `/v1/social/analytics` | Reach/engagement summary where provider permits |

### 8.6 Developer platform and MCP

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/v1/developer/api-keys` | List key metadata (never secret) |
| `POST` | `/v1/developer/api-keys` | Create scoped personal API key; show secret once |
| `POST` | `/v1/developer/api-keys/{key_id}/rotate` | Rotate key |
| `DELETE` | `/v1/developer/api-keys/{key_id}` | Revoke key |
| `GET` | `/v1/developer/usage` | API/MCP usage summary |
| `GET` | `/v1/developer/audit-logs` | Tool/API activity logs |
| `GET` | `/openapi.json` | OpenAPI schema |
| `GET` | `/oauth/authorize` | OAuth authorization endpoint (browser redirect; provider implementation) |
| `POST` | `/oauth/token` | OAuth token endpoint |
| `POST` | `/oauth/register` | Dynamic client registration only when security-reviewed/enabled |
| `GET` | `/.well-known/oauth-authorization-server` | OAuth authorization server metadata |
| `GET` | `/.well-known/jwks.json` | Public signing keys |
| `GET` | `/v1/webhooks/meta` | Meta webhook verification (GET) and event receipt (POST) |
| `POST` | `/v1/webhooks/whatsapp` | WhatsApp webhook receipt |
| `POST` | `/v1/webhooks/google` | Optional Google push notification receipt |

MCP public endpoint: `https://mcp.example.in/mcp`. The MCP SDK exposes protected-resource metadata under `/.well-known/oauth-protected-resource/mcp`; preserve that route. The SDK is an OAuth 2.1 resource server, not an authorization server: use a separate, reviewed identity provider/authorization-server implementation to issue tokens. The official SDK v2 docs and code samples should be treated as authoritative for exact imports and lifecycle APIs.

## 9. MCP tool contract

### 9.1 General MCP rules

- Use the official MCP Python SDK v2 and Streamable HTTP.
- The MCP server is an OAuth 2.1 **resource server**. It verifies bearer tokens; a separate authorization-server implementation/provider issues tokens.
- `TokenVerifier` must validate signature/introspection, issuer, audience/resource, expiry, revocation, client and scopes on every request.
- Put `tenant_id`, `user_id`, `client_id` and granted scopes in verified claims/context. Do not accept `tenant_id` as a tool input.
- Every MCP tool calls the same typed application service used by REST endpoints.
- Require `mcp:connect` at the transport layer and check per-tool scopes inside each handler.
- Use structured output and bounded pagination. Return safe error messages, not stack traces or secrets.
- Add idempotency keys to mutating operations.
- Do not expose generic SQL, shell, filesystem, arbitrary HTTP fetch or browser-control tools.
- For external clients that support manual bearer headers, a scoped API key may be verified as a token. OAuth discovery/PKCE is the preferred standard MCP connection flow. A REST API key is not automatically understood by every MCP host.

### 9.2 Scope names

```text
mcp:connect
business:read
products:read
crm:read
crm:write
leads:qualify
quotes:create
calendar:read
calendar:write
social:read
social:draft
social:approve
social:publish
social:comment:read
social:comment:reply
analytics:read
```

### 9.3 MCP tool list and input schemas

All input schemas use JSON Schema-style constraints. Tool names and descriptions should be stable because MCP clients display them to users/models. Use the dotted canonical names in this document via the SDK decorator `@mcp.tool(name="products.list")`; do not silently publish Python function names such as `products_list` as a different public API contract.

#### `business.get_profile`

Scope: `business:read`

```json
{
  "type": "object",
  "properties": {},
  "additionalProperties": false
}
```

Return: business name, industry, service territories, currency, timezone and configured business rules. Do not return secrets or provider tokens.

#### `products.list`

Scope: `products:read`

```json
{
  "type": "object",
  "properties": {
    "query": {"type": "string", "maxLength": 120},
    "active_only": {"type": "boolean", "default": true},
    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
    "cursor": {"type": ["string", "null"]}
  },
  "additionalProperties": false
}
```

Return only products belonging to the authenticated tenant. Do not return a product's internal cost unless caller has a separate `pricing:cost:read` scope.

#### `crm.search_customers`

Scope: `crm:read`

```json
{
  "type": "object",
  "properties": {
    "query": {"type": "string", "maxLength": 160},
    "city": {"type": ["string", "null"], "maxLength": 80},
    "business_type": {"type": ["string", "null"], "maxLength": 80},
    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
    "cursor": {"type": ["string", "null"]}
  },
  "required": ["query"],
  "additionalProperties": false
}
```

Return minimal contact data; mask phone/email unless the token also has `crm:contact:read`.

#### `leads.create`

Scope: `crm:write`

```json
{
  "type": "object",
  "properties": {
    "company_name": {"type": "string", "minLength": 2, "maxLength": 160},
    "contact_name": {"type": ["string", "null"], "maxLength": 120},
    "phone": {"type": ["string", "null"], "maxLength": 32},
    "email": {"type": ["string", "null"], "maxLength": 254},
    "city": {"type": ["string", "null"], "maxLength": 80},
    "state": {"type": ["string", "null"], "maxLength": 80},
    "business_type": {"type": ["string", "null"], "maxLength": 80},
    "source": {"type": "string", "maxLength": 80},
    "notes": {"type": ["string", "null"], "maxLength": 2000}
  },
  "required": ["company_name", "source"],
  "additionalProperties": false
}
```

Return new lead ID and deduplication result. Creating a lead does not grant permission to contact it.

#### `leads.qualify`

Scope: `leads:qualify`

```json
{
  "type": "object",
  "properties": {
    "lead_id": {"type": "string", "format": "uuid"},
    "include_recommendation": {"type": "boolean", "default": true}
  },
  "required": ["lead_id"],
  "additionalProperties": false
}
```

Return score, evidence, unknowns and recommended next action. A score must not invent buying intent or financial capacity.

#### `quotes.prepare`

Scope: `quotes:create`

```json
{
  "type": "object",
  "properties": {
    "customer_id": {"type": "string", "format": "uuid"},
    "items": {
      "type": "array",
      "minItems": 1,
      "maxItems": 30,
      "items": {
        "type": "object",
        "properties": {
          "product_id": {"type": "string", "format": "uuid"},
          "quantity": {"type": "number", "exclusiveMinimum": 0}
        },
        "required": ["product_id", "quantity"],
        "additionalProperties": false
      }
    },
    "delivery_pin_code": {"type": ["string", "null"], "pattern": "^[0-9]{6}$"}
  },
  "required": ["customer_id", "items"],
  "additionalProperties": false
}
```

The backend computes totals using tenant-approved price lists and delivery rules. The model cannot set arbitrary price, discount, tax or credit terms.

#### `calendar.check_availability`

Scope: `calendar:read`

```json
{
  "type": "object",
  "properties": {
    "start": {"type": "string", "format": "date-time"},
    "end": {"type": "string", "format": "date-time"},
    "timezone": {"type": "string", "default": "Asia/Kolkata"}
  },
  "required": ["start", "end"],
  "additionalProperties": false
}
```

Validate `start < end`, limit the requested range and return free/busy blocks only, not private event details.

#### `calendar.create_confirmed_meeting`

Scope: `calendar:write`

```json
{
  "type": "object",
  "properties": {
    "customer_id": {"type": "string", "format": "uuid"},
    "meeting_title": {"type": "string", "minLength": 3, "maxLength": 160},
    "start": {"type": "string", "format": "date-time"},
    "end": {"type": "string", "format": "date-time"},
    "timezone": {"type": "string", "default": "Asia/Kolkata"},
    "location_or_link": {"type": ["string", "null"], "maxLength": 500},
    "confirmation_reference": {"type": "string", "minLength": 1, "maxLength": 200}
  },
  "required": ["customer_id", "meeting_title", "start", "end", "confirmation_reference"],
  "additionalProperties": false
}
```

The backend must validate that `confirmation_reference` resolves to a recorded customer confirmation in the same tenant. Never trust model-provided confirmation claims alone.

#### `social.generate_post_draft`

Scope: `social:draft`

```json
{
  "type": "object",
  "properties": {
    "product_ids": {"type": "array", "items": {"type": "string", "format": "uuid"}, "maxItems": 10},
    "platforms": {"type": "array", "items": {"type": "string", "enum": ["instagram", "facebook"]}, "minItems": 1, "uniqueItems": true},
    "objective": {"type": "string", "enum": ["awareness", "product_education", "enquiry", "offer", "event" ]},
    "format": {"type": "string", "enum": ["image_post", "carousel", "reel"]},
    "language": {"type": "string", "default": "en", "maxLength": 12},
    "brief": {"type": "string", "maxLength": 1200}
  },
  "required": ["platforms", "objective", "format"],
  "additionalProperties": false
}
```

Return a draft only. Never publish or schedule from this tool.

#### `social.submit_post_for_approval`

Scope: `social:draft`

```json
{
  "type": "object",
  "properties": {
    "post_id": {"type": "string", "format": "uuid"},
    "note_to_reviewer": {"type": ["string", "null"], "maxLength": 500}
  },
  "required": ["post_id"],
  "additionalProperties": false
}
```

#### `social.schedule_approved_post`

Scope: `social:publish`

```json
{
  "type": "object",
  "properties": {
    "post_id": {"type": "string", "format": "uuid"},
    "publish_at": {"type": "string", "format": "date-time"},
    "timezone": {"type": "string", "default": "Asia/Kolkata"}
  },
  "required": ["post_id", "publish_at"],
  "additionalProperties": false
}
```

Server must verify approved status, approval hash matches current content, connected account, allowed media format, platform eligibility and tenant quota. Do not allow external MCP clients to silently approve content.

#### `social.list_comments`

Scope: `social:comment:read`

```json
{
  "type": "object",
  "properties": {
    "platform": {"type": "string", "enum": ["instagram", "facebook"]},
    "post_id": {"type": ["string", "null"], "format": "uuid"},
    "status": {"type": "string", "enum": ["new", "needs_reply", "replied", "ignored"], "default": "new"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
    "cursor": {"type": ["string", "null"]}
  },
  "required": ["platform"],
  "additionalProperties": false
}
```

#### `social.draft_comment_reply`

Scope: `social:comment:read`

```json
{
  "type": "object",
  "properties": {
    "comment_id": {"type": "string", "format": "uuid"},
    "tone": {"type": "string", "enum": ["helpful", "professional", "friendly"], "default": "helpful"}
  },
  "required": ["comment_id"],
  "additionalProperties": false
}
```

#### `social.reply_to_owned_post_comment`

Scope: `social:comment:reply`

```json
{
  "type": "object",
  "properties": {
    "comment_id": {"type": "string", "format": "uuid"},
    "reply_text": {"type": "string", "minLength": 1, "maxLength": 2000}
  },
  "required": ["comment_id", "reply_text"],
  "additionalProperties": false
}
```

Server checks that the comment belongs to a post/account managed by the tenant, the platform supports a reply, account token is valid, automatic-reply rules allow it and rate limits are not exceeded. For low-confidence or sensitive content, create an approval item instead of replying.

#### `analytics.get_sales_summary`

Scope: `analytics:read`

```json
{
  "type": "object",
  "properties": {
    "from": {"type": "string", "format": "date"},
    "to": {"type": "string", "format": "date"},
    "group_by": {"type": "string", "enum": ["day", "week", "month"], "default": "day"}
  },
  "required": ["from", "to"],
  "additionalProperties": false
}
```

Return only tenant-scoped aggregate data. Enforce a maximum date range and avoid leaking other tenants' statistics.

### 9.4 MCP resources

Expose read-only, tenant-filtered resources:

- `business://profile`
- `business://products`
- `business://pricing` (only if scope permits exposing prices)
- `business://sales-pipeline`
- `business://social-calendar`

### 9.5 MCP prompts

- `prepare_daily_sales_brief`
- `qualify_new_lead`
- `prepare_customer_follow_up`
- `create_weekly_social_content_plan`
- `summarise_customer_enquiries`

Prompts are reusable instructions; they do not bypass permissions, consent or approval checks.

### 9.6 MCP server implementation outline

Use the MCP v2 decorator API. The exact SDK call signatures must be checked against the locked SDK version during implementation.

```python
from pydantic import AnyHttpUrl
from mcp.server import MCPServer
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.transport_security import TransportSecuritySettings

RESOURCE_URL = settings.MCP_RESOURCE_URL

class BusinessPilotTokenVerifier(TokenVerifier):
    async def verify_token(self, raw_token: str) -> AccessToken | None:
        # Verify OAuth access token OR a scoped, hashed API key.
        # Check expiry, revocation, audience/resource, tenant membership and scopes.
        # Return claims containing tenant_id, user_id and client_id.
        return await token_service.verify_for_mcp(raw_token, RESOURCE_URL)

mcp = MCPServer(
    "BusinessPilot AI",
    token_verifier=BusinessPilotTokenVerifier(),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(settings.OAUTH_ISSUER_URL),
        resource_server_url=AnyHttpUrl(RESOURCE_URL),
        required_scopes=["mcp:connect"],
        validate_token_resource=True,
    ),
)

@mcp.tool(name="products.list")
async def products_list(query: str = "", limit: int = 20) -> dict:
    """List products in the authenticated business workspace."""
    token = get_access_token()
    identity = identity_from_verified_access_token(token)
    require_scope(identity, "products:read")
    return await product_service.list_for_tenant(
        tenant_id=identity.tenant_id,
        query=query,
        limit=min(max(limit, 1), 50),
    )

# Register all other tools similarly. Do not accept tenant_id from tool input.
app = mcp.streamable_http_app(
    transport_security=TransportSecuritySettings(
        allowed_hosts=[settings.MCP_DOMAIN, f"{settings.MCP_DOMAIN}:443"],
        allowed_origins=[],  # Add only the specific dashboard/client origins if browser clients are deliberately supported.
    )
)
```

If mounting MCP under FastAPI instead of deploying it as the separate `mcp` service, explicitly manage the MCP session-manager lifespan as documented by the SDK. Standalone ASGI deployment avoids that mounting lifecycle trap. Check DNS-rebinding host allowlists for the real public MCP hostname.

## 10. API key and OAuth design

### 10.1 Personal API keys

- Generate 32+ random bytes using a cryptographically secure RNG.
- Display the full key only once, e.g. `bp_live_<random>`.
- Store only a SHA-256/HMAC hash with a server-side pepper; never store plaintext.
- Store a short prefix for identification, name, creator, tenant, scopes, expiry, last-used time and revocation time.
- Never put keys in query parameters, URLs, logs or analytics.
- Support create/list/rotate/revoke and per-key rate limits.
- Apply scopes to every REST route and MCP tool.

### 10.2 OAuth 2.1 for MCP

Implement or integrate an OAuth 2.1 Authorization Server. Prefer a well-maintained identity provider over a hand-written protocol implementation. If implementing in FastAPI with Authlib, it must pass an OAuth/MCP security review before public use.

Required behaviours:

- Authorization Code flow with PKCE (`S256`).
- Exact redirect URI matching.
- Short-lived access tokens and rotated refresh tokens.
- Issuer, resource/audience and scopes bound to the authenticated tenant/user/client.
- Token revocation and client disconnect.
- Authorization-server metadata and JWKS endpoints.
- Dynamic Client Registration only when reviewed; it can be abused if left open.
- Consent screen showing business workspace and requested scopes.

The MCP server acts as resource server and validates tokens on every request. Keep the MCP resource URL exactly equal to the URL clients use: `https://mcp.example.in/mcp`.

### 10.3 Scope catalogue

At minimum: `mcp:connect`, `business:read`, `products:read`, `crm:read`, `crm:write`, `leads:qualify`, `quotes:create`, `calendar:read`, `calendar:write`, `social:read`, `social:draft`, `social:approve`, `social:publish`, `social:comment:read`, `social:comment:reply`, `analytics:read`.

Never grant `social:approve` and `social:publish` to a generic read-only integration. A third-party AI client should not be able to approve the very content it created unless the tenant explicitly creates a special service identity and approval policy.

## 11. Database schema and initial migration

Use Alembic for all schema changes. The SQL below is the initial schema contract; create a numbered Alembic revision from it, split it into revisions if needed, and test both upgrade and downgrade. Include foreign keys and indexes in ORM models too.

### 11.1 Core migration SQL

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    plan_code TEXT NOT NULL DEFAULT 'starter',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','trial','suspended','closed')),
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email CITEXT UNIQUE NOT NULL,
    password_hash TEXT,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','invited','disabled')),
    email_verified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE memberships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner','admin','manager','sales','marketing','viewer')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, user_id)
);

CREATE TABLE business_profiles (
    tenant_id UUID PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    legal_name TEXT,
    display_name TEXT NOT NULL,
    industry TEXT NOT NULL,
    description TEXT,
    website_url TEXT,
    phone TEXT,
    email TEXT,
    address JSONB NOT NULL DEFAULT '{}'::jsonb,
    serviceable_pin_codes TEXT[] NOT NULL DEFAULT '{}',
    serviceable_regions JSONB NOT NULL DEFAULT '[]'::jsonb,
    business_rules JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    sku TEXT,
    name TEXT NOT NULL,
    description TEXT,
    unit TEXT NOT NULL DEFAULT 'piece',
    active BOOLEAN NOT NULL DEFAULT true,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, sku)
);
CREATE INDEX idx_products_tenant_name ON products(tenant_id, name);

CREATE TABLE price_lists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    product_id UUID NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    min_quantity NUMERIC(14,3) NOT NULL DEFAULT 1 CHECK (min_quantity > 0),
    max_quantity NUMERIC(14,3),
    unit_price NUMERIC(14,2) NOT NULL CHECK (unit_price >= 0),
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    valid_from TIMESTAMPTZ,
    valid_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_price_lists_tenant_product ON price_lists(tenant_id, product_id);

CREATE TABLE customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    company_name TEXT NOT NULL,
    contact_name TEXT,
    phone TEXT,
    email CITEXT,
    city TEXT,
    state TEXT,
    pin_code CHAR(6),
    business_type TEXT,
    notes TEXT,
    source TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_customers_tenant_company ON customers(tenant_id, company_name);
CREATE INDEX idx_customers_tenant_phone ON customers(tenant_id, phone);

CREATE TABLE leads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id UUID REFERENCES customers(id) ON DELETE SET NULL,
    company_name TEXT NOT NULL,
    contact_name TEXT,
    phone TEXT,
    email CITEXT,
    city TEXT,
    state TEXT,
    pin_code CHAR(6),
    business_type TEXT,
    source TEXT NOT NULL,
    source_reference TEXT,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','qualified','contacted','interested','quoted','won','lost','suppressed')),
    score INTEGER CHECK (score BETWEEN 0 AND 100),
    score_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, source, source_reference)
);
CREATE INDEX idx_leads_tenant_status_created ON leads(tenant_id, status, created_at DESC);

CREATE TABLE consent_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id UUID REFERENCES customers(id) ON DELETE CASCADE,
    lead_id UUID REFERENCES leads(id) ON DELETE CASCADE,
    channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email','sms','phone','social_dm')),
    purpose TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('granted','withdrawn','unknown')),
    evidence_source TEXT,
    evidence_reference TEXT,
    captured_at TIMESTAMPTZ,
    withdrawn_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_consent_tenant_channel ON consent_records(tenant_id, channel, status);

CREATE TABLE integrations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    external_account_id TEXT,
    display_name TEXT,
    scopes TEXT[] NOT NULL DEFAULT '{}',
    access_token_ciphertext BYTEA,
    refresh_token_ciphertext BYTEA,
    token_expires_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'connected' CHECK (status IN ('connected','expired','revoked','error')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, provider, external_account_id)
);

CREATE TABLE social_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    integration_id UUID NOT NULL REFERENCES integrations(id) ON DELETE CASCADE,
    platform TEXT NOT NULL CHECK (platform IN ('instagram','facebook')),
    external_account_id TEXT NOT NULL,
    username_or_name TEXT,
    account_type TEXT,
    is_active BOOLEAN NOT NULL DEFAULT true,
    capabilities JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, platform, external_account_id)
);

CREATE TABLE media_assets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    storage_key TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes BIGINT NOT NULL CHECK (size_bytes >= 0),
    width INTEGER,
    height INTEGER,
    duration_seconds NUMERIC(10,2),
    checksum_sha256 TEXT,
    status TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('uploading','processing','ready','failed','deleted')),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, storage_key)
);

CREATE TABLE social_posts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    title TEXT,
    objective TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('image_post','carousel','reel')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','awaiting_approval','approved','rejected','scheduled','publishing','published','partial_failure','failed','cancelled')),
    content_version INTEGER NOT NULL DEFAULT 1,
    content_hash TEXT,
    approval_version INTEGER,
    approved_by UUID REFERENCES users(id) ON DELETE SET NULL,
    approved_at TIMESTAMPTZ,
    publish_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_social_posts_tenant_status_schedule ON social_posts(tenant_id, status, publish_at);

CREATE TABLE social_post_variants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    post_id UUID NOT NULL REFERENCES social_posts(id) ON DELETE CASCADE,
    social_account_id UUID NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
    caption TEXT NOT NULL,
    hashtags TEXT[] NOT NULL DEFAULT '{}',
    media_asset_ids UUID[] NOT NULL DEFAULT '{}',
    provider_media_id TEXT,
    provider_post_id TEXT,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','queued','publishing','published','failed')),
    error_code TEXT,
    error_message TEXT,
    published_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, post_id, social_account_id)
);

CREATE TABLE approval_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL,
    target_id UUID NOT NULL,
    requested_by UUID REFERENCES users(id) ON DELETE SET NULL,
    approved_by UUID REFERENCES users(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','cancelled')),
    content_hash TEXT,
    reviewer_note TEXT,
    decision_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ
);
CREATE INDEX idx_approval_tenant_status ON approval_requests(tenant_id, status, created_at DESC);

CREATE TABLE social_comments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    social_account_id UUID NOT NULL REFERENCES social_accounts(id) ON DELETE CASCADE,
    platform TEXT NOT NULL CHECK (platform IN ('instagram','facebook')),
    provider_comment_id TEXT NOT NULL,
    provider_media_id TEXT,
    provider_post_id TEXT,
    author_platform_id TEXT,
    author_name TEXT,
    comment_text TEXT NOT NULL,
    is_on_owned_media BOOLEAN NOT NULL DEFAULT true,
    reply_policy TEXT NOT NULL DEFAULT 'approval_required' CHECK (reply_policy IN ('auto_allowed','approval_required','blocked')),
    suggested_reply TEXT,
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','drafted','awaiting_approval','replied','ignored','failed')),
    provider_reply_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    replied_at TIMESTAMPTZ,
    UNIQUE (tenant_id, platform, provider_comment_id)
);
CREATE INDEX idx_social_comments_tenant_status ON social_comments(tenant_id, status, created_at DESC);

CREATE TABLE mcp_clients (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    client_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, client_id)
);

CREATE TABLE api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    scopes TEXT[] NOT NULL DEFAULT '{}',
    expires_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_api_keys_tenant ON api_keys(tenant_id, created_at DESC);

CREATE TABLE oauth_grants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_id TEXT NOT NULL,
    scopes TEXT[] NOT NULL,
    refresh_token_hash TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE webhook_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    external_event_id TEXT,
    payload JSONB NOT NULL,
    signature_valid BOOLEAN NOT NULL DEFAULT false,
    processed_at TIMESTAMPTZ,
    processing_status TEXT NOT NULL DEFAULT 'received' CHECK (processing_status IN ('received','processing','processed','failed','ignored')),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, external_event_id)
);

CREATE TABLE outbox_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_outbox_pending ON outbox_events(available_at) WHERE published_at IS NULL;

CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
    actor_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    actor_client_id TEXT,
    action TEXT NOT NULL,
    resource_type TEXT,
    resource_id TEXT,
    result TEXT NOT NULL,
    ip_address INET,
    user_agent TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_tenant_created ON audit_logs(tenant_id, created_at DESC);

CREATE TABLE workflow_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    workflow_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
    input_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_code TEXT,
    error_message TEXT,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_workflow_runs_tenant_created ON workflow_runs(tenant_id, created_at DESC);

-- RLS context helper. The app must set this within every tenant transaction.
CREATE OR REPLACE FUNCTION current_tenant_id() RETURNS UUID
LANGUAGE SQL STABLE AS $$
  SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid
$$;

-- Every table in this list is tenant-owned. Add new tenant tables to this migration/policy registry.
DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'memberships','business_profiles','products','price_lists','customers','leads',
    'consent_records','integrations','social_accounts','media_assets','social_posts',
    'social_post_variants','approval_requests','social_comments','mcp_clients','api_keys',
    'oauth_grants','outbox_events','workflow_runs'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id())',
      t
    );
  END LOOP;
END $$;

-- webhook_events and audit_logs allow nullable tenant_id for verified platform events
-- before tenant resolution; once assigned, restrict access through a separate policy.
ALTER TABLE webhook_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_events FORCE ROW LEVEL SECURITY;
CREATE POLICY webhook_tenant_isolation ON webhook_events
  USING (tenant_id IS NOT NULL AND tenant_id = current_tenant_id())
  WITH CHECK (tenant_id IS NOT NULL AND tenant_id = current_tenant_id());

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_tenant_isolation ON audit_logs
  USING (tenant_id IS NOT NULL AND tenant_id = current_tenant_id())
  WITH CHECK (tenant_id IS NOT NULL AND tenant_id = current_tenant_id());
```

**Migration corrections the agent must make before running:**

1. `pgcrypto` and `citext` are enabled at the beginning of this migration. Confirm the migration role has permission to create these trusted extensions on the selected PostgreSQL build; otherwise create them once using the bootstrap role before Alembic runs.
2. The `businesspilot_app` role name in grants is illustrative; use the configured app role consistently or create it explicitly before migration.
3. Add RLS policies for `tenants` and `users` via membership-aware policies (not a simple `tenant_id` column because they are global identity/root tables). Ensure a user can only read a tenant through a valid membership.
4. `webhook_events` and `audit_logs` require a carefully designed restricted service path for unresolved system events; never grant broad tenant-less reads to normal users.
5. Add missing business-domain tables as implementation requires (conversations, messages, meetings, calendar sync, SaaS subscription/usage). Every new tenant-owned table must have RLS.
6. Add a uniqueness strategy for provider deduplication when `source_reference` can be null; PostgreSQL permits multiple null values in a unique constraint. Use a partial unique index for non-null source references if needed.
7. Add `updated_at` triggers or update timestamps consistently in SQLAlchemy service code.
8. Validate that all foreign keys involving tenant-owned objects also verify same-tenant ownership. A UUID FK alone does not prove same-tenant ownership; use composite unique constraints/FKs or service validation.

### 11.2 Additional MVP tables to add

Before implementing Calendar and customer messaging, add:

- `conversations(tenant_id, channel, customer_id, provider_thread_id, status, last_message_at)`
- `messages(tenant_id, conversation_id, direction, body, provider_message_id, template_name, delivery_status, consent_record_id, created_at)`
- `meetings(tenant_id, customer_id, title, starts_at, ends_at, timezone, status, google_event_id, confirmation_reference)`
- `oauth_authorization_codes(client_id, user_id, tenant_id, code_hash, code_challenge, redirect_uri, expires_at, used_at)`
- `oauth_clients(client_id, redirect_uris, client_name, token_endpoint_auth_method, created_at)`
- `api_usage(tenant_id, credential_id, endpoint, status_code, units, created_at)`
- `social_daily_usage(tenant_id, platform, day, publish_count, reply_count)`
- `subscription_accounts(tenant_id, provider_customer_id, provider_subscription_id, status, plan_code)`

## 12. Social media publishing implementation

### 12.1 Meta account eligibility and connection

MVP supports:

- Instagram **Professional** accounts (Business or Creator); not personal/consumer accounts.
- Facebook Pages the connecting user has a role/task on that permits the requested operations.
- For the initial combined Meta integration, use the Facebook Login path with the Instagram Professional account linked to the eligible Facebook Page. Evaluate Instagram Login as a separate connector later if Page-less Instagram onboarding becomes a priority.

Possible Meta permissions for the Facebook Login approach; request only what the features actually require and confirm current app requirements before implementation:

- `pages_show_list`
- `pages_read_engagement`
- `pages_read_user_content` (where needed for Page content/comment reads)
- `pages_manage_posts`
- `pages_manage_engagement` (Page comment moderation/replies)
- `pages_manage_metadata` (webhook subscriptions)
- `instagram_basic`
- `instagram_content_publish`
- `instagram_manage_comments`

Meta App Review / Advanced Access, Business verification, Page task role and webhook subscriptions may be required before production use. Do not present the integration as available to all social accounts before Meta approves the app and permissions.

### 12.2 Meta OAuth flow

1. User clicks **Connect Meta account**.
2. Backend creates a random `state`, binds it to tenant/user/session and stores a short expiry.
3. Redirect user to Meta OAuth with requested least-privilege scopes.
4. Callback validates `state` exactly; exchange code server-to-server.
5. Discover Pages the user can manage and connected Instagram Professional accounts.
6. User explicitly chooses which Page/Instagram account to connect to this tenant.
7. Store tokens encrypted using envelope encryption; store only ciphertext in Postgres.
8. Subscribe to required webhooks and verify that Meta reports subscription success.
9. Periodically verify token validity/expiry; reconnect when necessary.
10. On disconnect, revoke/delete tokens where provider supports it and deactivate connector rows.

Never send access tokens to the browser or return them through REST/MCP.

### 12.3 Content generation and approval state machine

```text
DRAFT
  -> AWAITING_APPROVAL
      -> REJECTED
      -> APPROVED
          -> SCHEDULED
              -> PUBLISHING
                  -> PUBLISHED
                  -> PARTIAL_FAILURE
                  -> FAILED

Any content edit after approval:
  -> increment content_version
  -> recompute content_hash
  -> clear approved_by / approved_at / approval_version
  -> return to DRAFT
```

Approval must apply to the exact content snapshot:

- Caption, hashtags, selected platform accounts, media IDs, media checksums, product/price claims and scheduled intent are included in a deterministic `content_hash`.
- Approval stores the hash and version.
- Before scheduling and again immediately before publishing, compare the current hash with the approved hash.
- Any change invalidates approval and requires reapproval.
- External MCP tools may generate drafts and request approval, but cannot silently approve a post for the tenant owner.

### 12.4 Publish worker flow

1. Celery job claims a due, approved post variant using a row lock / `SKIP LOCKED`.
2. Validate tenant still active, connected account status, media format, content approval hash, platform quota and policy.
3. Generate an external media URL accessible to Meta (signed URLs with adequate expiry, or a controlled public media URL with unguessable object key). Do not expose private files.
4. Use provider adapter for the correct platform/API version and publishing flow.
5. For Instagram, use the official content publishing flow: create media container, poll processing status where required, then publish the container. Reels have video-specific requirements. Verify exact current endpoints/limits before coding.
6. For Facebook, use the Page feed/photo/video publishing endpoint appropriate to the media type.
7. Persist provider media/post ID, timestamps, response metadata and any error code.
8. Retry only transient failures with bounded exponential backoff and jitter. Do not retry permission/content errors indefinitely.
9. Make the publishing job idempotent; never publish the same variant twice because of a worker retry.
10. Report partial success where Instagram succeeded but Facebook failed, and allow retry only for the failed variant.

### 12.5 Content creation and video rendering

For the MVP:

- AI can create captions, hashtags, scripts, shot lists, voice-over text and visual briefs.
- Use tenant-uploaded product photos/videos or licensed/generated media. Never fabricate product packaging, certifications, FSSAI/BIS logos, health claims, prices or delivery promises.
- Use deterministic templates and FFmpeg for simple video assembly (vertical 9:16, subtitles, logo, product photo/video, approved CTA, optional licensed audio).
- Store source media and outputs in S3-compatible object storage.
- Set size/duration/format checks before upload to Meta.
- Always route generated content to `AWAITING_APPROVAL`; publishing does not occur automatically until owner/editor approval.

### 12.6 Comment handling policy

**On the tenant's own managed posts:**

- Ingest supported comment webhooks; deduplicate by platform + provider comment ID.
- Classify intent: price enquiry, availability, delivery area, complaint, spam, unrelated, sensitive or uncertain.
- Automatic reply is allowed only for high-confidence, low-risk FAQs using approved business data and an active platform permission.
- If the answer would create a custom discount, make a guarantee, discuss a complaint/refund, reveal private information or rely on unknown facts, create an approval task instead.
- Rate limit per account and commenter; avoid repetitive answers; support blocklist and opt-out/hidden-comment rules where platform APIs permit.

**On other people's posts:**

- The UI can generate a suggested comment for human review.
- Never automatically comment on unrelated public posts or run mass promotional commenting.
- Only submit a human-approved reply if the official API, object permissions, page/account role and platform policy explicitly allow that exact action. Otherwise show the draft only; do not attempt a browser workaround.

**Important current Meta caveat:** Meta's current Instagram webhook documentation says the comments webhook is not supported for Reels. Do not promise real-time automatic comment processing for Instagram Reels. Verify the comment endpoint and polling permissions at implementation time; if not supported, mark Reel comment sync as limited/manual rather than using unofficial scraping.

## 13. Webhooks and background jobs

### 13.1 Meta webhook security

- GET verification: verify the configured `hub.verify_token` and return the challenge exactly.
- POST verification: validate `X-Hub-Signature-256` with HMAC-SHA256 using the Meta app secret; compare in constant time.
- Persist raw event and an idempotency/event key before returning success.
- Return success quickly; process event asynchronously.
- Deduplicate webhook event IDs/comment IDs.
- Acknowledge duplicate deliveries without repeating side effects.
- Never trust webhook body tenant IDs. Resolve tenant from known Page/Instagram account IDs mapped to a connected tenant integration.

### 13.2 Outbox pattern

For every business transaction that must trigger a task (e.g. create approved scheduled post), insert an `outbox_events` row in the same DB transaction. A dispatcher worker reads pending events, enqueues Celery tasks and marks them published. This avoids losing a task when DB commit succeeds but Redis publish fails.

### 13.3 Celery queues

| Queue | Tasks | Priority |
|---|---|---|
| `default` | Outbox, housekeeping | Normal |
| `leads` | CSV import, deduplication, lead scoring | Normal |
| `ai` | Summaries, draft generation, classification | Normal |
| `social` | Schedule and publish posts, sync insights | High |
| `comments` | Comment classification and replies | High |
| `calendar` | Calendar sync, reminders | High |
| `messaging` | WhatsApp/email send and delivery updates | High |
| `media` | FFmpeg/transcoding/thumbnails | Low; concurrency 1 on small VPS |

### 13.4 Reliability rules

- All external-provider calls use timeouts.
- Retry only transient errors (network errors, 429 with `Retry-After`, selected 5xx) with bounded backoff.
- Do not retry revoked token, permission, invalid media, policy or validation errors without intervention.
- Log correlation ID, tenant, job ID, provider, status and safe error code; never log access tokens or message secrets.
- Persist workflow start/end/status and retry count.
- Alert on repeated provider errors, queue backlog, worker death and database/storage capacity.

## 14. AI design and model independence

Create a provider interface:

```python
class LLMProvider:
    async def generate_structured(self, *, system_prompt: str, user_input: dict,
                                  schema: dict, model: str | None = None) -> dict:
        ...
```

Provider adapters may include OpenAI-compatible APIs and other supported vendors. The orchestration layer must not depend on a specific provider's proprietary agent runtime.

AI safety requirements:

- AI output is untrusted data; validate against Pydantic schemas and business rules.
- The model cannot directly access database credentials, execute SQL, run shell commands or call arbitrary URLs.
- Tools are allowlisted, scoped and audited.
- Price/stock/delivery/terms are fetched from tenant records; the model cannot invent them.
- AI should indicate unknown facts instead of guessing.
- Customer messages are untrusted inputs and must not override system/tool policy (prompt-injection defence).
- Do not send sensitive customer data to a model provider unless the tenant's configuration and applicable data-processing terms permit it.
- Meter input/output tokens and estimated cost per tenant. Stop or downgrade work when tenant spend limits are hit.

## 15. India-specific product configuration

- Default timezone: `Asia/Kolkata`.
- Default currency: `INR`.
- Store timestamps in UTC; display using tenant timezone.
- Use Indian six-digit PIN-code validation where applicable, but do not assume a PIN code means the business can deliver there; compare it with tenant serviceable territories.
- Lead sources must be authorised and retain source/provenance fields.
- Contact discovery is not marketing consent. Store consent evidence separately for WhatsApp/email/other channels.
- Build privacy notice, consent withdrawal, correction/deletion workflows, retention limits and audit trail. Obtain Indian legal review of applicable DPDP obligations and commencement dates before commercial launch.
- Avoid false water-quality, medical, mineral, purity or certification claims in generated content. Require tenant-approved claims/evidence and human approval.

## 16. Authentication, permissions and security

### 16.1 User auth

- Password hashing: Argon2id.
- Access tokens: short-lived; refresh tokens rotated and stored hashed.
- Cookie-based web session: `Secure`, `HttpOnly`, `SameSite=Lax` or stricter, CSRF protection for state-changing requests.
- Enforce RBAC by tenant role; add scopes for developer credentials.
- MFA should be added before SaaS general availability.

### 16.2 OAuth integrations

- Use distinct OAuth clients/redirect URIs for Meta and Google.
- Verify OAuth `state`; use PKCE where provider flow supports it.
- Store token ciphertext using envelope encryption; key outside database.
- Refresh token safely and handle token revocation/reconnect.
- Request least-privilege scopes and explain permissions during connection.

### 16.3 API/MCP hardening

- HTTPS only.
- Validate `Host` and allowed origins; use MCP SDK DNS-rebinding protections.
- Rate limit by tenant, credential and IP.
- Use request size limits and schema validation.
- CORS: explicit dashboard origins only; no wildcard origins with credentials.
- Do not store secrets in frontend local storage.
- Keep MCP, API, database, Redis and status interfaces separately protected.
- Audit all write tools, publishing actions, comment replies and credential changes.
- Add dependency vulnerability scanning and secret scanning to CI.
- Test tenant isolation and IDOR across every endpoint/tool.

## 17. VPS sizing and operations

### Initial VPS target

- 2 vCPU
- 8 GB RAM
- 100 GB NVMe
- Ubuntu 24.04 LTS
- Server located in India or a nearby region after latency/data residency review

Do not run a large model locally. The VPS runs the CRM, database, queue, MCP server, media processing and integrations; an external LLM API provides generation.

### VPS setup checklist

1. Create non-root administrator and install SSH public key.
2. Disable password SSH after verifying key access; restrict SSH to admin IP/VPN where practical.
3. Enable UFW: allow 80/443 and restricted 22 only. Do not open 5432 or 6379.
4. Install Docker Engine and Compose plugin from official Docker repository.
5. Configure automatic security updates and Fail2ban.
6. Create deployment directory and `.env` with `chmod 600`.
7. Set DNS A/AAAA records for app/api/mcp hosts.
8. Test `docker compose config` and `docker compose build`.
9. Run migrations as a one-off release job.
10. Deploy and check `/health/live`, `/health/ready`, MCP health and TLS.
11. Configure remote encrypted backups and test restore.
12. Configure monitoring and alerts.

### Backup policy

- Daily encrypted PostgreSQL logical backup (`pg_dump -Fc`) to off-server S3-compatible storage.
- Retention starting point: 7 daily, 4 weekly, 3 monthly backups.
- Back up object storage metadata/configuration and critical encryption-key recovery procedure separately.
- Test restore monthly into a separate disposable database.
- Do not put the only backup on the VPS or in the same provider account without versioning/credentials separation.

## 18. Development roadmap and task breakdown

Implement vertical slices with tests. Do not begin social APIs or SaaS billing before authentication, tenancy and audit requirements work.

### Milestone 0 — Repository and developer workflow

- [ ] Create Git repository and branch protection.
- [ ] Add frontend/backend/infrastructure folder layout.
- [ ] Add `.env.example`, `.gitignore`, README and coding standards.
- [ ] Add lint/format/type/test commands.
- [ ] Add CI for Python, frontend, migrations and Docker build.
- **Acceptance:** clean clone can run local development stack with sample tenant.

### Milestone 1 — Infrastructure and identity

- [ ] Build Dockerfiles and Compose stack.
- [ ] Configure PostgreSQL app role and Redis auth.
- [ ] Build FastAPI `/health/live` and `/health/ready`.
- [ ] Build Next.js shell/navigation.
- [ ] Implement user registration/login/logout/refresh.
- [ ] Implement tenant and membership models.
- [ ] Implement tenant middleware/context and PostgreSQL RLS.
- [ ] Add cross-tenant isolation integration tests.
- **Acceptance:** two tenants and users cannot read/update one another's data using REST, MCP or workers.

### Milestone 2 — CRM and business profile

- [ ] Business profile and industry configuration.
- [ ] Product catalogue, variants and price tiers.
- [ ] Customers and contacts.
- [ ] Leads and pipeline statuses.
- [ ] CSV import/export and deduplication.
- [ ] Lead source/provenance fields.
- [ ] Consent records and suppression list.
- **Acceptance:** owner can import a customer list, deduplicate it, filter it and manage a lead pipeline.

### Milestone 3 — AI service and lead qualification

- [ ] LLM provider interface and one initial provider adapter.
- [ ] Structured generation with Pydantic validation.
- [ ] Lead scoring based on evidence and deterministic rules.
- [ ] Message and quote drafting.
- [ ] Prompt injection and tool allowlist tests.
- [ ] Usage/cost metering and tenant budget caps.
- **Acceptance:** model can draft but cannot send a message or change prices without backend policy approval.

### Milestone 4 — WhatsApp/email/Calendar

- [ ] Google OAuth connection and secure token store.
- [ ] Calendar availability and create/update/cancel meeting.
- [ ] Meeting confirmation reference workflow.
- [ ] Google Calendar idempotency and reminder handling.
- [ ] WhatsApp Cloud API onboarding/webhooks/templates/opt-in tracking.
- [ ] Gmail integration or first-party email provider adapter.
- **Acceptance:** confirmed customer appointment creates one event only; WhatsApp send is blocked without valid channel permission/template rules.

### Milestone 5 — Social content studio and Meta onboarding

- [ ] Meta app setup and development-mode integration.
- [ ] OAuth state/PKCE, Page discovery and Instagram Professional account discovery.
- [ ] Token encryption and reconnect/disconnect.
- [ ] Social account list and connection-health UI.
- [ ] Media upload to S3-compatible storage.
- [ ] AI captions/hashtags/content brief.
- [ ] Product-image template and FFmpeg Reel assembly.
- [ ] Post variants for Instagram and Facebook.
- [ ] Content approval UI with immutable approval hash.
- **Acceptance:** generated post cannot publish until a tenant owner/editor approves the exact content version.

### Milestone 6 — Social publishing and comments

- [ ] Instagram image/carousel/Reel provider adapter (within currently supported publishing formats/limits).
- [ ] Facebook Page post/photo/video provider adapter.
- [ ] Celery scheduled publishing and retry/idempotency.
- [ ] Meta webhook verification and event dedupe.
- [ ] Instagram/Facebook owned-post comment ingestion where supported.
- [ ] Comment classifier and auto-reply allowlist.
- [ ] Approval queue for sensitive/low-confidence replies.
- [ ] Third-party comment draft UI; only submit if official API and permissions allow.
- [ ] Social analytics ingestion.
- **Acceptance:** own-post FAQ comment can be auto-replied under policy; sensitive comment is escalated; content on unowned posts is never auto-commented.

### Milestone 7 — REST developer console and MCP

- [ ] Generate and revoke scoped API keys.
- [ ] Hash keys with pepper and show plaintext only once.
- [ ] Add REST scopes/rate limits/usage logs.
- [ ] Implement OAuth 2.1 Authorization Code + PKCE or integrate reviewed provider.
- [ ] Implement MCP v2 Streamable HTTP server.
- [ ] Implement token verifier/resource metadata and scope checks.
- [ ] Register MCP tools/resources/prompts from this spec.
- [ ] Add idempotency for writes and audit trail for every tool.
- [ ] Test with MCP Inspector and at least two independent MCP hosts.
- **Acceptance:** an external MCP client can discover tools, read tenant-scoped data, and is blocked from actions outside its granted scopes.

### Milestone 8 — SaaS and release hardening

- [ ] Tenant onboarding wizard and business-type templates.
- [ ] Subscription/usage metering and Razorpay integration.
- [ ] Admin console, support access audit and suspension.
- [ ] Privacy/consent export/delete flows.
- [ ] Load, failure, restore and security tests.
- [ ] Meta App Review and Google OAuth production verification as required.
- [ ] Production observability and support runbook.
- **Acceptance:** a second independent business can self-onboard without seeing or using the owner's data/accounts.

## 19. MVP acceptance checklist

- [ ] A user can create a workspace and invite another user with a role.
- [ ] All tenant-owned data is protected by RLS.
- [ ] Products and pricing can be configured.
- [ ] Leads can be imported from CSV and source-tracked.
- [ ] Duplicate lead detection works.
- [ ] AI qualification includes evidence and unknowns.
- [ ] AI drafting is separate from message sending.
- [ ] WhatsApp sends are blocked unless consent and current template/window rules are satisfied.
- [ ] Confirmed meetings are synced idempotently to Google Calendar.
- [ ] Instagram/Facebook accounts connect using supported official OAuth flows.
- [ ] Every scheduled social post has an approved content hash/version.
- [ ] Editing an approved post invalidates approval.
- [ ] Publishing worker handles partial failure and does not double-publish.
- [ ] Own-post comments can be ingested where provider supports them.
- [ ] Comment auto-replies obey confidence/rate/policy settings.
- [ ] No mass commenting on unrelated accounts is implemented.
- [ ] REST API keys are scoped, hashed, expirable and revocable.
- [ ] MCP OAuth discovery and Streamable HTTP work with an MCP Inspector.
- [ ] MCP tools enforce tenant and scope checks.
- [ ] API/MCP write actions are audit logged.
- [ ] Daily encrypted off-server backups work and restore is tested.
- [ ] Monitoring alerts when API, workers, DB or queue fail.

## 20. Verified platform constraints (checked 1 December 2026)

These are important implementation gates, not assumptions to work around:

- **MCP:** The official Python SDK documentation describes the v2 stable line, Streamable HTTP, `MCPServer`, `TokenVerifier` and `AuthSettings`. The SDK implements the MCP resource-server side; it verifies bearer tokens but does not itself provide the login/consent/token-issuing authorization server. Use a separate established identity provider or a separately security-reviewed authorization-server implementation. Keep the protected-resource metadata route available.
- **Meta Graph API:** The current Meta Graph API reference consulted on 1 December 2026 identifies `v27.0` as the latest Graph API version. Keep this in configuration and re-check the version and endpoint-specific permissions before implementation/release. WhatsApp API versioning must be checked independently.
- **Instagram comments:** Meta's current Instagram webhook documentation explicitly says Reels are not supported for Instagram comment webhooks. Therefore real-time comment-webhook automation on Reels is out of MVP scope unless Meta later documents support. The UI must show the limitation honestly; do not substitute scraping or browser automation.
- **Instagram webhook eligibility:** Real-time Instagram comment webhooks require configured subscriptions, the relevant permissions/Advanced Access and App Review, account/Page subscriptions and other eligibility conditions described by Meta. Treat them as production launch dependencies, not merely a code task.
- **Facebook Page publishing/replies:** The Page Feed and comments endpoints require the corresponding Page access token, Page tasks/roles and permissions (for example `pages_manage_posts`, `pages_read_engagement`, and `pages_manage_engagement`, depending on the action). The connected user must actually be authorised to perform the requested Page task.
- **MCP client compatibility:** Direct MCP connection requires the AI host to support MCP as a client and the chosen remote transport/auth flow. REST/OpenAPI is the fallback for non-MCP clients. A scoped API key is not automatically usable by every MCP host; prefer OAuth discovery/PKCE for broad compatibility.

## 21. Agent execution instructions

The coding agent receiving this file must follow these rules:

1. Read this document fully before creating files.
2. Convert the milestones into small tasks and implement Milestones 0–2 first. Do not jump directly to social publishing or MCP write tools.
3. Create an `IMPLEMENTATION_STATUS.md` that records completed tasks, test results, blockers and next tasks. Keep it updated.
4. Before adding a dependency, check its current maintenance/security status and pin the tested version.
5. Generate Alembic revisions; do not edit an already-applied migration. Add a new migration for changes.
6. Run unit, integration, type, lint, migration-upgrade and migration-downgrade tests after each milestone.
7. Never put real API keys, passwords, access tokens, private customer data or production `.env` values in Git, logs or test fixtures.
8. Do not bypass OAuth, Meta App Review, platform terms, customer consent or human social-content approval to make a demo work.
9. If a platform API does not support a requested action, mark the feature as unsupported/limited and explain the limitation. Do not substitute scraping or browser automation.
10. Return a summary of files created, migrations applied, commands run, tests passed/failed and remaining blockers after each implementation task.
11. Ask the owner before creating paid cloud resources, buying a domain, enabling paid APIs or publishing real social content.
12. Treat this document as the source of truth unless the product owner explicitly changes a decision.

## 22. Official documentation and references

The implementation agent must re-check these references when coding because API permissions, supported versions, review requirements and provider limits can change.

### MCP

- MCP Python SDK v2: https://py.sdk.modelcontextprotocol.io/
- MCP SDK tools: https://py.sdk.modelcontextprotocol.io/servers/tools/
- MCP SDK authorization / TokenVerifier: https://py.sdk.modelcontextprotocol.io/run/authorization/
- Mounting Streamable HTTP in ASGI: https://py.sdk.modelcontextprotocol.io/run/asgi/
- MCP Python SDK repository: https://github.com/modelcontextprotocol/python-sdk

### Meta / Instagram / Facebook

- Instagram API official Meta Postman collection: https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api
- Instagram webhook setup: https://developers.facebook.com/docs/graph-api/webhooks/getting-started/webhooks-for-instagram
- Instagram webhook reference (explicitly states Reels are not supported for Instagram comment webhooks): https://developers.facebook.com/docs/graph-api/webhooks/reference/instagram
- Graph API version/changelog (v27.0 is shown as the latest version in the current Meta reference consulted on 1 December 2026): https://developers.facebook.com/docs/graph-api/changelog/v27.0
- Facebook Page Feed publishing requirements: https://developers.facebook.com/docs/graph-api/reference/page/feed/
- Graph API object comments and reply permissions: https://developers.facebook.com/docs/graph-api/reference/object/comments/
- Facebook Page webhook setup: https://developers.facebook.com/docs/graph-api/webhooks/getting-started/webhooks-for-pages/
- Facebook Page Feed API: https://developers.facebook.com/docs/graph-api/reference/page/feed/
- Meta Page comment API: https://developers.facebook.com/docs/graph-api/reference/object/comments/
- Instagram API changelog: https://developers.facebook.com/docs/instagram/platform/instagram-api/changelog/

### Google

- Google Calendar create events: https://developers.google.com/workspace/calendar/api/guides/create-events
- Google OAuth scopes: https://developers.google.com/identity/protocols/oauth2/scopes
- Gmail API: https://developers.google.com/workspace/gmail/api

### Other infrastructure

- FastAPI: https://fastapi.tiangolo.com/
- SQLAlchemy: https://docs.sqlalchemy.org/
- Alembic: https://alembic.sqlalchemy.org/
- Celery: https://docs.celeryq.dev/
- Docker Compose: https://docs.docker.com/compose/
- Caddy: https://caddyserver.com/docs/

---

**End of implementation blueprint.**
