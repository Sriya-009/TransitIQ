# Booking completion milestone

## Fixed in this update

- Assignment now passes the booking passenger count into the shared vehicle availability check.
- Admin assignment choices are filtered by cargo capacity, seating capacity, and overlapping assigned trips visible to the admin.
- Assignment details show requested dates, passenger/cargo requirements, and the customer's selected vehicle.
- `selected_vehicle_id` is treated as a temporary quote hold only for pending/confirmed bookings with an unexpired quote. The actual `vehicle_id` is the allocation after assignment.
- Successful assignment clears `selected_vehicle_id`; both cancellation paths release it.
- Passenger-only bookings are supported with zero cargo weight. At least one of cargo weight or passenger count must be positive.
- Editing any search-dependent customer field clears the selected vehicle and stale search results. The customer must close the confirmation and run a fresh search before submitting.
- The maintenance workflow test now supplies both required start and end timestamps.
- Customer UI now starts Stripe Checkout and returns to a payment status page. Payment status is read from the backend and becomes paid only after the verified webhook updates the transaction.

## Payment API

- `POST /api/payments/checkout` starts the existing Stripe Checkout flow for an authorized booking.
- `GET /api/payments/booking/<booking_id>` returns the latest payment state for the booking owner or an admin.
- Stripe success and cancellation URLs return to `/payment/return`; the page polls the backend for webhook-confirmed payment status.

## Not completed in this milestone

- Vehicle detail pages and real vehicle photo management.
- Separate multi-step booking summary page and tax/add-on configuration.
- Invoice PDF generation.
- Refund request and processing workflow.
- Booking rescheduling workflow.
- Full mobile E2E, Stripe sandbox, PostgreSQL concurrency, and production deployment tests.

Do not treat payment as confirmed based only on the browser redirect. The verified Stripe webhook remains the source of truth.


## Payment integrity and reservation concurrency update

- Customer vehicle quote creation now locks the selected vehicle row (`SELECT ... FOR UPDATE`) before the server availability recheck and holds the lock through booking insertion/commit. PostgreSQL serializes competing quote creation for the same vehicle; SQLite does not provide equivalent row-lock semantics and is not a concurrency certification target.
- Starting Stripe Checkout extends the selected-vehicle quote hold through the 30-minute Checkout expiry plus a five-minute processing grace period. The hold is released when checkout expires, is explicitly cancelled, or provider creation fails.
- Checkout is gated until operations confirms the booking (or the booking has progressed to assigned), aligning the UI with the admin approval workflow.
- An open Stripe session is resumed on retry rather than creating another session. The cancellation return calls an authenticated endpoint that expires the Stripe session before marking the payment failed and releasing the hold.
- If a successful Stripe webhook arrives after the booking was cancelled/completed, the backend attempts an idempotent refund and records refund status/reference; if automatic refund cannot be completed, it marks the payment for operations reconciliation and notifies the customer.
- Added a regression test for the temporary vehicle hold remaining active beyond the original quote expiry while payment is pending.

**Validation limitation:** Python syntax compilation is run for this update. PostgreSQL concurrency tests, Flask runtime tests, Stripe sandbox refunds, and the React production build still require the project's dependencies and configured services.
