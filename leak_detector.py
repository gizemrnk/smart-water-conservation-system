"""Leak detection rules (Group 13).

Pure logic with no database or web code: give it the previous state and one
reading, get back the new state and the alert to raise (or None).
"""
from dataclasses import dataclass, replace

# Pipe burst: low pressure AND high flow
BURST_MAX_PRESSURE_BAR = 1.2
BURST_MIN_FLOW_LPM = 15.0
BURST_SAMPLES = 2  # consecutive readings, about 2 s at one reading per 2 s

# Micro-leak: a small flow that never stops
MICRO_MIN_FLOW_LPM = 0.5
MICRO_MAX_FLOW_LPM = 15.0
MICRO_DURATION_S = 30 * 60
# One out-of-range reading is ignored, but only if this many good readings
# follow before the next one. Otherwise the flow really is stopping.
MICRO_GLITCH_RECOVERY = 10

# Valve fault: water still flows this long after the valve was told to close.
# The delay gives the ESP32 time to read the command and the valve to move.
CLOSED_MIN_FLOW_LPM = 0.5
CLOSED_DURATION_S = 10.0

# A longer silence than this means we do not know what happened in between
MAX_GAP_S = 10.0

BURST = "BURST"
MICRO_LEAK = "MICRO_LEAK"
VALVE_FAULT = "VALVE_FAULT"


@dataclass(frozen=True)
class DetectorState:
    last_seen: float | None = None
    burst_count: int = 0
    flow_since: float | None = None  # start of the current continuous flow
    outside_count: int = 0  # good readings still needed after a glitch
    micro_reported: bool = False
    closed_flow_since: float | None = None  # flow seen while valve is closed
    fault_reported: bool = False


def evaluate_closed(state, flow_lpm, now):
    """Same as evaluate(), for a closed valve: VALVE_FAULT or None.

    Reported once; the operator has to reset before it can be raised again.
    """
    since = state.closed_flow_since
    if state.last_seen is not None and not 0 <= now - state.last_seen <= MAX_GAP_S:
        since = None
    if flow_lpm <= CLOSED_MIN_FLOW_LPM:
        since = None
    elif since is None:
        since = now

    fault = (
        since is not None
        and not state.fault_reported
        and now - since >= CLOSED_DURATION_S
    )
    # The open-valve counters are dropped on purpose
    state = DetectorState(
        last_seen=now,
        closed_flow_since=since,
        fault_reported=state.fault_reported or fault,
    )
    return state, VALVE_FAULT if fault else None


def evaluate(state, flow_lpm, pressure_bar, now):
    """Return (new_state, BURST | MICRO_LEAK | None). `now` is in seconds."""
    if state.last_seen is not None and not 0 <= now - state.last_seen <= MAX_GAP_S:
        state = DetectorState()
    state = replace(state, last_seen=now)

    bursting = (
        pressure_bar < BURST_MAX_PRESSURE_BAR and flow_lpm > BURST_MIN_FLOW_LPM
    )
    state = replace(state, burst_count=state.burst_count + 1 if bursting else 0)

    in_range = MICRO_MIN_FLOW_LPM < flow_lpm < MICRO_MAX_FLOW_LPM
    if in_range:
        since = now if state.flow_since is None else state.flow_since
        state = replace(
            state, flow_since=since, outside_count=max(0, state.outside_count - 1)
        )
    elif state.flow_since is not None:
        if state.outside_count > 0:
            state = replace(
                state, flow_since=None, outside_count=0, micro_reported=False
            )
        else:
            state = replace(state, outside_count=MICRO_GLITCH_RECOVERY)

    if state.burst_count >= BURST_SAMPLES:
        return state, BURST

    if (
        in_range
        and not state.micro_reported
        and now - state.flow_since >= MICRO_DURATION_S
    ):
        return replace(state, micro_reported=True), MICRO_LEAK

    return state, None
