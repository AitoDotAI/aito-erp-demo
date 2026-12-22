"""FastAPI application — Predictive ERP demo backend.

Thin API layer that delegates to Aito. Each endpoint is a direct
window into an Aito capability, not an abstraction over it.

Multi-tenant routing
────────────────────
The frontend's TopBar profile switcher writes the selected tenant id
into localStorage. `apiFetch` reads it and sends `X-Tenant: <id>` on
every API request. This module:

  1. Builds an `AitoClient` per tenant id from `config.tenants`. When a
     persona is not separately configured, its client points at the
     single-tenant default — so existing single-DB deployments work
     unchanged.
  2. `client_from_request(request)` reads `X-Tenant` and returns
     `(tenant_id, client)`.
  3. Cache keys are scoped via `cache.tenant_key(tenant, ...)`, and
     the persistent-cache layer routes to the right Aito DB based on
     the same prefix.

Serves the Next.js static export from frontend/out/ when available.
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
import logging
import secrets

from fastapi.responses import StreamingResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from src.aito_client import AitoClient, AitoError
from src import cache, query_log, timing
from src.config import DEFAULT_TENANT, TENANT_IDS, TenantId, load_config
from src.rate_limit import check_rate_limit

from src.po_service import DEMO_POS, compute_metrics, demo_pos_for, predict_batch, predict_single
from src import submission_store
from src.smartentry_service import INPUT_FIELDS, KNOWN_SUPPLIERS, known_suppliers_for, predict_fields
from src.approval_service import DEMO_APPROVAL_QUEUE, demo_approval_queue_for, predict_batch as predict_approval_batch
from src.anomaly_service import get_demo_anomalies
from src.supplier_service import get_supplier_intelligence
from src.rulemining_service import mine_rules, get_rule_summary
from src.catalog_service import get_incomplete, predict_attributes
from src.matching_service import batch as match_batch
from src.pricing_service import get_pricing_overview
from src.demand_service import get_demand_forecast
from src.inventory_service import get_inventory_status
from src.overview_service import get_overview
from src.project_service import get_portfolio, forecast_for_project, success_factors
from src.recommendation_service import (
    get_overview as get_recommendation_overview,
    get_cross_sell as get_recommendation_cross_sell,
    get_similar as get_recommendation_similar,
)
from src.utilization_service import (
    get_overview as get_utilization_overview,
    forecast_assignment as forecast_utilization_assignment,
)

config = load_config()


def _build_clients() -> dict[TenantId, AitoClient]:
    """One AitoClient per tenant. In single-tenant mode every persona
    resolves to the same underlying DB — but cache keys still differ,
    so switching personas in the UI never serves stale data.

    `tolerate_missing=True` so that views querying a table that hasn't
    been loaded for a tenant (e.g. Studio's `purchases`/`products`
    before `./do load-data --tenant=studio` runs) render an empty
    state instead of crashing the request with a 500.

    `creds_for()` — not `config.tenants` — is what picks between the v1
    and v2 credential sets, so `AITO_API_VERSION=v2` moves every tenant
    onto its `v2` environment with no other change here.
    """
    return {
        t: AitoClient.from_creds(
            config.creds_for(t).api_url,
            config.creds_for(t).api_key,
            tolerate_missing=True,
            api_version=config.api_version,
        )
        for t in config.tenants
    }


_clients: dict[TenantId, AitoClient] = _build_clients()


def client_from_request(request: Request) -> tuple[TenantId, AitoClient]:
    """Resolve `(tenant_id, AitoClient)` from the X-Tenant header.

    Falls back to DEFAULT_TENANT when the header is missing or names
    an unknown tenant — keeps curl-from-the-shell usable.
    """
    raw = request.headers.get("x-tenant", "").strip().lower()
    tenant: TenantId = raw if raw in TENANT_IDS else DEFAULT_TENANT  # type: ignore[assignment]
    return tenant, _clients[tenant]


VISITOR_COOKIE = "erp_visitor"


def _visitor_id(request: Request) -> str | None:
    """The opaque id the submit set for this browser, if it set one.

    It only scopes which in-memory submissions a visitor is shown; it is
    not a login and carries nothing about the visitor."""
    vid = request.cookies.get(VISITOR_COOKIE, "")
    return vid if len(vid) == 32 and all(c in "0123456789abcdef" for c in vid) else None


# Longest string a caller can put into an Aito `where`. Real values
# (supplier names, descriptions, SKUs) are far shorter.
MAX_INPUT_CHARS = 200


def _scalar_input(name: str, value):
    """A caller's value for an Aito `where`: a scalar, strings clamped.

    A dict or list would reach Aito as an operator or a composite
    (`{"supplier": {"$not": ...}}`), so it is refused with a 400.
    """
    if isinstance(value, str):
        return value[:MAX_INPUT_CHARS]
    if isinstance(value, (bool, int, float)):
        return value
    raise HTTPException(status_code=400,
                        detail=f"{name} must be a string or a number")


def _tk(tenant: TenantId, key: str) -> str:
    """Shorthand: scope a cache key to a tenant."""
    return cache.tenant_key(tenant, key)


def _warm_cache() -> None:
    """Pre-compute cacheable endpoints for every tenant on startup."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    def warm():
        # Initialise each tenant's persistent cache table once. Single-
        # tenant deployments register the same client three times, which
        # is harmless — the table already exists and PUT is idempotent.
        for tenant_id, client in _clients.items():
            if client.check_connectivity():
                cache.init_persistent_cache(client, tenant=tenant_id)

        if config.is_multi_tenant:
            tenants_to_warm: list[TenantId] = list(TENANT_IDS)
        else:
            # No point warming three identical tenants pointing at the
            # same DB — pick one and the rest will share its cache
            # entries on the underlying Aito (and pull through on first
            # request via the persistent layer).
            tenants_to_warm = [DEFAULT_TENANT]

        for tenant_id in tenants_to_warm:
            client = _clients[tenant_id]
            if not client.check_connectivity():
                print(f"  [{tenant_id}] Aito unreachable — skipping warmup.")
                continue
            print(f"Warming cache for tenant '{tenant_id}'...")
            _warm_one_tenant(tenant_id, client)

        print("Cache warm.")

    threading.Thread(target=warm, daemon=True).start()


def _warm_one_tenant(tenant_id: TenantId, aito: AitoClient) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def warm_or_load(key: str, compute_fn) -> None:
        scoped = _tk(tenant_id, key)
        existing = cache.get(scoped)
        if existing:
            print(f"  [{tenant_id}] loaded: {key} (from cache)")
            return
        try:
            with query_log.recording():
                result = compute_fn()
                cache.set(scoped, result)
            print(f"  [{tenant_id}] computed: {key}")
        except Exception as e:
            print(f"  [{tenant_id}] error warming {key}: {e}")

    def warm_po():
        def compute():
            predictions = predict_batch(aito, demo_pos_for(tenant_id), tenant=tenant_id)
            return {
                "pos": [p.to_dict() for p in predictions],
                "metrics": compute_metrics(predictions),
            }
        # `_v2` keys: these four responses changed shape (measured rules,
        # computed anomalies, min_support, provenance), and a payload cached
        # under the old key would be served without the new fields.
        warm_or_load("po_pending_v2", compute)

    def warm_approval():
        def compute():
            predictions = predict_approval_batch(aito, demo_approval_queue_for(tenant_id))
            return {"approvals": [p.to_dict() for p in predictions]}
        warm_or_load("approval_queue", compute)

    def warm_anomalies():
        warm_or_load("anomalies_scan_v2", lambda: {
            "anomalies": [f.to_dict() for f in get_demo_anomalies(aito, tenant_id)],
        })

    def warm_supplier():
        warm_or_load("supplier_overview", lambda: get_supplier_intelligence(aito).to_dict())

    def warm_rules():
        def compute():
            candidates = mine_rules(aito)
            return {
                "candidates": [c.to_dict() for c in candidates],
                "summary": get_rule_summary(candidates),
            }
        warm_or_load("rules_candidates_v2", compute)

    def warm_catalog():
        def compute():
            products, total = get_incomplete(aito)
            return {"products": [p.to_dict() for p in products], "total": total}
        warm_or_load("catalog_incomplete", compute)

    def warm_pricing():
        # New keys with the new response shapes: a persisted cache entry
        # under the old key holds the old shape, and would crash the page.
        warm_or_load("pricing_quotes_v2", lambda: get_pricing_overview(aito, tenant=tenant_id))

    def warm_demand():
        warm_or_load("demand_holdout_v2", lambda: get_demand_forecast(aito, tenant=tenant_id))

    def warm_inventory():
        warm_or_load("inventory_stock_v2", lambda: get_inventory_status(aito, tenant=tenant_id))

    def warm_overview():
        warm_or_load("overview_metrics_v2", lambda: get_overview(aito).to_dict())

    def warm_projects():
        warm_or_load("projects_portfolio_v3", lambda: get_portfolio(aito).to_dict())

    def warm_recommendations():
        # Aurora-only feature; skip for other personas (the API also
        # 404s for them, see RECOMMENDATIONS_TENANTS below).
        if tenant_id != "aurora":
            return
        warm_or_load("recommendations_overview",
                     lambda: get_recommendation_overview(aito).to_dict())

    def warm_utilization():
        warm_or_load("utilization_overview",
                     lambda: get_utilization_overview(aito).to_dict())

    def warm_smartentry():
        import json as _json
        from concurrent.futures import ThreadPoolExecutor as TPE
        def warm_supplier_entry(supplier):
            where = {"supplier": supplier}
            key = "smartentry:" + _json.dumps(where, sort_keys=True)
            warm_or_load(key, lambda: predict_fields(aito, where).to_dict())
        with TPE(max_workers=4) as vpool:
            list(vpool.map(warm_supplier_entry, known_suppliers_for(tenant_id)))

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(warm_po),
            pool.submit(warm_approval),
            pool.submit(warm_anomalies),
            pool.submit(warm_supplier),
            pool.submit(warm_rules),
            pool.submit(warm_smartentry),
        ]
        for f in futures:
            try:
                f.result()
            except Exception as e:
                print(f"  [{tenant_id}] warmup error: {e}")

    with ThreadPoolExecutor(max_workers=7) as pool:
        futures = [
            pool.submit(warm_catalog),
            pool.submit(warm_pricing),
            pool.submit(warm_demand),
            pool.submit(warm_inventory),
            pool.submit(warm_projects),
            pool.submit(warm_recommendations),
            pool.submit(warm_utilization),
        ]
        for f in futures:
            try:
                f.result()
            except Exception as e:
                print(f"  [{tenant_id}] warmup error: {e}")

    warm_overview()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # The warm-up runs when a SERVER starts, not when this module is
    # imported. It used to be a module-level call, so every eval script
    # that imported `src.app` for `_build_clients` computed every view for
    # every tenant and wrote them to `prediction_cache` on shared Aito.
    # `_warm_cache` starts a daemon thread and returns, so startup is not
    # held up by it.
    # WARM_CACHE=0 skips it: a developer checking a few views against
    # shared Aito should send only those views' queries, not a full burst
    # for every tenant (the suspected cause of the 2026-10-01 slowdown).
    if _os.environ.get("WARM_CACHE", "1") != "0":
        _warm_cache()
    yield


app = FastAPI(
    title="Predictive ERP — Aito Demo API",
    version="0.1.0",
    lifespan=_lifespan,
)

# CORS: cross-origin callers are allowed only when CORS_ORIGINS names
# them (comma-separated), in any mode. Without it the list is empty,
# i.e. same-origin only — which is all the app needs, because the
# frontend is served from the backend's own origin (and in dev the
# Next.js server proxies /api). curl does not send an Origin, so it is
# unaffected. The fallback used to be "*" whenever PUBLIC_DEMO or
# CORS_ORIGINS was unset, so a deploy that lost either variable let any
# site spend the demo's Aito budget from its visitors' browsers. A
# missing variable deliberately does not stop the app from starting:
# that would turn a config slip into an outage.
import os as _os

_PUBLIC = _os.environ.get("PUBLIC_DEMO", "").lower() in ("1", "true", "yes")
_cors_origins_env = _os.environ.get("CORS_ORIGINS", "").strip()
_allow_origins = [o.strip() for o in _cors_origins_env.split(",") if o.strip()]

@app.middleware("http")
async def strip_api_trailing_slash(request: Request, call_next):
    """Redirect /api/.../  →  /api/... so the API routes always match.

    The StaticFiles mount at "/" (added below) catches trailing-slash
    requests before FastAPI's redirect_slashes mechanism gets a chance,
    so a stale frontend bundle calling /api/smartentry/suppliers/ would
    otherwise be served the Next.js 404.html and the user sees "API 404"
    even though the real route exists at /api/smartentry/suppliers.
    307 preserves method + body — required for POST endpoints.
    """
    path = request.url.path
    if path.startswith("/api/") and path != "/api/" and path.endswith("/"):
        target = path.rstrip("/")
        if request.url.query:
            target = f"{target}?{request.url.query}"
        return RedirectResponse(url=target, status_code=307)
    return await call_next(request)


@app.middleware("http")
async def aito_timing_middleware(request: Request, call_next):
    """Bind a fresh per-request timing bucket and ship it back as a header.

    Every Aito HTTP call made while serving this request appends to the
    bucket via `timing.record_call`. On the way out we render the bucket
    as `X-Aito-Calls: _predict:28,_relate:142` — the frontend's latency
    pill component reads it. When no Aito calls were made (cache hit)
    the header is omitted, so the pill knows to render a "cached"
    indicator instead.
    """
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    timing.start_request()
    # Every query this request sends is recorded, so whatever the endpoint
    # caches carries them (see cache.set and src/query_log.py).
    with query_log.recording():
        response = await call_next(request)
    header_value = timing.render_header()
    if header_value:
        response.headers["X-Aito-Calls"] = header_value
        totals = timing.render_total_header()
        if totals:
            response.headers["X-Aito-Calls-Total"] = totals
    return response


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Three-tier cap, public deployments only.

    `PUBLIC_DEMO` gates it because that is what the deployment docs have
    always claimed, and because a developer running the booktest or the
    2000-line eval against a laptop is not the traffic this protects
    against — they are the person it would silently throttle.
    """
    if _PUBLIC and request.url.path.startswith("/api/"):
        client_ip = request.client.host if request.client else "unknown"
        # Read the same X-Tenant header the routing middleware uses so
        # the per-tenant tier can attribute the call correctly.
        tenant = (request.headers.get("x-tenant") or "").strip().lower() or None
        allowed, reason = check_rate_limit(client_ip, tenant=tenant)
        if not allowed:
            messages = {
                "ip":     "Rate limit exceeded for your IP. Try again in a minute.",
                "tenant": "This persona is busy. Try again in a moment, or switch profiles.",
                "global": "Demo is at capacity. Please try again in a minute.",
            }
            return JSONResponse(
                status_code=429,
                content={"error": messages.get(reason, "Rate limit exceeded.")},
                headers={"Retry-After": "60"},
            )
    return await call_next(request)


@app.middleware("http")
async def api_no_store_middleware(request: Request, call_next):
    """Nothing under /api is worth a browser keeping.

    A phone held a stored entry per API address that made `fetch` fail
    while the page itself loaded fine; opening one address by hand fixed
    that view and no other. Every answer is computed per request, so say
    so. Registered after the limiter, which puts it outside it: a 429
    must not be kept either.
    """
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# CORS goes on LAST, which in Starlette makes it OUTERMOST — every
# middleware added after another wraps it. That ordering is the whole
# point here: a middleware that short-circuits (the rate limiter returns
# 429 without calling the next handler) never reaches anything added
# before it, so a throttled response went back with no
# Access-Control-Allow-Origin and the browser refused to read it. The
# user saw "Failed to fetch" on every view at once and it looked like a
# total outage rather than a rate limit. A CORS layer is only useful if
# it is outside everything that can answer on its own.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allow_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    # Only the headers the frontend actually sends — narrower than "*"
    # while still permitting the X-Tenant routing header.
    allow_headers=["Content-Type", "X-Tenant"],
    # X-Aito-Calls carries per-request timing data the browser reads
    # to render the latency pill. CORS hides custom response headers
    # from JS unless explicitly exposed.
    expose_headers=["X-Aito-Calls", "X-Aito-Calls-Total"],
)


# ── Health & schema ──────────────────────────────────────────────

@app.get("/health")
def liveness():
    """Cheap liveness probe — does not touch Aito or per-tenant state.

    Matches the /health convention shared by all aito-demo-server demos so
    the unified container's nginx per-demo health proxies work uniformly.
    For an Aito-connectivity readiness check see /api/health below.
    """
    return {"ok": True}


@app.get("/api/health")
def health(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "health")
    cached = cache.get(cache_key)
    if cached:
        return cached
    connected = aito.check_connectivity()
    result = {
        "status": "ok",
        "tenant": tenant,
        "aito_connected": connected,
        "multi_tenant": config.is_multi_tenant,
    }
    # Not in public mode, for the same reason /api/tenants omits it.
    if not _PUBLIC:
        result["aito_url"] = aito._base_url
    cache.set(cache_key, result, ttl=60)
    return result


@app.get("/api/tenants")
def tenants_list():
    """Surface what the backend knows about — useful for the UI to
    confirm the multi-tenant config and for ops to verify env vars.

    In PUBLIC_DEMO mode we omit the raw Aito URLs (don't advertise
    which DBs are which on the public internet)."""
    base = {
        "default": DEFAULT_TENANT,
        "multi_tenant": config.is_multi_tenant,
        # Which Aito REST surface every query goes to. Safe to expose
        # publicly — it's a property of this deployment, not a secret,
        # and it's the first thing to check when v2 output looks off.
        "api_version": config.api_version,
    }
    if _PUBLIC:
        base["tenants"] = [{"id": t} for t in TENANT_IDS]
    else:
        base["tenants"] = [
            {
                "id": t,
                "aito_url": _clients[t]._base_url,
                "shared_with_default": _clients[t]._base_url == config.aito_api_url
                                       and config.is_multi_tenant is False,
            }
            for t in TENANT_IDS
        ]
    return base


@app.get("/api/schema")
def schema(request: Request):
    """The raw Aito schema is useful in dev (lets you inspect column
    types) but reveals internals on a public demo. Lock it down in
    PUBLIC_DEMO mode."""
    if _PUBLIC:
        return JSONResponse(
            status_code=404,
            content={"error": "Not available in public demo mode."},
        )
    _, aito = client_from_request(request)
    try:
        return aito.get_schema()
    except AitoError as exc:
        return {"error": str(exc), "status_code": exc.status_code}


# ── Procurement ──────────────────────────────────────────────────

@app.get("/api/po/pending")
def po_pending(request: Request):
    """PO queue with live Aito predictions for account, cost center, approver."""
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "po_pending_v2")
    cached = cache.get(cache_key)
    submissions = submission_store.list_submissions(_visitor_id(request), tenant)
    if cached and not submissions:
        return cached

    demo_predictions = predict_batch(aito, demo_pos_for(tenant), tenant=tenant)

    submitted_predictions = []
    for sub in submissions:
        po_input = {
            "purchase_id": sub["purchase_id"],
            "supplier": sub["supplier"],
            "description": sub["description"] or sub["supplier"],
            "amount_eur": sub["amount_eur"],
            "category": sub.get("category", "general"),
        }
        try:
            pred = predict_single(aito, po_input, tenant=tenant)
            submitted_predictions.append(pred)
        except Exception:
            continue

    all_predictions = submitted_predictions + demo_predictions
    result = {
        "pos": [p.to_dict() for p in all_predictions],
        "metrics": compute_metrics(all_predictions),
        # Surface user-submitted POs separately so the UI can flag the
        # "Aito just learned from these — next prediction reflects them"
        # ribbon at the top of the queue. Empty when no recent
        # submissions; the cache path skips this branch entirely.
        "recent_submissions": [
            {
                "purchase_id": s["purchase_id"],
                "supplier": s["supplier"],
                "submitted_at": s.get("submitted_at"),
            }
            for s in submissions
        ],
    }
    if not submissions:
        cache.set(cache_key, result)
    return result


@app.get("/api/smartentry/suppliers")
def smartentry_suppliers(request: Request):
    tenant, _ = client_from_request(request)
    return {"suppliers": known_suppliers_for(tenant)}


@app.post("/api/smartentry/predict")
def smartentry_predict(body: dict, request: Request):
    import json as _json
    tenant, aito = client_from_request(request)
    where = {k: _scalar_input(k, v) for k, v in body.items()
             if k in INPUT_FIELDS and v}
    if not where:
        return {"error": "at least one field is required"}
    cache_key = _tk(tenant, "smartentry:" + _json.dumps(where, sort_keys=True))
    cached = cache.get(cache_key)
    if cached:
        return cached
    entry_result = predict_fields(aito, where)
    result = entry_result.to_dict()
    cache.set(cache_key, result, ttl=300)
    return result


@app.post("/api/po/submit")
def po_submit(body: dict, request: Request, response: Response):
    tenant, _ = client_from_request(request)
    required = ["supplier", "amount_eur"]
    missing = [k for k in required if not body.get(k)]
    if missing:
        raise HTTPException(status_code=400, detail=f"missing fields: {', '.join(missing)}")
    try:
        amount_eur = float(body["amount_eur"])
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail=f"amount_eur must be a number, got {body['amount_eur']!r}"
        ) from None

    record = {
        "supplier": str(body["supplier"]),
        "description": str(body.get("description", "")),
        "amount_eur": amount_eur,
        "category": str(body.get("category", "general")),
        "cost_center": body.get("cost_center"),
        "account_code": body.get("account_code"),
        "approver": body.get("approver"),
        "project": body.get("project"),
        "source": body.get("source", "smart_entry"),
    }
    visitor = _visitor_id(request) or secrets.token_hex(16)
    response.set_cookie(
        VISITOR_COOKIE, visitor, max_age=submission_store.TTL_SECONDS,
        # The public demo is served over TLS that ends at a proxy, so the app
        # sees http there; Secure is set from the deployment, not the scheme.
        httponly=True, samesite="lax", secure=_PUBLIC or request.url.scheme == "https",
    )
    entry = submission_store.add_submission(record, visitor, tenant)
    # Invalidate cached PO queue for this tenant.
    cache._cache.pop(_tk(tenant, "po_pending_v2"), None)
    return {"ok": True, "purchase_id": entry["purchase_id"], "submitted_at": entry["submitted_at"]}


@app.get("/api/po/submissions")
def po_submissions(request: Request):
    tenant, _ = client_from_request(request)
    return {"submissions": submission_store.list_submissions(_visitor_id(request), tenant)}


@app.get("/api/approval/queue")
def approval_queue(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "approval_queue")
    cached = cache.get(cache_key)
    if cached:
        return cached
    predictions = predict_approval_batch(aito, demo_approval_queue_for(tenant))
    result = {"approvals": [p.to_dict() for p in predictions]}
    cache.set(cache_key, result)
    return result


# ── Intelligence ─────────────────────────────────────────────────

@app.get("/api/anomalies/scan")
def anomalies_scan(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "anomalies_scan_v2")
    cached = cache.get(cache_key)
    if cached:
        return cached
    flags = get_demo_anomalies(aito, tenant)
    result = {"anomalies": [f.to_dict() for f in flags]}
    cache.set(cache_key, result)
    return result


@app.get("/api/supplier/overview")
def supplier_overview(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "supplier_overview")
    cached = cache.get(cache_key)
    if cached:
        return cached
    intel = get_supplier_intelligence(aito)
    result = intel.to_dict()
    cache.set(cache_key, result)
    return result


@app.get("/api/rules/candidates")
def rules_candidates(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "rules_candidates_v2")
    cached = cache.get(cache_key)
    if cached:
        return cached
    candidates = mine_rules(aito)
    result = {
        "candidates": [c.to_dict() for c in candidates],
        "summary": get_rule_summary(candidates),
    }
    cache.set(cache_key, result)
    return result


# ── Product ──────────────────────────────────────────────────────

@app.get("/api/catalog/incomplete")
def catalog_incomplete(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "catalog_incomplete")
    cached = cache.get(cache_key)
    if cached:
        return cached
    products, total = get_incomplete(aito)
    result = {"products": [p.to_dict() for p in products], "total": total}
    cache.set(cache_key, result)
    return result


@app.post("/api/catalog/predict")
def catalog_predict(body: dict, request: Request):
    tenant, aito = client_from_request(request)
    sku = body.get("sku")
    if not sku:
        return {"error": "sku is required"}
    sku = _scalar_input("sku", sku)
    cache_key = _tk(tenant, f"catalog_predict:{sku}")
    cached = cache.get(cache_key)
    if cached:
        return cached
    enrichment = predict_attributes(aito, sku)
    result = enrichment.to_dict()
    cache.set(cache_key, result, ttl=300)
    return result


@app.get("/api/matching/batch")
def matching_batch(request: Request, size: int = 40, workers: int = 8,
                   offset: int = 0):
    """One run of the invoice-line matching queue, live.

    Not cached on purpose. The throughput on this response is a
    measurement of the run that produced it, and a cached measurement
    is a claim about a moment that has passed. The batch is capped so
    a public visitor cannot turn the demo into a load generator; the
    standing rate limits do the rest.
    """
    tenant, aito = client_from_request(request)
    return query_log.attach(match_batch(aito, tenant, size=min(max(size, 1), 60),
                                        workers=min(max(workers, 1), 12), offset=offset))


@app.get("/api/pricing/estimate")
def pricing_estimate(request: Request):
    tenant, aito = client_from_request(request)
    return cache.get_or_compute(
        _tk(tenant, "pricing_quotes_v2"),
        lambda: get_pricing_overview(aito, tenant=tenant),
    )


@app.get("/api/demand/forecast")
def demand_forecast(request: Request):
    tenant, aito = client_from_request(request)
    return cache.get_or_compute(
        _tk(tenant, "demand_holdout_v2"),
        lambda: get_demand_forecast(aito, tenant=tenant),
    )


@app.get("/api/inventory/status")
def inventory_status(request: Request):
    tenant, aito = client_from_request(request)
    return cache.get_or_compute(
        _tk(tenant, "inventory_stock_v2"),
        lambda: get_inventory_status(aito, tenant=tenant),
    )


# ── Recommendations (Aurora retail story) ────────────────────────
#
# Cross-sell + similar-product recommendations only ship for the
# Aurora persona — the side-nav already filters the link out of
# Metsä and Studio because their `orders` and `products` tables
# don't have the density Recommendations needs to be credible.
# This guard mirrors that decision at the API layer so anyone
# curling the endpoint directly gets a clean 404 instead of empty
# arrays / mismatched supplier rows.

RECOMMENDATIONS_TENANTS: set[TenantId] = {"aurora"}


def _require_recommendations_tenant(tenant: TenantId) -> None:
    if tenant not in RECOMMENDATIONS_TENANTS:
        raise HTTPException(
            status_code=404,
            detail=f"recommendations are not available for tenant '{tenant}'",
        )


@app.get("/api/recommendations/overview")
def recommendations_overview(request: Request):
    """Browsable product list + trending ribbon for the picker."""
    tenant, aito = client_from_request(request)
    _require_recommendations_tenant(tenant)
    cache_key = _tk(tenant, "recommendations_overview")
    cached = cache.get(cache_key)
    if cached:
        return cached
    overview = get_recommendation_overview(aito)
    result = overview.to_dict()
    cache.set(cache_key, result)
    return result


@app.get("/api/recommendations/cross-sell")
def recommendations_cross_sell(request: Request, sku: str):
    """`Customers who bought X also bought Y` — month co-occurrence."""
    tenant, aito = client_from_request(request)
    _require_recommendations_tenant(tenant)
    sku = _scalar_input("sku", sku)
    cache_key = _tk(tenant, f"recommendations_cross:{sku}")
    cached = cache.get(cache_key)
    if cached:
        return cached
    items = get_recommendation_cross_sell(aito, sku)
    result = {"items": [i.to_dict() for i in items]}
    cache.set(cache_key, result, ttl=600)
    return result


@app.get("/api/recommendations/similar")
def recommendations_similar(request: Request, sku: str):
    """Similar products by category + supplier + price band."""
    tenant, aito = client_from_request(request)
    _require_recommendations_tenant(tenant)
    sku = _scalar_input("sku", sku)
    cache_key = _tk(tenant, f"recommendations_similar:{sku}")
    cached = cache.get(cache_key)
    if cached:
        return cached
    items = get_recommendation_similar(aito, sku)
    result = {"items": [i.to_dict() for i in items]}
    cache.set(cache_key, result, ttl=600)
    return result


# ── Utilization & Capacity (Studio services story) ──────────────

@app.get("/api/utilization/overview")
def utilization_overview(request: Request):
    """Per-person current load + at-risk allocation + historical avg."""
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "utilization_overview")
    cached = cache.get(cache_key)
    if cached:
        return cached
    overview = get_utilization_overview(aito)
    result = overview.to_dict()
    cache.set(cache_key, result)
    return result


@app.post("/api/utilization/forecast")
def utilization_forecast(body: dict, request: Request):
    """`If we put person X on a typical {project_type}, what role
    and allocation do they take?` Uses _predict on the assignments
    table joined to projects.project_type."""
    _, aito = client_from_request(request)
    person = body.get("person")
    ptype = body.get("project_type")
    if not person or not ptype:
        return {"error": "person and project_type are required"}
    forecast = forecast_utilization_assignment(aito, person, ptype)
    return query_log.attach(forecast.to_dict())


# ── Operations / Projects ────────────────────────────────────────

@app.get("/api/projects/portfolio")
def projects_portfolio(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "projects_portfolio_v3")
    cached = cache.get(cache_key)
    if cached:
        return cached
    overview = get_portfolio(aito)
    result = overview.to_dict()
    cache.set(cache_key, result)
    return result


@app.get("/api/projects/success-factors")
def projects_success_factors(kpi: str, request: Request):
    """Properties of the work that go with one KPI ("combined" or an outcome field)."""
    from src.project_service import COMBINED, KPI_FIELDS
    if kpi != COMBINED and kpi not in KPI_FIELDS:
        raise HTTPException(status_code=400, detail=f"unknown kpi {kpi!r}")
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, f"projects_success_factors_v1:{kpi}")
    cached = cache.get(cache_key)
    if cached:
        return cached
    result = {"kpi": kpi, "success_factors": [f.to_dict() for f in success_factors(aito, kpi)]}
    cache.set(cache_key, result)
    return result


@app.post("/api/planner/estimate")
def planner_estimate(body: dict, request: Request):
    """What work of this shape actually cost, took and needed.

    Separate from /plan because it answers a question that comes
    BEFORE the plan: you describe the job, this says how big it is.
    """
    from src.planner_service import estimate_effort
    _, aito = client_from_request(request)
    if not body.get("project_type"):
        return {"error": "project_type is required"}
    return query_log.attach(estimate_effort(
        aito,
        project_type=str(body["project_type"]),
        scope_clarity=str(body.get("scope_clarity", "")),
        contract_type=str(body.get("contract_type", "")),
        novelty=str(body.get("novelty", "")),
        customer_size=str(body.get("customer_size", "")),
        technology=str(body.get("technology", "")),
        domain=str(body.get("domain", "")),
    ).to_dict())


@app.post("/api/planner/plan")
def planner_plan(body: dict, request: Request):
    """Staff, price and sales-risk a proposed engagement.

    POST rather than GET: the whole proposal is the query, and it is a
    dozen fields the user is editing on screen. Not cached for the same
    reason — every submission is a different question.
    """
    from src.planner_service import plan_engagement
    _, aito = client_from_request(request)
    # `team_size` is deliberately not required — 0 or absent means
    # "plan it for me", and the planner predicts it.
    required = ("customer", "project_type", "quoted_eur", "duration_days")
    missing = [f for f in required if body.get(f) in (None, "")]
    if missing:
        return {"error": f"missing required field(s): {', '.join(missing)}"}
    # Not cached, so the queries are stamped here rather than in cache.set.
    return query_log.attach(plan_engagement(
        aito,
        customer=str(body["customer"]),
        scope=str(body.get("scope", "")),
        project_type=str(body["project_type"]),
        quoted_eur=float(body["quoted_eur"]),
        duration_days=int(body["duration_days"]),
        team_size=int(body.get("team_size") or 0),
        priority=str(body.get("priority", "medium")),
        site=str(body.get("site", "")),
        technology=str(body.get("technology", "")),
        domain=str(body.get("domain", "")),
        contract_type=str(body.get("contract_type", "")),
        scope_clarity=str(body.get("scope_clarity", "")),
        novelty=str(body.get("novelty", "")),
        customer_size=str(body.get("customer_size", "")),
        team_seniority=str(body.get("team_seniority", "")),
        start_month=str(body.get("start_month", "")),
        required_skills=str(body.get("required_skills", "")),
        seniority=str(body.get("seniority", "")),
        local_only=bool(body.get("local_only", False)),
        roles_override=body.get("roles") or None,
        competing_bid=bool(body.get("competing_bid", False)),
        existing_customer=bool(body.get("existing_customer", True)),
    ).to_dict())


@app.get("/api/planner/options")
def planner_options(request: Request):
    """Project types and customers this tenant actually has history for,
    so the form offers real choices rather than free text."""
    from src.planner_service import planner_options as options
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "planner_options")
    cached = cache.get(cache_key)
    if cached:
        return cached
    result = options(aito, tenant)
    cache.set(cache_key, result)
    return result


@app.get("/api/forecast/outlook")
def forecast_outlook(request: Request):
    """Revenue outlook — the order book spread over the coming months,
    risk-adjusted by a per-project `_predict on_time`."""
    from src.forecast_service import get_outlook
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "forecast_outlook")
    cached = cache.get(cache_key)
    if cached:
        return cached
    result = get_outlook(aito).to_dict()
    cache.set(cache_key, result)
    return result


@app.post("/api/projects/forecast")
def projects_forecast(body: dict, request: Request):
    _, aito = client_from_request(request)
    project_id = body.get("project_id")
    if not project_id:
        return {"error": "project_id is required"}
    return query_log.attach(forecast_for_project(aito, project_id))


# ── Project Plan (Metsä — generative + matchmaking) ─────────────


@app.post("/api/project-plan/generate")
def project_plan_generate(body: dict, request: Request):
    """Aito-drafted project plan from a small context payload.
    See `task_service.generate_plan` for the per-task fan-out shape."""
    from src.task_service import generate_plan
    _, aito = client_from_request(request)
    project_type = body.get("project_type", "construction")
    region = body.get("region", "Helsinki")
    season = body.get("season", "summer")
    budget = body.get("estimated_budget_eur")
    plan = generate_plan(
        aito,
        project_type=project_type,
        region=region,
        season=season,
        estimated_budget_eur=float(budget) if budget else None,
    )
    return query_log.attach(plan.to_dict())


@app.post("/api/project-plan/stream")
def project_plan_stream(body: dict, request: Request):
    """The same plan as `/generate`, streamed as NDJSON.

    `/generate` does ~328 Aito calls and returns after all of them —
    sixteen seconds of blank screen, and in production a 502, because
    the timing header it accumulated outgrew nginx's proxy buffer.
    Streaming fixes the wait without asking Aito to do less work, which
    matters because the work IS the demonstration.

    One JSON object per line (`application/x-ndjson`) rather than SSE:
    this is a POST, and `EventSource` only speaks GET.

    Errors after the first byte cannot be a status code — the response
    has already begun 200 — so a failed task is an `error` line and the
    view renders what did arrive.
    """
    import json as _json

    from src.task_service import stream_plan
    _, aito = client_from_request(request)
    project_type = body.get("project_type", "construction")
    region = body.get("region", "Helsinki")
    season = body.get("season", "summer")
    budget = body.get("estimated_budget_eur")

    def lines():
        try:
            for event in stream_plan(
                aito,
                project_type=project_type,
                region=region,
                season=season,
                estimated_budget_eur=float(budget) if budget else None,
            ):
                yield _json.dumps(event, ensure_ascii=False) + "\n"
        except Exception:   # noqa: BLE001 — the client is mid-body
            # The details stay in the server log: an exception's text
            # carries the Aito request path and response body.
            logging.getLogger(__name__).exception(
                "project plan stream failed")
            yield _json.dumps({"type": "error", "fatal": True,
                               "message": "The plan could not be completed."}) + "\n"

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        # Proxies that buffer a response defeat the point of streaming
        # it; this is the header nginx reads to leave it alone.
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


@app.post("/api/project-plan/rerank")
def project_plan_rerank(body: dict, request: Request):
    """Subcontractor matchmaking for one task context.
    Returns top candidates ranked by P(success) via `_recommend`."""
    from src.task_service import rerank_assignees
    _, aito = client_from_request(request)
    phase = body.get("phase")
    project_type = body.get("project_type")
    region = body.get("region", "Helsinki")
    season = body.get("season", "summer")
    if not phase or not project_type:
        return {"error": "phase and project_type are required"}
    candidates = rerank_assignees(aito, phase, project_type, region, season)
    return query_log.attach({"candidates": [c.to_dict() for c in candidates]})


# Step-by-step walker — three small endpoints, one per "next" question.
# Each call ships a handful of `_predict`s and lights up the latency
# badge so visitors see Aito running at every choice.

@app.post("/api/project-plan/next-phase")
def project_plan_next_phase(body: dict, request: Request):
    from src.task_service import suggest_next_phase
    _, aito = client_from_request(request)
    options = suggest_next_phase(
        aito,
        project_type=body.get("project_type", "construction"),
        region=body.get("region", "Helsinki"),
        season=body.get("season", "summer"),
        accepted_phases=body.get("accepted_phases") or [],
    )
    return query_log.attach({"options": [o.to_dict() for o in options]})


@app.post("/api/project-plan/next-tasks")
def project_plan_next_tasks(body: dict, request: Request):
    from src.task_service import suggest_tasks_for_phase
    _, aito = client_from_request(request)
    phase = body.get("phase")
    project_type = body.get("project_type")
    if not phase or not project_type:
        return {"error": "phase and project_type are required"}
    options = suggest_tasks_for_phase(
        aito,
        project_type=project_type,
        phase=phase,
        region=body.get("region", "Helsinki"),
        season=body.get("season", "summer"),
        accepted_task_names=body.get("accepted_task_names") or [],
    )
    return query_log.attach({"options": [o.to_dict() for o in options]})


@app.post("/api/project-plan/next-assignee")
def project_plan_next_assignee(body: dict, request: Request):
    from src.task_service import suggest_assignees
    _, aito = client_from_request(request)
    required = ("project_type", "phase", "task_name")
    missing = [k for k in required if not body.get(k)]
    if missing:
        return {"error": f"missing: {', '.join(missing)}"}
    options = suggest_assignees(
        aito,
        project_type=body["project_type"],
        phase=body["phase"],
        task_name=body["task_name"],
        region=body.get("region", "Helsinki"),
        season=body.get("season", "summer"),
    )
    return query_log.attach({"options": [o.to_dict() for o in options]})


@app.post("/api/project-plan/phase-purchases")
def project_plan_phase_purchases(body: dict, request: Request):
    """Per-phase auto-PO suggestions — fired when the walker finishes
    a phase. Same payload shape as the full-plan generator's per-phase
    purchases, just scoped to one phase."""
    from src.task_service import predict_purchases_for_phase
    _, aito = client_from_request(request)
    phase = body.get("phase")
    project_type = body.get("project_type")
    if not phase or not project_type:
        return {"error": "phase and project_type are required"}
    suggestions = predict_purchases_for_phase(aito, project_type, phase)
    return query_log.attach({"purchases": [s.to_dict() for s in suggestions]})


@app.post("/api/project-plan/swap-supplier")
def project_plan_swap_supplier(body: dict, request: Request):
    """Top-N supplier candidates for a material category, optionally
    narrowed to a specific product line.

    Mixes Aito's `_predict from=purchases predict=supplier` hits (with
    `$why` for the popover) and supplier-portal listings (newly-
    registered suppliers from the ERP customer's acquired supplier
    management system). When `description` is supplied, the predict
    scopes to that exact product line so the dropdown surfaces who
    actually supplies it (e.g. "Steel erection batch") rather than
    the category at large."""
    from src.task_service import suggest_suppliers_for_category
    _, aito = client_from_request(request)
    category = body.get("category")
    description = body.get("description")
    if not category:
        return {"error": "category is required"}
    options = suggest_suppliers_for_category(aito, category, description=description)
    return query_log.attach({"options": [o.to_dict() for o in options]})


@app.post("/api/project-plan/task-materials")
def project_plan_task_materials(body: dict, request: Request):
    """Predict the typical material lines for one task.

    For each category the task's phase tends to draw from, picks the
    top product lines from history and runs `_predict supplier` +
    `_predict amount_eur` for each. Used by the walker to populate
    materials inline after a task is confirmed."""
    from src.task_service import predict_materials_for_task
    _, aito = client_from_request(request)
    phase = body.get("phase")
    if not phase:
        return {"error": "phase is required"}
    task_name = body.get("task_name")
    materials = predict_materials_for_task(aito, phase, task_name=task_name)
    return query_log.attach({"materials": [m.to_dict() for m in materials]})


# ── Cold start ───────────────────────────────────────────────────
#
# Static snapshot, captured offline by `scripts/capture_coldstart.py`
# against an Aito DB with write access (production demo keys are
# read-only). Surfaces the cold-start curve: how prediction quality
# changes from a 50-row tenant to a 5,000-row one. The view at
# `/coldstart` reads it and renders.

_COLDSTART_PATH = Path(__file__).resolve().parent.parent / "data" / "coldstart" / "results.json"


@app.get("/api/coldstart")
def coldstart():
    if not _COLDSTART_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail="Cold-start snapshot not captured yet — run scripts/capture_coldstart.py.",
        )
    import json as _json
    with open(_COLDSTART_PATH) as f:
        return _json.load(f)


# ── Cold start (live, slider-driven) ────────────────────────────
#
# Five cutoffs map to roughly 4% / 13% / 28% / 59% / 100% of the
# metsa fixture's history. The slider on /coldstart calls
# /api/coldstart/live?cutoff=YYYY-MM and the backend runs one
# `_evaluate` per target field: Aito learns from the purchases up to the
# cutoff and is tested on the month AFTER it, which is what "how good
# would it have been at that point" means. (A cutoff in `evaluate.where`
# only conditions the predicted row: it returned the full-history accuracy
# at every position. Testing on the earliest rows of the history instead
# would train on the future.) The last position has no month after it, so
# it trains on everything but the last month and tests on that.
# No data manipulation, works with read-only keys.
COLDSTART_CUTOFFS = [
    # Clustered at the cold-start zone where the signal lives.
    # cost_center predictions saturate fast on the metsa fixture
    # (per-supplier patterns stabilise within a few hundred rows),
    # so spreading the slider linearly across 4 years would land
    # 4 of 5 positions on the flat part of the curve.
    {"cutoff": "2022-06", "label": "First week",   "approx_rows": 68,   "train_through": "2022-06", "test_month": "2022-07"},
    {"cutoff": "2022-07", "label": "1 month",      "approx_rows": 138,  "train_through": "2022-07", "test_month": "2022-08"},
    {"cutoff": "2022-09", "label": "3 months",     "approx_rows": 278,  "train_through": "2022-09", "test_month": "2022-10"},
    {"cutoff": "2023-06", "label": "1 year",       "approx_rows": 910,  "train_through": "2023-06", "test_month": "2023-07"},
    {"cutoff": "2026-03", "label": "Full history", "approx_rows": 3252, "train_through": "2026-02", "test_month": "2026-03"},
]
COLDSTART_FIELDS = ["cost_center", "account_code", "approver"]
COLDSTART_FEATURE_FIELDS = ["supplier", "description", "amount_eur"]
HIGH_CONF_THRESHOLD = 0.85


MONTH_ROW_CAP = 200     # a month holds about 70 purchases; the cap is a guard, not a sample


def _coldstart_evaluate_one(aito: AitoClient, cutoff: str, field: str) -> dict:
    """Run one `_evaluate` for a (cutoff, field) pair.

    Aito learns from the purchases up to `train_through` and is tested on
    the whole month after it. `_evaluate` takes its test rows from inside
    the population it is given and leaves them out of what it learns from,
    so the population runs to the end of the test month and the training
    rows are exactly those up to `train_through`: `training_rows` says so,
    and the evidence never sees the future.
    """
    position = next((c for c in COLDSTART_CUTOFFS if c["cutoff"] == cutoff), None)
    if position is None:
        raise ValueError(f"Unknown cold-start cutoff {cutoff!r}")
    assert position["test_month"] > position["train_through"], position
    response = aito.evaluate_with_cases(
        table="purchases",
        predict_field=field,
        feature_fields=COLDSTART_FEATURE_FIELDS,
        test_where={"order_month": position["test_month"]},
        population_where={"order_month": {"$lte": position["test_month"]}},
        limit=MONTH_ROW_CAP,
    )
    cases = response.get("cases") or []
    high = [c for c in cases
            if float((c.get("top") or {}).get("$p") or 0) >= HIGH_CONF_THRESHOLD]
    high_correct = sum(1 for c in high if c.get("accurate"))
    return {
        "name": field,
        "accuracy": round(float(response.get("accuracy") or 0), 3),
        "base_accuracy": round(float(response.get("baseAccuracy") or 0), 3),
        "high_confidence_share": round(len(high) / len(cases), 3) if cases else 0.0,
        "high_confidence_accuracy": (
            round(high_correct / len(high), 3) if high else 0.0
        ),
        "total_cases": len(cases),
        "training_rows": int(response["trainSamples"]),
    }


@app.get("/api/coldstart/live")
def coldstart_live(request: Request, cutoff: str):
    """Run live `_evaluate` queries for one slider position. Returns
    one entry per target field. Cached per (tenant, cutoff)."""
    tenant, aito = client_from_request(request)
    valid_cutoffs = {c["cutoff"] for c in COLDSTART_CUTOFFS}
    if cutoff not in valid_cutoffs:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown cutoff '{cutoff}'. Valid: "
                   + ", ".join(c["cutoff"] for c in COLDSTART_CUTOFFS),
        )
    return cache.get_or_compute(
        _tk(tenant, f"coldstart_live:{cutoff}"),
        lambda: {
            "cutoff": cutoff,
            "fields": [
                _coldstart_evaluate_one(aito, cutoff, f)
                for f in COLDSTART_FIELDS
            ],
        },
    )


@app.get("/api/coldstart/cutoffs")
def coldstart_cutoffs():
    """Slider positions metadata."""
    return {"cutoffs": COLDSTART_CUTOFFS}


# ── Overview ─────────────────────────────────────────────────────

@app.get("/api/overview/metrics")
def overview_metrics(request: Request):
    tenant, aito = client_from_request(request)
    cache_key = _tk(tenant, "overview_metrics_v2")
    cached = cache.get(cache_key)
    if cached:
        return cached
    metrics = get_overview(aito)
    result = metrics.to_dict()
    cache.set(cache_key, result)
    return result


# ── Static files ─────────────────────────────────────────────────

_frontend_dir = Path(__file__).resolve().parent.parent / "frontend" / "out"
if _frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(_frontend_dir), html=True), name="frontend")
