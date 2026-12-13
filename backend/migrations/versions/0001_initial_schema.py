"""Initial TransitIQ schema (frozen baseline).

Revision ID: 0001_initial_schema
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("user",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("name",sa.String(120),nullable=False),
        sa.Column("email",sa.String(180),nullable=False,unique=True),
        sa.Column("phone",sa.String(30)),
        sa.Column("password_hash",sa.String(255),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True)),
        sa.Column("role",sa.String(20),server_default="customer"),
        sa.Column("active",sa.Boolean(),server_default=sa.true()))
    op.create_table("vehicle",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("registration",sa.String(40),nullable=False,unique=True),
        sa.Column("name",sa.String(100),nullable=False),
        sa.Column("vehicle_type",sa.String(50),server_default="Van"),
        sa.Column("capacity_kg",sa.Float(),server_default="1000"),
        sa.Column("status",sa.String(30),server_default="available"),
        sa.Column("fuel_level",sa.Float(),server_default="80"),
        sa.Column("last_lat",sa.Float()),sa.Column("last_lng",sa.Float()),
        sa.Column("last_seen",sa.DateTime(timezone=True)),
        sa.Column("driver_id",sa.Integer(),sa.ForeignKey("user.id")))
    op.create_table("booking",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("reference",sa.String(40),unique=True),
        sa.Column("pickup",sa.String(180),nullable=False),sa.Column("dropoff",sa.String(180),nullable=False),
        sa.Column("cargo_description",sa.String(250)),sa.Column("weight_kg",sa.Float(),server_default="0"),
        sa.Column("amount",sa.Float(),server_default="0"),
        sa.Column("preferred_vehicle_type",sa.String(60),server_default="Any suitable vehicle"),
        sa.Column("status",sa.String(30),server_default="pending"),
        sa.Column("customer_id",sa.Integer(),sa.ForeignKey("user.id"),nullable=False),
        sa.Column("vehicle_id",sa.Integer(),sa.ForeignKey("vehicle.id")),
        sa.Column("driver_id",sa.Integer(),sa.ForeignKey("user.id")),
        sa.Column("pickup_at",sa.DateTime(timezone=True)),sa.Column("return_at",sa.DateTime(timezone=True)),
        sa.Column("assigned_at",sa.DateTime(timezone=True)),
        sa.Column("passengers",sa.Integer(),server_default="0"),
        sa.Column("contact_phone",sa.String(30)),sa.Column("distance_km",sa.Float(),server_default="0"))
    op.create_table("trip",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("reference",sa.String(40),unique=True),
        sa.Column("booking_id",sa.Integer(),sa.ForeignKey("booking.id"),unique=True),
        sa.Column("origin",sa.String(180),nullable=False),sa.Column("destination",sa.String(180),nullable=False),
        sa.Column("status",sa.String(30),server_default="scheduled"),
        sa.Column("vehicle_id",sa.Integer(),sa.ForeignKey("vehicle.id")),
        sa.Column("driver_id",sa.Integer(),sa.ForeignKey("user.id")),
        sa.Column("customer_id",sa.Integer(),sa.ForeignKey("user.id")))
    op.create_table("shipment",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("tracking_number",sa.String(40),unique=True),
        sa.Column("origin",sa.String(180)),sa.Column("destination",sa.String(180)),
        sa.Column("status",sa.String(30),server_default="processing"),
        sa.Column("eta",sa.DateTime(timezone=True)),sa.Column("customer_id",sa.Integer(),sa.ForeignKey("user.id")))
    op.create_table("telemetry",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("vehicle_id",sa.Integer(),sa.ForeignKey("vehicle.id")),
        sa.Column("booking_id",sa.Integer(),sa.ForeignKey("booking.id")),
        sa.Column("lat",sa.Float()),sa.Column("lng",sa.Float()),
        sa.Column("speed_kph",sa.Float(),server_default="0"),sa.Column("heading",sa.Float(),server_default="0"),
        sa.Column("recorded_at",sa.DateTime(timezone=True)))
    op.create_table("payment",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("reference",sa.String(40),unique=True),
        sa.Column("booking_id",sa.Integer(),sa.ForeignKey("booking.id")),
        sa.Column("amount",sa.Float()),sa.Column("status",sa.String(30),server_default="pending"),
        sa.Column("provider_session_id",sa.String(200),unique=True))
    op.create_table("maintenance",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("vehicle_id",sa.Integer(),sa.ForeignKey("vehicle.id"),nullable=False),
        sa.Column("title",sa.String(160),nullable=False),sa.Column("description",sa.Text()),
        sa.Column("scheduled_at",sa.DateTime(timezone=True)),sa.Column("completed_at",sa.DateTime(timezone=True)),
        sa.Column("cost",sa.Float(),server_default="0"),sa.Column("status",sa.String(30),server_default="scheduled"))
    op.create_table("notification",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("user_id",sa.Integer(),sa.ForeignKey("user.id"),nullable=False),
        sa.Column("title",sa.String(160),nullable=False),sa.Column("message",sa.Text()),
        sa.Column("kind",sa.String(40),server_default="info"),sa.Column("is_read",sa.Boolean(),server_default=sa.false()),
        sa.Column("created_at",sa.DateTime(timezone=True)))
    op.create_table("fuel_log",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("vehicle_id",sa.Integer(),sa.ForeignKey("vehicle.id"),nullable=False),
        sa.Column("liters",sa.Float(),nullable=False),sa.Column("cost",sa.Float(),server_default="0"),
        sa.Column("odometer_km",sa.Float()),sa.Column("logged_at",sa.DateTime(timezone=True)),
        sa.Column("notes",sa.String(300)))
    op.create_table("geofence",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("name",sa.String(120),nullable=False),
        sa.Column("lat",sa.Float(),nullable=False),sa.Column("lng",sa.Float(),nullable=False),
        sa.Column("radius_m",sa.Float(),server_default="500"),sa.Column("active",sa.Boolean(),server_default=sa.true()))
    op.create_table("tracking_session",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("booking_id",sa.Integer(),sa.ForeignKey("booking.id"),nullable=False),
        sa.Column("token_hash",sa.String(64),nullable=False,unique=True),sa.Column("active",sa.Boolean(),server_default=sa.true()),
        sa.Column("created_at",sa.DateTime(timezone=True)),sa.Column("expires_at",sa.DateTime(timezone=True)),
        sa.Column("last_seen",sa.DateTime(timezone=True)))
    op.create_table("stripe_event",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("event_id",sa.String(255),nullable=False,unique=True),
        sa.Column("event_type",sa.String(120),nullable=False),sa.Column("processed_at",sa.DateTime(timezone=True)))
    # Explicit indexes are part of this frozen baseline, not inferred from current ORM metadata.
    for table,col in [("trip","booking_id"),("telemetry","vehicle_id"),("telemetry","booking_id"),
        ("payment","booking_id"),("maintenance","vehicle_id"),("notification","user_id"),
        ("fuel_log","vehicle_id"),("tracking_session","booking_id"),("tracking_session","expires_at")]:
        op.create_index(f"ix_{table}_{col}",table,[col],unique=False)
    op.create_index("ix_tracking_session_token_hash","tracking_session",["token_hash"],unique=False)
    op.create_index("ix_stripe_event_event_id","stripe_event",["event_id"],unique=False)

def downgrade():
    for table in ["stripe_event","tracking_session","geofence","fuel_log","notification","maintenance",
                  "payment","telemetry","shipment","trip","booking","vehicle","user"]:
        op.drop_table(table)
