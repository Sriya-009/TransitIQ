# TransitIQ – P0 review fixes

This update is based on the latest senior developer review. It focuses on the critical workflow/security corrections rather than claiming every commercial-platform feature is complete.

## Implemented in this update

1. Booking assignment synchronizes Booking, Trip, and Vehicle.driver_id.
2. Assignment creates or updates one Trip linked to its Booking in the same database transaction.
3. Reassignment revokes all active tracking links for that booking.
4. Tracking sessions expire 24 hours after scheduled return, with a 24-hour minimum window after assignment.
5. Telemetry rows carry booking_id. Customer location/history APIs only return telemetry for the requested owned booking and only while that journey is active.
6. Driver tracking links are checked against the current booking, driver, vehicle and linked Trip.
7. GPS permission is checked in the driver's browser before the backend trip is started. GPS state and last successful update are displayed.
8. The demo seed creates an in-progress assigned booking and linked Trip; the GPS simulator checks for this active assignment.
9. Future maintenance schedules do not immediately make a vehicle unavailable. Maintenance completion recalculates availability against other active work.
10. The dashboard weekly chart uses booking pickup counts from the database.
11. Added workflow regression tests for trip linkage, reassignment revocation, expiry, customer isolation, inactive drivers, active maintenance and cancellation.

## Important operating notes

- A driver's phone number is used to deliver the secure tracking URL through Twilio. A phone number does not reveal GPS by itself.
- The driver must open the URL, grant browser location permission, and keep the page open during the trip.
- Browser geolocation requires HTTPS in deployed environments (localhost is generally permitted for development).
- The tracking URL is a bearer credential. Do not post it publicly; revoke/regenerate it if it is shared unintentionally.
- Twilio SMS requires valid credentials and an approved sender number in backend/.env.
- The included additive migration is for SQLite. Existing PostgreSQL deployments need a reviewed Alembic/Flask-Migrate migration before deployment.
- Driver device-binding/OTP verification, adjustable GPS interval, ETA/route-deviation alerts and production retention policies remain future hardening tasks.

## Validation

All active backend Python source files passed syntax compilation. ZIP integrity was checked after packaging. Flask workflow tests and the React production build were not executed because Flask/npm dependencies were not installed in the build environment. Real-device GPS and Twilio delivery also require external verification. This is not a production certification.


## Follow-up hardening from the next review

1. Production startup now refuses missing/short/equal `SECRET_KEY` and `JWT_SECRET_KEY`; development-only fallback secrets are explicitly labelled.
2. Socket.IO's global `operations` room is admin-only. Drivers and customers join only their own user and assigned booking rooms.
3. Vehicle PATCH rejects direct `status` or `driver_id` changes. Operational availability remains controlled by assignment and maintenance logic.
4. Standalone `POST /api/trips` is disabled. Trips are created/updated through booking assignment; cancellation has a separate admin-only endpoint for scheduled linked trips.
5. Trip transitions are constrained: scheduled -> in_transit -> completed. Scheduled trips can be cancelled only through the separate cancellation endpoint. Completed/cancelled trips cannot be reopened.
6. Tracking link assignment and regeneration use the same session factory and expiry rule (later of return + 24h or now + 24h); previous sessions are revoked.
7. Booking creation now requires timezone-aware-or-UTC pickup and return timestamps, future pickup, return after pickup, and a configurable maximum duration.
8. Fare uses configurable server-side components: base + distance rate + weight rate + passenger rate. The distance is currently accepted as a validated estimate from the booking request; production-grade distance authority still requires trusted geocoding/routing integration.
9. Stripe checkout rejects a second pending/paid payment for a booking, reserves a payment record before creating checkout, uses a provider idempotency key, records webhook event IDs, validates amount/currency/status, and logs generic errors without returning provider exception details.
10. Flask-Migrate is initialized and a migration baseline plus payment-ledger migration are included. Existing production databases must be backed up and stamped only after schema inspection.

## Packaging and verification
- Removed the active `frontend/.env`; retained `frontend/.env.example`.
- `.gitignore` excludes environment files.
- Added tests for vehicle allocation bypass, standalone trip creation, booking dates, trip state transitions/cancellation and duplicate open payments.
- `npm install --package-lock-only` could not complete in the build environment, so no new `package-lock.json` is included. Run `npm install` in `frontend/` to generate it in your environment.
- Refund management/reconciliation, SMS/real GPS verification, production end-to-end tests and a full frontend redesign remain incomplete.


## Security / booking-to-tracking milestone

- `seed.py` now refuses production and requires explicit demo opt-in plus unique 14+ character passwords for all demo accounts. Public default credentials were removed.
- Driver tracking links are no longer sufficient by themselves: a separate SMS OTP is required, hashed server-side, expires in 10 minutes, has five attempts before a 15-minute lock, and binds the session to the first browser device identifier. The device binding is checked on every trip view/start/GPS/complete request. Access attempts are logged.
- OTP verification, tracking reads/actions and GPS updates are rate-limited. Production requires shared Redis storage.
- Reassignment now removes the booking's old resource references and calls `refresh_vehicle_status(old_vehicle)` to recompute availability.
- Maintenance records have start/end datetimes and conflict checks against active bookings and other maintenance windows.
- Stripe Checkout has a 30-minute expiry; a CLI reconciliation command recovers abandoned pending records and verifies provider sessions. Webhooks verify `payment_status`, amount and currency and handle asynchronous success/failure/expiry events.
- Production booking creation resolves addresses server-side and calculates route distance/duration with OSRM. Customer-supplied distance is not trusted in production. Provider choice, rate limits and service terms must be reviewed before commercial use.
- Customer tracking displays route geometry, GPS freshness and an estimated arrival time based on stored route duration and trip start.
- Added a frozen explicit initial migration and a forward upgrade migration for tracking, maintenance, payment and route fields.
- Added a driver-focused mobile workspace and an admin maintenance scheduling page.
- Frontend dependency lockfile generation was attempted offline but registry metadata was not cached. No fabricated package lockfile was added.

- Production config additionally requires PostgreSQL, HTTPS frontend URL, Redis-backed rate limits, and a real contact-bearing geocoding User-Agent. `psycopg` is included for PostgreSQL connections.


## Refund operations follow-up (latest milestone)

Late-payment refund handling now includes built-in reconciliation and an
administrator-controlled failed-refund workflow. Its scope is late captured
payments for cancelled/completed bookings, not all refund scenarios.

- Use the built-in scheduler (`python jobs_scheduler.py`), which runs refund reconciliation every five minutes; the CLI command remains available for manual runs.
- Pending and reconciliation-required refunds are retrieved from Stripe and
  their latest statuses are persisted.
- Failed refunds remain visible to administrators with the Stripe failure
  reason. They are not automatically retried.
- An administrator may retry only after Stripe confirms the previous refund
  is `failed`. Each genuinely new attempt receives a new attempt-specific
  idempotency key.
- An administrator may mark a failed or flagged refund resolved only with a
  required resolution note.
- Customers can see refund status and any available failure explanation on
  their booking record.

The command requires `STRIPE_SECRET_KEY`. Stripe test-mode verification,
database-backed automated test execution, and frontend production build must
be completed before deployment.


### Refund scheduler and manual resolution audit

The built-in single-instance scheduler now runs `reconcile-pending-refunds`
every five minutes when `STRIPE_SECRET_KEY` is configured. It uses
`max_instances=1` and coalescing to avoid overlapping executions. Run one
scheduler process per environment (`python jobs_scheduler.py`), not one per
web worker.

A refund may be marked resolved only after an administrator explicitly
confirms manual verification or handling outside Stripe and supplies evidence.
The system records the operator user ID, resolution timestamp, and evidence.
A note alone is not sufficient to close a refund whose Stripe outcome is
unknown.

Refund creation keys are attempt-specific:
`transitiq-refund-{payment.reference}-attempt-{attempt}`. A new key is used
only for a genuinely new attempt after Stripe confirms the previous refund
failed; timeout recovery reuses the same attempt key.

### Refund automation & audit hardening

The active scheduler now runs refund reconciliation every five minutes
alongside payment reconciliation, with `max_instances=1` and coalescing.
Run one `python jobs_scheduler.py` process per environment.

Manual resolution is restricted to an administrator who explicitly confirms
manual verification/out-of-Stripe handling and provides evidence. The system
stores operator ID, UTC timestamp and evidence. The attempt-specific Stripe
idempotency key format is
`transitiq-refund-{payment.reference}-attempt-{attempt}`.

The refund workflow test module now also covers authorization, retry safety,
resolution evidence/audit fields, failed-refund visibility, scheduler
registration, and scheduled CLI processing.
