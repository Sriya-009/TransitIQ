from datetime import datetime, timezone
from werkzeug.security import generate_password_hash, check_password_hash
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Index, text
db=SQLAlchemy()
def utcnow(): return datetime.now(timezone.utc)
class User(db.Model):
    id=db.Column(db.Integer,primary_key=True); name=db.Column(db.String(120),nullable=False)
    email=db.Column(db.String(180),unique=True,nullable=False); phone=db.Column(db.String(30)); password_hash=db.Column(db.String(255),nullable=False)
    created_at=db.Column(db.DateTime(timezone=True),default=utcnow)
    role=db.Column(db.String(20),default="customer"); active=db.Column(db.Boolean,default=True)
    def set_password(self,p): self.password_hash=generate_password_hash(p)
    def check_password(self,p): return check_password_hash(self.password_hash,p)
    def public(self): return {"id":self.id,"name":self.name,"email":self.email,"phone":self.phone,"role":self.role}
class Vehicle(db.Model):
    id=db.Column(db.Integer,primary_key=True); registration=db.Column(db.String(40),unique=True,nullable=False)
    name=db.Column(db.String(100),nullable=False); vehicle_type=db.Column(db.String(50),default="Van")
    capacity_kg=db.Column(db.Float,default=1000); seating_capacity=db.Column(db.Integer,default=4)
    base_fare=db.Column(db.Float); price_per_km=db.Column(db.Float); status=db.Column(db.String(30),default="available")
    fuel_level=db.Column(db.Float,default=80); last_lat=db.Column(db.Float); last_lng=db.Column(db.Float)
    last_seen=db.Column(db.DateTime(timezone=True)); driver_id=db.Column(db.Integer,db.ForeignKey("user.id"))
    driver=db.relationship("User")
    def public(self): return {"id":self.id,"registration":self.registration,"name":self.name,"vehicle_type":self.vehicle_type, "capacity_kg":self.capacity_kg,"seating_capacity":self.seating_capacity,
        "base_fare":self.base_fare,"price_per_km":self.price_per_km,"status":self.status,"fuel_level":self.fuel_level,"lat":self.last_lat,"lng":self.last_lng,"last_seen":self.last_seen.isoformat() if self.last_seen else None,"driver":self.driver.name if self.driver else None,"driver_id":self.driver_id}
class Trip(db.Model):
    id=db.Column(db.Integer,primary_key=True); reference=db.Column(db.String(40),unique=True)
    booking_id=db.Column(db.Integer,db.ForeignKey("booking.id"),unique=True,index=True)
    origin=db.Column(db.String(180),nullable=False); destination=db.Column(db.String(180),nullable=False)
    status=db.Column(db.String(30),default="scheduled"); vehicle_id=db.Column(db.Integer,db.ForeignKey("vehicle.id"))
    driver_id=db.Column(db.Integer,db.ForeignKey("user.id")); customer_id=db.Column(db.Integer,db.ForeignKey("user.id"))
    started_at=db.Column(db.DateTime(timezone=True))
    vehicle=db.relationship("Vehicle"); driver=db.relationship("User",foreign_keys=[driver_id]); customer=db.relationship("User",foreign_keys=[customer_id])
    booking=db.relationship("Booking",back_populates="trip",foreign_keys=[booking_id])
    def public(self): return {"id":self.id,"reference":self.reference,"booking_id":self.booking_id,"origin":self.origin,"destination":self.destination,"status":self.status,"vehicle":self.vehicle.registration if self.vehicle else None,"driver":self.driver.name if self.driver else None,"customer":self.customer.name if self.customer else None}
class Booking(db.Model):
    id=db.Column(db.Integer,primary_key=True); reference=db.Column(db.String(40),unique=True)
    pickup=db.Column(db.String(180),nullable=False); dropoff=db.Column(db.String(180),nullable=False)
    cargo_description=db.Column(db.String(250)); weight_kg=db.Column(db.Float,default=0); amount=db.Column(db.Float,default=0)
    preferred_vehicle_type=db.Column(db.String(60),default="Any suitable vehicle")
    status=db.Column(db.String(30),default="pending"); customer_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
    vehicle_id=db.Column(db.Integer,db.ForeignKey("vehicle.id")); selected_vehicle_id=db.Column(db.Integer,db.ForeignKey("vehicle.id"))
    quoted_at=db.Column(db.DateTime(timezone=True)); quote_expires_at=db.Column(db.DateTime(timezone=True)); driver_id=db.Column(db.Integer,db.ForeignKey("user.id"))
    pickup_at=db.Column(db.DateTime(timezone=True)); return_at=db.Column(db.DateTime(timezone=True)); assigned_at=db.Column(db.DateTime(timezone=True))
    passengers=db.Column(db.Integer,default=0); contact_phone=db.Column(db.String(30)); distance_km=db.Column(db.Float,default=0)
    pickup_lat=db.Column(db.Float);pickup_lng=db.Column(db.Float);dropoff_lat=db.Column(db.Float);dropoff_lng=db.Column(db.Float)
    route_geometry=db.Column(db.Text);route_duration_s=db.Column(db.Integer);distance_source=db.Column(db.String(40),default="customer_estimate")
    fare_breakdown=db.Column(db.Text)
    customer=db.relationship("User",foreign_keys=[customer_id]); vehicle=db.relationship("Vehicle",foreign_keys=[vehicle_id])
    selected_vehicle=db.relationship("Vehicle",foreign_keys=[selected_vehicle_id]); driver=db.relationship("User",foreign_keys=[driver_id])
    trip=db.relationship("Trip",back_populates="booking",uselist=False,foreign_keys="Trip.booking_id")
    def public(self): return {"id":self.id,"reference":self.reference,"pickup":self.pickup,"dropoff":self.dropoff,"cargo_description":self.cargo_description,"weight_kg":self.weight_kg,"amount":self.amount,"preferred_vehicle_type":self.preferred_vehicle_type or "Any suitable vehicle","status":self.status,"customer":self.customer.name if self.customer else None,"customer_phone":self.contact_phone or (self.customer.phone if self.customer else None), "vehicle_id":self.vehicle_id,"selected_vehicle_id":self.selected_vehicle_id,
        "selected_vehicle":{"id":self.selected_vehicle.id,"name":self.selected_vehicle.name,
            "vehicle_type":self.selected_vehicle.vehicle_type,"capacity_kg":self.selected_vehicle.capacity_kg,
            "seating_capacity":self.selected_vehicle.seating_capacity} if self.selected_vehicle else None,
        "vehicle":self.vehicle.registration if self.vehicle else None,
        "quoted_at":self.quoted_at.isoformat() if self.quoted_at else None,
        "quote_expires_at":self.quote_expires_at.isoformat() if self.quote_expires_at else None,"driver_id":self.driver_id,"driver":self.driver.name if self.driver else None,"pickup_at":self.pickup_at.isoformat() if self.pickup_at else None,"return_at":self.return_at.isoformat() if self.return_at else None,"assigned_at":self.assigned_at.isoformat() if self.assigned_at else None,"passengers":self.passengers,"distance_km":self.distance_km,"distance_source":self.distance_source,
        "route_geometry":self.route_geometry,"route_duration_s":self.route_duration_s,
        "fare_breakdown":self.fare_breakdown}
class Shipment(db.Model):
    id=db.Column(db.Integer,primary_key=True); tracking_number=db.Column(db.String(40),unique=True)
    origin=db.Column(db.String(180)); destination=db.Column(db.String(180)); status=db.Column(db.String(30),default="processing")
    eta=db.Column(db.DateTime(timezone=True)); customer_id=db.Column(db.Integer,db.ForeignKey("user.id"))
    customer=db.relationship("User")
    def public(self): return {"id":self.id,"tracking_number":self.tracking_number,"origin":self.origin,"destination":self.destination,"status":self.status,"eta":self.eta.isoformat() if self.eta else None}
class Telemetry(db.Model):
    id=db.Column(db.Integer,primary_key=True); vehicle_id=db.Column(db.Integer,db.ForeignKey("vehicle.id"),index=True)
    booking_id=db.Column(db.Integer,db.ForeignKey("booking.id"),index=True)
    lat=db.Column(db.Float); lng=db.Column(db.Float); speed_kph=db.Column(db.Float,default=0); heading=db.Column(db.Float,default=0)
    recorded_at=db.Column(db.DateTime(timezone=True),default=utcnow)
    def public(self): return {"vehicle_id":self.vehicle_id,"booking_id":self.booking_id,"lat":self.lat,"lng":self.lng,"speed_kph":self.speed_kph,"heading":self.heading,"recorded_at":self.recorded_at.isoformat()}
class Payment(db.Model):
    __table_args__ = (
        Index("uq_payment_open_booking", "booking_id", unique=True,
              sqlite_where=text("status IN ('pending','paid')"),
              postgresql_where=text("status IN ('pending','paid')")),
    )
    id=db.Column(db.Integer,primary_key=True); reference=db.Column(db.String(40),unique=True)
    booking_id=db.Column(db.Integer,db.ForeignKey("booking.id"),index=True); amount=db.Column(db.Float); status=db.Column(db.String(30),default="pending")
    provider_session_id=db.Column(db.String(200),unique=True)
    idempotency_key=db.Column(db.String(200))
    created_at=db.Column(db.DateTime(timezone=True),default=utcnow,index=True)
    checkout_expires_at=db.Column(db.DateTime(timezone=True),index=True)
    paid_at=db.Column(db.DateTime(timezone=True))
    refund_status=db.Column(db.String(30),default="not_required")
    refund_id=db.Column(db.String(200),unique=True)
    refund_failure_reason=db.Column(db.Text)
    refund_attempt=db.Column(db.Integer,default=0)
    refund_resolution_operator_id=db.Column(db.Integer,db.ForeignKey("user.id"))
    refund_resolved_at=db.Column(db.DateTime(timezone=True))
    refund_resolution_evidence=db.Column(db.Text)


class Maintenance(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    vehicle_id=db.Column(db.Integer,db.ForeignKey("vehicle.id"),nullable=False,index=True)
    title=db.Column(db.String(160),nullable=False); description=db.Column(db.Text)
    scheduled_at=db.Column(db.DateTime(timezone=True)); scheduled_end_at=db.Column(db.DateTime(timezone=True))
    completed_at=db.Column(db.DateTime(timezone=True))
    cost=db.Column(db.Float,default=0); status=db.Column(db.String(30),default="scheduled")
    vehicle=db.relationship("Vehicle")
class Notification(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    user_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
    title=db.Column(db.String(160),nullable=False); message=db.Column(db.Text)
    kind=db.Column(db.String(40),default="info"); is_read=db.Column(db.Boolean,default=False)
    created_at=db.Column(db.DateTime(timezone=True),default=utcnow)
class FuelLog(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    vehicle_id=db.Column(db.Integer,db.ForeignKey("vehicle.id"),nullable=False,index=True)
    liters=db.Column(db.Float,nullable=False); cost=db.Column(db.Float,default=0)
    odometer_km=db.Column(db.Float); logged_at=db.Column(db.DateTime(timezone=True),default=utcnow)
    notes=db.Column(db.String(300))
class Geofence(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    name=db.Column(db.String(120),nullable=False); lat=db.Column(db.Float,nullable=False)
    lng=db.Column(db.Float,nullable=False); radius_m=db.Column(db.Float,default=500)
    active=db.Column(db.Boolean,default=True)

class TrackingSession(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    booking_id=db.Column(db.Integer,db.ForeignKey("booking.id"),nullable=False,index=True)
    driver_id=db.Column(db.Integer,db.ForeignKey("user.id"),index=True)
    token_hash=db.Column(db.String(64),unique=True,nullable=False,index=True)
    active=db.Column(db.Boolean,default=True); created_at=db.Column(db.DateTime(timezone=True),default=utcnow)
    expires_at=db.Column(db.DateTime(timezone=True),index=True)
    last_seen=db.Column(db.DateTime(timezone=True))
    otp_hash=db.Column(db.String(64)); otp_expires_at=db.Column(db.DateTime(timezone=True))
    verified_at=db.Column(db.DateTime(timezone=True)); device_hash=db.Column(db.String(64))
    failed_attempts=db.Column(db.Integer,default=0); locked_until=db.Column(db.DateTime(timezone=True))
    booking=db.relationship("Booking")
    driver=db.relationship("User")


class StripeEvent(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    event_id=db.Column(db.String(255),unique=True,nullable=False,index=True)
    event_type=db.Column(db.String(120),nullable=False)
    processed_at=db.Column(db.DateTime(timezone=True),default=utcnow)


class TrackingAccessLog(db.Model):
    id=db.Column(db.Integer,primary_key=True)
    tracking_session_id=db.Column(db.Integer,db.ForeignKey("tracking_session.id"),nullable=False,index=True)
    action=db.Column(db.String(60),nullable=False)
    ip_address=db.Column(db.String(64))
    user_agent=db.Column(db.String(300))
    device_hash=db.Column(db.String(64))
    success=db.Column(db.Boolean,default=False)
    created_at=db.Column(db.DateTime(timezone=True),default=utcnow,index=True)
