"""
tools/test_alerts.py
Demo the Alert Engine by inserting synthetic readings and printing /api/alerts/latest.

Run with backend server up:
    (.venv) python -m uvicorn backend.app:app --reload --port 800
In another terminal (project root):
    (.venv) python tools/test_alerts.py
"""
import os, time, json, sqlite3, sys
import requests

# --- try to import your backend.db (preferred) ---
db = None
DB_PATH = "weather.sqlite3"  # default
try:
    from backend import db as _db
    db = _db
    DB_PATH = getattr(db, "DB_PATH", DB_PATH)
except Exception as e:
    print("[warn] backend.db import failed:", repr(e))
    # still fine; we'll fall back to sqlite3.connect(DB_PATH)

DB_PATH = os.path.abspath(DB_PATH)
print("Using DB:", DB_PATH)

def get_conn():
    """Return a sqlite3 connection. Prefer backend.db helpers if present."""
    # Try helpers from backend.db
    if db is not None:
        for name in ("_get_conn", "get_conn", "get_connection"):
            if hasattr(db, name):
                try:
                    conn = getattr(db, name)()
                    print(f"[conn] via backend.db.{name}()")
                    return conn
                except Exception as e:
                    print(f"[warn] backend.db.{name}() failed:", repr(e))
        # module-level connection?
        if hasattr(db, "conn") and getattr(db, "conn") is not None:
            print("[conn] using backend.db.conn")
            return getattr(db, "conn")

    # Fallback: open the path directly
    print("[conn] sqlite3.connect ->", DB_PATH)
    return sqlite3.connect(DB_PATH)

def insert(ts, node_id, temp_c, humidity, lux, water_mm, rssi=-60):
    conn = get_conn()
    conn.execute(
        "INSERT INTO readings (ts, node_id, temp_c, humidity, lux, water_mm, rssi) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ts, node_id, temp_c, humidity, lux, water_mm, rssi),
    )
    conn.commit()
    # if we opened our own ephemeral connection, close it
    try:
        if conn is not getattr(db, "conn", None):
            conn.close()
    except Exception:
        pass

def show_alert(tag=""):
    try:
        a = requests.get("http://127.0.0.1:800/api/alerts/latest", timeout=5).json()
        print(f"\n[{tag}] {json.dumps(a, indent=2)}\n")
    except Exception as e:
        print(f"[{tag}] Failed to fetch alerts:", repr(e))

def wait_and_show(sec=12, tag="after-wait"):
    time.sleep(sec)
    show_alert(tag)

def main():
    node = "tx-01"

    print("\n--- NORMAL (clear) ---")
    insert(time.time(), node, 27.2, 68.0, 150.0, 275.0)
    wait_and_show(12, "normal")

    print("\n--- HEAT (HI >= 40°C) ---")
    insert(time.time(), node, 38.5, 65.0, 150.0, 260.0)
    wait_and_show(12, "heat")

    print("\n--- FLOOD (level >= 300 mm) ---")
    insert(time.time(), node, 27.0, 80.0, 120.0, 350.0)
    wait_and_show(12, "flood-level")

    print("\n--- FLOOD (rapid rise) ---")
    insert(time.time() - 120, node, 27.0, 75.0, 120.0, 200.0)  # 2 min ago
    insert(time.time(),       node, 27.0, 75.0, 110.0, 320.0)  # now
    wait_and_show(12, "flood-rise")

    print("\n--- STORM proxy (lux drop + humidity up) ---")
    insert(time.time() - 120, node, 27.0, 60.0, 800.0, 275.0)  # bright/dry
    insert(time.time(),       node, 27.0, 75.0, 200.0, 275.0)  # dark/humid
    wait_and_show(12, "storm")

    print("\nDone.")
    show_alert("final")

if __name__ == "__main__":
    main()
