# Alembic / Flask-Migrate

Migration history is now explicit and versioned:
- `0001_initial_schema.py` is a frozen DDL baseline. It does not call `db.metadata.create_all()`.
- `0002_payment_idempotency.py` adds the unique open-payment constraint and event ledger compatibility.
- `0003_security_tracking_maintenance_payment_upgrade.py` upgrades the previous TransitIQ schema with driver OTP/device binding and audit logs, maintenance end times, payment lifecycle timestamps, trip start time, and server-calculated route/fare fields.

## New database
```bash
flask --app app db upgrade
```

## Existing production database
1. Take a database backup and prove it can be restored.
2. Inspect tables, columns, indexes, and the current `alembic_version`.
3. If this database exactly matches the frozen `0001` schema, stamp it:
   `flask --app app db stamp 0001_initial_schema`
4. Run `flask --app app db upgrade`.
5. Test the resulting schema and application against a restored copy before deployment.

Do not stamp a database that does not match the frozen baseline. For a different historical schema, create a one-off migration for that exact version and data shape. Never assume the SQLite development bootstrap is a production migration.


The customer vehicle-search milestone adds revision `0004_customer_vehicle_booking` for vehicle seating capacity, vehicle-specific pricing, selected vehicle references, and quote timestamps. Existing production databases should apply it with `flask db upgrade` after taking a backup.
