# Runbook — Roma Fiorita API

## Local development

```bash
docker compose up -d postgres redis
cd backend
cp .env.example .env
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
python seed.py
uvicorn app.main:app --reload       # http://localhost:8000/healthz
# worker (optional, needs Redis):
arq app.workers.arq.WorkerSettings
```

Tests / checks: `pytest`, `ruff check .`, `mypy app`.
Regenerate the client schema after API changes: `python -m scripts.export_openapi`
(commit `openapi.json`; `test_openapi_snapshot` fails on unintended drift).

## Deploy (Render, Frankfurt)

Blueprint = `render.yaml` (API web + arq worker + Postgres 16 + Redis). The API
`preDeployCommand` runs `alembic upgrade head` then `python -m scripts.create_owner`.
Health check: `/healthz` (readiness incl. DB: `/readyz`).

### First deploy (checklist)

All three apps must live on **subdomains of one domain** (`romafiorita.com`, `admin.`, `api.`).
Login cookies are `SameSite=Lax` on `.romafiorita.com`; on `*.onrender.com` /
`*.workers.dev` they count as different sites and admin + customer login silently fail.

1. **Render → New → Blueprint →** this repo. Fill the `sync: false` prompts:
   - `BOOTSTRAP_OWNER_EMAIL` / `BOOTSTRAP_OWNER_PASSWORD` (≥ 8 chars): your first admin login.
   - `STRIPE_SECRET_KEY` (`sk_test_…`/`rk_test_…` while testing). `STRIPE_WEBHOOK_SECRET`:
     fill after step 3.
   - `AWS_*`, `S3_BUCKET`, `S3_PUBLIC_BASE`: product photo uploads (blank = mock, no uploads).
   - `RESEND_API_KEY`: blank = emails are not sent (customer "forgot password" won't work).
   The worker reads `STRIPE_SECRET_KEY`/`RESEND_API_KEY`/`JWT_SECRET` from the API service.
2. **Custom domain:** API service → Settings → Custom Domains → `api.romafiorita.com`; add the
   CNAME it shows in Cloudflare DNS (**DNS only**, grey cloud, so Render can issue SSL).
3. **Stripe:** Developers → Webhooks → add `https://api.romafiorita.com/webhooks/stripe`,
   events `payment_intent.amount_capturable_updated`, `.succeeded`, `.payment_failed`,
   `.canceled`, `charge.refunded`, `charge.dispute.created`. Copy its signing
   secret into `STRIPE_WEBHOOK_SECRET` on the API service → it redeploys.
4. **Sample products (optional, testing):** API service → Shell → `python seed.py`
   (skips if any product exists).
5. **Check:** `https://api.romafiorita.com/readyz` → `{"status":"ready"}`; sign in at
   `admin.romafiorita.com` with the bootstrap owner; add staff in Settings → Staff & roles.
   Then delete `BOOTSTRAP_OWNER_PASSWORD` from the API env.
6. **Frontends** (Cloudflare, `romafiorita-frontend` repo), production env:
   - storefront: `NEXT_PUBLIC_API_BASE_URL=https://api.romafiorita.com`,
     `NEXT_PUBLIC_USE_MOCKS=false`, `NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY=pk_test_…`
   - admin: `VITE_API_BASE_URL=https://api.romafiorita.com`, `VITE_USE_MOCKS=false`,
     `VITE_STOREFRONT_URL=https://romafiorita.com` (Vite inlines these at build time).

Using different domains (e.g. staging)? Change `COOKIE_DOMAIN`, `CORS_ORIGINS`,
`STOREFRONT_URL`, `PAY_BASE_URL` in the dashboard to match.

Without Redis + worker the API still runs, but unpaid checkouts never release their shift
slot and a missed Stripe webhook is never recovered. Keep both while testing payments.

**Rollback:** redeploy the previous image from the Render dashboard. If a migration must be
reversed, run `alembic downgrade -1` via a one-off shell (only with approval; back up first).

## Migrations

```bash
alembic revision --autogenerate -m "msg"   # needs Postgres up
alembic upgrade head
alembic downgrade -1
```

Pre-deployment the initial migration is squashed/regenerated (ADR 0001); **once deployed,
migrations are append-only and two-step for any drop/rename**. CI verifies
`upgrade → downgrade → upgrade` on real Postgres.

## Common tasks

- **Rotate `JWT_SECRET`**: set a new value in Render → redeploy. All sessions are invalidated
  (tokens fail to verify); staff log in again.
- **Restore DB**: restore the Render Postgres backup, then `alembic upgrade head`.
- **Replay Stripe webhooks** (once Stripe is live): resend from the Stripe dashboard; the
  `stripe_events` table makes processing idempotent.
- **Peak day (Valentine's/Women's Day) checklist**: raise slot `capacity`/`daily_capacity` in
  admin settings and `blocked_dates` as needed; scale the web + worker plans; watch
  `/readyz`, request latency, and the held-payments queue.
- **GDPR request**: `GET /v1/admin/gdpr/export?email=` (access) ·
  `POST /v1/admin/gdpr/delete` (erasure — anonymises PII, keeps financial records).

## Health

- `/healthz` — liveness (process up).
- `/readyz` — readiness (DB reachable). Returns 503 if the DB is down.
