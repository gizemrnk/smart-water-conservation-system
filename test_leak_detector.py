"""Tests for the leak detection rules and their wiring into the API.

Run with:  python -m pytest -v
"""
import importlib
import sqlite3

import pytest

import leak_detector as ld
from test_app import client, telemetry  # noqa: F401  (shared fixture)

# Pressures relative to the setting, so the tests still pass after it is changed
NORMAL = ld.LEAK_PRESSURE_BAR * 1.5
LOW = ld.LEAK_PRESSURE_BAR * 0.5


def run(readings):
    """Feed (time, flow1, flow2, pressure) readings; return the events."""
    state, events = ld.DetectorState(), []
    for now, flow1, flow2, pressure in readings:
        state, event = ld.evaluate(state, flow2, pressure, now,
                                   flow1_lpm=flow1, flow2_lpm=flow2)
        if event:
            events.append((now, event))
    return events


def steady(flow1, flow2, pressure, start, seconds, step=2):
    return [(t, flow1, flow2, pressure)
            for t in range(start, start + seconds + 1, step)]


# --- The three scenarios ----------------------------------------------------

def test_normal_circulation_never_alerts():
    # Two hours: the old 30 minute rule gave a false warning here
    assert run(steady(0.0, 10.0, NORMAL, 0, 7200)) == []


def test_open_faucet_is_not_a_leak_even_with_low_pressure():
    assert run(steady(5.0, 5.0, LOW, 0, 7200)) == []


def test_leak_is_found_on_the_second_reading():
    events = run(steady(0.0, 10.0, NORMAL, 0, 60) + steady(0.0, 5.0, LOW, 62, 2))
    assert events == [(64, ld.LEAK)]


# --- Situations that look like a leak ---------------------------------------

def test_one_low_reading_is_ignored():
    readings = steady(0.0, 10.0, NORMAL, 0, 60) + [(62, 0.0, 10.0, LOW)]
    assert run(readings + steady(0.0, 10.0, NORMAL, 64, 60)) == []


def test_opening_the_faucet_between_two_readings_is_ignored():
    # The pressure drops at once, flow 1 only shows up in the next reading
    readings = steady(0.0, 10.0, NORMAL, 0, 60) + [(62, 0.0, 8.0, LOW)]
    assert run(readings + steady(5.0, 5.0, LOW, 64, 60)) == []


def test_pump_that_is_off_is_not_a_leak():
    assert run(steady(0.0, 0.0, 0.0, 0, 600)) == []


def test_pipes_filling_after_start_is_not_a_leak():
    readings = steady(0.0, 0.0, 0.0, 0, 20) + steady(0.0, 6.0, LOW, 22, 4)
    assert run(readings + steady(0.0, 10.0, NORMAL, 28, 60)) == []


def test_leak_that_is_there_from_the_start_is_found():
    assert run(steady(0.0, 5.0, LOW, 0, 60))[0] == (8, ld.LEAK)


def test_leak_starts_when_the_faucet_closes():
    events = run(steady(5.0, 5.0, LOW, 0, 60) + steady(0.0, 5.0, LOW, 62, 2))
    assert events == [(64, ld.LEAK)]


def test_pressure_exactly_on_the_limit_is_not_a_leak():
    assert run(steady(0.0, 10.0, ld.LEAK_PRESSURE_BAR, 0, 60)) == []


def test_without_flow1_nothing_is_reported():
    assert run(steady(None, 10.0, LOW, 0, 60)) == []


# --- Backend ----------------------------------------------------------------

@pytest.fixture
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


def send(client, clock, flow1, flow2, pressure, times=1):
    for _ in range(times):
        clock[0] += 2
        res = telemetry(client, flow_rate_lpm=flow2, pressure_bar=pressure,
                        flow1_lpm=flow1, flow2_lpm=flow2)
    return res.get_json()["valve_status"]


def messages(client):
    """Alert messages, newest first."""
    return [a["message"] for a in client.get("/api/v1/alerts").get_json()]


def stop_pump(client, clock):
    assert send(client, clock, 0.0, 10.0, NORMAL, times=5) == "OPEN"
    assert send(client, clock, 0.0, 5.0, LOW) == "OPEN"
    assert send(client, clock, 0.0, 5.0, LOW) == "CLOSED"


def test_leak_stops_the_pump_in_the_telemetry_reply(client, clock):
    stop_pump(client, clock)
    send(client, clock, 0.0, 0.0, 0.0, times=30)  # no repeated alerts
    assert messages(client) == ["Leak detected! Pump stopped"]
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["alert_type"] == "CRITICAL"
    assert state["pump_status"] == "STOPPED"


def test_normal_and_faucet_keep_the_pump_running(client, clock):
    assert send(client, clock, 0.0, 10.0, NORMAL, times=20) == "OPEN"
    assert send(client, clock, 5.0, 5.0, LOW, times=20) == "OPEN"
    assert messages(client) == []


def test_reset_after_the_leak_is_fixed_keeps_the_pump_running(client, clock):
    stop_pump(client, clock)
    send(client, clock, 0.0, 0.0, 0.0, times=5)
    client.post("/api/v1/reset")
    send(client, clock, 0.0, 0.0, 0.0)          # measured before the pump started
    send(client, clock, 0.0, 6.0, LOW, times=2)  # pipes are filling
    assert send(client, clock, 0.0, 10.0, NORMAL, times=20) == "OPEN"
    assert len(messages(client)) == 1


def test_reset_with_the_leak_still_open_stops_the_pump_again(client, clock):
    stop_pump(client, clock)
    client.post("/api/v1/reset")
    assert send(client, clock, 0.0, 5.0, LOW, times=6) == "CLOSED"
    assert len(messages(client)) == 2


def test_flow_with_stopped_pump_raises_one_pump_fault(client, clock):
    stop_pump(client, clock)
    send(client, clock, 0.0, 5.0, LOW, times=5)  # 8 s: pipes may be draining
    assert len(messages(client)) == 1
    send(client, clock, 0.0, 5.0, LOW, times=20)
    assert messages(client) == ["Pump stopped but water still flowing!",
                                "Leak detected! Pump stopped"]


def test_database_of_the_old_rules_is_upgraded(client, clock, monkeypatch):
    import app as app_module
    import database
    conn = sqlite3.connect(database.DATABASE)
    conn.execute("DROP TABLE detector_state")
    conn.execute("CREATE TABLE detector_state (device_id TEXT PRIMARY KEY, "
                 "last_seen REAL, burst_count INTEGER, micro_reported INTEGER)")
    conn.execute("INSERT INTO detector_state VALUES ('ESP32_01', 1, 0, 0)")
    conn.commit()
    conn.close()
    importlib.reload(app_module)  # simulates restarting the server
    stop_pump(app_module.app.test_client(), clock)
