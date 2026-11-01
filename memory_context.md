# SriNamo Farms Resort PMS - Memory Context

## Project Overview
Full-stack Property Management System for SriNamo Farms Resort & Farm Stays (40 rooms).
Internal tool for Admin + Receptionist. No guest-facing portal.
- **Backend**: FastAPI (Python) + SQLAlchemy 2.0 async + asyncpg + Alembic + PostgreSQL 16 + Redis 7 (port 3000)
- **Frontend**: React 19 + TypeScript + Vite + Tailwind CSS + shadcn/ui (port 5173)
- **Infra**: Docker Compose (Postgres, Redis, MinIO, n8n, Nginx) | 7 services
- **Automation**: n8n (self-hosted) for WhatsApp workflows
- **Payments**: Razorpay (online) + manual recording (cash/UPI/card)
- **Storage**: MinIO (S3-compatible) for ID documents and invoice PDFs

## Backend Migration: NestJS -> FastAPI Python (2026-06-02)
- Migrating from NestJS/TypeScript to FastAPI/Python
- ORM: Prisma Client Python (reusing existing schema.prisma, fully async)
- Task Queue: arq (async, Redis-backed, replaces BullMQ)
- No Node.js dependency -- Prisma engine is Rust binary
- README.md updated with Python dev setup instructions
- schema.prisma: generator changed to prisma-client-py with enable_experimental_decimal=true
- Auth endpoint working: POST /api/auth/login, GET /api/auth/me (bcrypt direct, not passlib)
- Seed script: backend/seed.py (Python, uses prisma Json() for JSON fields)
- Frontend login page: added quick-select toggle for Admin/Receptionist credentials
- DB migrated and seeded: 2 users, 4 room types, 40 rooms, 22 menu items, 4 activities
- PATH note: prisma-client-py.exe in C:\Users\kisho\AppData\Roaming\Python\Python311\Scripts (needs PATH or python -m prisma)
- Routers created: rooms.py, room_types.py, guests.py (with schemas/rooms.py), restaurant.py, housekeeping.py, activities.py, bookings.py, pricing.py, billing.py, reports.py, notifications.py, users.py
  - rooms: CRUD, availability check (date-range conflict detection), status board, by-type filter
  - room_types: CRUD with Json fields (amenities/images), delete protection if rooms exist
  - guests: CRUD with pagination, search (multi-field OR), guest history (bookings+payments), soft-delete aware
  - restaurant: Menu CRUD, food orders (room service/dine-in/walk-in), kitchen display endpoint, auto folio integration on order
  - housekeeping: Task CRUD, board view (rooms with pending tasks), auto room status update on cleaning completion
  - activities: Activity catalog CRUD, activity booking with capacity check per day, auto folio integration
  - bookings: Full lifecycle (CONFIRMED->CHECKED_IN->CHECKED_OUT), calendar, today arrivals/departures, conflict detection, auto folio creation, webhook triggers, booking code generation (SNF-YYYYMMDD-NNN), rate plan-based pricing
  - pricing: Rate plans CRUD (admin-only create/update/delete), day type (WEEKDAY/WEEKEND/ALL), priority-based
  - billing: Folio CRUD, payments (CASH/UPI/CARD/RAZORPAY/BANK_TRANSFER), payment summary with balance, GST invoice generation (6%+6% or 9%+9% based on tariff <=7500), invoice numbering (SNF-INV-FYFY-NNNNN)
  - reports: dashboard KPIs (occupancy, revenue, arrivals/departures, room status), occupancy/revenue/food-sales/guest-analytics reports
  - notifications: test webhook endpoint (POST to n8n)
  - users: Staff CRUD (admin-only), create/list/get/update/deactivate, bcrypt password hashing

## Backend Architecture (Created: 2026-06-02)

### 13 Modules (migrating to FastAPI routers/services)
- **auth**: JWT login/refresh + RBAC (Admin/Receptionist) via python-jose
- **users**: Staff CRUD (admin only)
- **rooms**: Room types CRUD + room inventory + status board + availability check
- **guests**: CRM with ID upload (Aadhaar/PAN/Passport/DL/Voter) to MinIO, search, birthday query
- **bookings**: Full lifecycle (confirm->checkin->checkout), calendar data, auto folio creation, conflict detection
- **pricing**: Rate plans (seasonal/weekday/weekend), priority-based price calculation per night
- **billing**: Folio tracking, payments, GST invoicing (6%+6% or 9%+9% based on tariff), invoice generation
- **restaurant**: Menu CRUD, food orders (room service/dine-in/walk-in), kitchen display, auto folio integration
- **housekeeping**: Room status board, task CRUD, auto-create cleaning task on checkout
- **activities**: Activity catalog + booking with capacity check, auto folio integration
- **reports**: Dashboard KPIs, occupancy/revenue/food-sales/guest-analytics reports
- **notifications**: n8n webhook triggers on booking events (confirmed/checkin/checkout/cancelled)
- **prisma**: Global PrismaService wrapping PrismaClient

### Prisma Schema: 16 models, 13 enums
Key models: User, RoomType, Room, Guest, Booking, RatePlan, Payment, Invoice, FolioItem, MenuItem, FoodOrder, FoodOrderItem, HousekeepingTask, Activity, ActivityBooking

### Seed Data
- Admin: admin@srinamo.com / admin123
- Receptionist: reception@srinamo.com / reception123
- 4 room types: Deluxe (12), Premium Suite (8), Farm Stay Cottage (10), Family Room (10) = 40 rooms
- 22 Indian cuisine menu items across 5 categories
- 4 activities: Farm Tour, Bonfire Night, Nature Walk, Cooking Class
- 12 sample guests (Indian names, with phone/email/ID/city)
- 16 bookings: 4 CHECKED_IN (one per room type), 8 CONFIRMED (today/tomorrow/this week), 4 CHECKED_OUT (past history)

### n8n Workflows (5 templates in n8n/workflows/)
- booking-confirmation.json, checkin-reminder.json, checkout-thankyou.json, birthday-wishes.json, promotional-offers.json

## Frontend Architecture (Created: 2026-06-02)

### Stack
- React 19, TypeScript 5.7, Vite 6, Tailwind CSS 3.4
- State: Zustand (auth), TanStack Query (server state)
- Forms: react-hook-form + zod validation
- UI: Custom shadcn-style components built on Radix primitives
- Charts: Recharts
- Routing: Custom hash-based (window.history + popstate events)
- API: Axios with JWT interceptor

### File Structure
```
frontend/src/
├── hooks/ (9 files - ALL fully implemented)
│   ├── useAuth.ts: useLogin, useCurrentUser, useLogout
│   ├── useRooms.ts: useRoomTypes, useRooms, useRoomStatusBoard, useAvailableRooms, CRUD
│   ├── useGuests.ts: useGuests, useGuest, useCreateGuest, useUpdateGuest, useSearchGuests
│   ├── useBookings.ts: useBookings, useBooking, useCreateBooking, useUpdateBookingStatus, useCalendarData
│   ├── useBilling.ts: useFolio, useAddFolioItem, usePayments, useRecordPayment, usePaymentSummary, useGenerateInvoice
│   ├── useRestaurant.ts: useMenuItems, useMenuCategories, CRUD, useOrders, useKitchenOrders(10s refresh)
│   ├── useHousekeeping.ts: useHousekeepingBoard, useHousekeepingTasks, useCreateTask, useUpdateTask
│   ├── useActivities.ts: useActivities, useCreateActivity, useUpdateActivity, useActivityBookings, useBookActivity
│   └── useReports.ts: useDashboard, useOccupancyReport, useRevenueReport, useFoodSalesReport, useGuestAnalytics
├── components/layout/ (header.tsx, app-layout.tsx - routing + lazy loading)
└── pages/ (15 page files - ALL fully implemented)
    ├── login.tsx, dashboard.tsx, calendar.tsx, rooms.tsx
    ├── bookings/ (index.tsx, new.tsx, detail.tsx)
    ├── guests/ (index.tsx, detail.tsx)
    ├── restaurant/ (index.tsx, kitchen.tsx)
    ├── housekeeping.tsx, activities.tsx, reports.tsx, settings.tsx
```

### Design System
- Brand: Emerald/green theme (bg-emerald-950 sidebar, emerald-600 primary)
- Layout: Dark sidebar + white content area
- Status colors: Emerald=Available/Confirmed, Blue=Occupied/CheckedIn, Red=Maintenance, Yellow=Cleaning, Purple=Inspected, Gray=Cancelled/NoShow

### Key Pages
- **Dashboard**: KPI cards + Recharts (occupancy line, revenue bar) + arrival/departure tables
- **Bookings**: List with filters + New booking form (guest search + room selection) + Detail with folio/payments
- **Calendar**: Custom grid-based booking calendar (rooms as rows, dates as columns)
- **Restaurant POS**: Menu grid + cart sidebar + order placement + kitchen display (3-column Kanban)
- **Housekeeping**: Color-coded room board + task management
- **Billing**: Folio items by category + payments + invoice generation (GST/Simple)
- **Reports**: Tabbed (Overview, Occupancy, Revenue, Food Sales, Guest Analytics) with Recharts
- **Settings**: Resort info, room types, rate plans, menu items, staff management

### API Endpoints Expected
All via /api proxy to backend:3000
- /auth/login, /auth/me, /auth/logout
- /rooms, /rooms/available, /room-types
- /guests, /guests/search, /guests/:id/bookings
- /bookings, /bookings/calendar, /bookings/:id/status, /bookings/:id/folio, /bookings/:id/payments, /bookings/:id/invoices
- /menu-items, /food-orders
- /housekeeping
- /activities, /activity-bookings
- /reports/dashboard, /reports/occupancy, /reports/revenue
- /settings/resort-info, /users, /rate-plans

### Prisma Query Fix (2026-06-02)
- Fixed invalid nested `select` inside `include` across all router files
- Prisma Client Python does NOT support `{"select": {...}}` inside `include` - must use `True`
- Prisma Client Python does NOT support `select=` kwarg in `find_many()` - use `find_many()` and access attrs in code
- Fixed files: rooms.py, room_types.py, reports.py, bookings.py, restaurant.py, housekeeping.py, activities.py, guests.py, pricing.py, users.py
- room_types.py: replaced `_count` with manual count via `include={"rooms": True}` + `len(rt.rooms)`
- reports.py: replaced `aggregate`/`group_by` (not supported) with `find_many` + manual Python aggregation
- main.py: added `PrismaJSONResponse` as default_response_class to handle Decimal/datetime serialization
- billing.py: was already valid (no nested select inside include)
- All 19 GET endpoints verified 200 OK

### Types Fix (2026-06-03)
- Created `frontend/src/types/index.ts` — was completely missing, crashing entire app on load
- Exported all 16 type aliases (enums), 20+ interfaces matching Prisma schema models
- Types: User, Room, RoomType, Guest, Booking, Payment, Invoice, FolioItem, MenuItem, FoodOrder, HousekeepingTask, Activity, ActivityBooking, RatePlan + request/response types
- Moved `navigate()` from `App.tsx` to `lib/navigate.ts` to break circular dependency (App→login→App)
- Updated 13 files importing `navigate` from `@/App` to `@/lib/navigate`
- Sign-in page now loads, logout dropdown in header works

### Dashboard roomStatusCounts Fix (2026-06-03)
- Backend `reports.py` returned `roomStatusCounts` as a dict `{"AVAILABLE": 20, ...}` but frontend `dashboard.tsx` called `.map()` expecting an array
- Fixed backend to return `[{"status": "AVAILABLE", "count": 20}, ...]` array format
- Root cause: Python dict is not iterable via `.map()` in JS

### Calendar & Restaurant Fix (2026-06-03)
- Calendar: backend returned grouped dict `{roomId: [bookings]}`, frontend expected flat array — fixed to return `bookings` directly
- Restaurant menu: backend returned `{"items": [...], "grouped": {...}}`, frontend expected plain `MenuItem[]` — fixed to return `items` directly
- Header: added "Switch User" dropdown option to swap between Admin/Receptionist without closing app

### ORM Migration: Prisma Client Python -> SQLAlchemy 2.0 Async (2026-06-03)
- **Why**: Prisma Client Python lacked aggregate/group_by, select inside include, transactions, raw SQL; community-maintained (not official)
- **New Stack**: SQLAlchemy 2.0 async + asyncpg driver + Alembic migrations
- **Files Changed**: database.py, main.py, dependencies.py, all 13 routers, seed.py
- **New Files**: app/models.py (15 SQLAlchemy models + 13 enums), app/serialize.py (row_to_dict helper), alembic/ (migration setup)
- **Key Improvements**:
  - Reports: SQL `func.sum()`, `func.count()`, `GROUP BY` for revenue/room-status/city-distribution (was: fetch-all + Python loop)
  - Connection pooling: asyncpg pool_size=10, max_overflow=20 (was: single Prisma engine)
  - Session-per-request via FastAPI `Depends(get_db)` (was: global singleton)
  - JSONB native for amenities/images (was: `Json()` wrapper)
  - Proper Decimal handling without experimental flag
  - Alembic ready for future schema migrations
- **Unchanged**: Frontend, API response shapes, schema.prisma (kept as reference), all endpoint URLs
- **Removed**: `prisma` from requirements, `PrismaJSONResponse` (renamed to `AppJSONResponse`)
- **Tested**: health, login, rooms, room-types, guests, menu, activities, dashboard -- all 72 routes loaded OK

### Receptionist Role Restrictions (2026-06-03)
- Hidden from Receptionist login: Reports page (sidebar + route), Revenue Today card on dashboard, Occupancy/Revenue charts on dashboard
- Sidebar: `adminOnly: true` added to Reports nav item
- Dashboard: Revenue card + charts wrapped in `{isAdmin && ...}` conditional
- App Layout: `adminOnlyRoutes` array blocks `/reports` for non-ADMIN, redirects to `/dashboard`
- Hooks: `useOccupancyReport` and `useRevenueReport` accept `enabled` param — skips API calls for receptionist

### Booking Detail Fixes (2026-06-03)
- `useCancelBooking` missing from `useBookings.ts` — added (calls `PATCH /bookings/:id/status` with `CANCELLED`)
- `useFolioItems` missing from `useBilling.ts` — added as alias for `useFolio`
- `app-layout.tsx` was not passing `bookingId`/`guestId` props extracted from URL path to detail page components — fixed with `pageProps` extraction
- Route type changed to `React.ComponentType<any>` to support props on lazy-loaded pages

### Performance
- Lazy-loaded pages via React.lazy + Suspense
- TanStack Query with 30s staleTime, auto-refetch off
- Dashboard auto-refreshes every 60s
- Kitchen display auto-refreshes every 10s
- Skeleton loading states on all pages
- SQLAlchemy asyncpg connection pool (pool_size=10, max_overflow=20)
- SQL-level aggregations in reports (no more fetch-all-then-count in Python)

### PMS Core Enhancements (2026-06-03)

#### Phase 1: Check-In Workflow Dialog
- **New model**: `BookingGuest` (id, bookingId, guestName, idType, idNumber, idDocumentUrl, createdAt) — tracks companions per booking
- **Booking model**: added `actualAdults`, `actualChildren` (nullable) — populated at check-in time
- **Upload router**: `POST /api/upload/id-document` — saves files to `backend/uploads/id-documents/`, serves via FastAPI StaticFiles at `/uploads/`
- **Check-in endpoint enhanced**: `PATCH /api/bookings/:id/status` now accepts `actualAdults`, `actualChildren`, `primaryIdDocumentUrl`, `companions[]` when status=CHECKED_IN
- **Frontend check-in dialog**: Opens on "Check In" click — collects guest count, primary ID file upload (required), optional companion names + ID uploads
- **Guest details section**: Shows actual guest count + companion list with ID doc links after check-in
- **Alembic migration**: `001_checkin_enhancements.py` — adds columns + BookingGuest table
- **Vite proxy**: `/uploads` proxied to backend:3000

#### Phase 2: Payment & Balance Improvements
- **Payment model**: added `paymentType` (nullable string: ADVANCE/PARTIAL/FINAL/REFUND)
- **Booking list**: added `paidAmount` calculation via batch SQL query, shows Paid/Partial/Unpaid badge
- **Checkout warning**: if balance > 0, shows dialog with "Settle Balance" or "Proceed Anyway" options
- **Billing API**: `POST /api/billing/payments` accepts optional `paymentType` field

#### Phase 3: Booking & Guest Edit
- **PUT /api/bookings/:id**: Edit dates, room, adults, children, specialRequests (CONFIRMED only), recalculates price on date/room change, validates room conflicts
- **Guest edit UI**: Edit dialog on guest detail page (name, phone, email, ID, address, city, state, notes) via existing `PATCH /api/guests/:id`
- **Guest update**: Added `idDocumentUrl` to `UpdateGuestRequest` schema
- **Frontend hooks**: `useUpdateBooking` added to useBookings.ts, `useGuestBookings` added to useGuests.ts

#### Phase 4: Logout/Switch User Polish
- **Header**: "Switch User" now shows target role label ("Switch to Receptionist" / "Switch to Admin"), navigates to `/login?switch=<role>`
- **Login page**: Auto-fills credentials for target role when `?switch=` query param present
- **Logout**: Unchanged — clears tokens, navigates to clean `/login`

#### Files Changed
- Backend: models.py, main.py, routers/bookings.py, routers/billing.py, routers/guests.py, routers/upload.py (new), alembic/versions/001_checkin_enhancements.py (new)
- Frontend: types/index.ts, hooks/useBookings.ts, hooks/useGuests.ts, pages/bookings/[id].tsx, pages/bookings/index.tsx, pages/guests/[id].tsx, components/layout/header.tsx, pages/login.tsx, vite.config.ts

### Fresh DB bootstrap + header logout + reports crash (2026-10-26)
- models.py: removed `create_type=False` so `create_all` emits `CREATE TYPE`. Shared `guest_source_enum` and `lead_occasion_enum`.
- seed.py: stamps `alembic stamp head` only when `alembic_version` is missing or empty. Existing revisions are not replayed.
- requirements.txt: `email-validator>=2.0` for Pydantic `EmailStr`.
- App.tsx calls `useCurrentUser()` so name/role survive refresh. Header shows name, Admin/Receptionist, and a visible Logout. Sidebar footer shows the same, including when collapsed.
- reports.tsx reads `occupancy.data` / `revenue.data` and maps `occupancy` → `rate`, `ROOM`/`FOOD`/`ACTIVITY` → chart keys. Stops `reduce is not a function` from unmounting the sidebar via ErrorBoundary.
- Performance: no extra queries on the hot path. `/auth/me` runs once per session. Reports no longer throws, so the shell stays mounted and navigation does not remount the app.

### Liquid-glass shell (2026-10-26)
- Tokens in `index.css` + Tailwind `darkMode: 'class'`. No-flash script in `index.html`. Theme key `theme` (`light` | `dark` | `system`). Glass blur is only on the shell; tables, inputs, and menus stay opaque `surface`.
- Shell: collapsible sidebar (`shrink-0`), guest search, theme toggle, empty notification bell, name/role/logout. Page errors stay inside `PageBoundary` so Reports cannot remove the menu. `localStorage.clear()` is not used, so the theme survives an error reset.
- Dashboard and reports use `lib/report-series.ts` (`occupancy` → `rate`, `ROOM`/`FOOD`/`ACTIVITY`, `categoryTotals`, `newGuestsThisMonth`, `topBySpent`). Admin still hides revenue.
- Fixes: kitchen `GET /restaurant/orders/kitchen`; invoice `POST /billing/invoices/{id}` with `isGstInvoice`; login 401 does not redirect; `/billing` and `/billing/:id` mount; booking search filters the loaded page; settings staff uses `GET/POST /users` and deactivate; `/settings` is admin-only; food orders send `orderType` and kitchen shows `PENDING`.
- Performance: one `/auth/me` per session, no inbox API, charts read the same report payloads, lazy routes unchanged. Backdrop blur is limited to header and sidebar. Fresh `docker compose down -v && up -d --build` stamped Alembic at head and logged in against seed.

### Theme contrast (2026-10-26)
- One status map in `lib/utils.ts` (`getStatusColor` / `getStatusDot`) pairs a tinted background with matching text for both themes. Room cards, housekeeping tiles, calendar bars, and badges use it.
- Native `select`/`option`/`input`/`textarea` use surface + text tokens and `color-scheme` per theme. Sidebar nav has top padding so the first item is not clipped. Logout lives only in the header account menu.
- Performance: no extra requests. Status colors are CSS variables, so theme switches do not restyle in JavaScript.

### Audit roadmap (2026-10-26)
- Folio `amount` is the unit price. Totals are `amount * quantity`. A 2-guest package is price × 2 once.

### Owner decisions (2026-10-26)
- GST rate is `GST_TOTAL_PERCENT` in config (default 0 until owner confirms). CGST and SGST are each half. Food is in that total. No slab. Not in `.env`.
- Staff-only CRM. Public `/enquire`, `/feedback`, and unauthenticated lead/feedback routes are gone. `/enquire` redirects to login. Leads QR removed. Guest tags and audit rows stay.
- WhatsApp: staff button → outbox (consent/DND) → n8n webhook. No Meta token. n8n send step is a noOp placeholder. Booking detail **Send WhatsApp** toasts SENT / FAILED / SKIPPED.
- ID files: admin views anytime. Reception upload/view/delete only while the file is a draft (not on a saved booking). After save, GET/DELETE 403. Files are never auto-deleted. Booking detail hides View ID and check-in ID upload for reception (JSX fragment fix so the page compiles).
- Dashboard omits `revenueToday`/`revenueWeek`/`revenueMonth` for reception. `/api/reports/revenue` is 403. Other report routes stay admin-only.
- README backs up Postgres (`pg_dump`/`psql`) and `uploads/` (`docker compose cp`).
- pytest: 12 passed (folio one-rate, ID role gates, reception dashboard keys).
- Performance: one GST multiply on the subtotal; revenue SQL runs only for admin; ID attach check is two indexed `contains` lookups. Booking page parse error removed so the lazy route loads once.

### Confirmed bug fixes (2026-10-26)
- Seed upserts the 8 real rooms only. Extra rooms and their bookings/folio/IDs are not deleted. Backend restart no longer FK-crashes or wipes live stays.
- Bookings list: hook flattens `meta` so pagination counts work. Date From/To uses overlap (`checkIn <= to` and `checkOut >= from`), end date inclusive.
- Guest list search calls `GET /guests/search?q=`.
- Housekeeping create posts `taskType`; All Status omits the filter; Type column shows `taskType`. No priority field (API has none).
- New booking: Website sends `ONLINE`. Calendar `?room=&date=` prefills stay dates and selected room.
- Performance: list overlap is the same two date comparisons as the calendar query. Guest search is one indexed ILIKE query. Seed no longer runs delete cascades.

### n8n Code node import (2026-10-27)
- Verify-and-Format in booking-confirmation / checkin-reminder / review-ask now exports as `n8n-nodes-base.code` typeVersion 2 with `mode=runOnceForAllItems`, `language=javaScript`, `jsCode`. Missing typeVersion caused n8n latest to show default myNewField.
- Secret check uses `$env.N8N_WEBHOOK_SECRET` (fail closed). Webhook item is `{ headers, body }`: secret from `json.headers['x-webhook-secret']`, payload from `json.body`. n8n compose passes `N8N_WEBHOOK_SECRET` and `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`. Only trusted admins may edit n8n workflows.
- Performance: import-only metadata; no extra CRM requests.

### Bulk Ask Review (2026-10-27)
- Bookings list: row and select-all checkboxes, action bar (count, Clear, Ask Review). Mixed status disables the button and says how many are not checked out. Selection clears when page or filters change.
- `POST /api/actions/bookings/review-bulk` reuses review-ask outbox + n8n. Skips not checked out, no phone, no consent, DND, already asked. Admin `force` only for resend (new idempotency key). Cap 20. Reception force is 403.
- Dialog + toast: queued vs skipped reasons. WhatsApp off still stores SKIPPED and the dialog says it was not delivered.
- pytest: `test_review_bulk_checked_out_dedupe_force_and_skips` passed.
- Performance: one request for the page (max 20), sequential awaits, no extra query on the list itself. Already-asked is one indexed outbox lookup per selected stay.

### Staff Enquiry (2026-10-29)
- New Enquiry and EnquiryRecording tables (migration 005). Lead APIs are unchanged. Sidebar Enquiry under Bookings is visible to Admin and Receptionist.
- Call recordings live in `uploads/call-recordings`, sniffed by file signature, 25 MB cap in config, served only through the authenticated enquiry route. Admin plays and deletes any recording. Reception plays only calls they took. Both can upload. Audit rows: UPLOAD, PLAY, DELETE. No auto-delete and no third-party transcription.
- pytest: `test_enquiries_crud_roles_and_recordings` failed first (404), then passed after the API.
- Performance: list is one filtered query plus a selectin of the staff name. Lookup is three indexed phone queries. Recording bytes are written once and streamed back with FileResponse.
- Checked in the browser: create, duplicate-phone links, notes draft after refresh, wav player, jpeg rejected, booking prefill then CONVERTED, guest link, dark mode, 360px page width, reception 403 on another staff recording.
- Named volume `uploads_data` mounted at `/app/uploads` (2026-10-30). `id-documents`, `invoices`, and `call-recordings` keep those paths. Files survive a backend recreate. Seed the volume from `docker compose cp` before the first recreate, or the new mount hides the old container layer.

### Small fixes (2026-10-30)
- Resort Info persists in one `ResortProfile` row (migration 006). `GET/PUT /api/settings/resort` is admin-only. Invoices still use config `RESORT_NAME`.
- Kitchen is in the sidebar under Restaurant for both roles. The active item is the longest path match, so Kitchen does not also highlight Restaurant.
- Rooms and Activities treat only `ADMIN` as admin. The unused MANAGER check is gone.
- `test_rate_limit_blocks_the_extra_call` is marked asyncio so pytest runs it instead of skipping the bare coroutine. API tests clear the in-memory login limiter between tests so a full run does not skip on HTTP 429. Seed-missing skips stay.
- Performance: one primary-key read and one upsert for resort info. Sidebar active state is a single pass over the nav list.

### Motion phase 1 (2026-10-30)
- CSS tokens `--dur-1` 120ms through `--dur-4` 400ms, two easings, 40ms stagger. Color tokens are registered `@property` colors. Theme toggle adds `theme-swap` for 180ms so colors ease instead of flashing. First paint does not animate.
- Shared utilities: fade-up, stagger, card lift, press scale, shimmer, check, pulse, row, slide-down, drawer, shake, dialog/dropdown/select panel. Motion is transform, translate, opacity. Sidebar width snaps; labels fade. Collapsed icons have tooltips. Mobile drawer slides. Tabs use a sliding pill. Reduced motion still forces near-zero duration and drops hover lift and overlay blur.
- No new npm package. Phase 2 action wiring is not started.
- Performance: theme transition runs on `html` custom properties only. Card lift and press use compositor properties. Shimmer is one gradient on skeleton nodes.

### Motion phase 2 (2026-10-31)
- AsyncButton shows a spinner, then a 280ms check, then the label. The request is not delayed. A failed save skips the check. Resort Info save and Create Booking use it. Booking navigates after the check.
- Guest erase uses a danger confirm dialog with one shake. The delete request starts on confirm.
- Dashboard check-in and check-out pulse the status badge and flash the row for 400ms after the API returns.
- Count-up and reveal components exist for the next phase. Count-up is one 400ms frame loop. Reduced motion jumps to the final number and skips the check and shake.
- Typecheck fixes so `npm run build` passes: folio categories include EXTRA/TAX/CANCELLED, activity create sends maxParticipants, guest id type is narrowed, optional room and guest fields. No API routes changed.
- Performance: feedback is one class toggle and one timer. No extra requests.

### Motion phase 3 (2026-10-31)
- Dashboard KPI numbers count up once from 0 (occupancy and revenue pass numbers plus a formatter). Sections fade in on scroll. Charts draw in 400ms and stay still under reduced motion. Room-status chips lift on hover. A ticker lists arrivals, departures, pending check-ins, and housekeeping already loaded on the page. An empty ticker is hidden.
- Login glass card staggers the logo, presets, and form. Two blurred orbs drift with translate only and pause when the tab is hidden. Grain sits at about 4% opacity. Pointer move shifts the orbs by at most 12px. Coarse pointers and reduced motion skip that. Sign In uses AsyncButton and navigates after the check, after the login request has returned.
- Reduced motion hides the orbs and shows the ticker as one static line.
- Performance: orbs are two compositor animations, paused off-screen. Parallax writes one style and does not re-render. Count-up is one 400ms frame loop per card. No extra API calls.

### Motion phase 4 (2026-10-31)
- Bookings selection bar slides in and counts the selected rows. Folio totals on the stay and on billing count from the previous number. Cancel booking and delete recording use a confirm dialog. The recording row fades after the delete returns.
- Header search opens a glass panel. Chips go to New booking, Kitchen, Billing, and Rooms. Typing still searches guests. Escape or a click outside closes it.
- Room tiles lift and, on a fine pointer, crossfade the status with the type and floor. Menu cards crossfade the price with the name. Quantity and the cart count scale for 120ms. Room, housekeeping, and kitchen status changes pulse the badge and flash the row after the API returns.
- Enquiry playback keeps the existing audio element and adds a play button. No video and no autoplay. Remaining save actions use the same pending-then-check button.
- Performance: hover and count changes are class and style updates. No new requests and no new packages.

### Leads filters (2026-10-31)
- Board and List share one URL query. Search, stage, source, occasion, owner, partner, follow-up, created dates, and value range run on the server. Quick views are presets with counts. Won and lost start collapsed. Each column loads 20 cards, then Show more asks for the next page. List pages 25 rows. New leads with no owner are assigned to the person who created them.
- Bulk stage, assign, and lost are admin-only, at most 20, and return updated versus skipped. Old list and board calls with no new params keep the same rows. `counts` is an extra field on the board.
- No new index. Existing stage, follow-up, owner, partner, and phone indexes cover the filters. A notes search still scans.
- Performance: the board is one count query plus one limited query per stage when `perColumn` is set, plus the six view counts. Show more is one page request. The unfiltered board still returns every card so older callers do not change.

### Stabilization (2026-10-31)
- Role tests cover resort settings, dashboard revenue, attached ID download, and recording delete. No rule changes in that step. Leads list, board, and the other lead routes are admin-only. Enquiry phone lookup stays on the enquiries router.
- Bookings, guests, guest detail, rooms, calendar, housekeeping, restaurant, kitchen, billing, partners, events, and activities show Try again when the load fails. The success layout is unchanged.
- An empty database runs `create_all`, then the booking overlap exclusion if it is missing, then `alembic stamp head`, then the upsert seed. `alembic upgrade head` is manual only and is not called from seed. Migration files were not edited. A wiped volume booted once, backend stayed healthy, the eight rooms were present, and a second overlapping stay was rejected by `booking_no_overlap`.
- Nginx accepts bodies up to 30m. The API still rejects recordings over 25 MB. `/api/health` runs `SELECT 1` and returns 503 when that fails. Compose was not edited.
- `scripts/backup.ps1` writes `backups/db-<stamp>.sql` from `pg_dump` inside Postgres and copies `/app/uploads` from the backend container. `backups/` is gitignored.
- Restore: stop the backend, then `Get-Content backups\db-<stamp>.sql -Raw | docker compose exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`. Copy files back with `docker compose cp backups\uploads-<stamp>\. backend:/app/uploads`. Start the backend again. A SQL restore into a database that already has rows can fail on duplicate keys. Take a fresh dump first.
- Performance: health adds one `SELECT 1` per probe. Error states add no requests until Try again. Lead routes reject reception before the queries run.
