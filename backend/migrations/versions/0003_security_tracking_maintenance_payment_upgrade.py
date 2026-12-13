"""Upgrade prior TransitIQ schemas for secure tracking and payment reconciliation.

Revision ID: 0003_security_tracking_maintenance_payment_upgrade
Revises: 0002_payment_idempotency
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0003_security_tracking_maintenance_payment_upgrade"
down_revision = "0002_payment_idempotency"
branch_labels = None
depends_on = None

def _add_columns(table, columns):
    inspector = inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    for name, column in columns:
        if name not in existing:
            op.add_column(table, column)

def upgrade():
    _add_columns("maintenance", [
        ("scheduled_end_at", sa.Column("scheduled_end_at", sa.DateTime(timezone=True))),
    ])
    _add_columns("tracking_session", [
        ("driver_id", sa.Column("driver_id", sa.Integer(), sa.ForeignKey("user.id"))),
        ("otp_hash", sa.Column("otp_hash", sa.String(64))),
        ("otp_expires_at", sa.Column("otp_expires_at", sa.DateTime(timezone=True))),
        ("verified_at", sa.Column("verified_at", sa.DateTime(timezone=True))),
        ("device_hash", sa.Column("device_hash", sa.String(64))),
        ("failed_attempts", sa.Column("failed_attempts", sa.Integer(), server_default="0")),
        ("locked_until", sa.Column("locked_until", sa.DateTime(timezone=True))),
    ])
    op.execute("UPDATE tracking_session SET driver_id = (SELECT driver_id FROM booking WHERE booking.id = tracking_session.booking_id) WHERE driver_id IS NULL")
    # Legacy links did not have a second factor or device binding: revoke every one.
    op.execute("UPDATE tracking_session SET active = false")
    _add_columns("payment", [
        ("created_at", sa.Column("created_at", sa.DateTime(timezone=True))),
        ("checkout_expires_at", sa.Column("checkout_expires_at", sa.DateTime(timezone=True))),
        ("idempotency_key", sa.Column("idempotency_key", sa.String(200))),
        ("paid_at", sa.Column("paid_at", sa.DateTime(timezone=True))),
    ])
    _add_columns("trip", [
        ("started_at", sa.Column("started_at", sa.DateTime(timezone=True))),
    ])
    _add_columns("booking", [
        ("route_duration_s", sa.Column("route_duration_s", sa.Integer())),
        ("pickup_lat", sa.Column("pickup_lat", sa.Float())),
        ("pickup_lng", sa.Column("pickup_lng", sa.Float())),
        ("dropoff_lat", sa.Column("dropoff_lat", sa.Float())),
        ("dropoff_lng", sa.Column("dropoff_lng", sa.Float())),
        ("route_geometry", sa.Column("route_geometry", sa.Text())),
        ("fare_breakdown", sa.Column("fare_breakdown", sa.Text())),
        ("distance_source", sa.Column("distance_source", sa.String(40), server_default="customer_estimate")),
    ])
    inspector = inspect(op.get_bind())
    tracking_indexes={i["name"] for i in inspect(op.get_bind()).get_indexes("tracking_session")}
    if "ix_tracking_session_driver_id" not in tracking_indexes:
        op.create_index("ix_tracking_session_driver_id","tracking_session",["driver_id"])
    if "tracking_access_log" not in inspector.get_table_names():
        op.create_table(
            "tracking_access_log",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tracking_session_id", sa.Integer(), sa.ForeignKey("tracking_session.id"), nullable=False),
            sa.Column("action", sa.String(60), nullable=False),
            sa.Column("ip_address", sa.String(64)),
            sa.Column("user_agent", sa.String(300)),
            sa.Column("device_hash", sa.String(64)),
            sa.Column("success", sa.Boolean(), server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True)),
        )
        op.create_index("ix_tracking_access_log_tracking_session_id", "tracking_access_log", ["tracking_session_id"])
        op.create_index("ix_tracking_access_log_created_at", "tracking_access_log", ["created_at"])
    inspector = inspect(op.get_bind())
    indexes = {i["name"] for i in inspector.get_indexes("payment")}
    if "ix_payment_created_at" not in indexes:
        op.create_index("ix_payment_created_at", "payment", ["created_at"])
    if "ix_payment_checkout_expires_at" not in indexes:
        op.create_index("ix_payment_checkout_expires_at", "payment", ["checkout_expires_at"])
    indexes = {i["name"] for i in inspect(op.get_bind()).get_indexes("payment")}
    if "uq_payment_idempotency_key" not in indexes:
        op.create_index("uq_payment_idempotency_key", "payment", ["idempotency_key"], unique=True)

def downgrade():
    # Intentionally conservative: dropping authentication and audit columns can
    # destroy evidence. Roll back using a tested database restore instead.
    pass
