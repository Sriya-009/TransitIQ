# Payment refund reconciliation

## Scope

This implemented automation covers **late captured payments for bookings that
have been cancelled or completed**. It is not a general-purpose refund workflow
for all customer refund requests, booking cancellations, disputes, or other
refund scenarios.

Late captured payments for cancelled/completed bookings use the shared
`refund_late_payment()` helper from both the Stripe webhook and payment
reconciliation command.

The Flask CLI command can also be run manually for an immediate reconciliation:

```bash
flask --app app reconcile-pending-refunds
```

For normal operation, the built-in scheduler runs the reconciliation job every
five minutes (see the scheduler section below). The CLI command is for manual,
one-off execution; do not schedule it independently when the built-in scheduler
is active. It selects captured payments whose
`refund_status` is `pending` or `reconciliation_required`:

- If a Stripe refund ID is stored, it retrieves that refund and copies its
  current Stripe status into the Payment record.
- If no refund ID was stored, it retrieves the Checkout Session and retries
  refund creation using the stable
  `transitiq-refund-{payment.reference}-attempt-{attempt}` idempotency key.
- If Stripe cannot be reached or the payment intent is unavailable, the
  record remains flagged for operations reconciliation.

The payment remains recorded as captured/paid; refund status is tracked
separately. Configure `STRIPE_SECRET_KEY` and ensure the deployed scheduler
runs the built-in scheduler. This command has not been verified against live
Stripe or Stripe test mode in this environment.


### Refund scheduler and manual resolution audit

The built-in single-instance scheduler now runs `reconcile-pending-refunds`
every five minutes when `STRIPE_SECRET_KEY` is configured. It uses
`max_instances=1` and coalescing to avoid overlapping executions. Run one
scheduler process per environment (`python jobs_scheduler.py`), not one per
web worker.

A refund may be marked resolved only after an administrator explicitly
confirms manual verification or handling outside Stripe and supplies evidence.
The system records the operator user ID, resolution timestamp, and evidence.
Those internal audit details are available only through the admin-only
`GET /api/admin/payments/{payment_id}/refund-audit` endpoint; customer payment
status responses expose only refund status and a safe resolution explanation.
Once created, the resolution audit fields cannot be overwritten through the
resolution action. A note alone is not sufficient to close a refund whose
Stripe outcome is unknown.

Refund creation keys are attempt-specific:
`transitiq-refund-{payment.reference}-attempt-{attempt}`. A new key is used
only for a genuinely new attempt after Stripe confirms the previous refund
failed; timeout recovery reuses the same attempt key.

## Built-in scheduler

Start exactly one scheduler process per deployment environment:

```bash
cd backend
python jobs_scheduler.py
```

When `STRIPE_SECRET_KEY` is configured, it schedules both
`reconcile-pending-payments` and `reconcile-pending-refunds` every five
minutes. Both jobs use `max_instances=1` and coalescing. Do not launch the
scheduler from each Flask/Gunicorn worker.

## Manual resolution audit

The administrator resolve action requires `manual_verified: true` and
evidence describing how the refund was verified or handled outside Stripe.
The API records the authenticated operator ID, UTC resolution timestamp,
and evidence text. A free-form note without explicit verification is rejected.
