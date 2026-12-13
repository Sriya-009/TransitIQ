import pytest
from freight_pricing import calculate_freight_fare, tyre_category


@pytest.mark.parametrize(
    "vehicle_type,distance,rate,expected",
    [
        ("12 Tyre Lorry", 274, 75, 20550),
        ("14 Tyre Lorry", 274, 90, 24660),
        ("16 Tyre Lorry", 274, 100, 27400),
        ("12 Tyre Lorry", 500, 75, 37500),
        ("12 Tyre Lorry", 500.1, 70, 35007),
        ("14 Tyre Lorry", 1000, 85, 85000),
        ("14 Tyre Lorry", 1000.1, 80, 80008),
        ("16 Tyre Lorry", 1500, 90, 135000),
        ("16 Tyre Lorry", 1500.1, 86, 129008.6),
    ],
)
def test_heavy_lorry_rate_card(vehicle_type, distance, rate, expected):
    result = calculate_freight_fare(distance, vehicle_type)
    assert result["rate_per_km"] == rate
    assert result["total"] == pytest.approx(expected)
    assert result["distance"] == pytest.approx(expected)
    assert result["base"] == 0
    assert result["weight"] == 0
    assert result["passengers"] == 0


def test_non_heavy_vehicle_uses_existing_generic_pricing():
    assert calculate_freight_fare(100, "Van") is None


def test_vehicle_type_detection():
    assert tyre_category("12 Tyre Lorry") == "12"
    assert tyre_category("14 Tyre Lorry") == "14"
    assert tyre_category("16 Tyre Lorry") == "16"
    assert tyre_category("Van") is None


def test_zero_distance_is_rejected():
    with pytest.raises(ValueError):
        calculate_freight_fare(0, "12 Tyre Lorry")
