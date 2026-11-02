"""Chargement de config.yaml (§0.2 : aucun seuil en dur dans le code)."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]          # socle_regimes/
PROJECT = ROOT.parent                                # capitalis_terminal/
CONFIG_PATH = ROOT / "config.yaml"

# Nomenclature des secteurs de la source (LSE / FMP) -> clés de config.yaml
SECTOR_KEY = {
    "Technology": "technology",
    "Healthcare": "healthcare",
    "Consumer Cyclical": "consumer_discretionary",
    "Communication Services": "communication",
    "Energy": "energy",
    "Basic Materials": "materials",
    "Industrials": "industrials",
    "Utilities": "utilities",
    "Consumer Defensive": "consumer_staples",
    "Financial Services": "financials",
    "Real Estate": "real_estate",
}
GOLD_INDUSTRIES = ("Gold", "Other Precious Metals", "Silver")
BANK_INSURANCE_HINTS = ("Bank", "Insurance")


def load(path: Path | str = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)
