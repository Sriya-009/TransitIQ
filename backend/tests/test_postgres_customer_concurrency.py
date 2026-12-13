"""PostgreSQL integration coverage for simultaneous customer vehicle quotes.

Run with TRANSITIQ_TEST_DATABASE_URL pointing at a disposable PostgreSQL DB.
SQLite is skipped because it does not implement SELECT FOR UPDATE row locking.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from flask_jwt_extended import create_access_token

from app import app, db
from models import Booking, User, Vehicle


def test_two_overlapping_customer_requests_only_one_reserves_selected_vehicle(client):
    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            pytest.skip("Requires PostgreSQL row-level locking; set TRANSITIQ_TEST_DATABASE_URL")
        customer = User.query.filter_by(role="customer").first()
        vehicle = Vehicle(
            registration="PG-RACE-1", name="Race van", capacity_kg=1500,
            seating_capacity=8, status="available",
        )
        db.session.add(vehicle)
        db.session.commit()
        customer_id, vehicle_id = customer.id, vehicle.id

    start = datetime.now(timezone.utc) + timedelta(days=10)
    barrier = threading.Barrier(2)

    def submit(offset_minutes):
        with app.app_context():
            auth_token = create_access_token(identity=str(customer_id))
        payload = {
            "pickup": "Guntur", "dropoff": "Vijayawada", "cargo_description": "Boxes",
            "weight_kg": 100, "distance_km": 50, "passengers": 0,
            "pickup_at": (start + timedelta(minutes=offset_minutes)).isoformat(),
            "return_at": (start + timedelta(hours=2, minutes=offset_minutes)).isoformat(),
            "selected_vehicle_id": vehicle_id,
        }
        barrier.wait(timeout=10)
        with app.test_client() as thread_client:
            return thread_client.post(
                "/api/bookings", json=payload,
                headers={"Authorization": f"Bearer {auth_token}"},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [0, 30]))

    assert sorted(response.status_code for response in results) == [201, 409]
    with app.app_context():
        active_holds = Booking.query.filter(
            Booking.selected_vehicle_id == vehicle_id,
            Booking.quote_expires_at > datetime.now(timezone.utc),
        ).count()
        assert active_holds == 1
