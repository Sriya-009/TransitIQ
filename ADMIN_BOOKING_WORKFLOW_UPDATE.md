# TransitIQ admin booking workflow update

## What changed
- Admins now see explicit **Accept booking** and **Reject** actions for pending requests.
- Accepting changes the booking from `pending` to `confirmed`; it does not silently assign a vehicle or driver.
- A confirmed booking can then use the existing **Assign vehicle & driver** workflow, which validates availability and creates the linked trip and tracking session.
- Customers receive an in-app notification when operations accepts a booking.
- Booking status updates are emitted to the operations room and the individual booking room.

## Apply
1. Back up your working project.
2. Extract this ZIP into a separate folder and compare/merge it with your working project.
3. Copy the updated `backend/app.py` and `frontend/src/App.jsx` into the corresponding folders in your working project.
4. Keep your existing local `backend/.env` file in place. It was intentionally not read, changed, or included in this archive.
5. Restart Flask and Vite.
6. Sign in using an admin account and open **Bookings**.

## Workflow
`pending` -> Admin accepts -> `confirmed` -> Admin assigns vehicle and driver -> `assigned`.

Rejecting a pending booking uses the existing `cancelled` state. Assignment remains protected by the existing backend validation.

## Validation
- `backend/app.py` passed Python syntax compilation.
- Frontend production build was not run in this environment; run `npm run build` inside `frontend` on your machine.
