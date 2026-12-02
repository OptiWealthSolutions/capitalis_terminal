"""
Auth hardening + multi-tenant isolation. Offline: no market data is fetched.

Production mode: anonymous/invalid tokens -> 401, other tenants' portfolios -> 404.
Dev bypass: only with ENV=development AND AUTH_DEV_BYPASS=1.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.main import app
from backend import decision_service, plan_gate
from backend.auth.jwt_handler import create_access_token, get_current_user_optional
from backend.database import db_context
from backend.routers import decision as decision_router
from backend.routers import portfolio as pf_router
from src.pf_engine.risk_management import comparison_engine

USER_A = "user-a-0000"
USER_B = "user-b-0000"


@pytest.fixture
def prod_env(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("AUTH_DEV_BYPASS", raising=False)
    monkeypatch.setattr(plan_gate, "get_subscription", lambda uid: None)


@pytest.fixture
def isolated_dbs(tmp_path, monkeypatch):
    pf_db, trk_db = tmp_path / "portfolios_v2.db", tmp_path / "tracker_v2.db"
    for mod in (pf_router, decision_service, comparison_engine):
        monkeypatch.setattr(mod, "_PF_DB_PATH", pf_db)
        monkeypatch.setattr(mod, "_TRACKER_DB_PATH", trk_db)
    pf_router._init_pf_db()
    pf_router._init_tracker_db()
    with db_context(pf_db) as conn:
        conn.execute(
            "INSERT INTO portfolios (id, user_id, name, tickers, weights, capital, method) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("pf-a", USER_A, "Alpha", json.dumps(["AAPL", "MSFT"]), json.dumps([0.5, 0.5]), 50000.0, "HRP"),
        )
    with db_context(trk_db) as conn:
        conn.execute(
            "INSERT INTO tracker_portfolios (id, user_id, name, data) VALUES (?, ?, ?, ?)",
            ("trk-a", USER_A, "Alpha Live",
             json.dumps({"positions": [{"ticker": "AAPL", "shares": 10, "entry_price": 150.0}]})),
        )
    return pf_db, trk_db


@pytest.fixture
def client():
    return TestClient(app)


def _auth(user_id: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id, f'{user_id}@test.io')}"}


# --- production mode: anonymous rejected -----------------------------------------

ANON_ROUTES = [
    ("get", "/api/portfolio/saved", None),
    ("get", "/api/portfolio/tracker", None),
    ("post", "/api/portfolio/roadmap", {"portfolio_id": "pf-a"}),
    ("post", "/api/portfolio/stress-test", {"portfolio_id": "pf-a"}),
    ("post", "/api/portfolio/simulation", {"portfolio_id": "pf-a"}),
    ("post", "/api/portfolio/comparison", {}),
    ("post", "/api/portfolio/performance", {"tickers": ["AAPL"], "weights": [1.0]}),
    ("get", "/api/decision/portfolios", None),
    ("get", "/api/alerts", None),
    ("post", "/api/alerts/check", None),
    ("get", "/api/settings/status", None),
]


@pytest.mark.parametrize("method,path,body", ANON_ROUTES)
def test_anonymous_rejected_in_production(prod_env, client, method, path, body):
    r = getattr(client, method)(path, **({"json": body} if body is not None else {}))
    assert r.status_code == 401, (path, r.status_code, r.text)


def test_invalid_token_rejected_in_production(prod_env, client):
    r = client.get("/api/portfolio/saved", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


def test_optional_user_is_none_in_production(prod_env):
    assert get_current_user_optional(credentials=None) is None


def test_bypass_flag_ignored_outside_development(prod_env, monkeypatch, client, isolated_dbs):
    monkeypatch.setenv("AUTH_DEV_BYPASS", "1")
    assert client.get("/api/portfolio/saved").status_code == 401


def test_development_without_flag_is_strict(monkeypatch, client, isolated_dbs):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("AUTH_DEV_BYPASS", raising=False)
    assert client.get("/api/portfolio/saved").status_code == 401


def test_dev_bypass_with_explicit_flag(monkeypatch, client, isolated_dbs):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_DEV_BYPASS", "1")
    r = client.get("/api/portfolio/saved")
    assert r.status_code == 200
    assert plan_gate.get_plan_for_user("anyone") == "institutional"


# --- plan lookup -------------------------------------------------------------------

def test_plan_resolved_from_subscription(prod_env, monkeypatch):
    subs = {
        "u-pro": {"plan": "pro", "status": "active"},
        "u-lapsed": {"plan": "premium", "status": "past_due"},
    }
    monkeypatch.setattr(plan_gate, "get_subscription", subs.get)
    assert plan_gate.get_plan_for_user("u-pro") == "pro"
    assert plan_gate.get_plan_for_user("u-lapsed") == "free"
    assert plan_gate.get_plan_for_user("u-none") == "free"


# --- cross-tenant isolation --------------------------------------------------------

@pytest.mark.parametrize("path", ["/api/portfolio/roadmap", "/api/portfolio/stress-test", "/api/portfolio/simulation"])
@pytest.mark.parametrize("ref", ["pf-a", "trk-a", "Alpha", "Alpha Live"])
def test_cross_tenant_portfolio_ref_is_404(prod_env, isolated_dbs, client, path, ref):
    r = client.post(path, json={"portfolio_id": ref}, headers=_auth(USER_B))
    assert r.status_code == 404, (path, ref, r.status_code, r.text)


def test_listings_are_tenant_scoped(prod_env, isolated_dbs, client):
    assert client.get("/api/portfolio/saved", headers=_auth(USER_B)).json() == []
    assert client.get("/api/portfolio/tracker", headers=_auth(USER_B)).json() == []
    assert [p["id"] for p in client.get("/api/portfolio/saved", headers=_auth(USER_A)).json()] == ["pf-a"]
    assert [p["id"] for p in client.get("/api/portfolio/tracker", headers=_auth(USER_A)).json()] == ["trk-a"]


def test_owner_resolves_own_portfolio(prod_env, isolated_dbs):
    _, trk_db = isolated_dbs
    with db_context(trk_db) as conn:
        assert pf_router._find_owned(conn, "tracker_portfolios", "id", "Alpha Live", [USER_A])["id"] == "trk-a"
        assert pf_router._find_owned(conn, "tracker_portfolios", "id", "Alpha Live", [USER_B]) is None


def test_cross_tenant_tracker_id_cannot_be_overwritten(prod_env, isolated_dbs, client):
    _, trk_db = isolated_dbs
    r = client.post(
        "/api/portfolio/roadmap/entry-points",
        json={"portfolio_id": "trk-a", "portfolio_name": "Hijack", "positions": [{"ticker": "TSLA", "shares": 1, "entry_price": 1}]},
        headers=_auth(USER_B),
    )
    assert r.status_code == 404
    r = client.post(
        "/api/portfolio/tracker",
        json={"id": "trk-a", "name": "Hijack", "positions": []},
        headers=_auth(USER_B),
    )
    assert r.status_code == 404
    with db_context(trk_db) as conn:
        rows = conn.execute("SELECT user_id, name FROM tracker_portfolios WHERE id = ?", ("trk-a",)).fetchall()
    assert [(r["user_id"], r["name"]) for r in rows] == [(USER_A, "Alpha Live")]


def test_comparison_only_sees_own_portfolios(prod_env, isolated_dbs, client):
    assert comparison_engine._get_available_portfolios([USER_B]) == []
    assert {p["name"] for p in comparison_engine._get_available_portfolios([USER_A])} == {"Alpha", "Alpha Live"}
    r = client.post("/api/portfolio/comparison", json={"portfolio_ids": ["Alpha"]}, headers=_auth(USER_B))
    assert r.status_code == 200
    assert r.json() == {"portfolios": [], "available_portfolios": []}


def test_decision_portfolios_scoped_to_principal(prod_env, isolated_dbs, client, monkeypatch):
    monkeypatch.setattr(decision_router.store, "list_mandates", lambda uid: [])
    refs = {p["id"] for p in client.get("/api/decision/portfolios", headers=_auth(USER_B)).json()}
    assert refs == set()


# --- agent keys keep working without a JWT -----------------------------------------

def test_agent_key_authenticates_without_jwt(prod_env, isolated_dbs, client, monkeypatch):
    monkeypatch.setattr(
        decision_router.store, "resolve_agent_key",
        lambda raw: {"user_id": USER_A, "scopes": ["read"]} if raw == "cap_good" else None,
    )
    monkeypatch.setattr(decision_router.store, "list_mandates", lambda uid: [])
    r = client.get("/api/decision/portfolios", headers={"X-Capitalis-Key": "cap_good"})
    assert r.status_code == 200
    assert {p["id"] for p in r.json()} == {"pf-a", "trk-a"}
    assert client.get("/api/decision/portfolios", headers={"X-Capitalis-Key": "cap_bad"}).status_code == 401


# --- cron endpoint -----------------------------------------------------------------

def test_alert_check_requires_cron_key(prod_env, client, monkeypatch):
    from backend.routers import alerts
    monkeypatch.setattr(alerts, "_CRON_KEY", "s3cret")
    monkeypatch.setattr(alerts, "get_all_active_alerts", lambda: [])
    assert client.post("/api/alerts/check", headers={"X-Cron-Key": "wrong"}).status_code == 401
    assert client.post("/api/alerts/check", headers={"X-Cron-Key": "s3cret"}).json() == {"triggered": 0, "checked": 0}
