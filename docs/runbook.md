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

## Deploy (AWS Lightsail, Frankfurt) — current

One instance runs everything: `docker-compose.prod.yml` = Caddy (auto-HTTPS) → API +
arq worker + Postgres 16 + Redis. Only ports 80/443 are published. Each `up` runs the
`migrate` service (`alembic upgrade head` + `scripts.create_owner`) before the API starts.

### First deploy

1. **Lightsail → Create instance:** Frankfurt (`eu-central-1`), Linux / Ubuntu 24.04 LTS,
   **$12 plan (2 GB)**. Enable **automatic snapshots**.
2. **Networking:** create + attach a **static IP**. IPv4 firewall: allow only 22, 80, 443
   (TCP) — remove everything else.
3. **DNS (Cloudflare):** `A api` → static IP, **Proxied (orange cloud)**. SSL/TLS mode
   **Full (strict)**. Create an **Origin Certificate** (SSL/TLS → Origin Server, PEM) and
   save it on the server as `deploy/certs/origin.pem` + `deploy/certs/origin.key`
   (`chmod 600` the key; never commit — gitignored). Caddy won't start without them.
4. **On the server:**
   ```bash
   sudo apt update && sudo apt -y upgrade
   curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker ubuntu  # re-login
   sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile \
     && sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   sudo apt -y install unattended-upgrades
   git clone <repo> ~/romafiorita && cd ~/romafiorita
   cp .env.prod.example .env.prod && chmod 600 .env.prod   # fill it in (openssl rand -hex 32)
   docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
   ```
5. **Backups:** `crontab -e` → line from the top of `deploy/backup.sh`. Run it once by hand
   and check `~/backups/`.
6. **Check:** `https://api.romafiorita.com/readyz` → `{"status":"ready"}`; sign in at
   `admin.romafiorita.com`; then blank `BOOTSTRAP_OWNER_PASSWORD` in `.env.prod`.
7. **Frontends:** same as Render step 6 below.

### Everyday

```bash
C="docker compose -f docker-compose.prod.yml --env-file .env.prod"
git pull && $C up -d --build        # deploy (migrations run first)
$C ps                                # status
$C logs -f api worker                # logs
$C exec api python seed.py           # sample products (testing)
$C exec postgres psql -U romafiorita # DB shell
```

**Rollback:** `git checkout <previous sha> && $C up -d --build`. Migrations are not
reverted automatically — `$C run --rm migrate alembic downgrade -1` only with approval,
after a backup.

**Restore:** `$C exec -T postgres pg_restore -U romafiorita -d romafiorita --clean <
~/backups/romafiorita-YYYY-MM-DD.dump`, or restore a Lightsail snapshot to a new instance
and move the static IP.

## Deploy (Render, Frankfurt) — alternative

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
