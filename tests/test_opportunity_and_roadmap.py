import sys
import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.main import app
from backend.auth.jwt_handler import create_access_token
from src.pf_engine.portfolio_optimization.opportunity_engine import PortfolioOpportunityOptimizer
from src.pf_engine.risk_management.roadmap_engine import build_portfolio_roadmap


def test_opportunity_optimizer_grid_search():
    optimizer = PortfolioOpportunityOptimizer()
    res = optimizer.run_grid_search()
    assert res["total_tested"] == 55
    assert res["compliant_count"] >= 25
    assert len(res["ideal_portfolios"]) == 5

    # Check Tier 3 (Balanced Optimal Champion)
    t3 = res["ideal_portfolios"]["tier_3_balanced_optimal"]
    assert t3["tier_code"] == "PF_TIER_3_BALANCED_OPTIMAL"
    assert t3["portfolio"]["metrics"]["volatility"] < 13.5
    assert t3["portfolio"]["metrics"]["cagr"] >= 13.5
    assert t3["portfolio"]["foundations_pct"] >= 30.0
    assert t3["portfolio"]["international_pct"] >= 20.0
    assert 10 <= t3["portfolio"]["n_assets"] <= 20


def test_roadmap_engine_fallback():
    res = build_portfolio_roadmap(
        tickers=["GLD", "SPY", "TLT", "ASML", "NVDA", "MSFT"],
        weights=[0.12, 0.12, 0.10, 0.22, 0.22, 0.22],
        total_capital=100000,
        cash_reserve_pct=10.0,
        positions=[],
    )
    assert res["total_capital"] == 100000.0
    assert res["cash_reserve"]["target_cash_eur"] == 10000.0
    assert len(res["assets"]) >= 5


def test_api_endpoints_integration():
    client = TestClient(app)
    token = create_access_token("test_user", "test@capitalis.io")
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Opportunity Grid
    resp_grid = client.post("/api/portfolio/opportunity-grid", json={"capital": 100000}, headers=headers)
    assert resp_grid.status_code == 200
    grid_json = resp_grid.json()
    assert grid_json["total_tested"] == 55
    assert "tier_3_balanced_optimal" in grid_json["ideal_portfolios"]

    # 2. Apply Ideal Portfolios
    resp_apply = client.post("/api/portfolio/apply-ideal-portfolios", json={"capital": 100000}, headers=headers)
    assert resp_apply.status_code == 200
    apply_json = resp_apply.json()
    assert apply_json["applied_count"] == 5

    # 3. Comparison View
    resp_comp = client.post("/api/portfolio/comparison", json={"portfolio_ids": None, "benchmark": "SPY"}, headers=headers)
    assert resp_comp.status_code == 200
    comp_json = resp_comp.json()
    assert len(comp_json["portfolios"]) >= 5

    # 4. Roadmap for Tier 3
    resp_road = client.post("/api/portfolio/roadmap", json={"portfolio_id": "PF_TIER_3_BALANCED_OPTIMAL", "total_capital": 100000}, headers=headers)
    assert resp_road.status_code == 200
    road_json = resp_road.json()
    assert len(road_json["assets"]) >= 10
