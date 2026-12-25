import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATABASE = os.environ.get(
    "WATER_DB_PATH", os.path.join(BASE_DIR, "water_system.db")
)


def get_connection():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def _add_column_if_missing(conn, table, column, definition):
    columns = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS telemetry (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                flow_rate_lpm REAL NOT NULL,
                pressure_bar REAL NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                alert_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Two flow sensors: flow1 = user faucet, flow2 = main line.
        # Optional, so readings from the older ESP32 format still work.
        _add_column_if_missing(conn, "telemetry", "flow1_lpm", "REAL")
        _add_column_if_missing(conn, "telemetry", "flow2_lpm", "REAL")

        _add_column_if_missing(conn, "alerts", "message", "TEXT")
        _add_column_if_missing(conn, "alerts", "pressure_bar", "REAL")
        _add_column_if_missing(conn, "alerts", "flow_rate_lpm", "REAL")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS device_state (
                device_id TEXT PRIMARY KEY,
                valve_status TEXT NOT NULL DEFAULT 'OPEN',
                active_alert TEXT NOT NULL DEFAULT 'NONE',
                message TEXT NOT NULL DEFAULT 'System Normal - Ready',
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                message TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Leak detector counters, so a restart does not lose them. They only
        # cover the last seconds, so the table of the old rules is just replaced
        columns = [row["name"] for row in
                   conn.execute("PRAGMA table_info(detector_state)")]
        if "burst_count" in columns:
            conn.execute("DROP TABLE detector_state")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS detector_state (
                device_id TEXT PRIMARY KEY,
                last_seen REAL,
                flow_since REAL,
                leak_count INTEGER NOT NULL DEFAULT 0,
                stopped_flow_since REAL,
                fault_reported INTEGER NOT NULL DEFAULT 0
            )
        """)


if __name__ == "__main__":
    init_db()
    print("Database created successfully!")
    print("Location:", DATABASE)