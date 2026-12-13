# Customer vehicle search milestone

## Customer workflow

1. Customer enters pickup and drop-off addresses.
2. Customer chooses pickup and return date/time.
3. Customer enters passenger count and cargo weight.
4. Customer optionally filters by vehicle category.
5. Frontend calls `GET /api/vehicles/availability`.
6. Results show vehicle cargo capacity, seating capacity, route distance/duration and vehicle-specific estimated price.
7. Selecting a result opens booking confirmation. The selected vehicle is sent as `selected_vehicle_id`.
8. The booking API rechecks availability server-side and creates a 15-minute quote hold.
9. Checkout rejects an expired selected-vehicle quote; customer must search and request a fresh quote.

## Availability API

`GET /api/vehicles/availability` parameters:

- `pickup_at` and `return_at`: ISO-8601 timestamps
- `pickup` and `dropoff`: both supplied for trusted route distance and duration
- `weight_kg` and `passengers`: capacity requirements
- `vehicle_type`: optional category filter; omit or use `Any suitable vehicle` for all categories

The response includes a `vehicles` array with `seating_capacity`, `capacity_kg`, `distance_km`, `duration_s`, `estimated_fare` and `fare_breakdown`.

## Vehicle pricing and capacity

`Vehicle` now has `seating_capacity`, `base_fare`, and `price_per_km`. When vehicle-specific prices are null, the application uses the configured default fare rates. Admin vehicle create/update APIs accept these fields.

## Assignment source of truth

`Booking.driver_id`, `Booking.vehicle_id`, `Trip.driver_id`, and `Trip.vehicle_id` are the authoritative assignment records. `Vehicle.driver_id` remains a legacy/current-driver hint and is not used to calculate driver vehicle counts or future assignments.

## Maintenance conflict rule

A scheduled maintenance record with a missing `scheduled_end_at` is treated as open-ended by availability, maintenance creation and maintenance update checks. In-progress maintenance always blocks availability. Vehicle operational status is recalculated after maintenance creation and updates.

## GPS simulator

`GPS_SIMULATOR_INTERVAL_SECONDS` controls the simulator interval (default 7 seconds). Browser GPS remains configured through `VITE_GPS_UPDATE_INTERVAL_MS` (default 7000 ms) and `VITE_GPS_MIN_MOVEMENT_METERS` (default 15 m).

## Remaining production work

The browser localStorage device identifier is still not a server-issued HttpOnly cookie credential. Stronger session-cookie handling, an admin availability calendar, actual trip-distance/completion records, and complete end-to-end verification remain future work. Install backend and frontend dependencies before running the full test suite and production build.
