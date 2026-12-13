"""Customer vehicle selection, capacity and quote fields.

Revision ID: 0004_customer_vehicle_booking
Revises: 0003_security_tracking_maintenance_payment_upgrade
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0004_customer_vehicle_booking"
down_revision = "0003_security_tracking_maintenance_payment_upgrade"
branch_labels = None
depends_on = None

def _add(table, columns):
    inspector=inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return
    existing={c["name"] for c in inspector.get_columns(table)}
    for name,column in columns:
        if name not in existing:
            op.add_column(table,column)

def upgrade():
    _add("vehicle", [
        ("seating_capacity", sa.Column("seating_capacity", sa.Integer(), nullable=False, server_default="4")),
        ("base_fare", sa.Column("base_fare", sa.Float(), nullable=True)),
        ("price_per_km", sa.Column("price_per_km", sa.Float(), nullable=True)),
    ])
    _add("booking", [
        ("selected_vehicle_id", sa.Column("selected_vehicle_id", sa.Integer(), nullable=True)),
        ("quoted_at", sa.Column("quoted_at", sa.DateTime(timezone=True), nullable=True)),
        ("quote_expires_at", sa.Column("quote_expires_at", sa.DateTime(timezone=True), nullable=True)),
    ])
    inspector=inspect(op.get_bind())
    booking_cols={c["name"] for c in inspector.get_columns("booking")} if "booking" in inspector.get_table_names() else set()
    if "selected_vehicle_id" in booking_cols:
        fk_names={fk.get("name") for fk in inspector.get_foreign_keys("booking")}
        if "fk_booking_selected_vehicle" not in fk_names:
            with op.batch_alter_table("booking") as batch:
                batch.create_foreign_key("fk_booking_selected_vehicle","vehicle",["selected_vehicle_id"],["id"])

def downgrade():
    with op.batch_alter_table("booking") as batch:
        for name in ["selected_vehicle_id","quoted_at","quote_expires_at"]:
            try: batch.drop_column(name)
            except Exception: pass
    with op.batch_alter_table("vehicle") as batch:
        for name in ["seating_capacity","base_fare","price_per_km"]:
            try: batch.drop_column(name)
            except Exception: pass
