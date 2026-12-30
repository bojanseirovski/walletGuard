import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ETHERSCAN_API_KEY", "")
    import app.main
    module = importlib.reload(app.main)
    with TestClient(module.app) as test_client:
        yield test_client


def test_health_and_index(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    page = client.get("/")
    assert page.status_code == 200 and "Wallet Sentinel" in page.text
    assert "x-frame-options" not in page.headers  # Pi Desktop embeds the app


def test_info_lists_chains_and_marks_evm_unavailable(client):
    info = client.get("/api/info").json()
    chains = {c["id"]: c for c in info["chains"]}
    assert {"pi-mainnet", "pi-testnet", "stellar", "bitcoin", "ethereum", "demo"} <= set(chains)
    assert chains["ethereum"]["available"] is False
    assert info["default_chain"] == "pi-mainnet"


def test_demo_scan_and_history(client):
    result = client.post("/api/scan", json={"chain": "demo", "address": "anything"}).json()
    assert result["level"] == "high" and result["findings"]
    assert any(a["flags"] for a in result["activities"])
    history = client.get("/api/history").json()
    assert history[0]["chain"] == "demo"


def test_settings_round_trip_and_validation(client):
    settings = client.get("/api/settings").json()
    settings["burst_count"] = 7
    settings["blocklist"] = [{"address": "GBAD", "note": "scam"}]
    assert client.put("/api/settings", json=settings).json()["burst_count"] == 7
    assert client.get("/api/settings").json()["blocklist"][0]["note"] == "scam"
    settings["drain_percent"] = 500
    assert client.put("/api/settings", json=settings).status_code == 422
    reset = client.post("/api/settings/reset").json()
    assert reset["burst_count"] == 4 and reset["blocklist"][0]["address"] == "GBAD"


def test_bad_requests(client):
    assert client.post("/api/scan", json={"chain": "nope", "address": "x"}).status_code == 400
    assert client.post("/api/scan", json={"chain": "ethereum", "address": "0x" + "1" * 40}).status_code == 400
    bad = client.post("/api/scan", json={"chain": "pi-mainnet", "address": "not-an-address"})
    assert bad.status_code == 400 and "start with G" in bad.json()["detail"]
