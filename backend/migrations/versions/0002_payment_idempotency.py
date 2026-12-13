"""Add payment idempotency constraint and Stripe event ledger."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_payment_idempotency"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    if "stripe_event" not in inspector.get_table_names():
        op.create_table(
            "stripe_event",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("event_id", sa.String(length=255), nullable=False, unique=True),
            sa.Column("event_type", sa.String(length=120), nullable=False),
            sa.Column("processed_at", sa.DateTime(timezone=True)),
        )
    indexes = {x["name"] for x in inspect(bind).get_indexes("payment")}
    if "uq_payment_open_booking" not in indexes:
        op.create_index("uq_payment_open_booking", "payment", ["booking_id"], unique=True,
            sqlite_where=sa.text("status IN ('pending','paid')"),
            postgresql_where=sa.text("status IN ('pending','paid')"))

def downgrade():
    bind = op.get_bind()
    if "uq_payment_open_booking" in {x["name"] for x in inspect(bind).get_indexes("payment")}:
        op.drop_index("uq_payment_open_booking", table_name="payment")
