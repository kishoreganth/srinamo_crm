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

`pytest` creates rooms, guests and bookings in the database it runs against. Run it only against a throw-away database, for example a separate Compose project: `docker compose -p srinamo_test up -d`, then `docker compose -p srinamo_test exec -e SRINAMO_TESTS_ON_DB=srinamo_pms backend python -m pytest`. Never run it against the live database: the suite refuses any database whose name does not end in `_test` unless `SRINAMO_TESTS_ON_DB` names it.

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

## Zoft AI assistant (calls, transcripts, recordings)

The resort's phone and website assistant runs on Zoft. The worker copies its work into the CRM with a read-only Zoft key (it can read this resort's calls and enquiry table, nothing else):

- **Within seconds, and every 2 minutes as a backup:** the assistant's save_enquiry flow calls `POST /api/agent/enquiries/sync` (assistant key) right after saving, and the CRM then pulls new rows itself. New rows of the Zoft table "Enquiries and booking requests" become CRM enquiries (source *AI assistant call* or *AI assistant chat*, status New, follow-up due now). Food preference has its own field.
- **Every minute:** the calls of every assistant listed in `ZOFT_AGENT_ID` / `ZOFT_AGENT_IDS` are saved in **AI calls**, linked to the enquiry saved on that call (Zoft's Call ID). Each call keeps its summary, transcript, what the AI did with its tools (for example the enquiry details it saved), the assistant and the exact version of its instructions, phone-line and AI statuses, billed seconds, any staff call-backs made from Zoft (with their own recordings and transcripts), and a copy of Zoft's own record for audits (internal costs and short-lived links removed). Recordings are copied once into `/app/uploads/call-recordings` (same volume and backups as staff recordings) and turned into small MP3s with ffmpeg (a 4-minute call is about 1 MB). Zoft "Talk here" test calls are skipped.
- Admin and reception can open calls and play recordings. Every transcript opened, recording played and export is logged. Admins get **AI calls > Call log** (filter by action, person and dates; download as CSV), a CSV of the call history, a **Sync runs** tab (every run that copied something, failed or warned, kept 180 days), the sync status with a completeness check (calls Zoft listed but missing from the CRM, and a warning if Zoft's 200-call window may have hidden older calls), and a **Sync now** button.

Setup: put the `ZOFT_*` lines Zoft gives you into `.env` (see `.env.example`), set `ZOFT_SYNC_ENABLED=true`, then run migration `009_zoft_calls` and rebuild (the worker now mounts `uploads_data` and the image includes ffmpeg):

```bash
docker compose build backend worker
docker compose run --rm backend python -m alembic upgrade head
docker compose up -d
```

The key expires once a year; when **AI calls** says Zoft refused the key, ask Zoft for a new one. Nothing is deleted from the CRM when the sync stops.

## AI assistant bookings (availability and unpaid holds)

During a call the Zoft assistant reaches the CRM live through two endpoints, both behind `AGENT_API_ENABLED=true` and the header `x-srinamo-agent-key: AGENT_API_KEY` (48 hex characters; rate limited):

- `POST /api/agent/availability` `{what_for, check_in (YYYY-MM-DD), nights, adults, children}`: free rooms for the party over those dates, with up to two nearby dates when full. Read only.
- `POST /api/agent/reservations` (same fields plus `name, phone, email, food_preference, details, language, call {ultravoxCallId, twilioCallSid, callerNumber}`): picks the fewest rooms that fit, locks them and holds them as `HOLD` inventory blocks linked to a new enquiry (status Follow-up). One reservation per call; a change of plan on the same call moves it. Only real calls (with a call id) hold rooms, so chats and Zoft's publish tests never do. Requests sent as a wedding, event or party are never held (the assistant sends a party that stays overnight in the rooms as a farm stay, with the occasion in the details). The admin gets a "Reservation held" email at once, and the call summary email after the call.

With `AGENT_MIN_GUESTS` set (SriNamo: 10), both endpoints answer `NOT ACCEPTED…` for a smaller group, mentioning that children under the free age (Settings, default 5) are complimentary; nothing is checked or held.

Holds have no expiry: they block the rooms like a booking until staff act. On the enquiry, **Release rooms** gives them back, and marking the enquiry Lost does the same. **Convert to booking** opens the booking form with the held rooms picked; saving the booking (after payment) replaces the hold in the same transaction and marks the enquiry Converted. The calendar shows holds as "Unpaid: <guest>", linking to the enquiry. The assistant never quotes prices or takes payment.

Answers are sentences for the assistant (`AVAILABLE…`, `NOT AVAILABLE…`, `RESERVED (not confirmed, unpaid)…`, `NOT RESERVED…`), with HTTP 200 for anything the caller can fix and 401/503 only for a wrong key or the API being off. In Zoft, the flows "SriNamo check availability" and "SriNamo reserve stay" call these endpoints; if the CRM does not answer they tell the assistant to take an enquiry instead. Going live needs the CRM on a public HTTPS address, with the two flows pointed at it.

## Emails

With `EMAIL_ENABLED=true` and the `ZOFT_EMAIL_*` lines set, the CRM emails through the Zoft "SriNamo CRM emails" flow (it checks the shared secret and sends from the Gmail connected in Zoft):

- **Booking confirmation** to the guest as soon as a booking is saved (dates, guests, rooms, package, add-ons, total, paid and balance).
- **Day-before reminder** to the guest at 09:00 IST (and 17:00 IST for late bookings) for confirmed stays starting tomorrow, once per booking.
- **New-call alert** to the resort email in **Settings > Resort info** when the AI assistant finishes a call: caller, number, what they asked for, summary and a link to the call. It waits up to 3 minutes for the enquiry saved on that call so the details are included.

Guests without an email address are logged as skipped. A failed send is retried every 2 minutes (3 attempts). Admins see every email (sent, failed, skipped), preview it, send it again and send a test under **Emails**. While `EMAIL_TEST_RECIPIENT` is set, every email goes to that inbox instead and its subject says who it was for. An email problem never blocks saving a booking.

## WhatsApp

Staff buttons in the CRM enqueue a message, check consent and DND, then POST to `{N8N_WEBHOOK_BASE}/{templateKey}` with `X-Webhook-Secret` when `WHATSAPP_ENABLED=true`. Import `n8n/workflows/booking-confirmation.json`, `checkin-reminder.json`, and `review-ask.json`. The send step is a placeholder: connect your own WhatsApp node in n8n. No Meta token is required in the PMS. When the flag is false, the outbox row is skipped.

`N8N_BLOCK_ENV_ACCESS_IN_NODE=false` lets Code nodes read `$env` (used for `N8N_WEBHOOK_SECRET`). Only trusted admins may edit n8n workflows.

### Existing bookings by phone

A caller can check, change or cancel a booking they already have. The assistant finds it only by the number they are calling from (the phone server's caller ID, matched on the last ten digits of the guest's or enquiry's phone); a number typed or said never looks anything up.

- `POST /api/agent/bookings/find` `{call {callerNumber}}`: upcoming unpaid holds and confirmed bookings for that number (`FOUND …`, `NONE FOUND …`, `NOT FOUND …`), each with a ref (the booking code, or `HOLD-xxxxxx`).
- `POST /api/agent/bookings/change` `{ref, action (change|cancel), check_in, nights, adults, children, room_type, food_preference, details, call}`:
  - Unpaid holds change at once: new dates, nights, people or room type are planned again under lock (if nothing fits, the old hold stays exactly as it was), food and notes are saved, and a cancellation releases the rooms and marks the enquiry Lost. The `AGENT_MIN_GUESTS` rule applies.
  - Confirmed bookings: food and notes are added to the booking's special requests at once. A change of dates, people or rooms, or a cancellation, becomes a change request for the team: one open enquiry per booking ("Change request from the guest…", linked to the booking, due today). Payment, price differences and refunds stay with staff.
  - Every change emails the resort (kind `booking-change`).

### WhatsApp through Zoft

Set `WHATSAPP_PROVIDER=zoft` to send the same outbox messages through the Zoft flow "SriNamo CRM WhatsApp" instead of n8n. The CRM POSTs `{templateKey, language, to, values {"1": …}, text}` to `ZOFT_WHATSAPP_WEBHOOK_URL` with the header `x-srinamo-secret: ZOFT_WHATSAPP_SECRET`. The flow sends through Twilio and answers with Twilio's message id, which marks the row SENT; failures retry like the n8n route.

- **Approved templates:** WhatsApp only delivers free text inside the guest's 24-hour window, so booking confirmations and reminders need templates approved by WhatsApp. Create them in Twilio (Content templates, English and Tamil, same order of values as the table above) and put their Content SIDs (`HX…`) in the flow's check step. Messages without a template go as plain text.
- **Sender:** for now the Twilio Sandbox (+1 415 523 8886), which only reaches phones that joined it. SriNamo's own WhatsApp number replaces it once registered.
- **Testing:** `WHATSAPP_TEST_RECIPIENT` sends every WhatsApp to that number, marked `[TEST for <guest number>]`.


## Tech Stack

- **Frontend**: React 19 + TypeScript + Vite + Tailwind CSS + shadcn/ui + Recharts
- **Backend**: FastAPI (Python) + SQLAlchemy 2.0 async + asyncpg + Alembic + python-jose JWT
- **Database**: PostgreSQL 16 + Redis 7
- **Storage**: MinIO (S3-compatible)
- **Task Queue**: arq (async, Redis-backed)
- **Automation**: n8n (WhatsApp workflows)
- **Infra**: Docker Compose + Nginx
