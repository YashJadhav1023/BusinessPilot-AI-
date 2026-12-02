# Implementation status

Source of truth: `BUSINESSPILOT_AI_IMPLEMENTATION_BLUEPRINT.md`. Nothing is deployed.
Branch: `feature/m0-m2-foundation`. Last updated: 2026-12-01.

## Summary

| Milestone | State |
|---|---|
| 0. Repository and developer workflow | Done locally. GitHub repo, CI run and branch protection pending (see Blockers) |
| 1. Infrastructure and identity | Done, except the MCP part of the isolation test (MCP is Milestone 7) |
| 2. CRM and business profile | Done |
| Extra (owner request): marketplace lead sources | IndiaMART done (official Pull API); TradeIndia limited until tested with a real account |
| Milestone 1 hardening: staff invites, roles, login throttle | Done |
| 3. AI service and lead qualification | Done in code; AI is off until the owner picks a provider and key |
| Website enquiry form (first-party lead source) | Done (branch `feature/enquiry-form`) |
| 4. Messaging and Calendar | Part 1 (Google Calendar, meetings) done on `feature/m4-calendar`; WhatsApp and email next |
| 5-8 | Not started |

## Milestone 4, part 1: Google Calendar and meetings

- [x] Google OAuth Authorization Code + PKCE (S256), `access_type=offline`. State is random,
      stored as an HMAC in `oauth_states` (10 min, single use, bound to tenant and user);
      the PKCE verifier is encrypted. Least scopes: `calendar.events`, `calendar.freebusy`.
- [x] Tokens stored as one AES-GCM blob per tenant; refreshed when expired; a refused refresh
      marks the connection `error`. Disconnect revokes at Google, then deletes our copy.
- [x] `/v1/meetings`: create (proposed), edit while proposed, confirm, sync, cancel. A meeting
      reaches Google only after staff record the confirmation (channel, note, who, when, and a
      `confirmation_reference`). The Google event id is derived from the meeting id, so a retry
      or double confirm never makes a second event. Events carry 1 h and 1 day reminders.
- [x] `/v1/calendar/availability`: busy blocks only, max 31 days, start before end.
- [x] Fixed: the lead-source scheduler now ignores non-marketplace integrations (Google).
- [x] Dashboard Calendar page. 12 tests (fake Google).
- Owner action to switch on: create a Google Cloud OAuth client (free) and set
  `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`.

OpenQodex review 4 (change `6e86ca5eb151`, separate subagent; no scanner could run on Windows):

| # | Finding | Action |
|---|---|---|
| 1 | major: OAuth callback not tied to the browser that started it (an attacker's link opened by a victim stores the victim's calendar in the attacker's workspace) | Fixed: HttpOnly SameSite=Lax cookie set on connect, its HMAC stored (migration 0009) and required at the callback; the starter must still be owner/admin. Test added. |
| 2 | minor: a cancel during sync left the Google event live | Fixed: the sync result is written under a row lock; if the meeting was cancelled meanwhile, the event is deleted. Test added. |
| 3 | minor: cancel skipped Google after an insert that timed out but succeeded | Fixed: cancel always deletes the fixed event id after any sync attempt. Test added. |

## Website enquiry form

- [x] `/v1/enquiry-forms` (owner/admin): create, list, turn off; each form has a hosted link
      and HTML to paste into the owner's website.
- [x] Public `GET/POST /v1/public/enquiry/{key}` (no login): found only by its public key
      (RLS policy `enquiry_forms_public_key_lookup`, active forms only), then runs in that
      form's tenant context. Submissions go through `create_lead()` (dedupe, suppression);
      a repeat enquiry adds a note to the existing lead.
- [x] Consent recorded only when the visitor ticks WhatsApp/email boxes, with the form as evidence.
- [x] Spam: hidden honeypot field, 10 submissions per IP per form per 15 minutes, length limits,
      phone or email required. Page sends a strict CSP and escapes all text.
- [x] Optional redirect to the owner's thank-you page (http/https URLs only). 11 tests.

OpenQodex review 3 (change `16b8a5f7e2d7`, separate subagent; no scanner could run on Windows):

| # | Finding | Action |
|---|---|---|
| 1 | major: a visitor matching an existing lead by company+city could grant WhatsApp consent for that lead's real number | Fixed: consent is saved only when the lead holds the exact phone/email the visitor typed; the visitor's details go on the lead's timeline instead. Test added. |
| 2 | minor: `PATCH {"active": null}` gave 500 | Fixed: 422 via `PatchModel`. |
| 3 | possible: single opt-in; anyone can tick consent for someone else's number | Accepted for now: double opt-in (confirm by WhatsApp reply) comes with Milestone 4 messaging. |
| 4 | possible: unknown form keys wrote throttle rows | Fixed: the key is checked before anything is written. |
| 5 | possible: submission counter lost updates | Fixed: atomic SQL increment. |

## Milestone 1 hardening (branch `feature/m1-hardening-m3-ai`)

- [x] `/v1/members`: list, invite (link shown once, token stored as HMAC, 72 h expiry), change
      role, remove. Owner role never granted/changed here; only the owner grants admin.
      Removal and role change apply on the next request.
- [x] `/v1/auth/accept-invite`: new users set a password; existing users must enter theirs.
- [x] Login throttle in PostgreSQL: 5 failures per email+IP or 20 per email in 15 min lock for
      15 min (429 + Retry-After). Keys are HMACs; emails are not stored in the throttle table.
- [x] Dashboard: Team page, accept-invite page. 7 tests.
- Invitation emails are not sent yet (Milestone 4); the owner copies the link.

## Milestone 3: AI service and lead qualification

- [x] Provider adapter (`app/ai/providers.py`): OpenAI-compatible JSON mode (works for OpenAI and
      Gemini's OpenAI endpoint), bounded retries with jitter; FakeProvider for tests. Replies are
      never logged, only their length.
- [x] Orchestrator: budget check (daily/monthly INR caps per tenant), Pydantic validation of every
      reply, metering to `ai_usage` (no prompt/reply text stored), customer text fenced in
      `<customer_data>` with tag-like text neutralised, fixed security rules in the system prompt.
- [x] Lead qualification: deterministic, explained points (enquiry source, phone, contact, service
      area by PIN/region, target customer type) plus AI intent signals that count only when the
      AI quotes the lead's own notes; AI effect capped at ±20. Unknowns listed, never guessed.
      Suppressed leads score 0. Works rules-only when AI is off or over budget.
- [x] Lead summary and message drafts. Drafts are never sent; they carry `can_send` from the
      consent/suppression policy; drafts that state a price not in the price list are discarded.
- [x] Quote drafts are pure code from valid price tiers; the request cannot carry a price;
      GST and unknown delivery are stated as notes.
- [x] Phone and email are not sent to the AI provider unless `LLM_SHARE_CONTACT_DETAILS=true`.
- [x] Dashboard: AI panel on the lead page. 10 tests (injection, fake prices, budget, isolation,
      invalid output, adapter retry).
- Owner decision needed: provider, model and price per token (`.env.example`, AI section).

## OpenQodex review 2 (against `ba9849f`, change `2dcf9508eb52`)

No scanner could run on Windows; findings come from the separate reviewer's reading.

| # | Finding | Action |
|---|---|---|
| 1 | critical: public accept-invite checked an existing account's password with no limit (password guessing, account takeover) | Fixed: the public endpoint only creates new accounts. Existing accounts join while signed in (`POST /v1/members/invitations/accept`), and the invite must match their email. Tests added. |
| 2 | major: login throttle check and count were separate (parallel bursts; first-time race gave 500) | Fixed: one atomic upsert counts the attempt before the password check. 12 parallel guesses: at most 5 reach the password check. |
| 3 | major: phones/emails in free-text notes reached the AI provider | Fixed: notes and activity text are masked (`[phone]`, `[email]`) unless `LLM_SHARE_CONTACT_DETAILS=true`. |
| 4 | minor: budget caps did nothing with default zero token prices | Fixed: `LLM_MAX_CALLS_PER_DAY` (default 200) always applies; production refuses to start an AI provider without prices. |
| 5 | minor: budget check raced with parallel calls | Fixed: check + reservation under a per-tenant advisory lock; a `pending` usage row counts at once (migration 0006). |
| 6 | minor: price guard missed "45 rupees", "45/-", "10% off", "discount" | Fixed: more price forms; any percentage or discount/offer wording discards the draft. |
| 7 | possible: invite link can create an account for someone else's email | Accepted until Milestone 4 email verification. Only the workspace that invited can be joined. |
| 8 | possible: anyone can lock a known email for 15 minutes | Accepted trade-off (per-email limit 20); revisit with MFA. |
| 9 | possible: unparseable replies metered as 0 tokens | Fixed: token counts kept from the provider's usage block. |
| 10 | possible: request fields were in the system prompt | Fixed: channel/purpose/language travel inside the fenced data. |

## Marketplace lead sources (owner request, 2026-12-01)

- [x] `/v1/integrations`: connect IndiaMART (CRM key) or TradeIndia (User ID, Profile ID, Key);
      list, disconnect, sync now, run history. Owner/admin only for connect/disconnect.
- [x] Keys are AES-256-GCM encrypted with `TOKEN_ENCRYPTION_KEY`, bound to tenant + provider,
      never returned or logged (httpx URL logging silenced; IndiaMART requires the key in the URL).
- [x] Sync: IndiaMART window = previous end minus 5 min overlap (IndiaMART "Strategy 2"), max 7 days,
      at most once per 5 minutes; each record becomes a lead via the same dedupe/suppression rules,
      keyed by `UNIQUE_QUERY_ID`. Bad optional fields are dropped; unusable records are counted as skipped.
- [x] Automatic: Celery beat every 5 minutes in production; `LEAD_SYNC_LOCAL_POLLER=true` does the
      same inside the API for local runs (`scripts/run-local.ps1`).
- [x] Cross-tenant scheduler path: policy `integrations_scheduler_list` (migration 0003) lists only
      connected integrations when `app.service='lead_sync'`; each sync then runs in its tenant context.
- [x] 10 tests: encryption binding, no plaintext at rest, sync/dedupe/overlap, 5-minute limit, bad key,
      rate limit, network error, TradeIndia mapping, tenant isolation, scheduler path, viewer denied.
- Not possible through official channels: searching all IndiaMART/JustDial buyers. Those APIs only give
  the enquiries your own seller account receives. JustDial has no public seller API; leads come via
  partner CRMs. Scraping is out of scope (blueprint 1.2 and 21.9).

## Milestone 0: repository and developer workflow

- [x] Git repository (`main` + feature branch). Branch protection: pending GitHub repo.
- [x] Folder layout: `backend/`, `frontend/`, `infrastructure/`, `scripts/` (blueprint section 4).
- [x] `.env.example` (placeholders only), `.gitignore`, `.gitattributes`, `README.md`, `CONTRIBUTING.md`.
- [x] Lint/format/type/test: ruff, mypy, pytest (backend); ESLint, tsc, next build (frontend).
- [x] CI `.github/workflows/ci.yml`: backend lint/types/tests on a `postgres:16` service
      (includes migration upgrade/downgrade), pip-audit, frontend lint/types/build/npm audit,
      `docker compose config`, both Docker image builds, gitleaks secret scan. Not run yet: no remote.
- [x] Clean clone runs locally with a sample tenant: `scripts/dev-db.ps1` (or `.sh`),
      `alembic upgrade head`, `python -m scripts.seed_sample` (covered by a test).

## Milestone 1: infrastructure and identity

- [x] `backend/Dockerfile` (non-root, uv lockfile), `frontend/Dockerfile` (multi-stage, non-root, standalone).
- [x] `infrastructure/compose.yaml`: postgres, redis (password via env, healthcheck script), one-off
      `migrate` job, api, worker, single scheduler, web, caddy, optional uptime-kuma. No public DB/Redis ports.
- [x] PostgreSQL roles (`infrastructure/postgres-init/`): bootstrap superuser, migrator (owns schema),
      app (runtime DML only). Neither is SUPERUSER or BYPASSRLS.
- [x] `/health/live`, `/health/ready` (checks DB and Redis).
- [x] Next.js shell: login, register, side navigation, workspace switcher, logout.
- [x] Register / login / logout / refresh / switch workspace; `/v1/me`; `/v1/tenants` CRUD;
      Argon2id; 15-min JWT access token; refresh token in HttpOnly SameSite=Strict cookie, stored as
      HMAC hash, rotated on use, replay revokes the family; refresh needs header `X-BP-CSRF: 1`.
- [x] Tenants, users, memberships with membership-aware RLS; roles owner/admin/manager/sales/marketing/viewer.
- [x] Tenant context: `SET LOCAL app.tenant_id / app.user_id` per transaction, from the signed token
      plus a live session + membership check. Bodies with `tenant_id` are rejected (422).
- [x] RLS enabled and FORCED on every table; composite `(tenant_id, id)` FKs; append-only audit log.
- [x] Isolation tests: database level, REST (every resource, reads/writes/lists/exports) and worker.
- [ ] MCP isolation test: deferred to Milestone 7, where the blueprint builds the MCP server.

## Milestone 2: CRM and business profile

- [x] Business profile and industry; serviceable PIN codes (6-digit check) and regions; business rules.
- [x] Products, variants, quantity price tiers (overlap and range checks); archive instead of delete.
- [x] Customers and contacts; search with escaped wildcards; city/type filters; keyset pagination.
- [x] Leads with pipeline statuses, status-change audit, pipeline counts.
- [x] Dedupe: source reference, phone (Indian numbers normalised), email, company + city. Per tenant.
- [x] CSV import (leads or customers) as a Celery task on the `leads` queue: row errors, in-file and
      existing duplicates, 5 MB / 10,000-row limits, file deleted after processing.
- [x] CSV export of leads and customers with spreadsheet-formula neutralising.
- [x] Source/provenance fields (`source`, `source_reference`).
- [x] Consent records (grant, withdraw) and suppression list; new or existing leads matching a
      suppression become `suppressed`; `app/policy/contact.py::can_contact` for later messaging.

## Migrations

| Revision | Content |
|---|---|
| `0001_identity_tenancy` | RLS helper functions, tenants, users, memberships, business_profiles, user_sessions, audit_logs |
| `0002_crm` | products, product_variants, price_lists, customers, contacts, leads, activities, consent_records, suppression_entries, import_jobs |
| `0003_lead_sources` | integrations (encrypted credentials), workflow_runs, scheduler list policy |
| `0004_invites_throttle` | invitations (token-hash lookup), login_throttle |
| `0005_ai_usage` | ai_usage metering for budget caps |
| `0006_ai_usage_pending` | `pending` status so a call is reserved before it runs |
| `0007_enquiry_forms` | enquiry_forms with public-key lookup policy |
| `0008_calendar` | oauth_states, meetings, `google` integration provider |
| `0009_oauth_browser_binding` | browser binding hash on oauth_states |

Applied to the local dev database (`.localdb`, port 55432). Tested: upgrade to head, downgrade to
0001, downgrade to base, upgrade to head again. The remaining blueprint 11.1 tables (social,
integrations, API keys, OAuth, webhooks, outbox, workflow runs) arrive with the milestones that use them.

## Test results (2026-12-01, Windows, PostgreSQL 16.16, Python 3.12.16)

| Check | Result |
|---|---|
| `uv run pytest -q` | 124 passed |
| `uv run ruff check .` / `ruff format --check .` | clean |
| `uv run mypy app scripts` | no issues (40 files) |
| `pip-audit` (production deps) | no known vulnerabilities |
| `npm run lint` / `npm run typecheck` | clean |
| `npm run build` | passed (16 routes) |
| Live smoke test (uvicorn + dev DB) | `/health/ready` ok, register ok, `/v1/me` ok |
| Docker image builds, `docker compose config` | not run locally (Docker not installed); in CI |
| OpenQodex review (separate subagent) | passed with warnings: 2 major, 7 minor; all handled below |

## OpenQodex review (2026-12-01, against `0675a98`)

Only 1 of 13 scanners could run on Windows (sqllint), so the review was mostly a static
review by the subagent. CI runs gitleaks, pip-audit and npm audit.

| # | Finding | Action |
|---|---|---|
| 1 | major: api/worker/scheduler got superuser and migrator passwords via `env_file` | Fixed: runtime services get an explicit variable list; only `migrate` gets `ALEMBIC_DATABASE_URL`. CI checks it with `jq`. |
| 2 | major: two tabs refreshing at once looked like token theft | Fixed: 30 s reuse grace after rotation; replay after that still revokes the family. Tests both. |
| 3 | minor: import job stuck `queued` if the broker is down | Fixed: job marked failed, file dropped, API returns 503. Test added. |
| 4 | minor: parallel duplicate insert returned 500 | Fixed: insert in a savepoint; on a unique clash the existing lead is returned. Test added. |
| 5 | minor: price overlap ignored validity dates | Fixed: tiers conflict only when quantities and validity periods both overlap. Test added. |
| 6 | minor: register returns 409 for a used email (account enumeration) | Accepted for now. A real fix needs email verification (Milestone 4 email) plus rate limits (Milestone 7). Login does not leak. |
| 7 | minor: passwords were whitespace-trimmed | Fixed: passwords are used exactly as typed. Test added. |
| 8-9 | minor: dev scripts used `Get-Random` for secrets | Fixed: cryptographic RNG. Existing local dev secrets were made before the fix; delete `.localdb` to regenerate (dev only, loopback). |

Four scanner candidates (ruff config, two `noqa` lines, a test subprocess call) were checked and are false positives.

## Decisions and deviations from the blueprint

1. **Separate migrator and app roles.** The blueprint uses one role for both. Here the runtime role
   owns no tables, so even SQL injection cannot `ALTER`/`DISABLE` RLS or `TRUNCATE`. The init
   script also uses `ALTER DEFAULT PRIVILEGES FOR ROLE <migrator>`; without `FOR ROLE` the
   blueprint's grants would not apply to migrated tables.
2. **PyJWT instead of Authlib** for access tokens (Authlib's JOSE module is deprecated). OAuth 2.1
   for MCP (Milestone 7) still needs a reviewed authorization server.
3. **CSRF**: custom header + SameSite=Strict + strict CORS instead of a double-submit cookie,
   because app and api are on different hosts.
4. **API served by `uvicorn app.main:create_app --factory`** so settings load at startup, not import.
5. **Import jobs** are enqueued after commit, not through the outbox table. The outbox (and its
   cross-tenant dispatcher service path) is added with scheduled publishing in Milestones 5-6.
6. **Login rate limiting** is not built yet; it lands with the rate-limit work in Milestone 7.
   Until then, keep the API off the public internet.

## Blockers / needs the owner

- GitHub: [YashJadhav1023/BusinessPilot-AI-](https://github.com/YashJadhav1023/BusinessPilot-AI-)
  (public). Commits are authored with the machine's global git identity.
- Docker is not installed on the dev PC, so image builds and `docker compose config` are checked in CI only.

## Next tasks

1. Get CI green on the pull request, then enable branch protection on `main`.
2. Owner merges the pull request.
3. Milestone 3: LLM provider interface, structured generation, lead scoring, drafting, budgets.
