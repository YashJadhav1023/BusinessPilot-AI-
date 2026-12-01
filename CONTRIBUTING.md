# Coding standards

## Workflow
- Work on a feature branch. `main` is protected; changes land through a pull request with
  green CI.
- Write a failing test first, then the code. Bug fixes start with a test that reproduces the bug.
- Keep changes small and focused. No speculative features.

## Backend (Python 3.12)
- Format and lint with ruff (`ruff format`, `ruff check`); type-check with `mypy app scripts`.
- Business rules live in service modules. REST routes (and later MCP tools) call the same
  services; they do not hold complex SQL or provider calls.
- Every database access goes through `Database.transaction(...)` / `Database.for_identity(...)`,
  which sets the RLS context. Never take `tenant_id` from a request body, query or tool input.
- Every new tenant-owned table needs: `tenant_id NOT NULL`, `UNIQUE (tenant_id, id)`,
  composite foreign keys to other tenant tables, `ENABLE` + `FORCE ROW LEVEL SECURITY` and a
  `tenant_isolation` policy. `tests/test_migrations.py` fails if any table lacks forced RLS.
- Schema changes are new Alembic revisions. Never edit an applied migration. Every revision
  has a working `downgrade()`; the test suite runs upgrade, downgrade and upgrade again.
- Write an audit row (`app.audit.record`) in the same transaction as every write.
- Return safe error messages. No stack traces, tokens or secrets in responses or logs.

## Frontend (Next.js + TypeScript)
- `npm run lint`, `npm run typecheck`, `npm run build` must pass.
- Keep the access token in memory only. Never put secrets in `NEXT_PUBLIC_*` variables.

## Secrets
- Never commit `.env`, keys, tokens, passwords or real customer data, including in tests.
- `.env.example` holds placeholders only.

## Dependencies
- Check maintenance and security status before adding one. Versions are pinned by
  `backend/uv.lock` and `frontend/package-lock.json`.
