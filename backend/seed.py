"""Create disposable demo data for local development only.

This script is intentionally unavailable in production. Use the normal admin
provisioning flow or a separately controlled operator bootstrap for production.
"""
import os
from datetime import datetime, timezone, timedelta
from app import app, create_tracking_session
from models import db, User, Vehicle, Trip, Booking, Shipment, Telemetry, TrackingSession

def run_seed():
    if app.config.get("ENVIRONMENT") == "production":
        raise SystemExit("Refusing to seed demo users/data in production.")
    if os.getenv("TRANSITIQ_ENABLE_DEMO_SEED", "").strip().lower() not in {"1", "true", "yes"}:
        raise SystemExit("Demo seed disabled. Set TRANSITIQ_ENABLE_DEMO_SEED=1 in local development to continue.")
    password_names=["TRANSITIQ_DEMO_ADMIN_PASSWORD","TRANSITIQ_DEMO_DRIVER_PASSWORD","TRANSITIQ_DEMO_CUSTOMER_PASSWORD"]
    missing=[name for name in password_names if len(os.getenv(name,""))<14]
    if missing:
        raise SystemExit("Set unique demo passwords (at least 14 characters) for: "+", ".join(missing))
    with app.app_context():
        db.create_all()
        now=datetime.now(timezone.utc)
        admin=User.query.filter_by(email="admin@transitiq.local").first()
        if not admin:
            admin=User(name="Demo Admin",email="admin@transitiq.local",role="admin")
            db.session.add(admin)
        # Reset demo account credentials to operator-supplied unique passwords.
        admin.set_password(os.environ["TRANSITIQ_DEMO_ADMIN_PASSWORD"])
        driver=User.query.filter_by(email="driver@transitiq.local").first()
        if not driver:
            driver=User(name="Demo Driver",email="driver@transitiq.local",role="driver",phone="+919000000000")
            db.session.add(driver)
        driver.set_password(os.environ["TRANSITIQ_DEMO_DRIVER_PASSWORD"])
        customer=User.query.filter_by(email="customer@transitiq.local").first()
        if not customer:
            customer=User(name="Demo Customer",email="customer@transitiq.local",role="customer",phone="+919000000001")
            db.session.add(customer)
        customer.set_password(os.environ["TRANSITIQ_DEMO_CUSTOMER_PASSWORD"])
        db.session.flush()
        vehicle=Vehicle.query.filter_by(registration="AP 39 AB 1024").first()
        if not vehicle:
            vehicle=Vehicle(registration="AP 39 AB 1024",name="Demo Delivery Van",vehicle_type="Delivery Van",
                capacity_kg=1500,status="available",fuel_level=76)
            db.session.add(vehicle);db.session.flush()
        vehicle.driver_id=driver.id
        vehicle.last_lat=16.5062;vehicle.last_lng=80.6480;vehicle.last_seen=now
        vehicle.status="reserved"
        booking=Booking.query.filter_by(reference="BKG-DEMO001").first()
        pickup_at=now-timedelta(minutes=1);return_at=now+timedelta(hours=2)
        if not booking:
            booking=Booking(reference="BKG-DEMO001",pickup="Vijayawada",dropoff="Guntur",
                cargo_description="Demo cargo",weight_kg=320,amount=4500,status="assigned",
                customer_id=customer.id,pickup_at=pickup_at,return_at=return_at,
                assigned_at=now,vehicle_id=vehicle.id,driver_id=driver.id,distance_km=40,passengers=0)
            db.session.add(booking);db.session.flush()
        else:
            booking.customer_id=customer.id;booking.vehicle_id=vehicle.id;booking.driver_id=driver.id
            booking.status="assigned";booking.pickup_at=pickup_at;booking.return_at=return_at;booking.assigned_at=now
        trip=Trip.query.filter_by(booking_id=booking.id).first()
        if not trip:
            trip=Trip(reference="TRP-DEMO001",booking_id=booking.id,origin=booking.pickup,destination=booking.dropoff,
                status="scheduled",vehicle_id=vehicle.id,driver_id=driver.id,customer_id=customer.id)
            db.session.add(trip)
        else:
            trip.origin=booking.pickup;trip.destination=booking.dropoff;trip.status="scheduled"
            trip.vehicle_id=vehicle.id;trip.driver_id=driver.id;trip.customer_id=customer.id;trip.started_at=None
        for old in TrackingSession.query.filter_by(booking_id=booking.id,active=True).all():old.active=False
        db.session.flush()
        raw,expiry,otp=create_tracking_session(booking)
        if not Shipment.query.filter_by(tracking_number="TRK-IND-10001").first():
            db.session.add(Shipment(tracking_number="TRK-IND-10001",origin="Vijayawada",destination="Guntur",
                status="pending",customer_id=customer.id,eta=now+timedelta(days=1)))
        db.session.commit()
        print("Local demo data seeded. Use the supplied demo passwords to sign in.")
        print(f"Demo driver tracking URL: {app.config['FRONTEND_URL'].rstrip('/')}/driver-track/{raw}")
        print(f"Demo driver OTP (local terminal only): {otp}")
        print("Copy the token and OTP into TRANSITIQ_DEMO_TRACKING_TOKEN and TRANSITIQ_DEMO_TRACKING_OTP before running gps_simulator.py.")

if __name__ == "__main__":
    run_seed()
