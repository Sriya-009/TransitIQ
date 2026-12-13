"""Track refund state for payments received after booking cancellation."""
from alembic import op
import sqlalchemy as sa

revision = "0005_payment_refund_tracking"
down_revision = "0004_customer_vehicle_booking"
branch_labels = None
depends_on = None

def upgrade():
    # Batch mode recreates the table on SQLite and uses ALTER TABLE where supported.
    with op.batch_alter_table("payment", recreate="auto") as batch_op:
        batch_op.add_column(sa.Column("refund_status", sa.String(length=30), nullable=True, server_default="not_required"))
        batch_op.add_column(sa.Column("refund_id", sa.String(length=200), nullable=True))
        batch_op.create_unique_constraint("uq_payment_refund_id", ["refund_id"])

def downgrade():
    with op.batch_alter_table("payment", recreate="auto") as batch_op:
        batch_op.drop_constraint("uq_payment_refund_id", type_="unique")
        batch_op.drop_column("refund_id")
        batch_op.drop_column("refund_status")
