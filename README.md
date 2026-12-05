# SriNamo Farms Resort - Property Management System

## Quick Start

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running
- [Python 3.12+](https://www.python.org/downloads/) (for local dev)
- [Node.js 22+](https://nodejs.org/) (for frontend only)

### Option 1: Full Docker (everything in containers)

```bash
# 1. Clone and enter project
cd SriNamoFarms_Booking

# 2. Create .env from example
cp .env.example .env

# 3. Start everything (Postgres, Redis, MinIO, Backend, Frontend, n8n, Nginx)
docker-compose up -d

# 4. Wait for services to be healthy (~30 seconds), then run migrations + seed
# The backend creates the tables and seeds itself on first start.
```

**Done. Open http://localhost:8088 in your browser.**

### Option 2: Docker for DB/Redis + Local Dev (recommended for development)

**Terminal 1 - Start infrastructure:**
```bash
docker-compose up -d postgres redis minio n8n
```

**Terminal 2 - Backend (Python + FastAPI):**
```bash
cd backend
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements.txt
python seed.py
python -m uvicorn app.main:app --reload --port 3000
```

**Terminal 3 - Frontend:**
```bash
cd frontend
npm install
npm run dev
```

**Done. Open http://localhost:5173 in your browser.**

> For local dev, update `.env` to use `localhost` instead of container names:
> ```
> DATABASE_URL=postgresql://srinamo:srinamo_secret_change_me@localhost:5432/srinamo_pms
> REDIS_HOST=localhost
> MINIO_ENDPOINT=http://localhost:9000
> ```

---

## Login Credentials

| Role | Email | Password |
|------|-------|----------|
| Admin | admin@srinamo.com | admin123 |
| Receptionist | reception@srinamo.com | reception123 |

---

## Services & Ports

| Service | URL | Purpose |
|---------|-----|---------|
| Frontend | http://localhost:5173 | React PMS Dashboard |
| Backend API | http://localhost:3000/api | FastAPI REST API |
| API Docs | http://localhost:3000/docs | Swagger UI (auto-generated) |
| Nginx | http://localhost:8088 | Reverse proxy (production) |
| n8n | http://localhost:5678 | WhatsApp automation workflows |
| MinIO Console | http://localhost:9001 | File storage admin |
| PostgreSQL | localhost:5432 | Database |
| Redis | localhost:6379 | Cache |

---

## Useful Commands

```bash
# View logs
docker-compose logs -f backend
docker-compose logs -f frontend

# Generate new migration after schema changes
cd backend && python -m alembic revision --autogenerate -m "description"

# Apply migrations
cd backend && python -m alembic upgrade head

# Stop everything
docker-compose down

# Stop and remove all data
docker-compose down -v
```

---

## Database lifecycle

A fresh database is created by `python seed.py`: it runs `create_all`, then stamps Alembic at head only when `alembic_version` is missing or empty. An existing database is updated with `alembic upgrade head` only. Do not stamp a database that already has a version row.

New schema changes are new revisions after `003_partner_geo`. Do not edit `001`, `002`, or `003`. Every revision includes `downgrade()`.

## Upgrading the server

When a release adds a database migration (this one adds `008_pricing_config`), run the migration once before starting the new backend:

```bash
git pull
docker compose build backend worker
docker compose run --rm backend python -m alembic upgrade head
docker compose up -d
```

If you skip the migration, the backend stops at start-up and prints the exact command to run. Take a backup first (see below).

## Pricing rules

- A booking is charged **day package price x paying guests x days**. 10 Dec to 12 Dec is 2 days; a same-day visit is 1 day.
- Children below the free age (Settings > Resort Info, default 5) are free. From that age they pay the adult rate.
- Add-ons: *Flat* = price x quantity, *Per person* = price x people, *Per unit per day* = price x quantity x days (extra bedding, Rs 50). An add-on with *Stock per day* (extra bedding: 40) is refused once that day's stock is used.
- Admin changes packages, add-ons, durations and stock in Settings. Restarting the backend never resets them.
- Cancelled and no-show bookings owe nothing unless an admin adds a *Cancellation fee* line; any advance above that is refunded by an admin.
- Reception cannot check out a guest who still owes money, cannot take more than the bill, and cannot check in a stay before its start date. An admin can override the check-out.

## Tests

`pytest` creates rooms, guests and bookings in the database it runs against. Run it only against a throw-away database, for example a separate Compose project: `docker compose -p srinamo_test up -d`, then `docker compose -p srinamo_test exec backend python -m pytest`. Never run it against the live database.

## Backup

ID files, invoice PDFs, and call recordings stay on disk under `/app/uploads`. That directory is the named volume `uploads_data` (`srinamo_crm_uploads_data` on this project). Paths inside it do not change: `/app/uploads/id-documents`, `/app/uploads/invoices`, and `/app/uploads/call-recordings`. Recordings are not deleted automatically. A database dump does not include these files. Back up both. The volume survives a backend container recreate. It does not survive `docker volume rm` or `docker compose down -v`.

Postgres:

```bash
docker compose exec -T postgres pg_dump -U srinamo srinamo_pms > srinamo-backup.sql
```

Private uploads. This copy includes `id-documents`, `invoices`, and `call-recordings`:

```bash
docker compose cp backend:/app/uploads ./srinamo-uploads-backup
```

Restore Postgres into an empty database, then put the files back. The copy writes into the volume through the running container. The backup folder must contain those three directories directly, not an extra `uploads` wrapper.

```bash
docker compose exec -T postgres psql -U srinamo srinamo_pms < srinamo-backup.sql
docker compose cp ./srinamo-uploads-backup/. backend:/app/uploads
```

### First time this volume is attached

Do this before `docker compose up` recreates the backend. Recreating first mounts an empty volume over `/app/uploads` and drops the files that were only in the old container layer.

From the repo root, with the current backend still running:

```bash
docker compose cp backend:/app/uploads ./srinamo-uploads-backup
docker volume create srinamo_crm_uploads_data
docker run --rm -v srinamo_crm_uploads_data:/dest -v "${PWD}/srinamo-uploads-backup:/src" alpine sh -c "cp -a /src/. /dest/"
docker compose up -d backend
```

If `./srinamo-uploads-backup` is already a current copy, skip the first line. After the backend is up, `id-documents` and `call-recordings` are still those paths inside `/app/uploads`.

There is no scheduled backup job. Run the dump and the uploads copy on a cadence you control.

## WhatsApp

Staff buttons in the CRM enqueue a message, check consent and DND, then POST to `{N8N_WEBHOOK_BASE}/{templateKey}` with `X-Webhook-Secret` when `WHATSAPP_ENABLED=true`. Import `n8n/workflows/booking-confirmation.json`, `checkin-reminder.json`, and `review-ask.json`. The send step is a placeholder: connect your own WhatsApp node in n8n. No Meta token is required in the PMS. When the flag is false, the outbox row is skipped.

`N8N_BLOCK_ENV_ACCESS_IN_NODE=false` lets Code nodes read `$env` (used for `N8N_WEBHOOK_SECRET`). Only trusted admins may edit n8n workflows.

## Tech Stack

- **Frontend**: React 19 + TypeScript + Vite + Tailwind CSS + shadcn/ui + Recharts
- **Backend**: FastAPI (Python) + SQLAlchemy 2.0 async + asyncpg + Alembic + python-jose JWT
- **Database**: PostgreSQL 16 + Redis 7
- **Storage**: MinIO (S3-compatible)
- **Task Queue**: arq (async, Redis-backed)
- **Automation**: n8n (WhatsApp workflows)
- **Infra**: Docker Compose + Nginx
