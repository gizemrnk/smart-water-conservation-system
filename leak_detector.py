"""Leak detection rules (Group 13).

The pump moves water from the bucket through the pipes and back, so the main
line always flows. Two taps are connected to it:
- user faucet, with flow sensor 1
- leak tap, with no sensor

    Scenario      flow 1 (faucet)  flow 2 (main)  pressure  result
    Normal        zero             flowing        normal    nothing
    Faucet open   flowing          flowing        any       nothing
    Leak          zero             flowing        low       LEAK, pump stops

Pure logic with no database or web code: give it the previous state and one
reading, get back the new state and the alert to raise (or None).
"""
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Settings: change these after measuring the real setup, then restart app.py
# ---------------------------------------------------------------------------

# Below this pressure, with the faucet closed, there is a leak. PLACEHOLDER:
# choose a value between the normal pressure and the leak tap pressure.
LEAK_PRESSURE_BAR = 1.2

# Above this, flow sensor 1 means the user faucet is open
FAUCET_OPEN_LPM = 0.5

# Above this, flow sensor 2 means the pump is moving water
MAIN_FLOW_LPM = 0.5

# Readings in a row that must show the leak (one reading every 2 s)
LEAK_SAMPLES = 2

# Low pressure is ignored this long after the water starts moving, because the
# pipes are still filling
START_GRACE_S = 5.0

# Pump fault: water still flows this long after the pump was told to stop
STOPPED_FLOW_S = 10.0

# A longer silence than this means we do not know what happened in between
MAX_GAP_S = 10.0

# ---------------------------------------------------------------------------

LEAK = "LEAK"
PUMP_FAULT = "PUMP_FAULT"


@dataclass(frozen=True)
class DetectorState:
    last_seen: float | None = None
    flow_since: float | None = None  # when the main line started flowing
    leak_count: int = 0
    stopped_flow_since: float | None = None  # flow seen while pump is stopped
    fault_reported: bool = False


def _gap(state, now):
    return state.last_seen is not None and not 0 <= now - state.last_seen <= MAX_GAP_S


def evaluate(state, flow_lpm, pressure_bar, now, flow1_lpm=None, flow2_lpm=None):
    """Rule while the pump runs. Return (new_state, LEAK | None).

    `now` is in seconds. Without flow 1 a leak looks the same as an open
    faucet, so nothing is reported.
    """
    main_flow = flow_lpm if flow2_lpm is None else flow2_lpm
    if _gap(state, now):
        state = DetectorState()

    # No main flow: the pump is off or unplugged, so low pressure is expected
    if main_flow <= MAIN_FLOW_LPM:
        return DetectorState(last_seen=now), None

    since = now if state.flow_since is None else state.flow_since
    leaking = (
        flow1_lpm is not None
        and flow1_lpm <= FAUCET_OPEN_LPM
        and pressure_bar < LEAK_PRESSURE_BAR
        and now - since >= START_GRACE_S
    )
    count = state.leak_count + 1 if leaking else 0
    state = DetectorState(last_seen=now, flow_since=since, leak_count=count)
    return state, LEAK if count >= LEAK_SAMPLES else None


def evaluate_closed(state, flow_lpm, now, flow1_lpm=None, flow2_lpm=None):
    """Rule while the pump is stopped (valve_status CLOSED).

    Return (new_state, PUMP_FAULT | None). Reported once; the operator has to
    reset before it can be raised again.
    """
    main_flow = flow_lpm if flow2_lpm is None else flow2_lpm
    since = None if _gap(state, now) else state.stopped_flow_since
    if main_flow <= MAIN_FLOW_LPM:
        since = None
    elif since is None:
        since = now

    fault = (
        since is not None
        and not state.fault_reported
        and now - since >= STOPPED_FLOW_S
    )
    state = DetectorState(
        last_seen=now,
        stopped_flow_since=since,
        fault_reported=state.fault_reported or fault,
    )
    return state, PUMP_FAULT if fault else None
