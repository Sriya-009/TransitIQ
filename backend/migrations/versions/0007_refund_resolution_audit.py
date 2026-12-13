"""Audit manual refund resolutions."""
from alembic import op
import sqlalchemy as sa

revision = "0007_refund_resolution_audit"
down_revision = "0006_refund_failure_operations"
branch_labels = None
depends_on = None

def upgrade():
    with op.batch_alter_table("payment", recreate="auto") as batch_op:
        batch_op.add_column(sa.Column("refund_resolution_operator_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("refund_resolved_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("refund_resolution_evidence", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_payment_refund_resolution_operator",
            "user", ["refund_resolution_operator_id"], ["id"]
        )

def downgrade():
    with op.batch_alter_table("payment", recreate="auto") as batch_op:
        batch_op.drop_constraint("fk_payment_refund_resolution_operator", type_="foreignkey")
        batch_op.drop_column("refund_resolution_evidence")
        batch_op.drop_column("refund_resolved_at")
        batch_op.drop_column("refund_resolution_operator_id")
