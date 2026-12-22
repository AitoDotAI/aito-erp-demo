"""What the public API gives away, and what it lets a caller put into a query.

From the demo-repo security audit of 2026-12-22. Four properties:

1. CORS is same-origin unless CORS_ORIGINS names the origins. The
   fallback was `*` whenever PUBLIC_DEMO or CORS_ORIGINS was unset, so a
   deploy that lost either variable let any site spend the demo's Aito
   budget from a visitor's browser. The frontend is served from the
   backend's own origin, so an empty list breaks nothing; a missing
   variable must not stop the app from starting either.
2. `/api/health` does not name the Aito URL in public mode, as
   `/api/tenants` already does not.
3. Values that end up in an Aito `where` are scalars and short. A dict
   value was passed through as-is, i.e. a caller could send operators.
4. A failed project-plan stream says that it failed, not the exception
   text, which carries the Aito request path and response body.

Aito is never called: the services are replaced with recorders.
"""

import importlib
import json

import pytest
from fastapi.testclient import TestClient

from src import cache

_FAKE = {"AITO_API_URL": "https://example.invalid", "AITO_API_KEY": "not-a-real-key"}
FOREIGN = "https://evil.example"


def _import_app(monkeypatch, **env):
    # Only the variables given here: a local dotenv file (the nix shell
    # copies the example one) would otherwise set CORS_ORIGINS on reload.
    import src.config
    monkeypatch.setattr(src.config, "_load_dotenv", lambda _path: None)
    for key in ("PUBLIC_DEMO", "CORS_ORIGINS"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {**_FAKE, **env}.items():
        monkeypatch.setenv(key, value)
    import src.app
    import src.rate_limit

    importlib.reload(src.rate_limit)
    module = importlib.reload(src.app)
    cache.clear()
    return module


# ── 1. CORS ──────────────────────────────────────────────────────

def test_cors_without_any_config_does_not_allow_a_foreign_origin(monkeypatch):
    module = _import_app(monkeypatch)
    r = TestClient(module.app).get("/health", headers={"Origin": FOREIGN})
    assert r.status_code == 200
    assert "access-control-allow-origin" not in r.headers, dict(r.headers)


def test_cors_public_without_origins_does_not_allow_a_foreign_origin(monkeypatch):
    """The variable going missing on the demo box must not open CORS,
    and must not stop the app from serving either."""
    module = _import_app(monkeypatch, PUBLIC_DEMO="1")
    r = TestClient(module.app).get("/health", headers={"Origin": FOREIGN})
    assert r.status_code == 200
    assert "access-control-allow-origin" not in r.headers, dict(r.headers)


def test_cors_preflight_from_a_foreign_origin_is_refused(monkeypatch):
    module = _import_app(monkeypatch)
    r = TestClient(module.app).options("/api/tenants", headers={
        "Origin": FOREIGN, "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") is None, dict(r.headers)


def test_cors_explicit_origins_work_outside_public_mode_too(monkeypatch):
    origin = "https://erp.aito.ai"
    module = _import_app(monkeypatch, CORS_ORIGINS=origin)
    client = TestClient(module.app)
    ok = client.get("/health", headers={"Origin": origin})
    assert ok.headers.get("access-control-allow-origin") == origin
    other = client.get("/health", headers={"Origin": FOREIGN})
    assert "access-control-allow-origin" not in other.headers


# ── 2. /api/health ───────────────────────────────────────────────

def _offline_health(module, monkeypatch):
    for client in module._clients.values():
        monkeypatch.setattr(client, "check_connectivity", lambda: True)
    return TestClient(module.app).get("/api/health", headers={"X-Tenant": "metsa"})


def test_health_in_public_mode_does_not_name_the_aito_url(monkeypatch):
    module = _import_app(monkeypatch, PUBLIC_DEMO="1")
    r = _offline_health(module, monkeypatch)
    assert r.status_code == 200
    assert "aito_url" not in r.json()
    assert "example.invalid" not in r.text


def test_health_in_dev_still_names_the_aito_url(monkeypatch):
    module = _import_app(monkeypatch)
    r = _offline_health(module, monkeypatch)
    assert r.json()["aito_url"] == module._clients["metsa"]._base_url


# ── 3. scalar-only predict inputs ────────────────────────────────

class _Recorder:
    def __init__(self, result):
        self.calls, self.result = [], result

    def __call__(self, aito, arg):
        self.calls.append(arg)
        return self.result


class _ToDict:
    def __init__(self, payload=None):
        self.payload = payload or {}

    def to_dict(self):
        return self.payload


@pytest.fixture
def public(monkeypatch):
    return _import_app(monkeypatch, PUBLIC_DEMO="1")


@pytest.mark.parametrize("value", [
    {"$gte": "A"},
    {"$not": "Lindström Oy"},
    ["a", "b"],
])
def test_smartentry_refuses_a_non_scalar_field_value(public, monkeypatch, value):
    rec = _Recorder(_ToDict())
    monkeypatch.setattr(public, "predict_fields", rec)
    r = TestClient(public.app).post("/api/smartentry/predict",
                                    json={"supplier": value})
    assert r.status_code == 400, r.text
    assert rec.calls == []


def test_smartentry_clamps_a_long_string_value(public, monkeypatch):
    rec = _Recorder(_ToDict())
    monkeypatch.setattr(public, "predict_fields", rec)
    r = TestClient(public.app).post("/api/smartentry/predict",
                                    json={"description": "x" * 5000, "cost_center": 42})
    assert r.status_code == 200, r.text
    (where,) = rec.calls
    assert len(where["description"]) == 200
    assert where["cost_center"] == 42


def test_catalog_predict_refuses_a_non_scalar_sku(public, monkeypatch):
    rec = _Recorder(_ToDict())
    monkeypatch.setattr(public, "predict_attributes", rec)
    r = TestClient(public.app).post("/api/catalog/predict",
                                    json={"sku": {"$startsWith": ""}})
    assert r.status_code == 400, r.text
    assert rec.calls == []


def test_catalog_predict_clamps_a_long_sku(public, monkeypatch):
    rec = _Recorder(_ToDict())
    monkeypatch.setattr(public, "predict_attributes", rec)
    r = TestClient(public.app).post("/api/catalog/predict", json={"sku": "S" * 5000})
    assert r.status_code == 200, r.text
    assert [len(s) for s in rec.calls] == [200]


@pytest.mark.parametrize("route,service", [
    ("/api/recommendations/cross-sell", "get_recommendation_cross_sell"),
    ("/api/recommendations/similar", "get_recommendation_similar"),
])
def test_recommendations_clamp_a_long_sku(public, monkeypatch, route, service):
    rec = _Recorder([])
    monkeypatch.setattr(public, service, rec)
    monkeypatch.setattr(public, "_require_recommendations_tenant", lambda t: None)
    r = TestClient(public.app).get(route, params={"sku": "S" * 5000})
    assert r.status_code == 200, r.text
    assert [len(s) for s in rec.calls] == [200]


# ── 4. no exception text in the project-plan stream ──────────────

SECRET = "Aito returned 500 for POST /api/v2/_predict: https://internal.invalid body"


def test_project_plan_stream_does_not_send_exception_text(public, monkeypatch):
    from src import task_service

    def boom(*_a, **_kw):
        yield {"type": "meta", "phases": [], "expected_tasks": 1}
        raise RuntimeError(SECRET)

    monkeypatch.setattr(task_service, "stream_plan", boom)
    r = TestClient(public.app).post("/api/project-plan/stream", json={})
    events = [json.loads(line) for line in r.text.splitlines() if line]
    error = events[-1]
    assert error["type"] == "error" and error["fatal"] is True
    assert error["message"]
    assert SECRET not in r.text and "internal.invalid" not in r.text


def test_a_failed_plan_task_does_not_send_exception_text(monkeypatch):
    from src import task_service
    from tests.test_task_stream import _events

    def fail(*_a, **_kw):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(task_service, "_predict_task_assignment", fail)
    errors = [e for e in _events() if e["type"] == "error"]
    assert errors, "the stub plan should have produced failed tasks"
    for e in errors:
        assert e["message"] and SECRET not in e["message"], e
