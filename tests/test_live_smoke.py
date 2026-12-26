"""The live smoke's content checks (scripts/live_smoke.py), offline.

Shapes follow main (#46: demand/pricing/inventory computed from data). The
failing shapes are what erp.aito.ai served on 29.9 before #46 was deployed.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "live_smoke", Path(__file__).resolve().parents[1] / "scripts" / "live_smoke.py")
smoke = importlib.util.module_from_spec(_spec)
sys.modules["live_smoke"] = smoke          # @dataclass looks its module up here
_spec.loader.exec_module(smoke)


def _product(history, aito):
    return {"sku": "SKU-1", "history": history, "horizon": [{"month": "2026-10", "aito": aito}]}


def test_demand_passes_when_a_product_is_forecast_from_history():
    assert "1/2" in smoke.check_demand(
        {"products": [_product([{"month": "2026-08", "qty": 3}], 4.2), _product([], 0)]})


def test_demand_fails_when_every_forecast_is_zero():
    # 29.9: every hero SKU had history [] and forecast 0
    with pytest.raises(AssertionError, match="non-zero forecast"):
        smoke.check_demand({"products": [_product([], 0), _product([], 0.0)]})


def test_demand_fails_on_the_pre_46_shape():
    with pytest.raises(AssertionError, match="no `products` list"):
        smoke.check_demand({"forecasts": [], "impact": {}, "month": "2026-09"})


def test_inventory_fails_when_everything_is_overstock():
    items = [{"sku": f"S{i}", "status": "overstock"} for i in range(4)]
    with pytest.raises(AssertionError, match="overstock"):
        smoke.check_inventory({"items": items, "counts": {"overstock": 4}})
    items[0]["status"] = "low"
    assert "3 overstock" in smoke.check_inventory({"items": items, "counts": {"overstock": 3}})


def test_pricing_needs_an_aito_estimate():
    body = {"products": [{"sku": "S", "quotes": [{"aito": 0, "flagged": False}]}]}
    with pytest.raises(AssertionError, match="Aito estimate"):
        smoke.check_pricing(body)
    body["products"][0]["quotes"].append({"aito": 24.9, "flagged": True})
    assert "1/2 quotes estimated, 1 flagged" in smoke.check_pricing(body)


def test_estimate_needs_comparables():
    with pytest.raises(AssertionError, match="comparable"):
        smoke.check_estimate({"cost_eur": 160904.76, "duration_days": 143, "neighbour_count": 0})
    assert "8 neighbours" in smoke.check_estimate(
        {"cost_eur": 160904.76, "duration_days": 143, "neighbour_count": 8})


def test_every_step_is_a_read():
    # the planner POSTs predict/estimate and store nothing; everything else is a GET
    posts = {s.name for s in smoke.STEPS if s.body is not None}
    assert posts == {"planner/plan", "planner/estimate"}


def test_each_view_runs_on_a_tenant_that_shows_it():
    # frontend/lib/tenants.ts hideRoutes: demand is aurora-only, utilization studio-only
    by_name = {s.name: s.tenant for s in smoke.STEPS}
    assert by_name["demand/forecast"] == "aurora"
    assert by_name["utilization/overview"] == "studio"
    assert by_name["recommendations/cross-sell"] == by_name["recommendations/similar"] == "aurora"


# Portfolio: the shape since #66 (src/project_service.py). A project in flight carries the forecast,
# a completed one what it recorded, and neither carries `success_p`.
OUTCOMES = ("financial_ok", "team_happy", "customer_happy", "on_time", "outcome_ok", "doors_opened")


def _in_flight(**changes):
    return {"project_id": "PRJ-2", "status": "active", "outcome_score": None,
            "combined": {"p": 0.6, "expected_score": 1.8},
            "outcomes": [{"field": f, "p": 0.5} for f in OUTCOMES], **changes}


def _completed(**changes):
    return {"project_id": "PRJ-1", "status": "complete", "outcome_score": "0",
            "combined": {}, "outcomes": [], **changes}


def test_portfolio_passes_on_what_the_page_shows():
    summary = smoke.check_portfolio({"projects": [_completed(), _in_flight(), _in_flight(status="at_risk")]})
    assert summary == "2 projects in flight forecast, 1 completed with a recorded outcome"


@pytest.mark.parametrize("projects, said", [
    ([], "`projects` has 0 items"),
    ([_completed()], "no project in flight"),
    ([_in_flight()], "no completed project"),
    ([_completed(), _in_flight(combined={})], "PRJ-2.*expected score"),
    ([_completed(), _in_flight(combined={"p": 0.6, "expected_score": None})], "PRJ-2.*expected score"),
    ([_completed(), _in_flight(outcomes=[])], "PRJ-2.*0 of 6 outcomes"),
    ([_completed(), _in_flight(outcomes=[{"field": f, "p": None} for f in OUTCOMES])], "PRJ-2.*0 of 6 outcomes"),
    ([_completed(), _in_flight(), _in_flight(project_id="PRJ-3", combined={})], "PRJ-3.*expected score"),
    ([_completed(outcome_score=None), _in_flight()], "PRJ-1.*no recorded outcome"),
])
def test_portfolio_fails_when_a_part_of_the_page_would_be_hollow(projects, said):
    with pytest.raises(AssertionError, match=said):
        smoke.check_portfolio({"projects": projects})
