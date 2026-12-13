import os, uuid, requests, secrets, hashlib, hmac, math, re, json
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_jwt_extended import JWTManager, jwt_required, create_access_token, get_jwt_identity, decode_token
from flask_socketio import SocketIO, join_room
from flask_migrate import Migrate
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sqlalchemy import func, or_, and_, text
from config import Config
from freight_pricing import calculate_freight_fare
from models import db, User, Vehicle, Trip, Booking, Shipment, Telemetry, Payment, Maintenance, Notification, FuelLog, Geofence, TrackingSession, StripeEvent, TrackingAccessLog
app=Flask(__name__); app.config.from_object(Config); db.init_app(app); migrate=Migrate(app, db)
CORS(app,origins=app.config["CORS_ORIGINS"]); JWTManager(app)
socketio=SocketIO(app,cors_allowed_origins=app.config["CORS_ORIGINS"],async_mode="threading")
limiter=Limiter(get_remote_address,app=app,default_limits=[],storage_uri=app.config["RATELIMIT_STORAGE_URI"])
def ok(x,s=200): return jsonify(x),s
def err(x,s=400): return jsonify({"error":x}),s
def me():
    try: return db.session.get(User,int(get_jwt_identity()))
    except Exception: return None
def ref(p): return p+"-"+uuid.uuid4().hex[:8].upper()
def refresh_vehicle_status(vehicle):
    if not vehicle or vehicle.status=="inactive":return
    now=datetime.now(timezone.utc)
    active_maintenance=Maintenance.query.filter_by(vehicle_id=vehicle.id).filter(
        (Maintenance.status=="in_progress") |
        ((Maintenance.status=="scheduled") & (Maintenance.scheduled_at!=None) & (Maintenance.scheduled_at<=now) &
         ((Maintenance.scheduled_end_at==None) | (Maintenance.scheduled_end_at>now)))
    ).first()
    if active_maintenance:
        vehicle.status="maintenance";return
    active_trip=Booking.query.filter_by(vehicle_id=vehicle.id,status="in_progress").first()
    if active_trip:
        vehicle.status="in_transit";return
    active_booking=Booking.query.filter_by(vehicle_id=vehicle.id,status="assigned").first()
    if active_booking:
        vehicle.status="reserved";return
    vehicle.status="available"


def parse_utc_datetime(value, field):
    try:
        parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
    except (TypeError,ValueError,AttributeError):
        raise ValueError(f"Valid {field} ISO-8601 date/time is required")
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

def vehicle_is_available(vehicle, pickup_at, return_at, weight_kg=0, passengers=0, exclude_booking_id=None):
    """Central interval-based availability check; status is operational state only."""
    if not vehicle or vehicle.status=="inactive":
        return False, "Vehicle is not operational"
    if float(vehicle.capacity_kg or 0) < float(weight_kg or 0):
        return False, "Vehicle cargo capacity is insufficient"
    if int(vehicle.seating_capacity or 0) < int(passengers or 0):
        return False, "Vehicle passenger capacity is insufficient"
    bookings=Booking.query.filter(
        or_(
            Booking.vehicle_id==vehicle.id,
            and_(Booking.selected_vehicle_id==vehicle.id,
                 Booking.status.in_(["pending","confirmed"]),
                 Booking.quote_expires_at!=None,
                 Booking.quote_expires_at>datetime.now(timezone.utc))
        ),
        Booking.status.in_(["pending","confirmed","assigned","in_progress"]),
        Booking.pickup_at < return_at, Booking.return_at > pickup_at)
    if exclude_booking_id is not None:
        bookings=bookings.filter(Booking.id!=exclude_booking_id)
    if bookings.first():
        return False, "Vehicle has an overlapping booking"
    maint=Maintenance.query.filter(Maintenance.vehicle_id==vehicle.id,
        or_(Maintenance.status=="in_progress",
            (Maintenance.status=="scheduled") & (Maintenance.scheduled_at != None) &
            (Maintenance.scheduled_at < return_at) &
            or_(Maintenance.scheduled_end_at == None, Maintenance.scheduled_end_at > pickup_at)))
    if maint.first():
        return False, "Vehicle has overlapping maintenance"
    return True, None

def create_tracking_session(booking):
    """Create a revocable link requiring a separate one-time driver OTP."""
    now=datetime.now(timezone.utc)
    if not booking.return_at:
        raise ValueError("Booking return date/time is required before tracking can be enabled")
    return_at=booking.return_at.replace(tzinfo=timezone.utc) if booking.return_at.tzinfo is None else booking.return_at
    expires=max(return_at+timedelta(hours=24), now+timedelta(hours=24))
    for old in TrackingSession.query.filter_by(booking_id=booking.id,active=True).all():
        old.active=False
    raw=secrets.token_urlsafe(32)
    otp=f"{secrets.randbelow(1000000):06d}"
    session=TrackingSession(booking_id=booking.id,driver_id=booking.driver_id,token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        otp_hash=hmac.new(app.config["SECRET_KEY"].encode(), otp.encode(), hashlib.sha256).hexdigest(),otp_expires_at=now+timedelta(minutes=10),
        active=True,expires_at=expires,failed_attempts=0)
    db.session.add(session)
    return raw,expires,otp

def tracking_audit(session, action, success, device_hash=None):
    db.session.add(TrackingAccessLog(tracking_session_id=session.id,action=action,
        ip_address=(request.remote_addr or "")[:64],
        user_agent=(request.headers.get("User-Agent") or "")[:300],
        device_hash=device_hash,success=bool(success)))

def require_verified_tracking(token):
    session=tracking_session_for(token)
    if not session:return None,err("Tracking link is invalid or expired",404)
    now=datetime.now(timezone.utc)
    if session.locked_until and (session.locked_until.replace(tzinfo=timezone.utc) if session.locked_until.tzinfo is None else session.locked_until)>now:
        return None,err("Tracking session temporarily locked. Contact operations.",429)
    if not session.verified_at or not session.device_hash:
        return None,err("Verify the driver OTP before accessing this trip",401)
    device_id=(request.headers.get("X-Tracking-Device") or "").strip()
    if not device_id:
        tracking_audit(session,"missing_device_binding",False)
        db.session.commit()
        return None,err("Tracking device session is required",401)
    candidate=hashlib.sha256(device_id.encode()).hexdigest()
    if not secrets.compare_digest(candidate,session.device_hash):
        tracking_audit(session,"device_mismatch",False,candidate)
        db.session.commit()
        return None,err("This tracking session is bound to a different device",403)
    return session,None

def tracking_session_for(token):
    digest=hashlib.sha256(token.encode()).hexdigest()
    ts=TrackingSession.query.filter_by(token_hash=digest,active=True).first()
    if not ts:return None
    now=datetime.now(timezone.utc)
    expiry=ts.expires_at
    if expiry and (expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry) <= now:
        ts.active=False;db.session.commit();return None
    b=ts.booking
    if not b or b.status not in {"assigned","in_progress"} or not b.driver_id or not b.vehicle_id:
        return None
    if ts.driver_id != b.driver_id:
        ts.active=False;db.session.commit();return None
    if not b.trip or b.trip.driver_id!=b.driver_id or b.trip.vehicle_id!=b.vehicle_id:
        return None
    return ts
def admin(fn):
    @wraps(fn)
    @jwt_required()
    def wrapped(*a,**k):
        if not me() or me().role!="admin": return err("Admin access required",403)
        return fn(*a,**k)
    return wrapped
@app.get("/api/health")
def health(): return ok({"status":"ok","service":"TransitIQ"})
@app.post("/api/auth/login")
@limiter.limit("10 per minute")
def login():
    d=request.get_json() or {}; u=User.query.filter_by(email=(d.get("email") or "").lower().strip()).first()
    if not u or not u.active or not u.check_password(d.get("password","")): return err("Invalid email or password",401)
    return ok({"access_token":create_access_token(identity=str(u.id)),"user":u.public()})
@app.post("/api/auth/signup")
def signup():
    d=request.get_json() or {}
    name=(d.get("name") or "").strip(); email=(d.get("email") or "").lower().strip(); password=d.get("password") or ""
    if len(name)<2 or "@" not in email or len(password)<8:
        return err("Enter your name, a valid email and a password with at least 8 characters")
    if User.query.filter_by(email=email).first(): return err("An account with this email already exists",409)
    user=User(name=name,email=email,phone=(d.get("phone") or "")[:30],role="customer",active=True); user.set_password(password)
    db.session.add(user); db.session.commit()
    return ok({"access_token":create_access_token(identity=str(user.id)),"user":user.public()},201)

@app.get("/api/auth/me")
@jwt_required()
def auth_me(): return ok({"user":me().public()})
@app.get("/api/dashboard/summary")
@jwt_required()
def summary():
    u=me(); q=Trip.query
    if u.role=="driver": q=q.filter_by(driver_id=u.id)
    if u.role=="customer": q=q.filter_by(customer_id=u.id)
    if u.role == "customer":
        bookings_q = Booking.query.filter_by(customer_id=u.id)
        shipments_q = Shipment.query.filter_by(customer_id=u.id)
        vehicles_q = Vehicle.query.filter(Vehicle.id.in_([t.vehicle_id for t in q.all() if t.vehicle_id]))
        revenue = db.session.query(func.coalesce(func.sum(Payment.amount),0)).join(Booking).filter(Payment.status=="paid", Booking.customer_id==u.id).scalar()
    elif u.role == "driver":
        bookings_q = Booking.query.filter(Booking.id.in_([-1]))
        shipments_q = Shipment.query.filter(Shipment.id.in_([-1]))
        assigned_vehicle_ids=db.session.query(Booking.vehicle_id).filter(
            Booking.driver_id==u.id,Booking.vehicle_id.isnot(None),
            Booking.status.in_(["assigned","in_progress"])).distinct()
        vehicles_q = Vehicle.query.filter(Vehicle.id.in_(assigned_vehicle_ids))
        revenue = 0
    else:
        bookings_q = Booking.query
        shipments_q = Shipment.query
        vehicles_q = Vehicle.query
        revenue = db.session.query(func.coalesce(func.sum(Payment.amount),0)).filter_by(status="paid").scalar()
    today=datetime.now(timezone.utc).date()
    weekly=[]
    for offset in range(6,-1,-1):
        day=today-timedelta(days=offset)
        day_start=datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc)
        day_end=day_start+timedelta(days=1)
        daily=bookings_q.filter(Booking.pickup_at>=day_start,Booking.pickup_at<day_end).count()
        weekly.append({"d":day.strftime("%a"),"v":daily})
    return ok({"metrics":{"vehicles":vehicles_q.count(),"active_trips":q.filter(Trip.status.in_(["started","in_transit"])).count(),"pending_bookings":bookings_q.filter_by(status="pending").count(),"shipments":shipments_q.count(),"revenue":float(revenue or 0)},"vehicles":[v.public() for v in vehicles_q.all()],"recent_trips":[t.public() for t in q.order_by(Trip.id.desc()).limit(10)],"weekly_activity":weekly})
@app.get("/api/vehicles")
@jwt_required()
def vehicles():
    u=me(); q=Vehicle.query
    if u.role=="driver":
        assigned_ids=db.session.query(Booking.vehicle_id).filter(Booking.driver_id==u.id,
            Booking.vehicle_id.isnot(None),Booking.status.in_(["assigned","in_progress"])).subquery()
        q=q.filter(Vehicle.id.in_(assigned_ids))
    elif u.role=="customer": return err("Vehicle directory is not available for customers",403)
    return ok([v.public() for v in q.all()])
@app.get("/api/vehicles/availability")
@jwt_required()
@limiter.limit("30 per minute")
def vehicle_availability():
    try:
        pickup_at=parse_utc_datetime(request.args.get("pickup_at"),"pickup_at")
        return_at=parse_utc_datetime(request.args.get("return_at"),"return_at")
        weight=float(request.args.get("weight_kg",0) or 0)
        passengers=int(request.args.get("passengers",0) or 0)
        vehicle_type=(request.args.get("vehicle_type") or "Any suitable vehicle").strip()
    except (ValueError,TypeError) as ex:
        return err(str(ex))
    if return_at<=pickup_at or pickup_at<=datetime.now(timezone.utc):
        return err("Return must be after a future pickup time")
    if weight<0 or weight>100000 or passengers<0 or passengers>100:
        return err("Enter valid cargo weight and passenger count")
    route=None
    pickup=request.args.get("pickup","").strip()
    dropoff=request.args.get("dropoff","").strip()
    if bool(pickup)!=bool(dropoff):return err("Provide both pickup and drop-off locations for an accurate quote")
    if pickup and dropoff:
        try:route=trusted_route_for_addresses(pickup,dropoff)
        except Exception:return err("Trusted route estimate is unavailable for these locations",422)
    distance=route["distance_km"] if route else None
    fare={"base":round(app.config["FARE_BASE"],2),
          "distance":round(distance*app.config["FARE_PER_KM"],2) if distance is not None else None,
          "weight":round(weight*app.config["FARE_PER_KG"],2),
          "passengers":round(passengers*app.config["FARE_PER_PASSENGER"],2)}
    fare["estimated_total"]=round(sum(x for x in fare.values() if x is not None),2) if distance is not None else None
    results=[]
    for vehicle in Vehicle.query.filter(Vehicle.status!="inactive").order_by(Vehicle.vehicle_type.asc(),Vehicle.capacity_kg.asc()).all():
        if vehicle_type not in {"", "Any suitable vehicle"} and vehicle.vehicle_type.lower()!=vehicle_type.lower():
            continue
        available,reason=vehicle_is_available(vehicle,pickup_at,return_at,weight,passengers)
        if available:
            vehicle_fare = calculate_freight_fare(distance, vehicle.vehicle_type) if distance is not None else None
            if vehicle_fare is None:
                vehicle_base=vehicle.base_fare if vehicle.base_fare is not None else app.config["FARE_BASE"]
                vehicle_rate=vehicle.price_per_km if vehicle.price_per_km is not None else app.config["FARE_PER_KM"]
                vehicle_fare={"base":round(vehicle_base,2),
                    "distance":round(distance*vehicle_rate,2) if distance is not None else None,
                    "weight":round(weight*app.config["FARE_PER_KG"],2),
                    "passengers":round(passengers*app.config["FARE_PER_PASSENGER"],2)}
                vehicle_fare["estimated_total"]=round(sum(x for x in vehicle_fare.values() if x is not None),2) if distance is not None else None
            else:
                vehicle_fare["estimated_total"] = vehicle_fare["total"]
            results.append({"id":vehicle.id,"name":vehicle.name,"registration":vehicle.registration,
                "vehicle_type":vehicle.vehicle_type,"capacity_kg":vehicle.capacity_kg,
                "seating_capacity":vehicle.seating_capacity,"estimated_fare":vehicle_fare["estimated_total"],
                "fare_breakdown":vehicle_fare,"distance_km":distance,"duration_s":route["duration_s"] if route else None})
    return ok({"pickup_at":pickup_at.isoformat(),"return_at":return_at.isoformat(),
               "vehicles":results,"route_distance_km":distance,"pricing_note":"Estimated server-side quote; final quote is confirmed when booking is created."})

@app.get("/api/vehicles/types")
@jwt_required()
def vehicle_types():
    return ok([row[0] for row in db.session.query(Vehicle.vehicle_type).filter(Vehicle.status!="inactive").distinct().order_by(Vehicle.vehicle_type).all() if row[0]])

@app.get("/api/vehicles/catalog")
@jwt_required()
def vehicle_catalog():
    # Backward-compatible endpoint: only current-time availability, not status-only filtering.
    now=datetime.now(timezone.utc)
    rows=[]
    for v in Vehicle.query.filter(Vehicle.status!="inactive").all():
        available,_=vehicle_is_available(v,now,now+timedelta(minutes=1),0)
        if available:
            rows.append({"id":v.id,"name":v.name,"vehicle_type":v.vehicle_type,"capacity_kg":v.capacity_kg,"registration":v.registration})
    return ok(rows)

@app.post("/api/vehicles")
@admin
def add_vehicle():
    d=request.get_json() or {}
    if "driver_id" in d or "status" in d:
        return err("Driver allocation and operational status must be managed through booking workflows",409)
    if not d.get("registration") or not d.get("name"): return err("Registration and name required")
    try:
        capacity=float(d.get("capacity_kg",1000));seats=int(d.get("seating_capacity",4))
        base_fare=float(d["base_fare"]) if d.get("base_fare") not in (None,"") else None
        price_per_km=float(d["price_per_km"]) if d.get("price_per_km") not in (None,"") else None
    except (TypeError,ValueError):return err("Invalid vehicle capacity, seats or pricing")
    if capacity<=0 or seats<1 or (base_fare is not None and base_fare<0) or (price_per_km is not None and price_per_km<0):
        return err("Capacity, seating and pricing values must be positive")
    v=Vehicle(registration=d["registration"].upper(),name=d["name"],vehicle_type=d.get("vehicle_type","Van"),
        capacity_kg=capacity,seating_capacity=seats,base_fare=base_fare,price_per_km=price_per_km)
    db.session.add(v)
    try: db.session.commit()
    except Exception: db.session.rollback(); return err("Registration already exists",409)
    socketio.emit("vehicle_created",v.public(),room="operations"); return ok(v.public(),201)
@app.patch("/api/vehicles/<int:i>")
@admin
def edit_vehicle(i):
    v=db.session.get(Vehicle,i)
    if not v:return err("Vehicle not found",404)
    d=request.get_json() or {}
    if "status" in d or "driver_id" in d:
        return err("Vehicle status and driver allocation must be changed through booking assignment or maintenance workflows",409)
    # Operational status and driver allocation are controlled by booking/maintenance workflows.
    for k in ["name","vehicle_type","capacity_kg","seating_capacity","base_fare","price_per_km","fuel_level"]:
        if k in d:
            try:
                value=(int(d[k]) if k=="seating_capacity" else float(d[k])) if k in {"capacity_kg","seating_capacity","base_fare","price_per_km","fuel_level"} else str(d[k]).strip()
            except (TypeError,ValueError):
                return err(f"Invalid {k}")
            if k in {"capacity_kg","seating_capacity"} and value<=0:return err("Vehicle capacity and seating must be positive")
            if k in {"base_fare","price_per_km"} and value<0:return err("Vehicle pricing cannot be negative")
            if k=="fuel_level" and not 0<=value<=100:return err("Fuel level must be between 0 and 100")
            if k in {"name","vehicle_type"} and not value:return err(f"{k} cannot be empty")
            setattr(v,k,value)
    db.session.commit();socketio.emit("vehicle_updated",v.public(),room="operations");return ok(v.public())
@app.get("/api/users/drivers")
@admin
def list_drivers():
    return ok([u.public() for u in User.query.filter_by(role="driver",active=True).order_by(User.name.asc()).all()])

@app.post("/api/users/drivers")
@admin
def create_driver():
    d=request.get_json() or {}
    name=(d.get("name") or "").strip(); email=(d.get("email") or "").lower().strip(); password=d.get("password") or ""; phone=(d.get("phone") or "").strip()
    if not name or "@" not in email or len(password)<10 or len(phone)<8: return err("Name, valid email, mobile number and password (at least 10 characters) are required")
    if User.query.filter_by(email=email).first(): return err("An account with this email already exists",409)
    user=User(name=name,email=email,phone=phone[:30],role="driver",active=True); user.set_password(password)
    db.session.add(user); db.session.commit()
    return ok(user.public(),201)

@app.patch("/api/users/drivers/<int:driver_id>/phone")
@admin
def update_driver_phone(driver_id):
    u=db.session.get(User,driver_id);phone=(request.get_json() or {}).get("phone","").strip()
    if not u or u.role!="driver":return err("Driver not found",404)
    if len(phone)<8 or len(phone)>30:return err("Enter a valid phone number including country code")
    u.phone=phone;db.session.commit();return ok(u.public())

@app.get("/api/trips")
@jwt_required()
def trips():
    u=me();q=Trip.query
    if u.role=="driver":q=q.filter_by(driver_id=u.id)
    if u.role=="customer":q=q.filter_by(customer_id=u.id)
    return ok([t.public() for t in q.order_by(Trip.id.desc()).all()])
@app.post("/api/trips")
@admin
def add_trip():
    return err("Standalone trip creation is disabled. Assign a booking to create its linked trip.", 410)
@app.patch("/api/trips/<int:i>/status")
@jwt_required()
def trip_status(i):
    u=me();t=db.session.get(Trip,i)
    if not t:return err("Trip not found",404)
    if u.role!="admin":return err("Drivers must use their secure GPS tracking link to start or complete a trip",403)
    s=(request.get_json() or {}).get("status")
    transitions={"scheduled":{"in_transit"},"in_transit":{"completed"}}
    if s not in transitions.get(t.status,set()):
        return err(f"Invalid trip transition: {t.status} -> {s}",409)
    if not t.booking:
        return err("Trip is not linked to a booking; manual dispatch is disabled",409)
    t.status=s
    b=t.booking
    if s=="in_transit":
        b.status="in_progress"
        t.started_at=datetime.now(timezone.utc)
        if t.vehicle:t.vehicle.status="in_transit"
    elif s in {"completed","cancelled"}:
        b.status=s
        if t.vehicle:
            if t.vehicle.driver_id==t.driver_id:t.vehicle.driver_id=None
            refresh_vehicle_status(t.vehicle)
        for session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():session.active=False
    db.session.commit()
    socketio.emit("trip_updated",t.public(),room="operations")
    socketio.emit("booking_updated",b.public(),room=f"booking:{b.id}")
    return ok(t.public())
@app.post("/api/trips/<int:i>/cancel")
@admin
def cancel_trip(i):
    t=db.session.get(Trip,i)
    if not t:return err("Trip not found",404)
    if not t.booking:return err("Trip is not linked to a booking",409)
    if t.status!="scheduled":return err("Only scheduled trips can be cancelled",409)
    b=t.booking;b.status="cancelled";t.status="cancelled"
    if t.vehicle:
        if t.vehicle.driver_id==t.driver_id:t.vehicle.driver_id=None
        refresh_vehicle_status(t.vehicle)
    for session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():session.active=False
    db.session.commit()
    socketio.emit("booking_updated",b.public(),room=f"booking:{b.id}")
    socketio.emit("trip_updated",t.public(),room="operations")
    return ok(t.public())

@app.get("/api/bookings")
@jwt_required()
def bookings():
    q=Booking.query
    if me().role=="customer":q=q.filter_by(customer_id=me().id)
    elif me().role=="driver":q=q.filter_by(driver_id=me().id)
    return ok([b.public() for b in q.order_by(Booking.id.desc()).all()])
def trusted_route_for_addresses(pickup,dropoff):
    """Resolve place names server-side and obtain driving distance from OSRM."""
    geo_headers={"User-Agent":app.config["GEOCODING_USER_AGENT"]}
    def geocode(address):
        response=requests.get(app.config["GEOCODING_URL"],params={"q":address,"format":"jsonv2","limit":1},headers=geo_headers,timeout=12)
        response.raise_for_status()
        matches=response.json()
        if not matches:raise ValueError("Address could not be located")
        return float(matches[0]["lat"]),float(matches[0]["lon"])
    p_lat,p_lng=geocode(pickup);d_lat,d_lng=geocode(dropoff)
    coords=f"{p_lng},{p_lat};{d_lng},{d_lat}"
    response=requests.get(f'{app.config["OSRM_BASE_URL"].rstrip("/")}/route/v1/driving/{coords}',
        params={"overview":"full","geometries":"geojson"},timeout=15)
    response.raise_for_status()
    routes=response.json().get("routes") or []
    if not routes:raise ValueError("No drivable route found")
    route=routes[0]
    return {"distance_km":round(float(route["distance"])/1000,2),"duration_s":int(route["duration"]),
        "pickup_lat":p_lat,"pickup_lng":p_lng,"dropoff_lat":d_lat,"dropoff_lng":d_lng,
        "geometry":route.get("geometry"),"source":"server_geocoded_osrm"}

@app.post("/api/bookings")
@jwt_required()
@limiter.limit("3 per minute")
def add_booking():
    if me().role!="customer":return err("Only customers can create bookings",403)
    d=request.get_json() or {}
    if not d.get("pickup") or not d.get("dropoff"):return err("Pickup and drop-off required")
    try:
        weight=float(d.get("weight_kg",0)); passengers=int(d.get("passengers",0)); distance=float(d.get("distance_km",0))
        pickup_at=datetime.fromisoformat(d["pickup_at"]) if d.get("pickup_at") else None
        return_at=datetime.fromisoformat(d["return_at"]) if d.get("return_at") else None
    except (TypeError,ValueError,KeyError): return err("Enter valid weight, passenger count and pickup/return dates")
    if weight<0 or weight>100000 or passengers<0 or passengers>100 or (weight==0 and passengers==0):
        return err("Enter valid requirements: provide cargo weight, passengers, or both")
    route_data=None
    if app.config.get("TESTING"):
        # Deterministic estimate is allowed only in tests; production never trusts client distance.
        if distance<=0 or distance>5000:return err("Test booking requires a valid deterministic distance")
    else:
        try:
            route_data=trusted_route_for_addresses(d["pickup"].strip(),d["dropoff"].strip())
            distance=route_data["distance_km"]
        except Exception:
            app.logger.warning("Trusted route calculation unavailable for new booking")
            return err("We could not calculate a trusted route distance. Check both addresses or contact operations.",422)
    if distance<=0 or distance>5000:return err("Calculated route distance is outside supported limits",422)
    if pickup_at is None or return_at is None:
        return err("Pickup and return date/time are required")
    if pickup_at.tzinfo is None: pickup_at=pickup_at.replace(tzinfo=timezone.utc)
    if return_at.tzinfo is None: return_at=return_at.replace(tzinfo=timezone.utc)
    now=datetime.now(timezone.utc)
    if pickup_at <= now:return err("Pickup date/time must be in the future")
    if return_at<=pickup_at:return err("Return time must be after pickup time")
    if return_at-pickup_at > timedelta(days=app.config["MAX_BOOKING_DAYS"]):
        return err(f"Booking duration cannot exceed {app.config['MAX_BOOKING_DAYS']} days")
    # A selected vehicle is revalidated on the server before creating a time-limited quote.
    vehicle_type=(d.get("preferred_vehicle_type") or "Any suitable vehicle").strip()[:60]
    selected_vehicle=None
    if d.get("selected_vehicle_id"):
        try:selected_vehicle_id=int(d["selected_vehicle_id"])
        except (TypeError,ValueError):return err("Selected vehicle ID is invalid")
        # Serialize quote creation for this vehicle on PostgreSQL. The row lock is
        # held through the availability recheck and booking insert/commit.
        selected_vehicle=Vehicle.query.filter_by(id=selected_vehicle_id).with_for_update().first()
        if not selected_vehicle:return err("Selected vehicle was not found",404)
        if vehicle_type not in {"", "Any suitable vehicle"} and selected_vehicle.vehicle_type.lower()!=vehicle_type.lower():
            return err("Selected vehicle does not match the requested category",409)
        available,why=vehicle_is_available(selected_vehicle,pickup_at,return_at,weight,passengers)
        if not available:return err(why or "Selected vehicle is no longer available",409)
    fare_vehicle_type = selected_vehicle.vehicle_type if selected_vehicle else vehicle_type
    fare_parts = calculate_freight_fare(distance, fare_vehicle_type)
    if fare_parts is None:
        base=selected_vehicle.base_fare if selected_vehicle and selected_vehicle.base_fare is not None else app.config["FARE_BASE"]
        per_km=selected_vehicle.price_per_km if selected_vehicle and selected_vehicle.price_per_km is not None else app.config["FARE_PER_KM"]
        fare_parts={"base":round(base,2),"distance":round(distance*per_km,2),
            "weight":round(weight*app.config["FARE_PER_KG"],2),
            "passengers":round(passengers*app.config["FARE_PER_PASSENGER"],2)}
        amount=round(sum(fare_parts.values()),2);fare_parts["total"]=amount
    else:
        amount=fare_parts["total"]
    quoted_at=datetime.now(timezone.utc)
    b=Booking(reference=ref("BKG"),pickup=d["pickup"].strip(),dropoff=d["dropoff"].strip(),cargo_description=(d.get("cargo_description") or "General cargo")[:250],weight_kg=weight,amount=amount,preferred_vehicle_type=vehicle_type,customer_id=me().id,pickup_at=pickup_at,return_at=return_at,passengers=passengers,contact_phone=(d.get("contact_phone") or me().phone or "")[:30],distance_km=distance,
        selected_vehicle_id=selected_vehicle.id if selected_vehicle else None,quoted_at=quoted_at,
        quote_expires_at=quoted_at+timedelta(minutes=15),
        pickup_lat=route_data["pickup_lat"] if route_data else None,pickup_lng=route_data["pickup_lng"] if route_data else None,
        dropoff_lat=route_data["dropoff_lat"] if route_data else None,dropoff_lng=route_data["dropoff_lng"] if route_data else None,
        route_geometry=json.dumps(route_data["geometry"]) if route_data else None,
        route_duration_s=int(route_data["duration_s"]) if route_data else None,
        distance_source=route_data["source"] if route_data else "customer_estimate",
        fare_breakdown=json.dumps(fare_parts))
    db.session.add(b);db.session.commit();socketio.emit("booking_created",b.public(),room="operations");return ok(b.public(),201)
@app.patch("/api/bookings/<int:i>/status")
@admin
def booking_status(i):
    b=db.session.get(Booking,i)
    if not b:return err("Booking not found",404)
    s=(request.get_json() or {}).get("status")
    if s not in {"pending","confirmed","cancelled"}:return err("Use the assignment workflow to assign a vehicle and driver")
    allowed={"pending":{"confirmed","cancelled"},"confirmed":{"cancelled"}}
    if s!=b.status and s not in allowed.get(b.status,set()):return err("Invalid booking status transition",409)
    if s=="cancelled":
        b.status="cancelled";b.selected_vehicle_id=None
        for ts in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():ts.active=False
        if b.trip:b.trip.status="cancelled"
        if b.vehicle:
            if b.vehicle.driver_id==b.driver_id:b.vehicle.driver_id=None
            refresh_vehicle_status(b.vehicle)
        if b.selected_vehicle and b.selected_vehicle.id != (b.vehicle.id if b.vehicle else None):
            refresh_vehicle_status(b.selected_vehicle)
    else:
        b.status=s
        if s == "confirmed":
            notify(b.customer_id, "Booking accepted",
                   f"Your booking {b.reference} has been accepted by operations. Vehicle and driver assignment will follow.",
                   "success")
        elif s == "pending":
            notify(b.customer_id, "Booking returned to pending",
                   f"Booking {b.reference} is pending operations review again.")
    db.session.commit()
    payload=b.public()
    socketio.emit("booking_updated",payload,room="operations")
    socketio.emit("booking_updated",payload,room=f"booking:{b.id}")
    return ok(payload)
@app.get("/api/shipments")
@jwt_required()
def shipments():
    q=Shipment.query
    if me().role=="customer":q=q.filter_by(customer_id=me().id)
    elif me().role=="driver":return ok([])  # shipments are not exposed until an explicit driver assignment exists
    return ok([s.public() for s in q.order_by(Shipment.id.desc()).all()])
@app.patch("/api/shipments/<int:i>/status")
@jwt_required()
def shipment_status(i):
    if me().role!="admin":return err("Only administrators can update shipment status until shipment-driver assignments are configured",403)
    s=db.session.get(Shipment,i)
    if not s:return err("Shipment not found",404)
    status=(request.get_json() or {}).get("status")
    if status not in {"processing","picked_up","in_transit","out_for_delivery","delivered","delayed"}:return err("Invalid status")
    s.status=status;db.session.commit();socketio.emit("shipment_updated",s.public(),room="operations");return ok(s.public())
@app.post("/api/telemetry")
@jwt_required()
def telemetry():
    d=request.get_json() or {}
    try:vid=int(d["vehicle_id"]);lat=float(d["lat"]);lng=float(d["lng"]);speed=float(d.get("speed_kph",0))
    except (KeyError,ValueError,TypeError):return err("vehicle_id, lat and lng required")
    if not(-90<=lat<=90 and -180<=lng<=180 and 0<=speed<=300):return err("Coordinates or speed out of range")
    v=db.session.get(Vehicle,vid)
    if not v:return err("Vehicle not found",404)
    if me().role not in {"admin","driver"}: return err("Not authorized to submit vehicle telemetry",403)
    active_booking=Booking.query.filter_by(vehicle_id=vid,driver_id=me().id,status="in_progress").first() if me().role=="driver" else None
    if me().role=="driver" and not active_booking:return err("GPS updates are allowed only during an active assigned trip",403)
    p=Telemetry(vehicle_id=vid,booking_id=active_booking.id if active_booking else None,lat=lat,lng=lng,speed_kph=speed,heading=float(d.get("heading",0)))
    v.last_lat=lat;v.last_lng=lng;v.last_seen=datetime.now(timezone.utc);db.session.add(p);db.session.commit()
    payload=p.public()|{"registration":v.registration};socketio.emit("vehicle_location",payload,room="operations")
    if active_booking:socketio.emit("booking_location",payload,room=f"booking:{active_booking.id}")
    return ok(payload,201)
@app.get("/api/vehicles/<int:i>/location")
@jwt_required()
def location(i):
    u=me();v=db.session.get(Vehicle,i)
    if not v:return err("Vehicle not found",404)
    q=Telemetry.query.filter_by(vehicle_id=i)
    if u.role=="driver":
        b=Booking.query.filter_by(driver_id=u.id,vehicle_id=i).filter(Booking.status.in_(["assigned","in_progress"])).first()
        if not b:return err("Not authorized",403)
        q=q.filter_by(booking_id=b.id)
    elif u.role=="customer":
        try:bid=int(request.args.get("booking_id",""))
        except ValueError:return err("A valid booking_id is required",400)
        b=Booking.query.filter_by(id=bid,customer_id=u.id,vehicle_id=i).filter(Booking.status.in_(["assigned","in_progress"])).first()
        if not b:return err("Not authorized",403)
        q=q.filter_by(booking_id=b.id)
    elif u.role!="admin":return err("Not authorized",403)
    return ok([p.public() for p in reversed(q.order_by(Telemetry.id.desc()).limit(100).all())])
@app.get("/api/routes/route")
@jwt_required()
def route():
    try:
        c=f'{request.args["fromLng"]},{request.args["fromLat"]};{request.args["toLng"]},{request.args["toLat"]}'
        r=requests.get(f'{app.config["OSRM_BASE_URL"].rstrip("/")}/route/v1/driving/{c}',params={"overview":"full","geometries":"geojson"},timeout=12);r.raise_for_status()
        x=r.json()["routes"][0];return ok({"distance_m":x["distance"],"duration_s":x["duration"],"geometry":x["geometry"]})
    except Exception as e:return err("Routing provider unavailable: "+str(e),502)
@app.post("/api/payments/checkout")
@jwt_required()
@limiter.limit("5 per minute")
def checkout():
    provider = os.getenv("PAYMENT_PROVIDER", "stripe").strip().lower()
    if provider == "mock":
        try:
            d=request.get_json() or {}
            booking=db.session.get(Booking,int(d.get("booking_id",0)))
            if not booking or (me().role!="admin" and booking.customer_id!=me().id):
                return err("Booking not found",404)
            if booking.status in {"cancelled","completed"}:
                return err("Payment is unavailable for this booking status",409)
            if booking.status not in {"confirmed","assigned"}:
                return err("Payment becomes available after operations confirms your booking and final quote",409)
            if booking.amount<=0:return err("Booking amount must be positive")
            existing=Payment.query.filter(Payment.booking_id==booking.id,Payment.status.in_(["pending","paid"])).order_by(Payment.id.desc()).first()
            if existing and existing.status=="paid":return err("This booking has already been paid",409)
            if existing and existing.provider_session_id and existing.provider_session_id.startswith("mock_"):
                payment=existing
            else:
                payment=Payment(reference=ref("PAY"),booking_id=booking.id,amount=booking.amount,status="pending",
                    checkout_expires_at=datetime.now(timezone.utc)+timedelta(minutes=30),
                    idempotency_key=f"mock-checkout-{uuid.uuid4().hex}")
                db.session.add(payment)
                db.session.flush()
                payment.provider_session_id=f"mock_{payment.reference}"
                db.session.commit()
            return ok({"mock_mode":True,"checkout_url":f'{app.config["FRONTEND_URL"].rstrip("/")}/payment/return?booking_id={booking.id}&payment_id={payment.id}&mock=1',
                       "payment_reference":payment.reference,"payment_id":payment.id})
        except Exception:
            db.session.rollback()
            app.logger.exception("Mock checkout creation failed")
            return err("Unable to create mock checkout",500)
    if provider != "stripe":return err("Unsupported PAYMENT_PROVIDER. Use stripe or mock.",500)
    if not app.config["STRIPE_SECRET_KEY"]:return err("Configure STRIPE_SECRET_KEY in backend/.env",503)
    try:
        import stripe
        stripe.api_key=app.config["STRIPE_SECRET_KEY"];d=request.get_json() or {};b=db.session.get(Booking,int(d.get("booking_id",0)))
        if not b or (me().role!="admin" and b.customer_id!=me().id):return err("Booking not found",404)
        if b.status in {"cancelled","completed"}:return err("Payment is unavailable for this booking status",409)
        if b.status not in {"confirmed","assigned"}:
            return err("Payment becomes available after operations confirms your booking and final quote",409)
        if b.selected_vehicle_id and b.quote_expires_at:
            quote_expiry=b.quote_expires_at.replace(tzinfo=timezone.utc) if b.quote_expires_at.tzinfo is None else b.quote_expires_at
            if quote_expiry<=datetime.now(timezone.utc):
                return err("Vehicle quote expired. Search availability and request a refreshed quote before payment.",409)
        if b.amount<=0:return err("Booking amount must be positive")
        existing=Payment.query.filter(Payment.booking_id==b.id,Payment.status.in_(["pending","paid"])).order_by(Payment.id.desc()).first()
        if existing and existing.status=="paid":
            return err("This booking has already been paid",409)
        if existing and existing.provider_session_id:
            try:
                old_session=stripe.checkout.Session.retrieve(existing.provider_session_id)
                if old_session.get("status")=="open" and old_session.get("url"):
                    return ok({"checkout_url":old_session.url,"payment_reference":existing.reference,"resumed":True})
                if old_session.get("status")=="expired":
                    existing.status="failed"
                    b.quote_expires_at=datetime.now(timezone.utc)
                    db.session.commit()
                else:
                    return err("The existing checkout session is still being processed. Please retry shortly.",409)
            except Exception:
                app.logger.warning("Could not retrieve existing Stripe checkout session for %s",existing.reference)
                return err("Existing checkout could not be resumed. Please try again shortly.",409)
        elif existing:
            created=existing.created_at.replace(tzinfo=timezone.utc) if existing.created_at and existing.created_at.tzinfo is None else existing.created_at
            if created and created+timedelta(minutes=35)<=datetime.now(timezone.utc):
                existing.status="failed"; b.quote_expires_at=datetime.now(timezone.utc); db.session.commit()
            else:
                return err("Checkout is being created. Please retry in a moment.",409)
        payment_ref=ref("PAY")
        checkout_deadline=datetime.now(timezone.utc)+timedelta(minutes=30)
        # Keep the selected vehicle unavailable beyond Stripe's expiry to allow
        # webhook/reconciliation processing to finish safely.
        b.quote_expires_at=checkout_deadline+timedelta(minutes=5)
        provider_key=f"transitiq-checkout-{payment_ref}"
        p=Payment(reference=payment_ref,booking_id=b.id,amount=b.amount,status="pending",
            checkout_expires_at=checkout_deadline,idempotency_key=provider_key)
        db.session.add(p)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            return err("A payment is already pending or completed for this booking",409)
        try:
            s=stripe.checkout.Session.create(mode="payment",
                success_url=f'{app.config["FRONTEND_URL"].rstrip("/")}/payment/return?booking_id={b.id}&session_id={{CHECKOUT_SESSION_ID}}',
                cancel_url=f'{app.config["FRONTEND_URL"].rstrip("/")}/payment/return?booking_id={b.id}&cancelled=1',line_items=[{"price_data":{"currency":"inr","product_data":{"name":b.reference},"unit_amount":int(b.amount*100)},"quantity":1}],
                metadata={"booking_id":str(b.id),"payment_reference":payment_ref},
                expires_at=int(checkout_deadline.timestamp()),
                idempotency_key=provider_key)
            p.provider_session_id=s.id
            db.session.commit()
        except Exception:
            db.session.rollback()
            failed=Payment.query.filter_by(reference=payment_ref).first()
            if failed:
                failed.status="failed"
                current_booking=db.session.get(Booking,failed.booking_id)
                if current_booking and current_booking.status not in {"cancelled","completed"}:
                    current_booking.quote_expires_at=datetime.now(timezone.utc)
                db.session.commit()
            app.logger.exception("Stripe checkout provider call failed")
            return err("Payment provider is temporarily unavailable",502)
        return ok({"checkout_url":s.url,"payment_reference":p.reference})
    except Exception:
        db.session.rollback()
        app.logger.exception("Stripe checkout failed")
        return err("Payment provider is temporarily unavailable",502)
@app.post("/api/payments/mock/complete")
@jwt_required()
@limiter.limit("10 per minute")
def complete_mock_payment():
    """Development-only simulator; never processes real money."""
    if os.getenv("PAYMENT_PROVIDER", "stripe").strip().lower() != "mock":
        return err("Mock payments are disabled",404)
    data=request.get_json() or {}
    try: payment_id=int(data.get("payment_id",0))
    except (TypeError,ValueError): return err("Valid payment_id is required",400)
    outcome=data.get("outcome")
    if outcome not in {"success","failure"}: return err("Outcome must be success or failure",400)
    payment=db.session.get(Payment,payment_id)
    if not payment or not payment.provider_session_id or not payment.provider_session_id.startswith("mock_"):
        return err("Mock payment not found",404)
    booking=db.session.get(Booking,payment.booking_id)
    if not booking or (me().role!="admin" and booking.customer_id!=me().id):
        return err("Booking not found",404)
    if payment.status=="paid": return err("Payment is already completed",409)
    if payment.status!="pending": return err("Only pending mock payments can be completed",409)
    if outcome=="success":
        payment.status="paid"; payment.paid_at=datetime.now(timezone.utc)
        payment.refund_status="not_required"
    else:
        payment.status="failed"
        payment.refund_failure_reason="Mock payment was simulated as failed."
        if booking.status not in {"cancelled","completed"}:
            booking.quote_expires_at=datetime.now(timezone.utc)
    db.session.commit()
    return ok({"status":payment.status,"payment_reference":payment.reference,
               "message":"Simulated payment only. No money was charged."})

@app.post("/api/payments/cancel-checkout")
@jwt_required()
@limiter.limit("5 per minute")
def cancel_checkout():
    """Expire an abandoned Stripe session and release its temporary vehicle hold."""
    try:
        import stripe
        stripe.api_key=app.config["STRIPE_SECRET_KEY"]
        d=request.get_json() or {}
        booking=db.session.get(Booking,int(d.get("booking_id",0)))
        if not booking or (me().role!="admin" and booking.customer_id!=me().id):
            return err("Booking not found",404)
        payment=Payment.query.filter_by(booking_id=booking.id,status="pending").order_by(Payment.id.desc()).first()
        if not payment:
            return ok({"status":"not_started"})
        if payment.provider_session_id:
            try:
                session=stripe.checkout.Session.retrieve(payment.provider_session_id)
                if session.get("payment_status")=="paid":
                    return err("Payment has already been received. Refresh payment status instead of cancelling.",409)
                if session.get("status")=="open":
                    stripe.checkout.Session.expire(payment.provider_session_id)
                elif session.get("status")!="expired":
                    return err("Checkout is still being processed by the payment provider.",409)
            except Exception:
                app.logger.warning("Stripe session expiration failed for %s",payment.reference)
                return err("Checkout could not be cancelled at the payment provider. Please retry.",502)
        payment.status="failed"
        if booking.status not in {"cancelled","completed"}:
            booking.quote_expires_at=datetime.now(timezone.utc)
        db.session.commit()
        return ok({"status":"failed","message":"Checkout cancelled; you can request payment again after confirmation."})
    except Exception:
        db.session.rollback()
        app.logger.exception("Checkout cancellation failed")
        return err("Unable to cancel checkout",500)

@app.get("/api/payments/booking/<int:booking_id>")
@jwt_required()
def booking_payment_status(booking_id):
    booking=db.session.get(Booking,booking_id)
    if not booking or (me().role!="admin" and booking.customer_id!=me().id):
        return err("Booking not found",404)
    payment=Payment.query.filter_by(booking_id=booking.id).order_by(Payment.id.desc()).first()
    if not payment:return ok({"booking_id":booking.id,"status":"not_started","payment":None})
    return ok({"booking_id":booking.id,"status":payment.status,"payment":{
        "id":payment.id,"reference":payment.reference,"amount":payment.amount,"created_at":payment.created_at.isoformat() if payment.created_at else None,
        "paid_at":payment.paid_at.isoformat() if payment.paid_at else None,
        "refund_status":payment.refund_status or "not_required",
        "refund_failure_reason":(
            "Refund manually verified and marked resolved."
            if payment.refund_status == "resolved" else payment.refund_failure_reason
        ),
        "refund_attempt":payment.refund_attempt or 0,
        "checkout_expires_at":payment.checkout_expires_at.isoformat() if payment.checkout_expires_at else None}})

def refund_late_payment(payment, booking, session, stripe_module):
    """Create or refresh an idempotent refund for a captured late payment.

    A stored Stripe refund ID is always retrieved rather than recreated.
    If creation previously timed out before its ID was saved, the same
    idempotency key safely retrieves/replays the original Stripe operation.
    """
    current_status = payment.refund_status or "not_required"
    if current_status in {"succeeded", "refunded"}:
        return current_status

    # If Stripe already returned a refund ID, reconcile its live status.
    if payment.refund_id:
        try:
            refund = stripe_module.Refund.retrieve(payment.refund_id)
            payment.refund_status = refund.get("status") or current_status
            if payment.refund_status == "failed":
                payment.refund_failure_reason = refund.get("failure_reason") or "Stripe reported that the refund failed."
            elif payment.refund_status in {"succeeded", "pending"}:
                payment.refund_failure_reason = None
        except Exception:
            payment.refund_status = "reconciliation_required"
            app.logger.exception("Could not retrieve refund for payment %s", payment.reference)
        return payment.refund_status

    payment_intent = session.get("payment_intent") if session else None
    if not payment_intent:
        payment.refund_status = "reconciliation_required"
    else:
        try:
            attempt = int(payment.refund_attempt or 0) + 1
            refund = stripe_module.Refund.create(
                payment_intent=payment_intent,
                idempotency_key=f"transitiq-refund-{payment.reference}-attempt-{attempt}",
            )
            payment.refund_attempt = attempt
            payment.refund_id = refund.get("id")
            payment.refund_status = refund.get("status") or "pending"
            payment.refund_failure_reason = refund.get("failure_reason")
        except Exception as exc:
            payment.refund_status = "reconciliation_required"
            payment.refund_failure_reason = str(exc)[:1000]
            app.logger.exception("Automatic refund failed for cancelled booking %s", booking.reference)

    # Notify once when the refund workflow first enters a tracked state.
    if current_status not in {"pending", "reconciliation_required"}:
        db.session.add(Notification(
            user_id=booking.customer_id,
            title="Payment received after cancellation",
            message="Your payment was received after this booking was cancelled. A refund is being processed or requires operations review.",
            kind="payment_refund",
        ))
    return payment.refund_status

@app.get("/api/admin/payments/<int:payment_id>/refund-audit")
@jwt_required()
def admin_payment_refund_audit(payment_id):
    """Return internal refund-resolution audit details to administrators only."""
    if me().role != "admin":
        return err("Administrator access required",403)
    payment = db.session.get(Payment, payment_id)
    if not payment:
        return err("Payment not found",404)
    return ok({
        "payment_id": payment.id,
        "refund_status": payment.refund_status or "not_required",
        "resolution": {
            "operator_id": payment.refund_resolution_operator_id,
            "resolved_at": payment.refund_resolved_at.isoformat() if payment.refund_resolved_at else None,
            "evidence": payment.refund_resolution_evidence,
        } if payment.refund_resolution_operator_id or payment.refund_resolved_at or payment.refund_resolution_evidence else None,
    })


@app.post("/api/payments/<int:payment_id>/refund/action")
@jwt_required()
@limiter.limit("10 per minute")
def payment_refund_action(payment_id):
    """Allow administrators to retry a failed refund or mark it resolved."""
    if me().role != "admin":
        return err("Administrator access required",403)
    payment = db.session.get(Payment, payment_id)
    if not payment:
        return err("Payment not found",404)
    booking = db.session.get(Booking, payment.booking_id)
    data = request.get_json() or {}
    action = data.get("action")
    if action == "resolve":
        evidence = str(data.get("evidence") or "").strip()
        verification = data.get("manual_verified") is True
        if not verification:
            return err("Confirm that the refund was manually verified or handled outside Stripe",400)
        if len(evidence) < 12:
            return err("Provide meaningful resolution evidence (at least 12 characters)",400)
        if payment.refund_resolution_operator_id or payment.refund_resolved_at or payment.refund_resolution_evidence:
            return err("Refund resolution audit is immutable; this payment is already resolved",409)
        if payment.refund_status not in {"failed","reconciliation_required"}:
            return err("Only failed or flagged refunds can be resolved",409)
        payment.refund_status = "resolved"
        payment.refund_failure_reason = "Refund manually verified and marked resolved."
        payment.refund_resolution_operator_id = me().id
        payment.refund_resolved_at = datetime.now(timezone.utc)
        payment.refund_resolution_evidence = evidence[:4000]
        db.session.commit()
        return ok({"refund_status":payment.refund_status,
                   "refund_failure_reason":payment.refund_failure_reason,
                   "resolution_operator_id":payment.refund_resolution_operator_id,
                   "resolved_at":payment.refund_resolved_at.isoformat(),
                   "resolution_evidence":payment.refund_resolution_evidence})
    if action != "retry":
        return err("Action must be retry or resolve",400)
    if payment.refund_status != "failed":
        return err("Only a failed refund can be retried. Reconcile or resolve flagged refunds first.",409)
    if not payment.provider_session_id:
        return err("Original Stripe checkout session is unavailable; resolve this refund manually",409)
    try:
        import stripe
        stripe.api_key = app.config["STRIPE_SECRET_KEY"]
        session = stripe.checkout.Session.retrieve(payment.provider_session_id)
        # A refund ID must be confirmed failed before a new attempt is created.
        if payment.refund_id:
            previous = stripe.Refund.retrieve(payment.refund_id)
            if previous.get("status") != "failed":
                return err("Stripe does not confirm the previous refund failed; retry blocked",409)
        payment_intent = session.get("payment_intent")
        if not payment_intent:
            return err("Stripe payment intent is unavailable; manual review required",409)
        next_attempt = int(payment.refund_attempt or 0) + 1
        refund = stripe.Refund.create(
            payment_intent=payment_intent,
            idempotency_key=f"transitiq-refund-{payment.reference}-attempt-{next_attempt}",
        )
        payment.refund_attempt = next_attempt
        payment.refund_id = refund.get("id")
        payment.refund_status = refund.get("status") or "pending"
        payment.refund_failure_reason = refund.get("failure_reason")
        if booking:
            db.session.add(Notification(user_id=booking.customer_id,
                title="Refund retry initiated",
                message="Operations has initiated another attempt to process your refund.",
                kind="payment_refund"))
        db.session.commit()
        return ok({"refund_status":payment.refund_status,"refund_attempt":payment.refund_attempt,
                   "refund_failure_reason":payment.refund_failure_reason})
    except Exception as exc:
        db.session.rollback()
        app.logger.exception("Operations refund retry failed for payment %s",payment.reference)
        return err("Refund retry failed; reconciliation or manual review is required",502)

@app.post("/api/payments/webhook")
def stripe_webhook():
    secret=app.config.get("STRIPE_WEBHOOK_SECRET")
    if not secret: return err("Stripe webhook is not configured",503)
    try:
        import stripe
        event=stripe.Webhook.construct_event(request.get_data(),request.headers.get("Stripe-Signature",""),secret)
        if StripeEvent.query.filter_by(event_id=event["id"]).first():
            return ok({"received":True,"duplicate":True})
        event_row=StripeEvent(event_id=event["id"],event_type=event["type"])
        db.session.add(event_row)
        if event["type"] in {"checkout.session.completed","checkout.session.async_payment_succeeded","checkout.session.async_payment_failed","checkout.session.expired"}:
            session=event["data"]["object"]
            payment=Payment.query.filter_by(provider_session_id=session.get("id")).with_for_update().first()
            if not payment:
                payment=Payment.query.filter_by(reference=(session.get("metadata") or {}).get("payment_reference")).with_for_update().first()
                if payment and session.get("id"):payment.provider_session_id=session.get("id")
            if payment and payment.status!="paid":
                booking=db.session.get(Booking,payment.booking_id)
                valid_amount=int(session.get("amount_total",-1))==int(round(payment.amount*100))
                valid_currency=session.get("currency")=="inr"
                if event["type"] in {"checkout.session.completed","checkout.session.async_payment_succeeded"}:
                    # A completed Checkout Session can still have an unpaid asynchronous method.
                    if (event["type"]=="checkout.session.async_payment_succeeded" or session.get("payment_status")=="paid") and booking and valid_amount and valid_currency:
                        payment.status="paid";payment.paid_at=datetime.now(timezone.utc)
                        if booking.status in {"cancelled","completed"}:
                            # Webhook and scheduled reconciliation share the same refund path.
                            refund_late_payment(payment, booking, session, stripe)
                    elif event["type"]=="checkout.session.completed" and session.get("payment_status")!="paid":
                        payment.status="pending"
                    else:
                        payment.status="failed"
                        if booking and booking.status not in {"cancelled","completed"}:
                            booking.quote_expires_at=datetime.now(timezone.utc)
                elif event["type"] in {"checkout.session.async_payment_failed","checkout.session.expired"} and payment.status=="pending":
                    payment.status="failed"
                    if booking and booking.status not in {"cancelled","completed"}:
                        booking.quote_expires_at=datetime.now(timezone.utc)
        db.session.commit()
        return ok({"received":True})
    except Exception:
        db.session.rollback()
        app.logger.warning("Stripe webhook rejected: signature, payload, or database validation failed")
        return err("Invalid Stripe webhook signature or payload",400)



# ---- Extended transport operations API ----
def notify(user_id,title,message,kind="info"):
    n=Notification(user_id=user_id,title=title,message=message,kind=kind)
    db.session.add(n)
    socketio.emit("notification",{"title":title,"message":message,"kind":kind},room=f"user:{user_id}")
    return n

@app.get("/api/admin/customers")
@admin
def admin_customers():
    rows=User.query.filter_by(role="customer").order_by(User.id.desc()).all()
    return ok([{"id":u.id,"name":u.name,"email":u.email,"active":u.active,"created_at":u.created_at.isoformat() if getattr(u,"created_at",None) else None,
               "bookings":Booking.query.filter_by(customer_id=u.id).count()} for u in rows])

@app.patch("/api/admin/users/<int:user_id>/active")
@admin
def admin_user_active(user_id):
    u=db.session.get(User,user_id)
    if not u or u.role=="admin": return err("User not found or cannot be changed",404)
    u.active=bool((request.get_json() or {}).get("active",False))
    db.session.commit()
    return ok({"id":u.id,"active":u.active})

@app.post("/api/bookings/<int:booking_id>/assign")
@limiter.limit("10 per minute")
@admin
def assign_booking(booking_id):
    d=request.get_json() or {}; b=Booking.query.filter_by(id=booking_id).with_for_update().first()
    if not b:return err("Booking not found",404)
    if b.status not in {"pending","confirmed","assigned"}:return err("Only pending or confirmed bookings can be assigned",409)
    try: vehicle_id=int(d.get("vehicle_id")); driver_id=int(d.get("driver_id"))
    except (TypeError,ValueError):return err("A vehicle and driver are required")
    # PostgreSQL row locks plus a SQLite no-op write serialize competing allocations.
    if db.engine.dialect.name == "sqlite":
        db.session.execute(text("UPDATE vehicle SET status=status WHERE id=:vid"),{"vid":vehicle_id})
    v=Vehicle.query.filter_by(id=vehicle_id).with_for_update().first(); driver=User.query.filter_by(id=driver_id).with_for_update().first()
    if not v or v.status=="inactive":return err("Vehicle is not operationally operational",409)
    if not driver or driver.role!="driver" or not driver.active:return err("Active driver not found",404)
    if not b.pickup_at or not b.return_at:return err("Booking must have pickup and return date/time before assignment",409)
    available,availability_reason=vehicle_is_available(v,b.pickup_at,b.return_at,b.weight_kg,
        passengers=b.passengers or 0,exclude_booking_id=b.id)
    if not available:return err(availability_reason or "Vehicle is unavailable for this period",409)
    # A booking must not overlap another allocation for either resource.
    overlap=(Booking.query.filter(Booking.id!=b.id,Booking.status.in_(["assigned","in_progress"]),
        Booking.pickup_at < b.return_at,Booking.return_at > b.pickup_at))
    if overlap.filter(Booking.vehicle_id==v.id).first():return err("Vehicle has another booking during this time",409)
    if overlap.filter(Booking.driver_id==driver.id).first():return err("Driver has another booking during this time",409)
    if app.config.get("ENVIRONMENT") == "production" and not (driver.phone and app.config.get("TWILIO_ACCOUNT_SID") and app.config.get("TWILIO_AUTH_TOKEN") and app.config.get("TWILIO_FROM_NUMBER")):
        return err("Driver OTP delivery is not configured; assignment cannot create a usable tracking session",503)
    now=datetime.now(timezone.utc)
    for mrec in Maintenance.query.filter_by(vehicle_id=v.id).filter(Maintenance.status.in_(["scheduled","in_progress"])).all():
        mstart=mrec.scheduled_at
        mend=mrec.scheduled_end_at or mstart
        if mrec.status=="in_progress" or (mstart and mend and mstart < b.return_at and mend > b.pickup_at):
            return err("Vehicle has a maintenance booking during this reservation",409)
    old_vehicle=b.vehicle; old_driver_id=b.driver_id
    # Revoke every previous tracking URL before changing assignment.
    for old in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():old.active=False
    # Clear stale vehicle-driver links when this booking is moved elsewhere.
    if old_vehicle and old_vehicle.id!=v.id:
        # Remove the booking's old allocation first, then recompute from every
        # remaining booking and maintenance interval (never force "available").
        b.vehicle_id=None
        b.driver_id=None
        if old_vehicle.driver_id==old_driver_id:
            other_driver_booking=Booking.query.filter(Booking.id!=b.id,Booking.vehicle_id==old_vehicle.id,
                Booking.status.in_(["assigned","in_progress"])).first()
            old_vehicle.driver_id=other_driver_booking.driver_id if other_driver_booking else None
        refresh_vehicle_status(old_vehicle)
    # Booking/Trip are authoritative for time-based driver assignments.
    # Vehicle.driver_id is not changed for future reservations; Booking/Trip own assignment history.
    if b.pickup_at <= now < b.return_at:
        v.driver_id=driver.id
    b.vehicle_id=v.id;b.selected_vehicle_id=None;b.driver_id=driver.id;b.status="assigned";b.assigned_at=now
    v.status="reserved"
    # Booking and Trip are created/updated in one transaction and share one lifecycle.
    trip=b.trip
    if not trip:
        trip=Trip(reference=ref("TRP"),booking_id=b.id,origin=b.pickup,destination=b.dropoff,
            status="scheduled",vehicle_id=v.id,driver_id=driver.id,customer_id=b.customer_id)
        db.session.add(trip)
    else:
        trip.origin=b.pickup;trip.destination=b.dropoff;trip.vehicle_id=v.id
        trip.driver_id=driver.id;trip.customer_id=b.customer_id;trip.status="scheduled"
    raw,expires,otp=create_tracking_session(b)
    notify(b.customer_id,"Booking assigned",f"Booking {b.reference} has a vehicle and driver assigned.")
    notify(driver.id,"New trip assignment",f"Booking {b.reference}: {b.pickup} to {b.dropoff}.")
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return err("Assignment could not be completed; no changes were saved",409)
    link=f'{app.config["FRONTEND_URL"].rstrip("/")}/driver-track/{raw}'
    sms_sent=False
    if driver.phone and app.config.get("TWILIO_ACCOUNT_SID") and app.config.get("TWILIO_AUTH_TOKEN") and app.config.get("TWILIO_FROM_NUMBER"):
        try:
            url=f'https://api.twilio.com/2010-04-01/Accounts/{app.config["TWILIO_ACCOUNT_SID"]}/Messages.json'
            auth=(app.config["TWILIO_ACCOUNT_SID"],app.config["TWILIO_AUTH_TOKEN"])
            link_resp=requests.post(url,auth=auth,data={"From":app.config["TWILIO_FROM_NUMBER"],"To":driver.phone,
                "Body":f'TransitIQ trip {b.reference}. Open this link to share GPS: {link}. A separate SMS contains your verification code.'},timeout=10)
            link_resp.raise_for_status()
            otp_resp=requests.post(url,auth=auth,data={"From":app.config["TWILIO_FROM_NUMBER"],"To":driver.phone,
                "Body":f'TransitIQ verification code: {otp}. Expires in 10 minutes. Never share this code.'},timeout=10)
            otp_resp.raise_for_status();sms_sent=True
        except Exception:
            app.logger.exception("Driver tracking SMS could not be sent")
            if app.config.get("ENVIRONMENT") == "production":
                for active_session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():active_session.active=False
                db.session.commit()
                return err("Driver OTP could not be delivered. Tracking session revoked; retry assignment notification.",502)
    elif app.config.get("ENVIRONMENT") == "production":
        for active_session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():active_session.active=False
        db.session.commit()
        return err("Driver OTP delivery is unavailable; tracking session revoked.",503)
    result={"booking":b.public(),"trip":trip.public(),"tracking_link":link,"tracking_expires_at":expires.isoformat(),"sms_sent":sms_sent}
    if app.config.get("ENVIRONMENT")!="production" and os.getenv("TRANSITIQ_EXPOSE_DEMO_OTP","").lower() in {"1","true","yes"}:
        result["demo_otp"]=otp
    return ok(result)

@app.post("/api/bookings/<int:booking_id>/cancel")
@jwt_required()
def cancel_booking(booking_id):
    b=db.session.get(Booking,booking_id);u=me()
    if not b:return err("Booking not found",404)
    if u.role!="admin" and b.customer_id!=u.id:return err("Not authorized",403)
    if b.status in {"in_progress","completed"}:return err("This booking can no longer be cancelled",409)
    b.status="cancelled";b.selected_vehicle_id=None
    if b.trip:b.trip.status="cancelled"
    if b.vehicle:
        if b.vehicle.driver_id==b.driver_id:b.vehicle.driver_id=None
        refresh_vehicle_status(b.vehicle)
    if b.selected_vehicle and b.selected_vehicle.id != (b.vehicle.id if b.vehicle else None):
        refresh_vehicle_status(b.selected_vehicle)
    if u.role!="admin":
        for a in User.query.filter_by(role="admin",active=True).all():notify(a.id,"Booking cancelled",f"Customer cancelled {b.reference}.")
    for ts in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():ts.active=False
    db.session.commit();return ok(b.public())

@app.get("/api/notifications")
@jwt_required()
def my_notifications():
    rows=Notification.query.filter_by(user_id=me().id).order_by(Notification.id.desc()).limit(100).all()
    return ok([{"id":n.id,"title":n.title,"message":n.message,"kind":n.kind,"is_read":n.is_read,"created_at":n.created_at.isoformat()} for n in rows])

@app.patch("/api/notifications/<int:nid>/read")
@jwt_required()
def read_notification(nid):
    n=db.session.get(Notification,nid)
    if not n or n.user_id!=me().id:return err("Notification not found",404)
    n.is_read=True;db.session.commit();return ok({"updated":True})

@app.get("/api/maintenance")
@admin
def maintenance_list():
    rows=Maintenance.query.order_by(Maintenance.id.desc()).all()
    return ok([{"id":m.id,"vehicle_id":m.vehicle_id,"vehicle":m.vehicle.registration if m.vehicle else None,"title":m.title,
      "description":m.description,"scheduled_at":m.scheduled_at.isoformat() if m.scheduled_at else None,
      "scheduled_end_at":m.scheduled_end_at.isoformat() if m.scheduled_end_at else None,
      "duration_hours":round((m.scheduled_end_at-m.scheduled_at).total_seconds()/3600,2) if m.scheduled_at and m.scheduled_end_at else None,
      "completed_at":m.completed_at.isoformat() if m.completed_at else None,"cost":m.cost,"status":m.status} for m in rows])

@app.post("/api/maintenance")
@admin
def maintenance_create():
    d=request.get_json() or {}
    try:
        v=db.session.get(Vehicle,int(d.get("vehicle_id",0)))
        cost=float(d.get("cost",0) or 0)
        scheduled=datetime.fromisoformat(d["scheduled_at"]) if d.get("scheduled_at") else None
        scheduled_end=datetime.fromisoformat(d["scheduled_end_at"]) if d.get("scheduled_end_at") else None
    except (TypeError,ValueError):return err("Valid vehicle, cost and scheduled start/end dates are required")
    if not v or not d.get("title"):return err("Valid vehicle and maintenance title required")
    if cost<0:return err("Maintenance cost cannot be negative")
    if scheduled and scheduled.tzinfo is None:scheduled=scheduled.replace(tzinfo=timezone.utc)
    if scheduled_end and scheduled_end.tzinfo is None:scheduled_end=scheduled_end.replace(tzinfo=timezone.utc)
    if not scheduled or not scheduled_end or scheduled_end<=scheduled:return err("Maintenance start and end are required; end must be after start")
    conflicts=Booking.query.filter(or_(Booking.vehicle_id==v.id,Booking.selected_vehicle_id==v.id),
        Booking.status.in_(["pending","confirmed","assigned","in_progress"]),
        Booking.pickup_at < scheduled_end,Booking.return_at > scheduled).first()
    if conflicts:return err("Maintenance period conflicts with an existing vehicle booking",409)
    maintenance_conflict=Maintenance.query.filter(Maintenance.vehicle_id==v.id,Maintenance.status.in_(["scheduled","in_progress"]),
        or_(Maintenance.status=="in_progress",
            (Maintenance.scheduled_at < scheduled_end) &
            or_(Maintenance.scheduled_end_at==None,Maintenance.scheduled_end_at > scheduled))).first()
    if maintenance_conflict:return err("Maintenance period overlaps another maintenance record",409)
    m=Maintenance(vehicle_id=v.id,title=d["title"][:160],description=(d.get("description") or "")[:2000],
        scheduled_at=scheduled,scheduled_end_at=scheduled_end,cost=cost,status="scheduled")
    db.session.add(m)
    # Future scheduled work does not make the vehicle unavailable today.
    refresh_vehicle_status(v)
    db.session.commit()
    for admin_user in User.query.filter_by(role="admin",active=True).all():
        notify(admin_user.id,"Maintenance scheduled",f"{v.registration}: {m.title}","warning")
    db.session.commit()
    return ok({"id":m.id,"vehicle_id":m.vehicle_id,"status":m.status,"scheduled_at":m.scheduled_at.isoformat() if m.scheduled_at else None,
        "scheduled_end_at":m.scheduled_end_at.isoformat() if m.scheduled_end_at else None,
        "duration_hours":round((m.scheduled_end_at-m.scheduled_at).total_seconds()/3600,2)},201)

@app.patch("/api/maintenance/<int:mid>")
@admin
def maintenance_update(mid):
    m=db.session.get(Maintenance,mid)
    if not m:return err("Maintenance record not found",404)
    d=request.get_json() or {}
    if "status" in d:
        if d["status"] not in {"scheduled","in_progress","completed","cancelled"}:return err("Invalid status")
        m.status=d["status"]
        if m.status=="completed":m.completed_at=datetime.now(timezone.utc)
    if "cost" in d:
        try:m.cost=float(d["cost"])
        except (TypeError,ValueError):return err("Invalid maintenance cost")
        if m.cost<0:return err("Maintenance cost cannot be negative")
    if "scheduled_at" in d or "scheduled_end_at" in d:
        try:
            start=datetime.fromisoformat(d.get("scheduled_at",m.scheduled_at.isoformat()))
            end=datetime.fromisoformat(d.get("scheduled_end_at",m.scheduled_end_at.isoformat()))
        except (TypeError,ValueError,AttributeError):return err("Valid maintenance start and end are required")
        if start.tzinfo is None:start=start.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:end=end.replace(tzinfo=timezone.utc)
        if end<=start:return err("Maintenance end must be after start")
        conflict=Booking.query.filter(or_(Booking.vehicle_id==m.vehicle_id,Booking.selected_vehicle_id==m.vehicle_id),
            Booking.status.in_(["pending","confirmed","assigned","in_progress"]),
            Booking.pickup_at < end,Booking.return_at > start).first()
        if conflict:return err("Maintenance period conflicts with an existing booking",409)
        other_maintenance=Maintenance.query.filter(Maintenance.id!=m.id,Maintenance.vehicle_id==m.vehicle_id,
            Maintenance.status.in_(["scheduled","in_progress"]),
            or_(Maintenance.status=="in_progress",
                (Maintenance.scheduled_at < end) &
                or_(Maintenance.scheduled_end_at==None,Maintenance.scheduled_end_at > start))).first()
        if other_maintenance:return err("Maintenance period overlaps another maintenance record",409)
        m.scheduled_at=start;m.scheduled_end_at=end
    if m.vehicle:refresh_vehicle_status(m.vehicle)
    db.session.commit()
    return ok({"id":m.id,"status":m.status,"cost":m.cost,"vehicle_status":m.vehicle.status if m.vehicle else None})

@app.get("/api/fuel")
@admin
def fuel_list():
    rows=FuelLog.query.order_by(FuelLog.id.desc()).limit(500).all()
    return ok([{"id":x.id,"vehicle_id":x.vehicle_id,"vehicle":x.vehicle.registration if x.vehicle else None,"liters":x.liters,"cost":x.cost,"odometer_km":x.odometer_km,"logged_at":x.logged_at.isoformat()} for x in rows])

@app.post("/api/fuel")
@jwt_required()
def fuel_create():
    d=request.get_json() or {};u=me()
    try:vid=int(d["vehicle_id"]);liters=float(d["liters"]);cost=float(d.get("cost",0))
    except (KeyError,TypeError,ValueError):return err("Vehicle, liters and valid cost required")
    v=db.session.get(Vehicle,vid)
    if not v:return err("Vehicle not found",404)
    if u.role=="driver" and v.driver_id!=u.id:return err("Vehicle not assigned to driver",403)
    if u.role not in {"admin","driver"}:return err("Not authorized",403)
    if liters<=0 or cost<0:return err("Fuel quantity or cost is invalid")
    f=FuelLog(vehicle_id=vid,liters=liters,cost=cost,odometer_km=float(d["odometer_km"]) if d.get("odometer_km") else None,notes=(d.get("notes") or "")[:300])
    v.fuel_level=min(100,max(0,v.fuel_level or 0))
    db.session.add(f);db.session.commit();return ok({"id":f.id,"vehicle_id":vid,"liters":liters,"cost":cost},201)

@app.get("/api/geofences")
@admin
def geofence_list():
    return ok([{"id":g.id,"name":g.name,"lat":g.lat,"lng":g.lng,"radius_m":g.radius_m,"active":g.active} for g in Geofence.query.all()])

@app.post("/api/geofences")
@admin
def geofence_create():
    d=request.get_json() or {}
    try:lat=float(d["lat"]);lng=float(d["lng"]);radius=float(d.get("radius_m",500))
    except (KeyError,TypeError,ValueError):return err("Valid coordinates required")
    if not(-90<=lat<=90 and -180<=lng<=180 and 50<=radius<=50000):return err("Coordinates or radius out of range")
    g=Geofence(name=(d.get("name") or "Geofence")[:120],lat=lat,lng=lng,radius_m=radius)
    db.session.add(g);db.session.commit();return ok({"id":g.id,"name":g.name},201)

@app.get("/api/vehicles/<int:vid>/history")
@jwt_required()
def vehicle_history(vid):
    u=me();v=db.session.get(Vehicle,vid)
    if not v:return err("Vehicle not found",404)
    q=Telemetry.query.filter_by(vehicle_id=vid)
    if u.role=="customer":
        try: bid=int(request.args.get("booking_id",""))
        except ValueError:return err("A valid booking_id is required",400)
        allowed=Booking.query.filter_by(id=bid,customer_id=u.id,vehicle_id=vid).filter(Booking.status.in_(["assigned","in_progress"])).first()
        if not allowed:return err("Not authorized",403)
        q=q.filter_by(booking_id=allowed.id)
    elif u.role=="driver":
        allowed=Booking.query.filter_by(driver_id=u.id,vehicle_id=vid).filter(Booking.status.in_(["assigned","in_progress"])).first()
        if not allowed:return err("Not authorized",403)
        q=q.filter_by(booking_id=allowed.id)
    elif u.role!="admin":return err("Not authorized",403)
    rows=q.order_by(Telemetry.id.desc()).limit(500).all()
    return ok([p.public() for p in reversed(rows)])


@app.get("/api/bookings/<int:booking_id>/tracking")
@jwt_required()
def customer_tracking(booking_id):
    b=db.session.get(Booking,booking_id);u=me()
    if not b:return err("Booking not found",404)
    if u.role!="admin" and not (u.role=="customer" and b.customer_id==u.id):return err("Not authorized",403)
    if not b.vehicle_id:return err("A vehicle has not been assigned yet",409)
    if b.status not in {"assigned","in_progress"}:return err("Tracking is no longer available for this booking",410)
    v=b.vehicle
    latest=Telemetry.query.filter_by(vehicle_id=v.id,booking_id=b.id).order_by(Telemetry.id.desc()).first()
    seen=latest.recorded_at if latest else None
    age=(datetime.now(timezone.utc)-(seen.replace(tzinfo=timezone.utc) if seen and seen.tzinfo is None else seen)).total_seconds() if seen else None
    eta=None
    if b.status=="in_progress" and b.trip and b.trip.started_at and b.route_duration_s:
        started=b.trip.started_at.replace(tzinfo=timezone.utc) if b.trip.started_at.tzinfo is None else b.trip.started_at
        eta=(started+timedelta(seconds=b.route_duration_s)).isoformat()
    return ok({"booking":b.public(),"location":{"lat":latest.lat if latest else None,"lng":latest.lng if latest else None,
        "last_seen":seen.isoformat() if seen else None,"stale":age is None or age>120},
        "eta":eta,"eta_basis":"OSRM estimated route duration from trip start" if eta else None})

@app.get("/api/bookings/<int:booking_id>/tracking/history")
@jwt_required()
def booking_tracking_history(booking_id):
    u=me();b=db.session.get(Booking,booking_id)
    if not b:return err("Booking not found",404)
    if u.role!="admin" and not (u.role=="customer" and b.customer_id==u.id):return err("Not authorized",403)
    if b.status not in {"assigned","in_progress"}:return err("Tracking is no longer available for this booking",410)
    rows=Telemetry.query.filter_by(vehicle_id=b.vehicle_id,booking_id=b.id).order_by(Telemetry.id.asc()).limit(2000).all()
    return ok([p.public() for p in rows])

@app.post("/api/driver-tracking/<token>/resume")
@limiter.limit("20 per minute")
def driver_tracking_resume(token):
    session=tracking_session_for(token)
    if not session:return err("Tracking link is invalid or expired",404)
    device_id=str((request.get_json() or {}).get("device_id") or "").strip()
    if not session.verified_at or not session.device_hash or len(device_id)<20:
        return err("Driver OTP verification is required",401)
    candidate=hashlib.sha256(device_id.encode()).hexdigest()
    if not secrets.compare_digest(candidate,session.device_hash):
        tracking_audit(session,"resume_device_mismatch",False,candidate);db.session.commit()
        return err("This tracking session is bound to another device",403)
    tracking_audit(session,"resume",True,candidate);db.session.commit()
    return ok({"verified":True})

@app.post("/api/driver-tracking/<token>/verify")
@limiter.limit("5 per 15 minutes")
def driver_tracking_verify(token):
    session=tracking_session_for(token)
    if not session:return err("Tracking link is invalid or expired",404)
    now=datetime.now(timezone.utc)
    if session.locked_until and (session.locked_until.replace(tzinfo=timezone.utc) if session.locked_until.tzinfo is None else session.locked_until)>now:
        tracking_audit(session,"otp_verify",False)
        db.session.commit()
        return err("Too many attempts. Tracking is temporarily locked.",429)
    d=request.get_json() or {}
    otp=str(d.get("otp") or "").strip()
    device_id=str(d.get("device_id") or "").strip()
    if not re.fullmatch(r"\d{6}",otp) or len(device_id)<20 or len(device_id)>200:
        tracking_audit(session,"otp_verify",False)
        db.session.commit()
        return err("Enter the six-digit OTP and a valid device session",400)
    otp_exp=session.otp_expires_at
    otp_exp=otp_exp.replace(tzinfo=timezone.utc) if otp_exp and otp_exp.tzinfo is None else otp_exp
    candidate=hmac.new(app.config["SECRET_KEY"].encode(), otp.encode(), hashlib.sha256).hexdigest()
    if not session.otp_hash or not otp_exp or otp_exp<=now or not secrets.compare_digest(candidate,session.otp_hash):
        session.failed_attempts=(session.failed_attempts or 0)+1
        if session.failed_attempts>=5:session.locked_until=now+timedelta(minutes=15)
        tracking_audit(session,"otp_verify",False)
        db.session.commit()
        return err("Invalid or expired OTP",401)
    device_hash=hashlib.sha256(device_id.encode()).hexdigest()
    if session.device_hash and not secrets.compare_digest(session.device_hash,device_hash):
        tracking_audit(session,"device_mismatch",False,device_hash)
        db.session.commit()
        return err("This tracking link is already bound to another device. Contact operations to reset it.",403)
    session.device_hash=device_hash;session.verified_at=now;session.failed_attempts=0;session.otp_hash=None;session.otp_expires_at=None
    tracking_audit(session,"otp_verify",True,device_hash)
    db.session.commit()
    return ok({"verified":True,"booking_reference":session.booking.reference})

@app.get("/api/driver-tracking/<token>")
@limiter.limit("30 per minute")
def driver_tracking_info(token):
    ts,error=require_verified_tracking(token)
    if error:return error
    tracking_audit(ts,"view_trip",True,ts.device_hash)
    if ts.booking.status not in {"assigned","in_progress"}:return err("Tracking link is invalid or expired",404)
    b=ts.booking
    db.session.commit()
    return ok({"booking_reference":b.reference,"booking_id":b.id,"pickup":b.pickup,"dropoff":b.dropoff,"status":b.status,
        "vehicle":b.vehicle.registration if b.vehicle else None,"expires_at":ts.expires_at.isoformat() if ts.expires_at else None})

@app.post("/api/driver-tracking/<token>/start")
@limiter.limit("5 per minute")
def driver_tracking_start(token):
    ts,error=require_verified_tracking(token)
    if error:return error
    b=ts.booking
    tracking_audit(ts,"start_trip",True,ts.device_hash)
    if b.status not in {"assigned","in_progress"}:return err("Trip is not ready for tracking",409)
    b.status="in_progress";b.vehicle.status="in_transit"
    if b.trip:
        b.trip.status="in_transit";b.trip.started_at=datetime.now(timezone.utc)
    db.session.commit()
    return ok({"started":True,"booking_reference":b.reference})

@app.post("/api/driver-tracking/<token>/location")
@limiter.limit("30 per minute")
def driver_tracking_location(token):
    ts,error=require_verified_tracking(token)
    if error:return error
    b=ts.booking
    if b.status!="in_progress":return err("Start the assigned trip before sharing location",409)
    d=request.get_json() or {}
    try:lat=float(d["lat"]);lng=float(d["lng"]);speed=float(d.get("speed_kph",0));heading=float(d.get("heading",0))
    except (KeyError,TypeError,ValueError):return err("Latitude and longitude are required")
    if not(-90<=lat<=90 and -180<=lng<=180 and 0<=speed<=250 and 0<=heading<=360):return err("GPS values are outside valid ranges")
    v=b.vehicle;v.last_lat=lat;v.last_lng=lng;v.last_seen=datetime.now(timezone.utc)
    point=Telemetry(vehicle_id=v.id,booking_id=b.id,lat=lat,lng=lng,speed_kph=speed,heading=heading);ts.last_seen=v.last_seen
    tracking_audit(ts,"gps_update",True,ts.device_hash);db.session.add(point);db.session.commit()
    payload=point.public()|{"registration":v.registration,"booking_id":b.id}
    socketio.emit("vehicle_location",payload,room="operations");socketio.emit("booking_location",payload,room=f"booking:{b.id}")
    return ok({"received":True,"recorded_at":v.last_seen.isoformat()})

@app.post("/api/driver-tracking/<token>/complete")
@limiter.limit("5 per minute")
def driver_tracking_complete(token):
    ts,error=require_verified_tracking(token)
    if error:return error
    b=ts.booking
    tracking_audit(ts,"complete_trip",True,ts.device_hash)
    if b.status!="in_progress":return err("Trip is not active",409)
    b.status="completed"
    if b.vehicle.driver_id==b.driver_id:b.vehicle.driver_id=None
    refresh_vehicle_status(b.vehicle)
    if b.trip:b.trip.status="completed"
    for active_session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():active_session.active=False
    db.session.commit()
    socketio.emit("booking_completed",b.public(),room=f"booking:{b.id}");return ok({"completed":True})

@app.post("/api/bookings/<int:booking_id>/tracking-link")
@limiter.limit("5 per minute")
@admin
def regenerate_tracking_link(booking_id):
    b=db.session.get(Booking,booking_id)
    if not b or not b.driver_id or b.status not in {"assigned","in_progress"}:return err("An active assigned booking is required to create a tracking link",404)
    try:
        raw,expiry,otp=create_tracking_session(b)
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("Tracking link regeneration failed")
        return err("Tracking link could not be regenerated",500)
    link=f'{app.config["FRONTEND_URL"].rstrip("/")}/driver-track/{raw}'
    sms_sent=False
    if b.driver and b.driver.phone and app.config.get("TWILIO_ACCOUNT_SID") and app.config.get("TWILIO_AUTH_TOKEN") and app.config.get("TWILIO_FROM_NUMBER"):
        try:
            url=f'https://api.twilio.com/2010-04-01/Accounts/{app.config["TWILIO_ACCOUNT_SID"]}/Messages.json'
            auth=(app.config["TWILIO_ACCOUNT_SID"],app.config["TWILIO_AUTH_TOKEN"])
            link_resp=requests.post(url,auth=auth,data={"From":app.config["TWILIO_FROM_NUMBER"],"To":b.driver.phone,
                "Body":f'TransitIQ trip {b.reference}. Open this link to share GPS: {link}. A separate SMS contains your verification code.'},timeout=10)
            link_resp.raise_for_status()
            otp_resp=requests.post(url,auth=auth,data={"From":app.config["TWILIO_FROM_NUMBER"],"To":b.driver.phone,
                "Body":f'TransitIQ verification code: {otp}. Expires in 10 minutes. Never share this code.'},timeout=10)
            otp_resp.raise_for_status();sms_sent=True
        except Exception:
            app.logger.exception("Tracking OTP delivery failed")
            for session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():session.active=False
            db.session.commit()
            return err("OTP delivery failed; tracking session revoked",502)
    elif app.config.get("ENVIRONMENT")=="production":
        for session in TrackingSession.query.filter_by(booking_id=b.id,active=True).all():session.active=False
        db.session.commit()
        return err("Driver OTP delivery is not configured",503)
    result={"tracking_link":link,"tracking_expires_at":expiry.isoformat(),"sms_sent":sms_sent}
    if app.config.get("ENVIRONMENT")!="production" and os.getenv("TRANSITIQ_EXPOSE_DEMO_OTP","").lower() in {"1","true","yes"}:
        result["demo_otp"]=otp
    return ok(result)


@socketio.on("connect")
def connected(auth=None):
    token=(auth or {}).get("token") if isinstance(auth,dict) else None
    if not token:
        return False
    try:
        claims=decode_token(token)
        identity=str(claims.get("sub"))
        user=db.session.get(User,int(identity))
        if not user or not user.active: return False
        # Global fleet telemetry is visible to admins only.
        if user.role == "admin":
            join_room("operations")
        join_room(f"user:{user.id}")
        if user.role=="customer":
            for b in Booking.query.filter_by(customer_id=user.id).filter(Booking.status.in_(["assigned","in_progress"])).all():join_room(f"booking:{b.id}")
        elif user.role=="driver":
            for b in Booking.query.filter_by(driver_id=user.id).filter(Booking.status.in_(["assigned","in_progress"])).all():join_room(f"booking:{b.id}")
        return True
    except Exception:
        return False
@app.cli.command("purge-expired-gps")
def purge_expired_gps():
    """Delete GPS telemetry older than the configured retention period."""
    cutoff=datetime.now(timezone.utc)-timedelta(days=app.config["GPS_RETENTION_DAYS"])
    deleted=Telemetry.query.filter(Telemetry.recorded_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
    print(f"Deleted {deleted} telemetry rows older than {app.config['GPS_RETENTION_DAYS']} days.")

@app.cli.command("purge-tracking-audit")
def purge_tracking_audit():
    """Apply the configured retention policy to tracking access audit records."""
    cutoff=datetime.now(timezone.utc)-timedelta(days=app.config["TRACKING_AUDIT_RETENTION_DAYS"])
    deleted=TrackingAccessLog.query.filter(TrackingAccessLog.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
    print(f"Deleted {deleted} tracking audit rows older than {app.config['TRACKING_AUDIT_RETENTION_DAYS']} days.")

@app.cli.command("reconcile-pending-payments")
def reconcile_pending_payments():
    """Reconcile Stripe sessions; schedule this command with cron/Task Scheduler."""
    if not app.config.get("STRIPE_SECRET_KEY"):
        raise SystemExit("STRIPE_SECRET_KEY is not configured")
    import stripe
    stripe.api_key=app.config["STRIPE_SECRET_KEY"]
    now=datetime.now(timezone.utc)
    rows=Payment.query.filter_by(status="pending").all()
    changed=0
    for payment in rows:
        if not payment.provider_session_id:
            # Checkout creation may have crashed before persisting the provider session.
            if payment.created_at and (now-(payment.created_at.replace(tzinfo=timezone.utc) if payment.created_at.tzinfo is None else payment.created_at)).total_seconds()>2700:
                payment.status="failed";changed+=1
            continue
        try:
            session=stripe.checkout.Session.retrieve(payment.provider_session_id)
            booking=db.session.get(Booking,payment.booking_id)
            amount_ok=int(session.get("amount_total",-1))==int(round(payment.amount*100))
            if session.get("payment_status")=="paid" and amount_ok and session.get("currency")=="inr":
                if booking and booking.status not in {"cancelled","completed"}:
                    payment.status="paid";payment.paid_at=now
                else:
                    # Funds captured after cancellation/completion must be refunded,
                    # not silently recorded as a failed payment.
                    payment.status="paid"
                    payment.paid_at=payment.paid_at or now
                    if booking:
                        refund_late_payment(payment, booking, session, stripe)
                changed+=1
            elif session.get("status")=="expired":
                payment.status="failed"
                if booking and booking.status not in {"cancelled","completed"}:
                    booking.quote_expires_at=now
                changed+=1
            elif payment.checkout_expires_at and (payment.checkout_expires_at.replace(tzinfo=timezone.utc) if payment.checkout_expires_at.tzinfo is None else payment.checkout_expires_at)<=now:
                payment.status="failed"
                if booking and booking.status not in {"cancelled","completed"}:
                    booking.quote_expires_at=now
                changed+=1
        except Exception:
            app.logger.warning("Payment reconciliation could not retrieve payment reference %s",payment.reference)
    db.session.commit()
    print(f"Reconciled {len(rows)} pending payments; changed {changed}.")


def reconcile_refund_payment(payment, booking, stripe_module):
    """Refresh one refund; provider/session errors remain explicitly flagged."""
    try:
        if payment.refund_id:
            refund = stripe_module.Refund.retrieve(payment.refund_id)
            payment.refund_status = refund.get("status") or "pending"
            if payment.refund_status == "failed":
                payment.refund_failure_reason = refund.get("failure_reason") or "Stripe reported that the refund failed."
            elif payment.refund_status in {"succeeded", "pending"}:
                payment.refund_failure_reason = None
            return payment.refund_status
        if not payment.provider_session_id:
            payment.refund_status = "reconciliation_required"
            payment.refund_failure_reason = "Original Stripe checkout session is unavailable."
            return payment.refund_status
        session = stripe_module.checkout.Session.retrieve(payment.provider_session_id)
        return refund_late_payment(payment, booking, session, stripe_module)
    except Exception as exc:
        payment.refund_status = "reconciliation_required"
        payment.refund_failure_reason = str(exc)[:1000]
        app.logger.exception("Refund reconciliation failed for payment %s", payment.reference)
        return payment.refund_status


@app.cli.command("reconcile-pending-refunds")
def reconcile_pending_refunds():
    """Refresh Stripe refund statuses and retry safely recoverable refund requests.

    Schedule this independently from reconcile-pending-payments (for example,
    every 5-10 minutes). Stripe refund creation uses a stable idempotency key.
    """
    if not app.config.get("STRIPE_SECRET_KEY"):
        raise SystemExit("STRIPE_SECRET_KEY is not configured")
    import stripe
    stripe.api_key = app.config["STRIPE_SECRET_KEY"]
    rows = Payment.query.filter(
        Payment.status == "paid",
        Payment.refund_status.in_(["pending", "reconciliation_required"]),
    ).all()
    checked = 0
    for payment in rows:
        booking = db.session.get(Booking, payment.booking_id)
        if not booking:
            payment.refund_status = "reconciliation_required"
            continue
        reconcile_refund_payment(payment, booking, stripe)
        checked += 1
    db.session.commit()
    print(f"Checked {checked} pending refunds.")


@app.errorhandler(404)
def missing(e):
    return err("Endpoint not found", 404)


@app.errorhandler(500)
def broken(e):
    db.session.rollback()
    return err("Internal server error", 500)


if app.config.get("ENVIRONMENT") != "production":
    with app.app_context():
        db.create_all()

        # Lightweight additive migration for existing SQLite installations.
        if db.engine.dialect.name == "sqlite":
            from sqlalchemy import text

            columns = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(booking)")
                ).fetchall()
            }

            additions = {
                "preferred_vehicle_type": "VARCHAR(60) DEFAULT 'Any suitable vehicle'",
                "vehicle_id": "INTEGER",
                "driver_id": "INTEGER",
                "pickup_at": "DATETIME",
                "return_at": "DATETIME",
                "assigned_at": "DATETIME",
                "passengers": "INTEGER DEFAULT 0",
                "contact_phone": "VARCHAR(30)",
                "distance_km": "FLOAT DEFAULT 0",
                "pickup_lat": "FLOAT",
                "pickup_lng": "FLOAT",
                "dropoff_lat": "FLOAT",
                "dropoff_lng": "FLOAT",
                "route_geometry": "TEXT",
                "route_duration_s": "INTEGER",
                "distance_source": "VARCHAR(40) DEFAULT 'customer_estimate'",
                "fare_breakdown": "TEXT",
            }

            additions.update({
                "selected_vehicle_id": "INTEGER",
                "quoted_at": "DATETIME",
                "quote_expires_at": "DATETIME",
            })

            for col, ddl in additions.items():
                if col not in columns:
                    db.session.execute(
                        text(f"ALTER TABLE booking ADD COLUMN {col} {ddl}")
                    )

            vehicle_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(vehicle)")
                ).fetchall()
            }

            for col, ddl in {
                "seating_capacity": "INTEGER NOT NULL DEFAULT 4",
                "base_fare": "FLOAT",
                "price_per_km": "FLOAT",
            }.items():
                if col not in vehicle_cols:
                    db.session.execute(
                        text(f"ALTER TABLE vehicle ADD COLUMN {col} {ddl}")
                    )

            trip_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(trip)")
                ).fetchall()
            }

            if "booking_id" not in trip_cols:
                db.session.execute(
                    text("ALTER TABLE trip ADD COLUMN booking_id INTEGER")
                )

            if "started_at" not in trip_cols:
                db.session.execute(
                    text("ALTER TABLE trip ADD COLUMN started_at DATETIME")
                )

            telemetry_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(telemetry)")
                ).fetchall()
            }

            if "booking_id" not in telemetry_cols:
                db.session.execute(
                    text("ALTER TABLE telemetry ADD COLUMN booking_id INTEGER")
                )

            tracking_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(tracking_session)")
                ).fetchall()
            }

            if "expires_at" not in tracking_cols:
                db.session.execute(
                    text("ALTER TABLE tracking_session ADD COLUMN expires_at DATETIME")
                )

            db.session.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ux_trip_booking_id ON trip(booking_id)")
            )
            db.session.execute(
                text("CREATE INDEX IF NOT EXISTS ix_telemetry_booking_id ON telemetry(booking_id)")
            )
            db.session.execute(
                text("CREATE INDEX IF NOT EXISTS ix_tracking_expires_at ON tracking_session(expires_at)")
            )

            maintenance_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(maintenance)")
                ).fetchall()
            }

            if "scheduled_end_at" not in maintenance_cols:
                db.session.execute(
                    text("ALTER TABLE maintenance ADD COLUMN scheduled_end_at DATETIME")
                )

            tracking_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(tracking_session)")
                ).fetchall()
            }

            tracking_additions = {
                "driver_id": "INTEGER",
                "otp_hash": "VARCHAR(64)",
                "otp_expires_at": "DATETIME",
                "verified_at": "DATETIME",
                "device_hash": "VARCHAR(64)",
                "failed_attempts": "INTEGER DEFAULT 0",
                "locked_until": "DATETIME",
            }

            for col, ddl in tracking_additions.items():
                if col not in tracking_cols:
                    db.session.execute(
                        text(f"ALTER TABLE tracking_session ADD COLUMN {col} {ddl}")
                    )

            db.session.execute(
                text("UPDATE tracking_session SET active=0 WHERE driver_id IS NULL")
            )
            db.session.execute(
                text("CREATE INDEX IF NOT EXISTS ix_tracking_session_driver_id ON tracking_session(driver_id)")
            )

            payment_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(payment)")
                ).fetchall()
            }

            payment_additions = {
                "created_at": "DATETIME",
                "checkout_expires_at": "DATETIME",
                "idempotency_key": "VARCHAR(200)",
                "paid_at": "DATETIME",
            }

            for col, ddl in payment_additions.items():
                if col not in payment_cols:
                    db.session.execute(
                        text(f"ALTER TABLE payment ADD COLUMN {col} {ddl}")
                    )

            db.session.execute(
                text("CREATE INDEX IF NOT EXISTS ix_payment_created_at ON payment(created_at)")
            )

            payment_columns = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(payment)")
                ).fetchall()
            }

            if "refund_status" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_status VARCHAR(30) DEFAULT 'not_required'")
                )

            if "refund_id" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_id VARCHAR(200)")
                )

            if "refund_failure_reason" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_failure_reason TEXT")
                )

            if "refund_attempt" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_attempt INTEGER DEFAULT 0")
                )

            if "refund_resolution_operator_id" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_resolution_operator_id INTEGER")
                )

            if "refund_resolved_at" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_resolved_at DATETIME")
                )

            if "refund_resolution_evidence" not in payment_columns:
                db.session.execute(
                    text("ALTER TABLE payment ADD COLUMN refund_resolution_evidence TEXT")
                )

            db.session.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_refund_id ON payment(refund_id)")
            )
            db.session.execute(
                text("CREATE INDEX IF NOT EXISTS ix_payment_checkout_expires_at ON payment(checkout_expires_at)")
            )
            db.session.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_idempotency_key ON payment(idempotency_key)")
            )

            db.session.execute(
                text("UPDATE tracking_session SET expires_at=datetime(created_at, '+1 day') WHERE expires_at IS NULL AND created_at IS NOT NULL")
            )

            user_cols = {
                row[1]
                for row in db.session.execute(
                    text("PRAGMA table_info(user)")
                ).fetchall()
            }

            if "phone" not in user_cols:
                db.session.execute(
                    text("ALTER TABLE user ADD COLUMN phone VARCHAR(30)")
                )

            if "created_at" not in user_cols:
                db.session.execute(
                    text("ALTER TABLE user ADD COLUMN created_at DATETIME")
                )

            db.session.commit()

        # Backfill a Trip row for legacy assigned bookings.
        for booking in Booking.query.filter(
            Booking.vehicle_id.isnot(None),
            Booking.driver_id.isnot(None)
        ).all():

            if not booking.trip:
                linked_trip = Trip(
                    reference=ref("TRP"),
                    booking_id=booking.id,
                    origin=booking.pickup,
                    destination=booking.dropoff,
                    status=(
                        "in_transit" if booking.status == "in_progress"
                        else "completed" if booking.status == "completed"
                        else "cancelled" if booking.status == "cancelled"
                        else "scheduled"
                    ),
                    vehicle_id=booking.vehicle_id,
                    driver_id=booking.driver_id,
                    customer_id=booking.customer_id,
                )
                db.session.add(linked_trip)

            if (
                booking.status in {"assigned", "in_progress"}
                and booking.vehicle
                and not booking.vehicle.driver_id
            ):
                booking.vehicle.driver_id = booking.driver_id

        db.session.commit()

else:
    # Production schema changes are applied explicitly with flask db upgrade.
    app.logger.info(
        "Production schema management is delegated to Flask-Migrate."
    )


if __name__ == "__main__":
    socketio.run(
        app,
        host="0.0.0.0",
        port=5000,
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
        allow_unsafe_werkzeug=True,
    )
