# TransitIQ — Security and Booking-to-Tracking Milestone

React + Vite frontend and Flask/SQLAlchemy backend for transport booking, dispatch and GPS tracking.

## Local setup

### Backend (PowerShell)
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
# Edit backend/.env with local values
python app.py
```

### Frontend
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Backend health: `http://127.0.0.1:5000/api/health`.

## Demo seed (local development only)

The seed script refuses production and is disabled unless explicitly opted into. Set three unique passwords of at least 14 characters in `backend/.env`:
- `TRANSITIQ_ENABLE_DEMO_SEED=1`
- `TRANSITIQ_DEMO_ADMIN_PASSWORD=...`
- `TRANSITIQ_DEMO_DRIVER_PASSWORD=...`
- `TRANSITIQ_DEMO_CUSTOMER_PASSWORD=...`

Then run `python seed.py` from `backend/`. The seed resets any pre-existing local demo accounts to the supplied passwords and creates a scheduled demo booking with a secure driver tracking URL and OTP. Copy the token and OTP printed in the local terminal into `TRANSITIQ_DEMO_TRACKING_TOKEN` and `TRANSITIQ_DEMO_TRACKING_OTP` in `backend/.env`. Run `python gps_simulator.py` to exercise the OTP-protected tracking endpoints. For local admin assignment tests without Twilio, set `TRANSITIQ_EXPOSE_DEMO_OTP=1`; the API returns an OTP only in development. Never enable that flag in production. No public/default demo passwords are shipped. Never run the demo seed against a production database.

## Production configuration

Set `APP_ENV=production`, two distinct random secrets of at least 32 characters, PostgreSQL `DATABASE_URL`, HTTPS `FRONTEND_URL`, `CORS_ORIGINS`, and shared Redis `RATELIMIT_STORAGE_URI`. Configure Twilio for driver OTP delivery and an approved geocoding/routing provider. Never package `.env` files.

Production booking requests geocode pickup/drop-off addresses server-side and calculate driving distance/duration using the configured geocoder and OSRM-compatible routing endpoint. The public Nominatim default is suitable for development only; production operators must select a provider whose service terms and rate limits fit their workload.

## Driver tracking security

1. Admin assigns a booking to a vehicle and driver.
2. TransitIQ sends the tracking URL and the one-time OTP in separate SMS messages.
3. The driver opens the URL, enters the six-digit OTP, and the browser session becomes bound to its device identifier.
4. Every tracking view/start/GPS/complete request must present the matching device binding.
5. OTP expires after 10 minutes; five failed attempts lock the session for 15 minutes. Tracking endpoints are rate-limited and access attempts are audited.
6. GPS sharing requires browser permission and HTTPS outside localhost. Closing the page stops GPS updates.

The tracking URL is a bearer credential and must not be posted publicly. The OTP is sent separately and must never be shared.

## Maintenance, payments and GPS retention

- Maintenance requires start/end timestamps and rejects overlaps with assigned bookings and other maintenance records.
- Stripe Checkout sessions expire after 30 minutes. Webhooks verify payment status, amount and currency and handle asynchronous success/failure/expiry events.
- Run the dedicated single-instance scheduler process with `python jobs_scheduler.py`. It reconciles pending Stripe sessions every 5 minutes, purges old GPS telemetry daily at 03:15 UTC, and applies tracking-audit retention daily at 03:30 UTC. Do not start one scheduler per web worker.
- The underlying commands can also be run manually: `flask --app app reconcile-pending-payments` and `flask --app app purge-expired-gps` and `flask --app app purge-tracking-audit`.
- Configure `GPS_RETENTION_DAYS` before scheduling cleanup.

## Database migrations

The initial migration is a frozen explicit schema rather than dynamically calling current ORM metadata. Migration `0003` upgrades the previous TransitIQ schema with tracking OTP/device fields, access logs, maintenance end times, payment lifecycle timestamps and trusted route fields.

For a new production database:
```bash
flask --app app db upgrade
```

For an existing database:
1. Take and verify a restorable backup.
2. Inspect the current schema and Alembic version.
3. If the database matches the frozen `0001` baseline, stamp it with `flask --app app db stamp 0001_initial_schema`.
4. Apply `flask --app app db upgrade`.
5. Test the upgrade against a restored copy before production rollout.

Do not stamp a database based only on its filename or age. The schema must match the frozen baseline. If it does not, write a one-off reconciliation migration for that exact schema.

## Validation status

- Python syntax compilation is checked during packaging.
- Backend tests are in `backend/tests`; install `requirements-dev.txt` and run `pytest -q`.
- PostgreSQL concurrency test is skipped unless the test database uses PostgreSQL.
- Frontend production build, real mobile GPS, Twilio SMS and Stripe live/sandbox payments require their dependencies and external credentials. They are not represented as passed by this source package.
- The active `frontend/package-lock.json` is still missing. An npm lockfile-only install was attempted, but registry access did not complete in this environment. In a network-enabled environment, run `cd frontend && npm install` and commit the generated `package-lock.json`. Lockfiles under `legacy-original/` do not lock the active frontend.

## Known limits

- ETA uses OSRM route duration from trip start and does not yet incorporate live traffic.
- Full refunds, financial reconciliation workflows, saved customer addresses, driver documents, and comprehensive admin reports remain future work.
- The preserved `legacy-original/` directory is reference source only; it is not mounted into the active app.


### Late-payment refund reconciliation

The implemented automated refund workflow is limited to **late captured payments
for bookings that have been cancelled or completed**. It is not a general-purpose
refund workflow for every customer refund request, booking cancellation, or
payment dispute.

The built-in scheduler runs `reconcile-pending-refunds` every five minutes
when `STRIPE_SECRET_KEY` is configured. Start exactly one scheduler process per
environment:

```bash
cd backend
python jobs_scheduler.py
```

For an immediate, one-off reconciliation, run the Flask CLI command manually
from `backend/`:

```bash
flask --app app reconcile-pending-refunds
```

The CLI command is a manual operation; do not configure a second recurring
schedule for it while the built-in scheduler is running. Failed refunds are
not retried automatically. Administrators review the failure and may retry
only after Stripe confirms the previous refund failed, or manually resolve
the case with explicit verification and evidence.


### Refund scheduler and manual resolution audit

The built-in single-instance scheduler now runs `reconcile-pending-refunds`
every five minutes when `STRIPE_SECRET_KEY` is configured. It uses
`max_instances=1` and coalescing to avoid overlapping executions. Run one
scheduler process per environment (`python jobs_scheduler.py`), not one per
web worker.

A refund may be marked resolved only after an administrator explicitly
confirms manual verification or handling outside Stripe and supplies evidence.
The system records the operator user ID, resolution timestamp, and evidence.
These internal details are available only through the admin-only audit
endpoint described below. A note alone is not sufficient to close a refund
whose Stripe outcome is unknown.

Refund creation keys are attempt-specific:
`transitiq-refund-{payment.reference}-attempt-{attempt}`. A new key is used
only for a genuinely new attempt after Stripe confirms the previous refund
failed; timeout recovery reuses the same attempt key.


### Refund privacy and audit access

Customer payment status (`GET /api/payments/booking/{booking_id}`) returns refund
status and a safe resolution explanation only; it does not expose internal
operator identifiers or resolution evidence. Administrators can retrieve the
internal resolution audit through
`GET /api/admin/payments/{payment_id}/refund-audit`. Resolution audit fields
are immutable through the refund resolution API.


### Development-only mock payments

For local UI and booking-flow development without Stripe/Razorpay credentials,
set `PAYMENT_PROVIDER=mock` in `backend/.env` and restart Flask. The customer
checkout route creates a pending local payment and opens the payment return
page, where a developer can simulate success or failure. The backend records
the selected outcome and reports that no money was charged.

The mock completion endpoint is authenticated, restricted to the booking
owner or an administrator, rate-limited, and available only when
`PAYMENT_PROVIDER=mock`. It must never be enabled in production or exposed as
a real payment method. Mock payments do not verify bank settlement, send
provider webhooks, or perform real refunds. The existing Stripe integration
remains available by setting `PAYMENT_PROVIDER=stripe` and configuring its
credentials. For production payments, integrate and verify a real provider
such as Razorpay; never treat a mock success as a real payment.
