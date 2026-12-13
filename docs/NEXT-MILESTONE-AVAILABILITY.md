# TransitIQ – Availability and GPS Milestone

## Date-based vehicle availability

`GET /api/vehicles/availability` requires a logged-in user and accepts:

- `pickup_at`: ISO-8601 date/time (required)
- `return_at`: ISO-8601 date/time (required)
- `weight_kg`: optional cargo weight (default `0`)
- `passengers`: optional passenger count (default `0`)
- `pickup` and `dropoff`: optional pair of addresses. When both are supplied, the server calculates the route using the configured trusted routing provider and returns a distance-based estimate.

Example:

```text
GET /api/vehicles/availability?pickup_at=2026-12-10T09:00:00%2B05:30&return_at=2026-12-10T18:00:00%2B05:30&weight_kg=250&pickup=Vijayawada&dropoff=Guntur
```

Availability is computed from booking interval overlap, maintenance interval overlap, operational deactivation, and vehicle capacity. The API does not use `Vehicle.status == available` as the availability source. Legacy maintenance rows with a missing end time are treated as open-ended and block bookings from their scheduled start onward; `in_progress` maintenance blocks availability even if its timestamps are incomplete.

## Assignment ownership

`Booking.driver_id` and its linked `Trip.driver_id` are authoritative for scheduled driver assignments. `Vehicle.driver_id` remains as a legacy/current-driver display field and is only refreshed for an assignment that is active now. Future bookings must be read from Booking/Trip records.

## GPS update throttling

The driver tracking page sends location updates no more often than `VITE_GPS_UPDATE_INTERVAL_MS` (default 7000 ms), and suppresses small movements using `VITE_GPS_MIN_MOVEMENT_METERS` (default 15 m). The backend rate limit remains enabled.

## OTP verification

Six-digit OTP values are now stored as HMAC-SHA256 digests keyed with the application secret, rather than plain SHA-256 hashes. Production must use a strong, unique `SECRET_KEY`; rotating it invalidates outstanding OTPs.

## Remaining security limitation

The current localStorage device identifier is a continuity check, not hardware-backed device authentication. A copied identifier can be replayed. For a production deployment, use a same-site HTTPS session cookie with `Secure`, `HttpOnly`, and `SameSite` attributes, ensure the frontend/API deployment supports credentialed CORS, and add explicit session-secret rotation/revocation. Do not describe localStorage binding as strong device authentication.
