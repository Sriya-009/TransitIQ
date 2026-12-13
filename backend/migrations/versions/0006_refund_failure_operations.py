"""Add refund failure audit and retry tracking."""
from alembic import op
import sqlalchemy as sa

revision = "0006_refund_failure_operations"
down_revision = "0005_payment_refund_tracking"
branch_labels = None
depends_on = None

def upgrade():
    with op.batch_alter_table("payment", recreate="auto") as batch_op:
        batch_op.add_column(sa.Column("refund_failure_reason", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("refund_attempt", sa.Integer(), nullable=False, server_default="0"))

def downgrade():
    with op.batch_alter_table("payment", recreate="auto") as batch_op:
        batch_op.drop_column("refund_attempt")
        batch_op.drop_column("refund_failure_reason")
