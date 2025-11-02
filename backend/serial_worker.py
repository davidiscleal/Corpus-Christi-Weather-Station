# ------------------------------------------------------------
# Ingest lines from ESP32 receiver and insert into SQLite.
# Supports:
#   • JSON lines
#   • CSV lines: node,ms,tempC,tempF,humidity,hiC,hiF,lightRaw,water_mm,rssi
#   • single-value RSSI lines like "-63" (updates last RSSI)
# Guarantees:
#   • 'iso' is ALWAYS populated (UTC ISO-8601)
#   • Skips boot banners and CSV headers (e.g., "iso_time,...")
# ------------------------------------------------------------

import os
import time
import json
import traceback
from datetime import datetime, timezone

from dotenv import load_dotenv
from backend.models import ReadingIn
from backend.db import SessionLocal

load_dotenv()

# ---- Config (override in backend/.env) ----
SERIAL_PORT = os.getenv("SERIAL_PORT", "COM6" if os.name == "nt" else "/dev/ttyUSB0")
BAUD = int(os.getenv("BAUD", "115200"))
MOCK = os.getenv("MOCK", "0") == "1"
READ_TIMEOUT = float(os.getenv("READ_TIMEOUT", "1.0"))
RECONNECT_DELAY = float(os.getenv("RECONNECT_DELAY", "2.0"))
PRINT_EVERY = int(os.getenv("PRINT_EVERY", "1"))

if not MOCK:
    try:
        import serial  # pyserial
    except Exception:
        print("[serial_worker] pyserial not installed. Run: pip install pyserial")
        raise


def _coerce_float(x):
    try:
        return float(x)
    except Exception:
        return None


def _iso_from_ts(ts: float) -> str:
    # Always return a timezone-aware UTC ISO string
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


# Keep the last seen RSSI if the device sends it on its own line
_last_rssi = None


def _looks_like_header_token(tok: str) -> bool:
    tok_l = tok.strip().lower()
    return tok_l in {
        "iso", "iso_time", "time", "ts", "node", "node_id",
        "temp_c", "tempf", "humidity", "hic", "hif", "light", "light_raw",
        "water_mm", "cm", "m", "rssi"
    }


def _normalize_json(obj: dict) -> dict:
    node_id = obj.get("node_id") or obj.get("node") or "tx-01"

    temp_c = _coerce_float(obj.get("temp_c") or obj.get("tempC") or obj.get("temperature_c"))
    humidity = _coerce_float(obj.get("humidity"))

    lux = _coerce_float(obj.get("lux"))
    if lux is None:
        lux = _coerce_float(obj.get("light_raw") or obj.get("light"))

    # Prefer embedded RSSI; else use last seen
    global _last_rssi
    rssi = _coerce_float(obj.get("rssi") or obj.get("rssi_dbm") or obj.get("wifi_rssi"))
    if rssi is None:
        rssi = _last_rssi
    else:
        _last_rssi = rssi

    # water level (prefer mm)
    water_mm = _coerce_float(obj.get("water_mm"))
    if water_mm is None:
        water_mm = _coerce_float(obj.get("mm") or obj.get("water_mm_raw"))
    if water_mm is None:
        cm = _coerce_float(obj.get("cm") or obj.get("water_cm") or obj.get("distance_cm"))
        if cm is not None:
            water_mm = cm * 10.0
    if water_mm is None:
        meters = _coerce_float(obj.get("m") or obj.get("meters") or obj.get("distance_m"))
        if meters is not None:
            water_mm = meters * 1000.0

    ts = _coerce_float(obj.get("ts")) or time.time()
    iso = obj.get("iso") or _iso_from_ts(ts)

    flags = obj.get("flags")
    if isinstance(flags, (dict, list)):
        flags = json.dumps(flags, separators=(",", ":"))

    return {
        "node_id": node_id,
        "ts": ts,
        "iso": iso,                        # <- always set
        "temp_c": temp_c,
        "humidity": humidity,
        "lux": lux,
        "water_mm": water_mm,
        "rssi": rssi,
        "flags": flags,
    }


def _normalize_csv(line: str) -> dict | None:
    """
    Expected CSV:
      node, ms, tempC, tempF, humidity, hiC, hiF, lightRaw, water_mm, rssi
    """
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 2:
        return None

    # Skip headers like "iso_time,..." or "node,ms,..."
    if _looks_like_header_token(parts[0]):
        return None

    node = parts[0] or "tx-01"
    if node.upper() in ("NA", "N/A"):
        node = "tx-01"
    # If some firmware mistakenly sends "iso_time" as the first field in data rows, treat as default node:
    if node.lower() == "iso_time":
        node = "tx-01"

    # parts[1] = ms since boot (we'll use wall time)
    temp_c = _coerce_float(parts[2]) if len(parts) > 2 else None
    humidity = _coerce_float(parts[4]) if len(parts) > 4 else None
    light_raw = _coerce_float(parts[7]) if len(parts) > 7 else None
    water_mm = _coerce_float(parts[8]) if len(parts) > 8 else None

    global _last_rssi
    rssi = _coerce_float(parts[9]) if len(parts) > 9 else None
    if rssi is None:
        rssi = _last_rssi
    else:
        _last_rssi = rssi

    ts = time.time()
    iso = _iso_from_ts(ts)

    return {
        "node_id": node,
        "ts": ts,
        "iso": iso,               # <- always set
        "temp_c": temp_c,
        "humidity": humidity,
        "lux": light_raw,         # treat raw ADC as 'lux' for now
        "water_mm": water_mm,
        "rssi": rssi,
        "flags": None,
    }


def normalize_line(decoded: str) -> dict | None:
    """Try JSON, then CSV, then single-value RSSI. Ignore boot banners."""
    s = decoded.strip()
    if not s:
        return None

    # Ignore ESP32 boot spam
    boot_prefixes = ("ets ", "rst:", "ESP-ROM", "op", "load:", "entry ", "l 29", "l 8")
    if s.startswith(boot_prefixes):
        return None

    # Single integer/float line (RSSI)
    # ex: "-63"
    try:
        val = float(s)
        global _last_rssi
        _last_rssi = val
        return None  # no insert, just update last RSSI cache
    except Exception:
        pass

    # JSON
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            return _normalize_json(obj)
        except Exception:
            pass

    # CSV
    pkt = _normalize_csv(s)
    if pkt:
        return pkt

    # Unknown line type
    return None


def insert_packet(pkt: dict) -> int:
    with SessionLocal() as db:
        row = ReadingIn(
            node_id=pkt["node_id"],
            ts=pkt["ts"],
            iso=pkt["iso"],  # iso is guaranteed
            temp_c=pkt.get("temp_c"),
            humidity=pkt.get("humidity"),
            lux=pkt.get("lux"),
            water_mm=pkt.get("water_mm"),
            rssi=pkt.get("rssi"),
            flags=pkt.get("flags"),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


def _print_insert(row_id: int, pkt: dict):
    print(
        f"[db] id={row_id} node={pkt['node_id']} iso={pkt['iso']} "
        f"temp_c={pkt.get('temp_c')} humidity={pkt.get('humidity')} lux={pkt.get('lux')} "
        f"water_mm={pkt.get('water_mm')} rssi={pkt.get('rssi')}"
    )


def run_mock_loop():
    print(f"[serial_worker] MOCK=1 — emitting fake packets once per second")
    i = 0
    while True:
        ts = time.time()
        pkt = {
            "node_id": "tx-01",
            "ts": ts,
            "iso": _iso_from_ts(ts),
            "temp_c": 23.0 + (i % 5) * 0.05,
            "humidity": 57.0 + (i % 7) * 0.1,
            "lux": 4095.0,
            "water_mm": 280.0 + (i % 3) * 0.5,
            "rssi": -60.0 - (i % 4),
            "flags": None,
        }
        row_id = insert_packet(pkt)
        if i % PRINT_EVERY == 0:
            _print_insert(row_id, pkt)
        i += 1
        time.sleep(1.0)


def run_serial_loop():
    print(f"[serial_worker] Opening {SERIAL_PORT} @ {BAUD}, timeout={READ_TIMEOUT}s")
    while True:
        try:
            with serial.Serial(SERIAL_PORT, BAUD, timeout=READ_TIMEOUT) as ser:
                i = 0
                while True:
                    line = ser.readline()
                    if not line:
                        continue
                    decoded = line.decode("utf-8", errors="ignore").strip()
                    pkt = normalize_line(decoded)
                    if pkt is None:
                        # throttle noisy lines
                        if i % 20 == 0:
                            print(f"[serial] ignored line: {decoded[:120]!r}")
                        i += 1
                        continue
                    row_id = insert_packet(pkt)
                    if i % PRINT_EVERY == 0:
                        _print_insert(row_id, pkt)
                    i += 1

        except KeyboardInterrupt:
            print("\n[serial_worker] Ctrl-C pressed, exiting.")
            return
        except Exception as e:
            print("[serial_worker] Port error — will retry:")
            print("".join(traceback.format_exception(e)))
            time.sleep(RECONNECT_DELAY)
            print("[serial_worker] Reconnecting...")


def main():
    print(f"[serial_worker] Starting. MOCK={int(MOCK)} PORT={SERIAL_PORT} BAUD={BAUD}")
    if MOCK:
        run_mock_loop()
    else:
        run_serial_loop()


if __name__ == "__main__":
    main()
