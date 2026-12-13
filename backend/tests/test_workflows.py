from datetime import datetime, timedelta, timezone
from flask_jwt_extended import create_access_token
from app import app, db, vehicle_is_available
from models import User, Vehicle, Booking, TrackingSession, Payment


def token(user_id):
    with app.app_context():
        return create_access_token(identity=str(user_id))


def make_booking(client, customer_token, pickup_at, return_at, weight=100, selected_vehicle_id=None):
    return client.post("/api/bookings", headers={"Authorization": f"Bearer {customer_token}"}, json={
        "pickup": "Guntur", "dropoff": "Vijayawada", "cargo_description": "Boxes",
        "weight_kg": weight, "distance_km": 50, "passengers": 0,
        "pickup_at": pickup_at.isoformat(), "return_at": return_at.isoformat(), "amount": 1,
        **({"selected_vehicle_id": selected_vehicle_id} if selected_vehicle_id else {})
    })


def test_customer_amount_is_server_calculated_and_dates_saved(client):
    with app.app_context():
        customer = User.query.filter_by(role="customer").first(); cid = customer.id
    ct = token(cid); now = datetime.now(timezone.utc)
    response = make_booking(client, ct, now + timedelta(days=1), now + timedelta(days=1, hours=2))
    assert response.status_code == 201
    assert response.json["amount"] > 1
    assert response.json["pickup_at"]


def test_assignment_creates_tracking_session(client):
    with app.app_context():
        admin = User.query.filter_by(role="admin").first(); driver = User.query.filter_by(role="driver").first(); customer = User.query.filter_by(role="customer").first()
        v = Vehicle(registration="TEST-1", name="Van", capacity_kg=1000, status="available")
        db.session.add(v); db.session.commit(); vid=v.id; aid=admin.id; did=driver.id; cid=customer.id
    now = datetime.now(timezone.utc)
    created = make_booking(client, token(cid), now + timedelta(days=1), now + timedelta(days=1, hours=3))
    bid=created.json["id"]
    response=client.post(f"/api/bookings/{bid}/assign",headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":vid,"driver_id":did})
    assert response.status_code == 200
    assert response.json["tracking_link"].startswith("http://localhost:5173/driver-track/")
    with app.app_context():
        assert TrackingSession.query.filter_by(booking_id=bid,active=True).count()==1


def test_customer_cannot_read_another_customers_booking(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first(); other=User(name="Other",email="other@test.local",role="customer");other.set_password("OtherPassword123");db.session.add(other);db.session.commit();oid=other.id
    response=client.get("/api/bookings",headers={"Authorization":f"Bearer {token(oid)}"})
    assert response.status_code==200
    assert response.json==[]


def test_overlapping_vehicle_assignment_is_rejected(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first();customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="OVERLAP-1",name="Truck",capacity_kg=1000,status="available");db.session.add(vehicle);db.session.commit();aid=admin.id;did=driver.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=2)
    first=make_booking(client,token(cid),start,start+timedelta(hours=4))
    second=make_booking(client,token(cid),start+timedelta(hours=2),start+timedelta(hours=6))
    headers={"Authorization":f"Bearer {token(aid)}"}
    assert client.post(f"/api/bookings/{first.json['id']}/assign",headers=headers,json={"vehicle_id":vid,"driver_id":did}).status_code==200
    conflict=client.post(f"/api/bookings/{second.json['id']}/assign",headers=headers,json={"vehicle_id":vid,"driver_id":did})
    assert conflict.status_code==409


def test_assignment_syncs_vehicle_and_creates_linked_trip(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="SYNC-1",name="Van",capacity_kg=1000,status="available")
        db.session.add(vehicle);db.session.commit();aid=admin.id;did=driver.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=3)
    booking=make_booking(client,token(cid),start,start+timedelta(hours=3))
    response=client.post(f"/api/bookings/{booking.json['id']}/assign",
        headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":vid,"driver_id":did})
    assert response.status_code==200
    with app.app_context():
        saved=db.session.get(Booking,booking.json["id"])
        # Booking and Trip own future assignments; Vehicle.driver_id is only a current-driver hint.
        assert saved.driver_id==did
        assert saved.vehicle.driver_id is None
        assert saved.trip is not None
        assert saved.trip.booking_id==saved.id
        assert saved.trip.vehicle_id==vid
        assert saved.trip.driver_id==did


def test_reassignment_revokes_previous_tracking_link(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        second=User(name="Second Driver",email="driver2@test.local",role="driver");second.set_password("SecondPassword123")
        vehicle=Vehicle(registration="REASSIGN-1",name="Van",capacity_kg=1000,status="available")
        db.session.add_all([second,vehicle]);db.session.commit();aid=admin.id;did=driver.id;did2=second.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=4)
    booking=make_booking(client,token(cid),start,start+timedelta(hours=3))
    headers={"Authorization":f"Bearer {token(aid)}"}
    first=client.post(f"/api/bookings/{booking.json['id']}/assign",headers=headers,json={"vehicle_id":vid,"driver_id":did})
    old_token=first.json["tracking_link"].rsplit("/",1)[-1]
    second_response=client.post(f"/api/bookings/{booking.json['id']}/assign",headers=headers,json={"vehicle_id":vid,"driver_id":did2})
    assert second_response.status_code==200
    assert client.get(f"/api/driver-tracking/{old_token}").status_code==404
    with app.app_context():
        assert TrackingSession.query.filter_by(booking_id=booking.json["id"],active=True).count()==1


def test_expired_tracking_link_is_rejected(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="EXPIRE-1",name="Van",capacity_kg=1000,status="available")
        db.session.add(vehicle);db.session.commit();aid=admin.id;did=driver.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=5)
    booking=make_booking(client,token(cid),start,start+timedelta(hours=2))
    response=client.post(f"/api/bookings/{booking.json['id']}/assign",
        headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":vid,"driver_id":did})
    raw=response.json["tracking_link"].rsplit("/",1)[-1]
    with app.app_context():
        session=TrackingSession.query.filter_by(booking_id=booking.json["id"],active=True).first()
        session.expires_at=datetime.now(timezone.utc)-timedelta(seconds=1);db.session.commit()
    assert client.get(f"/api/driver-tracking/{raw}").status_code==404


def test_customer_tracking_history_is_booking_scoped(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        other=User(name="Other",email="history-other@test.local",role="customer")
        other.set_password("OtherPassword123");db.session.add(other);db.session.commit()
        vid=Vehicle.query.first().id;other_id=other.id
        b=Booking(reference="HISTORY-OTHER",pickup="A",dropoff="B",customer_id=other_id,
            vehicle_id=vid,status="in_progress",amount=1)
        db.session.add(b);db.session.flush()
        db.session.add(Telemetry(vehicle_id=vid,booking_id=b.id,lat=16.5,lng=80.6))
        db.session.commit();bid=b.id;cid=customer.id
    response=client.get(f"/api/bookings/{bid}/tracking/history",
        headers={"Authorization":f"Bearer {token(cid)}"})
    assert response.status_code==403


def test_future_maintenance_does_not_block_vehicle_now(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();vehicle=Vehicle(registration="FUTURE-M",name="Van",status="available")
        db.session.add(vehicle);db.session.commit();aid=admin.id;vid=vehicle.id
    response=client.post("/api/maintenance",headers={"Authorization":f"Bearer {token(aid)}"},
        json={"vehicle_id":vid,"title":"Scheduled service",
              "scheduled_at":(datetime.now(timezone.utc)+timedelta(days=30)).isoformat(),
              "scheduled_end_at":(datetime.now(timezone.utc)+timedelta(days=30,hours=2)).isoformat()})
    assert response.status_code==201
    with app.app_context():
        assert db.session.get(Vehicle,vid).status=="available"


def test_inactive_driver_cannot_be_assigned(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        driver.active=False
        vehicle=Vehicle(registration="INACTIVE-D",name="Van",capacity_kg=1000,status="available")
        db.session.add(vehicle);db.session.commit();aid=admin.id;did=driver.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=6)
    booking=make_booking(client,token(cid),start,start+timedelta(hours=2))
    response=client.post(f"/api/bookings/{booking.json['id']}/assign",
        headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":vid,"driver_id":did})
    assert response.status_code==404


def test_vehicle_under_active_maintenance_cannot_be_assigned(client):
    from models import Maintenance
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="MAINT-1",name="Van",capacity_kg=1000,status="available")
        db.session.add(vehicle);db.session.flush()
        db.session.add(Maintenance(vehicle_id=vehicle.id,title="Engine repair",status="in_progress"))
        db.session.commit();aid=admin.id;did=driver.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=7)
    booking=make_booking(client,token(cid),start,start+timedelta(hours=2))
    response=client.post(f"/api/bookings/{booking.json['id']}/assign",
        headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":vid,"driver_id":did})
    assert response.status_code==409


def test_cancelled_booking_revokes_tracking_link_and_trip(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="CANCEL-1",name="Van",capacity_kg=1000,status="available")
        db.session.add(vehicle);db.session.commit();aid=admin.id;did=driver.id;cid=customer.id;vid=vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=8)
    booking=make_booking(client,token(cid),start,start+timedelta(hours=2))
    headers={"Authorization":f"Bearer {token(aid)}"}
    assigned=client.post(f"/api/bookings/{booking.json['id']}/assign",headers=headers,json={"vehicle_id":vid,"driver_id":did})
    raw=assigned.json["tracking_link"].rsplit("/",1)[-1]
    cancelled=client.post(f"/api/bookings/{booking.json['id']}/cancel",headers={"Authorization":f"Bearer {token(cid)}"})
    assert cancelled.status_code==200
    assert client.get(f"/api/driver-tracking/{raw}").status_code==404
    with app.app_context():
        saved=db.session.get(Booking,booking.json["id"])
        assert saved.trip.status=="cancelled"
        assert saved.vehicle.status=="available"


def test_date_based_vehicle_availability_checks_seats_and_category(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        van=Vehicle(registration="AVAIL-VAN",name="Passenger Van",vehicle_type="Van",
                    capacity_kg=1200,seating_capacity=8,status="reserved")
        bus=Vehicle(registration="AVAIL-BUS",name="Mini Bus",vehicle_type="Bus",
                    capacity_kg=2000,seating_capacity=20,status="available")
        db.session.add_all([van,bus]);db.session.commit();cid=customer.id
    start=datetime.now(timezone.utc)+timedelta(days=8)
    params={"pickup_at":start.isoformat(),"return_at":(start+timedelta(hours=4)).isoformat(),
            "weight_kg":100,"passengers":6}
    response=client.get("/api/vehicles/availability",headers={"Authorization":f"Bearer {token(cid)}"},query_string=params)
    assert response.status_code==200
    found={v["registration"]:v for v in response.json["vehicles"]}
    assert "AVAIL-VAN" in found
    assert found["AVAIL-VAN"]["seating_capacity"]==8
    assert "AVAIL-BUS" in found
    filtered=client.get("/api/vehicles/availability",headers={"Authorization":f"Bearer {token(cid)}"},
        query_string={**params,"vehicle_type":"Van"})
    assert filtered.status_code==200
    assert {v["registration"] for v in filtered.json["vehicles"]}=={"AVAIL-VAN"}


def test_assignment_rejects_vehicle_with_too_few_seats(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first()
        driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="SEAT-CHECK-1",name="Four Seater",capacity_kg=1000,
                        seating_capacity=4,status="available")
        db.session.add(vehicle);db.session.commit()
        aid,did,cid,vid=admin.id,driver.id,customer.id,vehicle.id
    start=datetime.now(timezone.utc)+timedelta(days=10)
    response=client.post("/api/bookings",headers={"Authorization":f"Bearer {token(cid)}"},json={
        "pickup":"A","dropoff":"B","weight_kg":0,"passengers":8,"distance_km":30,
        "pickup_at":start.isoformat(),"return_at":(start+timedelta(hours=2)).isoformat()})
    assert response.status_code==201
    assigned=client.post(f"/api/bookings/{response.json['id']}/assign",
        headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":vid,"driver_id":did})
    assert assigned.status_code==409
    assert "passenger capacity" in assigned.json["error"].lower()


def test_passenger_only_booking_allows_zero_cargo(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first();cid=customer.id
    start=datetime.now(timezone.utc)+timedelta(days=12)
    response=client.post("/api/bookings",headers={"Authorization":f"Bearer {token(cid)}"},json={
        "pickup":"A","dropoff":"B","weight_kg":0,"passengers":4,"distance_km":30,
        "pickup_at":start.isoformat(),"return_at":(start+timedelta(hours=2)).isoformat()})
    assert response.status_code==201
    assert response.json["weight_kg"]==0
    assert response.json["passengers"]==4


def test_zero_cargo_and_zero_passengers_is_rejected(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first();cid=customer.id
    start=datetime.now(timezone.utc)+timedelta(days=13)
    response=client.post("/api/bookings",headers={"Authorization":f"Bearer {token(cid)}"},json={
        "pickup":"A","dropoff":"B","weight_kg":0,"passengers":0,"distance_km":30,
        "pickup_at":start.isoformat(),"return_at":(start+timedelta(hours=2)).isoformat()})
    assert response.status_code==400


def test_assignment_clears_temporary_selected_vehicle_hold(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first()
        driver=User.query.filter_by(role="driver").first()
        customer=User.query.filter_by(role="customer").first()
        selected=Vehicle(registration="HOLD-SELECTED",name="Selected Van",capacity_kg=1000,seating_capacity=8)
        allocated=Vehicle(registration="HOLD-ALLOCATED",name="Allocated Van",capacity_kg=1000,seating_capacity=8)
        db.session.add_all([selected,allocated]);db.session.commit()
        aid,did,cid,selected_id,allocated_id=admin.id,driver.id,customer.id,selected.id,allocated.id
    start=datetime.now(timezone.utc)+timedelta(days=15)
    created=client.post("/api/bookings",headers={"Authorization":f"Bearer {token(cid)}"},json={
        "pickup":"A","dropoff":"B","weight_kg":0,"passengers":4,"distance_km":25,
        "selected_vehicle_id":selected_id,"pickup_at":start.isoformat(),
        "return_at":(start+timedelta(hours=3)).isoformat()})
    assert created.status_code==201
    booking_id=created.json["id"]
    assigned=client.post(f"/api/bookings/{booking_id}/assign",
        headers={"Authorization":f"Bearer {token(aid)}"},json={"vehicle_id":allocated_id,"driver_id":did})
    assert assigned.status_code==200
    with app.app_context():
        saved=db.session.get(Booking,booking_id)
        assert saved.vehicle_id==allocated_id
        assert saved.selected_vehicle_id is None


def test_payment_pending_hold_survives_original_quote_expiry(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        vehicle=Vehicle(registration="PAY-HOLD-1",name="Van",capacity_kg=1000,seating_capacity=4,status="available")
        db.session.add(vehicle);db.session.commit()
        now=datetime.now(timezone.utc)
        booking=Booking(reference="PAY-HOLD-BKG",pickup="A",dropoff="B",customer_id=customer.id,
            weight_kg=100,amount=100,status="confirmed",selected_vehicle_id=vehicle.id,
            pickup_at=now+timedelta(days=2),return_at=now+timedelta(days=2,hours=2),
            quoted_at=now-timedelta(minutes=20),quote_expires_at=now+timedelta(minutes=15))
        db.session.add(booking);db.session.commit()
        payment=Payment(reference="PAY-HOLD-PAY",booking_id=booking.id,amount=100,status="pending",
            checkout_expires_at=now+timedelta(minutes=30))
        # Checkout creation extends quote_expires_at to checkout expiry + grace.
        booking.quote_expires_at=payment.checkout_expires_at+timedelta(minutes=5)
        db.session.add(payment);db.session.commit()
        available,reason=vehicle_is_available(vehicle,booking.pickup_at,booking.return_at,100,0)
        assert not available
        assert reason=="Vehicle has an overlapping booking"
