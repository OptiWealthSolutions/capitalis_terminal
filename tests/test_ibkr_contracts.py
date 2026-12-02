import json

import pytest

from backend import ibkr_contracts as IB


@pytest.fixture
def registry(tmp_path, monkeypatch):
    path = tmp_path / "contracts.json"
    path.write_text(json.dumps({"IMI.L": {"available": True, "conid": 144206341, "exchange": "LSE"}}))
    monkeypatch.setattr(IB, "REGISTRY_PATH", path)
    return path


def test_availability_bases(registry):
    ex = {"NWG": "NYSE", "AAPL": "NASDAQ", "BRK-B": "NYSE", "XYZ": "OTC"}
    out = IB.availability(["IMI.L", "NWG", "AAPL", "BRK-B", "XYZ", "LVMUY", "PUBGY", "ZZZZ", "SAP.DE", "^GSPC"], ex)
    basis = {k: v["basis"] for k, v in out.items()}
    assert basis == {
        "IMI.L": "verified", "NWG": "us_listed", "AAPL": "us_listed", "BRK-B": "us_listed",
        "XYZ": "otc_unverified", "LVMUY": "otc_unverified", "PUBGY": "otc_unverified",
        "ZZZZ": "unverified", "SAP.DE": "unverified", "^GSPC": "not_a_security",
    }
    assert out["LVMUY"]["available"] is None and out["NWG"]["available"] is True


def test_unknown_plain_ticker_not_assumed_tradable(registry):
    assert IB.availability(["ABCD"], {})["ABCD"]["available"] is None


def test_record_rejects_wrong_listing(registry):
    with pytest.raises(ValueError):
        IB.record([{"ticker": "SAP.DE", "available": True, "exchange": "NYSE"}])
    reg = IB.record([{"ticker": "SAP.DE", "available": True, "exchange": "IBIS", "conid": 14204}])
    assert reg["SAP.DE"]["exchange"] == "IBIS"
    assert IB.availability(["SAP.DE"])["SAP.DE"]["basis"] == "verified"
