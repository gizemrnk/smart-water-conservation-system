"""Tests for the leak detection rules and their wiring into the API.

Run with:  python -m pytest -v
"""
import pytest

import leak_detector as ld
from test_app import client, telemetry  # noqa: F401  (shared fixture)


def run(readings, state=None):
    """Feed (time, flow, pressure) readings; return final state and events."""
    state = state or ld.DetectorState()
    events = []
    for now, flow, pressure in readings:
        state, event = ld.evaluate(state, flow, pressure, now)
        if event:
            events.append((now, event))
    return state, events


def steady(flow, pressure, start, seconds, step=2):
    return [(t, flow, pressure) for t in range(start, start + seconds + 1, step)]


# --- Rules ------------------------------------------------------------------

def test_burst_needs_two_consecutive_readings():
    _, events = run([(0, 18.5, 0.4)])
    assert events == []
    _, events = run([(0, 18.5, 0.4), (2, 18.5, 0.4)])
    assert events == [(2, ld.BURST)]


def test_single_spike_is_not_a_burst():
    _, events = run([(0, 18.5, 0.4), (2, 4.8, 3.4), (4, 18.5, 0.4)])
    assert events == []


@pytest.mark.parametrize("flow, pressure", [
    (18.5, 3.4),   # high flow, normal pressure: heavy use
    (4.8, 0.4),    # low pressure, normal flow: supply problem
    (15.0, 0.4),   # exactly on the flow limit
    (18.5, 1.2),   # exactly on the pressure limit
])
def test_not_a_burst(flow, pressure):
    _, events = run(steady(flow, pressure, 0, 20))
    assert events == []


def test_micro_leak_after_30_minutes_and_only_once():
    _, events = run(steady(1.0, 3.15, 0, 3600))
    assert events == [(1800, ld.MICRO_LEAK)]


def test_flow_that_stops_restarts_the_timer():
    readings = (
        steady(1.0, 3.15, 0, 1700)
        + steady(0.0, 3.4, 1702, 4)
        + steady(1.0, 3.15, 1708, 1700)
    )
    _, events = run(readings)
    assert events == []


def test_one_bad_reading_does_not_restart_the_timer():
    readings = steady(1.0, 3.15, 0, 1000) + [(1002, 0.0, 3.4)]
    readings += steady(1.0, 3.15, 1004, 800)
    _, events = run(readings)
    assert events == [(1800, ld.MICRO_LEAK)]


def test_flow_that_keeps_stopping_is_not_a_leak():
    readings = [(t, 1.0 if t % 4 else 0.0, 3.2) for t in range(0, 3600, 2)]
    _, events = run(readings)
    assert events == []


def test_lost_connection_restarts_the_timer():
    readings = steady(1.0, 3.15, 0, 1000) + steady(1.0, 3.15, 1500, 1000)
    _, events = run(readings)
    assert events == []


# --- Backend ----------------------------------------------------------------

@pytest.fixture
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


def send(client, clock, flow, pressure, after=2):
    clock[0] += after
    res = telemetry(client, flow_rate_lpm=flow, pressure_bar=pressure)
    return res.get_json()["valve_status"]


def alerts(client):
    return client.get("/api/v1/alerts").get_json()


def test_burst_closes_the_valve_in_the_telemetry_reply(client, clock):
    assert send(client, clock, 18.5, 0.4) == "OPEN"
    assert send(client, clock, 18.5, 0.4) == "CLOSED"
    send(client, clock, 18.5, 0.4)  # still leaking: no duplicate alert
    assert [a["severity"] for a in alerts(client)] == ["critical"]


def test_reset_starts_counting_again(client, clock):
    send(client, clock, 18.5, 0.4)
    send(client, clock, 18.5, 0.4)
    client.post("/api/v1/reset")
    assert send(client, clock, 18.5, 0.4) == "OPEN"
    assert send(client, clock, 18.5, 0.4) == "CLOSED"


def test_micro_leak_warns_and_keeps_the_valve_open(client, clock):
    for _ in range(302):  # one reading every 6 s for just over 30 minutes
        valve = send(client, clock, 1.0, 3.15, after=6)
    assert valve == "OPEN"
    assert [a["severity"] for a in alerts(client)] == ["warning"]
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["alert_type"] == "WARNING"


def close_valve(client, clock):
    send(client, clock, 18.5, 0.4)
    assert send(client, clock, 18.5, 0.4) == "CLOSED"


def test_flow_with_closed_valve_raises_one_valve_fault(client, clock):
    close_valve(client, clock)
    for _ in range(5):  # 8 s of flow: the valve may still be moving
        send(client, clock, 5.0, 0.4)
    assert len(alerts(client)) == 1
    for _ in range(20):
        assert send(client, clock, 5.0, 0.4) == "CLOSED"
    messages = [a["message"] for a in alerts(client)]  # newest first
    assert messages == ["Valve closed but water still flowing!", "Pipe Burst!"]
    state = client.get("/api/v1/status").get_json()["state"]
    assert state["alert_type"] == "CRITICAL"
    assert state["message"] == "Valve closed but water still flowing!"


def test_valve_that_closes_properly_is_not_a_fault(client, clock):
    close_valve(client, clock)
    send(client, clock, 6.0, 0.4)  # still closing
    for _ in range(20):
        send(client, clock, 0.0, 0.4)
    assert len(alerts(client)) == 1


def test_valve_fault_can_be_raised_again_after_reset(client, clock):
    for _ in range(2):
        close_valve(client, clock)
        for _ in range(8):
            send(client, clock, 5.0, 0.4)
        client.post("/api/v1/reset")
    assert len(alerts(client)) == 4
