from datetime import datetime, timedelta, timezone
from flask_jwt_extended import create_access_token
from app import app, db
from models import User, Vehicle, Booking, Trip

def auth(user_id):
    with app.app_context():
        return {"Authorization": f"Bearer {create_access_token(identity=str(user_id))}"}

def test_vehicle_patch_cannot_bypass_allocation(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first()
        vehicle=Vehicle(registration="PATCH-GUARD",name="Van")
        db.session.add(vehicle);db.session.commit();vid=vehicle.id;aid=admin.id
    response=client.patch(f"/api/vehicles/{vid}",headers=auth(aid),json={"status":"available","driver_id":999})
    assert response.status_code==409

def test_standalone_trip_creation_is_disabled(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first();aid=admin.id
    response=client.post("/api/trips",headers=auth(aid),json={"origin":"A","destination":"B"})
    assert response.status_code==410

def test_booking_requires_future_pickup_and_return(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first();cid=customer.id
    headers=auth(cid)
    missing=client.post("/api/bookings",headers=headers,json={"pickup":"A","dropoff":"B"})
    assert missing.status_code==400
    now=datetime.now(timezone.utc)
    past=client.post("/api/bookings",headers=headers,json={"pickup":"A","dropoff":"B",
        "weight_kg":10,"distance_km":10,"pickup_at":(now-timedelta(hours=1)).isoformat(),
        "return_at":(now+timedelta(hours=1)).isoformat()})
    assert past.status_code==400

def test_trip_status_cannot_skip_or_reverse_lifecycle(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first()
        customer=User.query.filter_by(role="customer").first()
        driver=User.query.filter_by(role="driver").first()
        vehicle=Vehicle(registration="STATE-1",name="Van")
        db.session.add(vehicle);db.session.flush()
        start=datetime.now(timezone.utc)+timedelta(days=2)
        booking=Booking(reference="STATE-BKG",pickup="A",dropoff="B",customer_id=customer.id,
            vehicle_id=vehicle.id,driver_id=driver.id,pickup_at=start,return_at=start+timedelta(hours=2),status="assigned")
        db.session.add(booking);db.session.flush()
        trip=Trip(reference="STATE-TRP",booking_id=booking.id,origin="A",destination="B",
            vehicle_id=vehicle.id,driver_id=driver.id,customer_id=customer.id,status="scheduled")
        db.session.add(trip);db.session.commit();tid=trip.id;aid=admin.id
    skip=client.patch(f"/api/trips/{tid}/status",headers=auth(aid),json={"status":"completed"})
    assert skip.status_code==409
    started=client.patch(f"/api/trips/{tid}/status",headers=auth(aid),json={"status":"in_transit"})
    assert started.status_code==200
    reverse=client.patch(f"/api/trips/{tid}/status",headers=auth(aid),json={"status":"scheduled"})
    assert reverse.status_code==409
    done=client.patch(f"/api/trips/{tid}/status",headers=auth(aid),json={"status":"completed"})
    assert done.status_code==200
    reverse_done=client.patch(f"/api/trips/{tid}/status",headers=auth(aid),json={"status":"in_transit"})
    assert reverse_done.status_code==409

def test_trip_cancellation_is_separate_and_scheduled_only(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first()
        customer=User.query.filter_by(role="customer").first()
        trip=Trip(reference="CANCEL-TRP",origin="A",destination="B",customer_id=customer.id,status="scheduled")
        db.session.add(trip);db.session.commit();tid=trip.id;aid=admin.id
    response=client.post(f"/api/trips/{tid}/cancel",headers=auth(aid))
    assert response.status_code==409  # manual/unlinked trip cannot be cancelled


def test_only_one_open_payment_per_booking(client):
    from models import Payment
    from sqlalchemy.exc import IntegrityError
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        booking=Booking(reference="PAY-IDEMP",pickup="A",dropoff="B",customer_id=customer.id,amount=100)
        db.session.add(booking);db.session.flush()
        db.session.add(Payment(reference="PAY-ONE",booking_id=booking.id,amount=100,status="pending"))
        db.session.commit()
        db.session.add(Payment(reference="PAY-TWO",booking_id=booking.id,amount=100,status="pending"))
        try:
            db.session.commit()
            assert False, "Second open payment should violate unique partial index"
        except IntegrityError:
            db.session.rollback()


def test_tracking_link_requires_otp_before_trip_access(client):
    from app import create_tracking_session
    from models import TrackingSession
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        driver=User.query.filter_by(role="driver").first()
        vehicle=Vehicle(registration="OTP-TEST",name="OTP Van")
        db.session.add(vehicle);db.session.flush()
        start=datetime.now(timezone.utc)+timedelta(days=1)
        booking=Booking(reference="OTP-BOOK",pickup="A",dropoff="B",customer_id=customer.id,
            driver_id=driver.id,vehicle_id=vehicle.id,status="assigned",pickup_at=start,return_at=start+timedelta(hours=2))
        db.session.add(booking);db.session.flush()
        db.session.add(Trip(reference="OTP-TRIP",booking_id=booking.id,origin="A",destination="B",
            vehicle_id=vehicle.id,driver_id=driver.id,customer_id=customer.id,status="scheduled"))
        db.session.flush()
        raw,expires,otp=create_tracking_session(booking)
        db.session.commit();bid=booking.id
    response=client.get(f"/api/driver-tracking/{raw}")
    assert response.status_code==401
    device="test-device-session-identifier-00001"
    invalid=client.post(f"/api/driver-tracking/{raw}/verify",json={"otp":"000000","device_id":device})
    assert invalid.status_code==401
    valid=client.post(f"/api/driver-tracking/{raw}/verify",json={"otp":otp,"device_id":device})
    assert valid.status_code==200
    resumed=client.post(f"/api/driver-tracking/{raw}/resume",json={"device_id":device})
    assert resumed.status_code==200
    view=client.get(f"/api/driver-tracking/{raw}",headers={"X-Tracking-Device":device})
    assert view.status_code==200
    wrong_device=client.get(f"/api/driver-tracking/{raw}",headers={"X-Tracking-Device":"another-device-session-identifier"})
    assert wrong_device.status_code==403

def test_tracking_otp_attempts_lock_session(client):
    from app import create_tracking_session
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        driver=User.query.filter_by(role="driver").first()
        vehicle=Vehicle(registration="OTP-LOCK",name="OTP Van")
        db.session.add(vehicle);db.session.flush()
        start=datetime.now(timezone.utc)+timedelta(days=1)
        booking=Booking(reference="OTP-LOCK-BOOK",pickup="A",dropoff="B",customer_id=customer.id,
            driver_id=driver.id,vehicle_id=vehicle.id,status="assigned",pickup_at=start,return_at=start+timedelta(hours=2))
        db.session.add(booking);db.session.flush()
        db.session.add(Trip(reference="OTP-LOCK-TRIP",booking_id=booking.id,origin="A",destination="B",
            vehicle_id=vehicle.id,driver_id=driver.id,customer_id=customer.id,status="scheduled"))
        db.session.flush()
        raw,expires,otp=create_tracking_session(booking);db.session.commit()
    for _ in range(5):
        response=client.post(f"/api/driver-tracking/{raw}/verify",json={"otp":"111111","device_id":"otp-device-session-identifier"})
    assert response.status_code==401
    locked=client.post(f"/api/driver-tracking/{raw}/verify",json={"otp":otp,"device_id":"otp-device-session-identifier"})
    assert locked.status_code==429

def test_maintenance_requires_non_overlapping_start_and_end(client):
    with app.app_context():
        admin=User.query.filter_by(role="admin").first()
        vehicle=Vehicle(registration="MAINT-TEST",name="Maintenance Van")
        db.session.add(vehicle);db.session.commit();aid=admin.id;vid=vehicle.id
    start=(datetime.now(timezone.utc)+timedelta(days=3)).isoformat()
    end=(datetime.now(timezone.utc)+timedelta(days=4)).isoformat()
    bad=client.post("/api/maintenance",headers=auth(aid),json={"vehicle_id":vid,"title":"Service","scheduled_at":end,"scheduled_end_at":start})
    assert bad.status_code==400
    good=client.post("/api/maintenance",headers=auth(aid),json={"vehicle_id":vid,"title":"Service","scheduled_at":start,"scheduled_end_at":end})
    assert good.status_code==201

def test_concurrent_assignment_same_vehicle_is_serialized_on_postgres(client):
    import concurrent.futures
    from flask import current_app
    with app.app_context():
        if db.engine.dialect.name!="postgresql":
            import pytest
            pytest.skip("Run this integration test against PostgreSQL to verify row-level locking.")
        admin=User.query.filter_by(role="admin").first()
        customer=User.query.filter_by(role="customer").first()
        drivers=User.query.filter_by(role="driver").all()
        if len(drivers)<2:
            second=User(name="Second Driver",email="second-driver@test.local",phone="+919000000004",role="driver")
            second.set_password("DriverPassword123");db.session.add(second);db.session.flush();drivers.append(second)
        vehicle=Vehicle(registration="CONCURRENT-1",name="Concurrent Van")
        db.session.add(vehicle);db.session.flush()
        start=datetime.now(timezone.utc)+timedelta(days=5)
        bookings=[]
        for n in range(2):
            b=Booking(reference=f"CONCURRENT-{n}",pickup="A",dropoff="B",customer_id=customer.id,
                pickup_at=start,return_at=start+timedelta(hours=2),weight_kg=10,status="confirmed")
            db.session.add(b);db.session.flush();bookings.append(b.id)
        aid=admin.id;vid=vehicle.id;dids=[drivers[0].id,drivers[1].id]
        db.session.commit()
        token=create_access_token(identity=str(aid))
    def assign(pair):
        bid,did=pair
        with app.test_client() as c:
            return c.post(f"/api/bookings/{bid}/assign",headers={"Authorization":f"Bearer {token}"},
                json={"vehicle_id":vid,"driver_id":did}).status_code
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        statuses=list(pool.map(assign,zip(bookings,dids)))
    assert sum(code==200 for code in statuses)==1
    assert sum(code==409 for code in statuses)==1


def test_demo_seed_refuses_production(monkeypatch):
    from seed import run_seed
    monkeypatch.setitem(app.config,"ENVIRONMENT","production")
    with __import__("pytest").raises(SystemExit):
        run_seed()

def test_booking_quote_uses_server_rate_components_in_test_mode(client):
    with app.app_context():
        customer=User.query.filter_by(role="customer").first();cid=customer.id
    now=datetime.now(timezone.utc)
    response=client.post("/api/bookings",headers=auth(cid),json={"pickup":"A","dropoff":"B",
        "weight_kg":10,"passengers":2,"distance_km":40,
        "pickup_at":(now+timedelta(days=2)).isoformat(),"return_at":(now+timedelta(days=2,hours=3)).isoformat()})
    assert response.status_code==201
    body=response.get_json()
    assert body["amount"]==1088.0  # 500 base + 480 distance + 8 weight + 100 passengers
    assert body["distance_source"]=="customer_estimate"
    assert body["fare_breakdown"]


def test_trusted_route_helper_uses_server_geocoder_and_osrm(monkeypatch):
    from types import SimpleNamespace
    from app import trusted_route_for_addresses
    responses=[
        SimpleNamespace(raise_for_status=lambda:None,json=lambda:[{"lat":"16.50","lon":"80.60"}]),
        SimpleNamespace(raise_for_status=lambda:None,json=lambda:[{"lat":"16.30","lon":"80.40"}]),
        SimpleNamespace(raise_for_status=lambda:None,json=lambda:{"routes":[{"distance":42000,"duration":3600,"geometry":{"type":"LineString","coordinates":[[80.6,16.5],[80.4,16.3]]}}]})
    ]
    calls=[]
    def fake_get(url,**kwargs):
        calls.append((url,kwargs));return responses.pop(0)
    monkeypatch.setattr("app.requests.get",fake_get)
    result=trusted_route_for_addresses("Pickup address","Dropoff address")
    assert result["distance_km"]==42.0
    assert result["duration_s"]==3600
    assert result["source"]=="server_geocoded_osrm"
    assert len(calls)==3

def test_stripe_webhook_does_not_mark_unpaid_checkout_as_paid(client,monkeypatch):
    import sys
    from types import SimpleNamespace
    from models import Payment
    with app.app_context():
        customer=User.query.filter_by(role="customer").first()
        booking=Booking(reference="WEBHOOK-TEST",pickup="A",dropoff="B",customer_id=customer.id,amount=200,status="confirmed")
        db.session.add(booking);db.session.flush()
        payment=Payment(reference="PAY-WEBHOOK",booking_id=booking.id,amount=200,status="pending",provider_session_id="cs_webhook")
        db.session.add(payment);db.session.commit();bid=booking.id
    event_holder={"event":{"id":"evt_unpaid","type":"checkout.session.completed","data":{"object":{
        "id":"cs_webhook","payment_status":"unpaid","amount_total":20000,"currency":"inr"}}}}
    fake_stripe=SimpleNamespace(Webhook=SimpleNamespace(construct_event=lambda *args:event_holder["event"]))
    monkeypatch.setitem(sys.modules,"stripe",fake_stripe)
    monkeypatch.setitem(app.config,"STRIPE_WEBHOOK_SECRET","whsec_test")
    unpaid=client.post("/api/payments/webhook",data=b"payload",headers={"Stripe-Signature":"test"})
    assert unpaid.status_code==200
    with app.app_context():
        assert db.session.get(Payment,1).status=="pending"
    event_holder["event"]={"id":"evt_async_paid","type":"checkout.session.async_payment_succeeded","data":{"object":{
        "id":"cs_webhook","payment_status":"paid","amount_total":20000,"currency":"inr"}}}
    paid=client.post("/api/payments/webhook",data=b"payload",headers={"Stripe-Signature":"test"})
    assert paid.status_code==200
    with app.app_context():
        assert Payment.query.filter_by(reference="PAY-WEBHOOK").first().status=="paid"
