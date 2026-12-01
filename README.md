# BusinessPilot AI

Multi-tenant B2B sales and marketing automation SaaS. The first tenant is a wholesale
packaged-drinking-water business in India. The design and all product decisions are in
[BUSINESSPILOT_AI_IMPLEMENTATION_BLUEPRINT.md](BUSINESSPILOT_AI_IMPLEMENTATION_BLUEPRINT.md),
which is the source of truth. Progress is tracked in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

Nothing is deployed. Milestones 0-2 are implemented: repository and tooling, identity and
tenancy with PostgreSQL row-level security, and the CRM.

## Layout

| Path | What it is |
|---|---|
| `backend/` | FastAPI modular monolith, Celery tasks, Alembic migrations, tests |
| `frontend/` | Next.js dashboard |
| `infrastructure/` | Docker Compose stack, Caddyfile, PostgreSQL role bootstrap |
| `scripts/` | Local PostgreSQL for development and tests |
| `.github/workflows/ci.yml` | Lint, types, tests, migrations, audits, Docker builds, secret scan |

## Local development (no Docker needed)

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/), Node.js 22, and PostgreSQL 16
server binaries (on Windows, unpack the EDB "binaries" zip to `%USERPROFILE%\.local\pgsql16`).

```powershell
# 1. Local PostgreSQL on 127.0.0.1:55432 (data in .localdb/, git-ignored)
.\scripts\dev-db.ps1            # Linux/macOS: ./scripts/dev-db.sh

# 2. Backend
cd backend
uv sync
Get-Content ..\.localdb\dev.env | % { $k,$v = $_ -split '=',2; Set-Item "Env:$k" $v }
$env:APP_ENV="development"; $env:AUTH_COOKIE_SECURE="false"; $env:CELERY_TASK_ALWAYS_EAGER="true"
$env:APP_SECRET_KEY="<32+ random chars>"; $env:JWT_SIGNING_KEY="<32+ random chars>"
uv run alembic upgrade head
uv run python -m scripts.seed_sample --email demo@example.com   # sample tenant
uv run uvicorn app.main:create_app --factory --reload --port 8000

# 3. Frontend (another terminal)
cd frontend
npm ci
$env:NEXT_PUBLIC_API_BASE_URL="http://localhost:8000/v1"; npm run dev
```

API docs (development only): http://localhost:8000/docs

## Checks

```powershell
cd backend
uv run ruff check . ; uv run ruff format --check . ; uv run mypy app scripts
uv run pytest -q                  # needs the local PostgreSQL from step 1

cd ../frontend
npm run lint ; npm run typecheck ; npm run build
```

The test suite runs against real PostgreSQL. It creates a throwaway database and roles per
run, applies migrations as the migrator role and runs the app as the restricted app role.
In CI the database comes from a `postgres:16` service (`TEST_PG_ADMIN_URL`).

## Security model in one screen

- Every tenant-owned row has `tenant_id`. PostgreSQL RLS is enabled and forced on every table.
- The API sets `app.tenant_id` / `app.user_id` with `SET LOCAL` per transaction, from the
  signed token plus a live membership check. Request bodies cannot pick a tenant.
- Three database roles: bootstrap superuser (init only), migrator (owns schema, runs
  Alembic), app (runtime, DML only, owns nothing, cannot alter or disable RLS).
- References between tenant rows use composite `(tenant_id, id)` foreign keys.
- Passwords use Argon2id. Access tokens last 15 minutes. Refresh tokens are HttpOnly
  SameSite=Strict cookies, stored as HMAC hashes, rotated on use, and a replayed token
  revokes the whole session family.
- `audit_logs` is append-only (enforced by a trigger).
- CSV exports neutralise spreadsheet formulas.

## Production deployment (not done yet)

See blueprint sections 6 and 17. In short: copy `.env.example` to `.env`, fill every
placeholder, `docker compose -f infrastructure/compose.yaml build`, run
`docker compose -f infrastructure/compose.yaml --profile release run --rm migrate`, then `up -d`.
Ask the owner before creating any paid resource or domain.
