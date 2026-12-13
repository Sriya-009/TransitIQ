# TransitIQ Enhanced Architecture

```mermaid
flowchart TD
  UI[React + Vite Operations UI] -->|JWT REST| API[Flask API]
  UI -->|JWT Socket.IO| WS[Socket.IO]
  API --> DB[(SQLAlchemy: SQLite local / PostgreSQL deploy)]
  GPS[GPS device / simulator] -->|Authenticated telemetry| API
  API --> WS
  API --> ROUTE[OSRM-compatible routing]
  API --> PAY[Stripe Checkout + signed webhook]
```

## Active application

- React/Vite frontend in `frontend/`.
- Flask endpoints and SQLAlchemy models in `backend/`.
- Admin, driver and customer roles.
- JWT-protected REST and JWT-gated Socket.IO connection.
- Role-scoped dashboard and vehicle access.
- Authenticated vehicle telemetry and live map updates.

## Preserved legacy modules

The original uploaded project's AI logistics agent, LLM provider, GPS advanced endpoints, Razorpay flows, Celery/Redis tasks, and React chat/tracking/admin components are preserved in `legacy-original/`. They are not imported by the active API. Their original MySQL schema, configuration and API contracts must be reconciled through migrations and integration tests before mounting them.

## Production requirements still outstanding

Tenant/organization-level authorization, event-level record authorization, GPS device-specific credentials, payment idempotency/reconciliation/refunds, rate limiting, audit logging, secrets management, PostgreSQL migrations, Redis-backed Socket.IO, backups, monitoring, and retention controls.
