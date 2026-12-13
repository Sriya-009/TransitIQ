"""TransitIQ heavy-lorry freight rate card.

Rates are selected by vehicle tyre category and total one-way route distance.
Boundary policy: 500 km belongs to slab 1; 1,000 km to slab 2;
1,500 km to slab 3. Distances above 1,500 km use slab 4.
"""
from __future__ import annotations

RATE_CARD = {
    "12": (
        (500, 75.0),
        (1000, 70.0),
        (1500, 67.0),
        (float("inf"), 65.0),
    ),
    "14": (
        (500, 90.0),
        (1000, 85.0),
        (1500, 80.0),
        (float("inf"), 76.0),
    ),
    "16": (
        (500, 100.0),
        (1000, 95.0),
        (1500, 90.0),
        (float("inf"), 86.0),
    ),
}


def tyre_category(vehicle_type: str | None) -> str | None:
    """Return 12, 14, or 16 for supported heavy-lorry labels."""
    label = (vehicle_type or "").strip().lower()
    for category in RATE_CARD:
        if category in label and ("tyre" in label or "tire" in label or label == category):
            return category
    return None


def calculate_freight_fare(distance_km: float, vehicle_type: str) -> dict | None:
    """Calculate the approved heavy-lorry distance-only freight fare.

    Returns None for vehicle categories outside this rate card so other fleet
    categories can continue using the existing generic pricing configuration.
    """
    distance = float(distance_km)
    if distance <= 0:
        raise ValueError("Distance must be greater than zero")
    category = tyre_category(vehicle_type)
    if category is None:
        return None

    slabs = RATE_CARD[category]
    for index, (upper_bound, rate) in enumerate(slabs):
        if distance <= upper_bound:
            lower_bound = 0 if index == 0 else slabs[index - 1][0]
            band = (
                f"0–{int(upper_bound)} km" if index == 0
                else f"above {int(lower_bound)}–{int(upper_bound)} km"
                if upper_bound != float("inf")
                else f"above {int(lower_bound)} km"
            )
            break

    total = round(distance * rate, 2)
    return {
        "base": 0.0,
        "distance": total,
        "rate_per_km": rate,
        "distance_band": band,
        "weight": 0.0,
        "passengers": 0.0,
        "total": total,
    }
