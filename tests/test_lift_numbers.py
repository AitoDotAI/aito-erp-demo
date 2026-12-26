"""A small lift must reach the page as a number that still says something."""

from src.lift_numbers import round_lift
from src.why_processor import process_factors


def test_a_small_lift_keeps_significant_digits():
    assert round_lift(0.00043219) == 0.000432
    assert round_lift(0.0052) == 0.0052
    assert round_lift(0.004, 2) == 0.004


def test_larger_lifts_round_as_before():
    assert round_lift(1.3912) == 1.391
    assert round_lift(1.3912, 2) == 1.39
    assert round_lift(0.05, 2) == 0.05
    assert round_lift(0.0) == 0.0


def test_the_explanation_does_not_send_a_small_lift_as_zero():
    why = {"type": "product", "factors": [
        {"type": "baseP", "value": 0.34, "proposition": {"gl": {"$has": "4000"}}},
        {"type": "relatedPropositionLift", "value": 0.00043,
         "proposition": {"description": {"$has": "pump"}}},
    ]}
    assert [l["lift"] for l in process_factors(why, 0.01)["lifts"]] == [0.00043]
