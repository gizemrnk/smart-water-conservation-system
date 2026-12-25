import inspect
import math
import os
import time
from dataclasses import asdict

from flask import Flask, jsonify, request, send_from_directory

import leak_detector
from database import BASE_DIR, get_connection, init_db

app = Flask(__name__)

init_db()

DEFAULT_DEVICE_ID = "ESP32_01"
ALLOWED_SEVERITIES = {"info", "warning", "critical"}


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def is_valid_number(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and value >= 0
    )


def is_valid_text(value):
    return isinstance(value, str) and value.strip() != ""


def resolve_device_id(conn, requested):
    if is_valid_text(requested):
        return requested.strip()
    row = conn.execute(
        "SELECT device_id FROM telemetry ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return row["device_id"] if row else DEFAULT_DEVICE_ID


def get_device_state(conn, device_id):
    conn.execute(
        "INSERT OR IGNORE INTO device_state (device_id) VALUES (?)",
        (device_id,),
    )
    return conn.execute(
        "SELECT * FROM device_state WHERE device_id = ?", (device_id,)
    ).fetchone()


def update_device_state(conn, device_id, **fields):
    get_device_state(conn, device_id)
    assignments = ", ".join(f"{key} = ?" for key in fields)
    conn.execute(
        f"UPDATE device_state SET {assignments}, updated_at = CURRENT_TIMESTAMP "
        f"WHERE device_id = ?",
        (*fields.values(), device_id),
    )


def save_alert(conn, device_id, alert_type, severity, message,
               pressure, flow_rate):
    """Store an alert and apply it to the valve. Returns the alert id."""
    cursor = conn.execute(
        """
        INSERT INTO alerts
        (device_id, alert_type, severity, message, pressure_bar, flow_rate_lpm)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (device_id, alert_type, severity, message, pressure, flow_rate),
    )

    state = get_device_state(conn, device_id)
    text = message or f"{alert_type} ({severity})"

    if severity == "critical":
        update_device_state(
            conn, device_id,
            valve_status="CLOSED", active_alert="CRITICAL", message=text,
        )
    elif severity == "warning" and state["active_alert"] != "CRITICAL":
        update_device_state(
            conn, device_id, active_alert="WARNING", message=text,
        )

    return cursor.lastrowid


def clear_detector(conn, device_id):
    conn.execute("DELETE FROM detector_state WHERE device_id = ?", (device_id,))


def call_detector(rule, *args, **sensor_values):
    """Call one of Onur's rules, passing flow1_lpm / flow2_lpm only if the
    rule accepts them. So the backend keeps working while the rule changes."""
    accepted = inspect.signature(rule).parameters
    extra = {k: v for k, v in sensor_values.items() if k in accepted}
    return rule(*args, **extra)


def run_leak_detection(conn, device_id, flow_rate, pressure,
                       flow1=None, flow2=None):
    state = get_device_state(conn, device_id)

    row = conn.execute(
        "SELECT * FROM detector_state WHERE device_id = ?", (device_id,)
    ).fetchone()
    previous = leak_detector.DetectorState()
    if row is not None:
        values = dict(row)
        del values["device_id"]
        for flag in ("micro_reported", "fault_reported"):
            values[flag] = bool(values[flag])
        previous = leak_detector.DetectorState(**values)

    if state["valve_status"] == "CLOSED":
        current, event = call_detector(
            leak_detector.evaluate_closed, previous, flow_rate, time.time(),
            flow1_lpm=flow1, flow2_lpm=flow2,
        )
    else:
        current, event = call_detector(
            leak_detector.evaluate, previous, flow_rate, pressure, time.time(),
            flow1_lpm=flow1, flow2_lpm=flow2,
        )

    fields = {"device_id": device_id, **asdict(current)}
    conn.execute(
        f"INSERT OR REPLACE INTO detector_state ({', '.join(fields)}) "
        f"VALUES ({', '.join('?' * len(fields))})",
        tuple(fields.values()),
    )

    if event == leak_detector.BURST:
        save_alert(conn, device_id, "CRITICAL", "critical",
                   "Pipe Burst!", pressure, flow_rate)
    elif event == leak_detector.VALVE_FAULT:
        save_alert(conn, device_id, "CRITICAL", "critical",
                   "Pump stopped but water still flowing!", pressure, flow_rate)
    elif event == leak_detector.MICRO_LEAK:
        save_alert(conn, device_id, "WARNING", "warning",
                   "Micro-leak (>30 min)", pressure, flow_rate)


DASHBOARD_DIRS = [
    os.path.join(os.path.dirname(BASE_DIR), "dashboard"),
    BASE_DIR,
]


@app.route("/", methods=["GET"])
def dashboard():
    for folder in DASHBOARD_DIRS:
        if os.path.exists(os.path.join(folder, "index.html")):
            return send_from_directory(folder, "index.html")
    return health()


@app.route("/api/v1/health", methods=["GET"])
def health():
    return jsonify({
        "message": "Smart Water System Backend",
        "status": "running",
        "database": "connected",
    })


@app.route("/api/v1/telemetry", methods=["POST"])
def add_telemetry():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON data"}), 400

    required_fields = ["device_id", "flow_rate_lpm", "pressure_bar"]
    if any(field not in data for field in required_fields):
        return jsonify({"error": "Missing required fields"}), 400

    device_id = data["device_id"]
    flow_rate = data["flow_rate_lpm"]
    pressure = data["pressure_bar"]

    if not is_valid_text(device_id):
        return jsonify({"error": "Invalid device ID"}), 400

    if not (is_valid_number(flow_rate) and is_valid_number(pressure)):
        return jsonify({"error": "Invalid sensor values"}), 400

    # Optional: flow1 = user faucet, flow2 = main line
    flow1 = data.get("flow1_lpm")
    flow2 = data.get("flow2_lpm")
    for value in (flow1, flow2):
        if value is not None and not is_valid_number(value):
            return jsonify({"error": "Invalid sensor values"}), 400

    device_id = device_id.strip()

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO telemetry
            (device_id, flow_rate_lpm, pressure_bar, flow1_lpm, flow2_lpm)
            VALUES (?, ?, ?, ?, ?)
            """,
            (device_id, flow_rate, pressure, flow1, flow2),
        )
        reading_id = cursor.lastrowid
        run_leak_detection(conn, device_id, flow_rate, pressure, flow1, flow2)
        state = get_device_state(conn, device_id)

    return jsonify({
        "message": "Telemetry saved successfully",
        "id": reading_id,
        "valve_status": state["valve_status"],
    }), 201


@app.route("/api/v1/telemetry/latest", methods=["GET"])
def get_latest_telemetry():
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM telemetry ORDER BY id DESC LIMIT 1"
        ).fetchone()

    if row is None:
        return jsonify({"message": "No telemetry data found"}), 404

    return jsonify(dict(row)), 200


@app.route("/api/v1/telemetry", methods=["GET"])
def get_telemetry_history():
    device_id = request.args.get("device_id")
    limit = request.args.get("limit", default=100, type=int)
    limit = max(1, min(limit, 1000))

    query = "SELECT * FROM telemetry"
    params = []
    if device_id:
        query += " WHERE device_id = ?"
        params.append(device_id)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()

    return jsonify([dict(row) for row in reversed(rows)]), 200


@app.route("/api/v1/alerts", methods=["POST"])
def add_alert():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON data"}), 400

    required_fields = ["device_id", "alert_type", "severity"]
    if any(field not in data for field in required_fields):
        return jsonify({"error": "Missing required fields"}), 400

    device_id = data["device_id"]
    alert_type = data["alert_type"]
    severity = data["severity"]

    if not all(is_valid_text(v) for v in [device_id, alert_type, severity]):
        return jsonify({"error": "Invalid alert data"}), 400

    severity = severity.strip().lower()
    if severity not in ALLOWED_SEVERITIES:
        return jsonify({
            "error": "Invalid severity",
            "allowed": sorted(ALLOWED_SEVERITIES),
        }), 400

    message = data.get("message")
    pressure = data.get("pressure_bar")
    flow_rate = data.get("flow_rate_lpm")

    if message is not None and not isinstance(message, str):
        return jsonify({"error": "Invalid message"}), 400
    for value in (pressure, flow_rate):
        if value is not None and not is_valid_number(value):
            return jsonify({"error": "Invalid sensor values"}), 400

    device_id = device_id.strip()
    alert_type = alert_type.strip()

    with get_connection() as conn:
        alert_id = save_alert(conn, device_id, alert_type, severity,
                              message, pressure, flow_rate)

        state = get_device_state(conn, device_id)

    return jsonify({
        "message": "Alert saved successfully",
        "id": alert_id,
        "valve_status": state["valve_status"],
    }), 201


@app.route("/api/v1/alerts", methods=["GET"])
def get_alerts():
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM alerts ORDER BY id DESC"
        ).fetchall()

    return jsonify([dict(row) for row in rows]), 200


@app.route("/api/v1/status", methods=["GET"])
def get_status():
    with get_connection() as conn:
        device_id = resolve_device_id(conn, request.args.get("device_id"))
        state = get_device_state(conn, device_id)

        latest = conn.execute(
            """
            SELECT * FROM telemetry WHERE device_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (device_id,),
        ).fetchone()

        logs = conn.execute(
            """
            SELECT time(timestamp, 'localtime') AS time,
                   UPPER(severity) AS type,
                   pressure_bar AS pressure,
                   flow_rate_lpm AS flow,
                   COALESCE(message, alert_type) AS message,
                   timestamp, 0 AS source, id
            FROM alerts WHERE device_id = ?
            UNION ALL
            SELECT time(timestamp, 'localtime'), event_type, NULL, NULL,
                   message, timestamp, 1, id
            FROM events WHERE device_id = ?
            ORDER BY timestamp DESC, source DESC, id DESC
            LIMIT 50
            """,
            (device_id, device_id),
        ).fetchall()

    return jsonify({
        "state": {
            "device_id": device_id,
            "pressure_bar": latest["pressure_bar"] if latest else 0.0,
            "flow_rate_lpm": latest["flow_rate_lpm"] if latest else 0.0,
            "flow1_lpm": latest["flow1_lpm"] if latest else None,
            "flow2_lpm": latest["flow2_lpm"] if latest else None,
            "valve_status": state["valve_status"],
            # Same command as valve_status, in the words the dashboard shows
            "pump_status": "STOPPED" if state["valve_status"] == "CLOSED"
                           else "RUNNING",
            "alert_type": state["active_alert"],
            "message": state["message"],
            "timestamp": latest["timestamp"] if latest else None,
        },
        "logs": [
            {k: row[k] for k in ("time", "type", "pressure", "flow",
                                 "message", "timestamp")}
            for row in logs
        ],
    }), 200


@app.route("/api/v1/valve/<device_id>", methods=["GET"])
def get_valve(device_id):
    with get_connection() as conn:
        state = get_device_state(conn, device_id)

    return jsonify({
        "device_id": device_id,
        "valve_status": state["valve_status"],
    }), 200


@app.route("/api/v1/reset", methods=["POST"])
def manual_reset():
    data = request.get_json(silent=True) or {}

    with get_connection() as conn:
        device_id = resolve_device_id(conn, data.get("device_id"))
        update_device_state(
            conn, device_id,
            valve_status="OPEN", active_alert="NONE",
            message="Manual Reset Executed",
        )
        clear_detector(conn, device_id)
        conn.execute(
            "INSERT INTO events (device_id, event_type, message) VALUES (?, ?, ?)",
            (device_id, "RESET", "System manually reset by operator"),
        )

    return jsonify({
        "message": "Reset completed",
        "device_id": device_id,
        "valve_status": "OPEN",
    }), 200


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5001)),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )