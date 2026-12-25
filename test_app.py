"""Automated API tests for the Flask backend.

Run with:  pip install pytest  then  python -m pytest -v
"""
import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Each test uses its own empty database, never the real one
    monkeypatch.setenv("WATER_DB_PATH", str(tmp_path / "test.db"))
    import database
    import app as app_module
    importlib.reload(database)
    importlib.reload(app_module)
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def telemetry(client, **overrides):
    body = {"device_id": "ESP32_01", "flow_rate_lpm": 4.8, "pressure_bar": 3.4}
    body.update(overrides)
    return client.post("/api/v1/telemetry", json=body)


def alert(client, **overrides):
    body = {"device_id": "ESP32_01", "alert_type": "burst_leak", "severity": "critical"}
    body.update(overrides)
    return client.post("/api/v1/alerts", json=body)


# --- Telemetry --------------------------------------------------------------

def test_valid_telemetry_is_saved(client):
    res = telemetry(client)
    assert res.status_code == 201
    assert res.get_json()["valve_status"] == "OPEN"
    latest = client.get("/api/v1/telemetry/latest").get_json()
    assert latest["flow_rate_lpm"] == 4.8


@pytest.mark.parametrize("overrides", [
    {"flow_rate_lpm": -1},
    {"pressure_bar": -0.5},
    {"flow_rate_lpm": "4.8"},
    {"pressure_bar": True},
    {"flow_rate_lpm": None},
    {"device_id": ""},
    {"device_id": "   "},
    {"device_id": 123},
])
def test_invalid_telemetry_is_rejected(client, overrides):
    assert telemetry(client, **overrides).status_code == 400


def test_missing_field_is_rejected(client):
    res = client.post("/api/v1/telemetry", json={"device_id": "ESP32_01"})
    assert res.status_code == 400


def test_broken_json_is_rejected(client):
    res = client.post("/api/v1/telemetry", data="{bad json",
                      content_type="application/json")
    assert res.status_code == 400


def test_latest_returns_404_when_empty(client):
    assert client.get("/api/v1/telemetry/latest").status_code == 404


def test_history_is_oldest_first_and_limited(client):
    for flow in [1.0, 2.0, 3.0]:
        telemetry(client, flow_rate_lpm=flow)
    rows = client.get("/api/v1/telemetry?limit=2").get_json()
    assert [r["flow_rate_lpm"] for r in rows] == [2.0, 3.0]


# --- Alerts -----------------------------------------------------------------

def test_invalid_severity_is_rejected(client):
    assert alert(client, severity="extreme").status_code == 400


def test_critical_alert_closes_valve(client):
    telemetry(client)
    assert alert(client, message="Pipe burst").get_json()["valve_status"] == "CLOSED"
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["valve_status"] == "CLOSED"
    assert state["alert_type"] == "CRITICAL"
    # The dashboard shows the real last reading, so a valve that does not
    # close fully is still visible
    assert state["flow_rate_lpm"] == 4.8
    assert client.get("/api/v1/valve/ESP32_01").get_json()["valve_status"] == "CLOSED"


def test_warning_keeps_valve_open(client):
    telemetry(client)
    alert(client, alert_type="micro_leak", severity="warning")
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["valve_status"] == "OPEN"
    assert state["alert_type"] == "WARNING"


def test_warning_does_not_hide_active_critical(client):
    alert(client)
    alert(client, alert_type="micro_leak", severity="warning")
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["alert_type"] == "CRITICAL"


# --- Status and reset -------------------------------------------------------

def test_status_works_with_empty_database(client):
    res = client.get("/api/v1/status")
    assert res.status_code == 200
    assert res.get_json()["state"]["alert_type"] == "NONE"


def test_reset_reopens_valve_and_is_logged(client):
    telemetry(client)
    alert(client)
    # The dashboard sends reset with no body
    assert client.post("/api/v1/reset").status_code == 200
    body = client.get("/api/v1/status").get_json()
    assert body["state"]["valve_status"] == "OPEN"
    assert body["state"]["alert_type"] == "NONE"
    assert body["logs"][0]["type"] == "RESET"
    assert body["logs"][1]["type"] == "CRITICAL"


def test_state_survives_restart(client, monkeypatch):
    telemetry(client)
    alert(client)
    import app as app_module
    importlib.reload(app_module)  # simulates restarting the server
    new_client = app_module.app.test_client()
    state = new_client.get("/api/v1/status").get_json()["state"]
    assert state["valve_status"] == "CLOSED"


def test_dashboard_is_served(client):
    res = client.get("/")
    assert res.status_code == 200


# --- Two flow sensors (flow1 = user faucet, flow2 = main line) ---------------

def test_two_flows_are_saved_and_shown_in_status(client):
    res = telemetry(client, flow_rate_lpm=10.0, flow1_lpm=0.0, flow2_lpm=10.0)
    assert res.status_code == 201
    latest = client.get("/api/v1/telemetry/latest").get_json()
    assert latest["flow1_lpm"] == 0.0
    assert latest["flow2_lpm"] == 10.0
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["flow1_lpm"] == 0.0
    assert state["flow2_lpm"] == 10.0


def test_old_format_without_two_flows_still_works(client):
    assert telemetry(client).status_code == 201
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["flow1_lpm"] is None
    assert state["flow2_lpm"] is None


@pytest.mark.parametrize("overrides", [
    {"flow1_lpm": -1},
    {"flow2_lpm": "5"},
    {"flow1_lpm": True},
])
def test_invalid_two_flows_are_rejected(client, overrides):
    assert telemetry(client, **overrides).status_code == 400


def test_two_flows_are_passed_to_leak_rule(client, monkeypatch):
    import leak_detector
    received = {}

    def fake_rule(state, flow_lpm, pressure_bar, now,
                  flow1_lpm=None, flow2_lpm=None):
        received.update(flow1_lpm=flow1_lpm, flow2_lpm=flow2_lpm)
        return state, None

    monkeypatch.setattr(leak_detector, "evaluate", fake_rule)
    telemetry(client, flow1_lpm=4.5, flow2_lpm=5.0)
    assert received == {"flow1_lpm": 4.5, "flow2_lpm": 5.0}


def test_pump_status_follows_valve_status(client):
    telemetry(client)
    assert client.get("/api/v1/status").get_json()["state"]["pump_status"] == "RUNNING"
    alert(client)
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["valve_status"] == "CLOSED"
    assert state["pump_status"] == "STOPPED"
    client.post("/api/v1/reset")
    assert client.get("/api/v1/status").get_json()["state"]["pump_status"] == "RUNNING"
