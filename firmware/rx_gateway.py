# firmware/rx_gateway.py
# Normalize ESP32 serial output (CSV or JSON) to backend schema and print JSON lines.
import sys, json, time, re
from datetime import datetime, timezone
import serial

# === CONFIG ===
PORT = "COM4"        # <- set your receiver's COM port
BAUD = 115200
NODE_ID = "tx-01"    # <- unique id for this node/receiver

# --- helpers ---
NUM = re.compile(r"^-?\d+(\.\d+)?$")

def now_ts_iso():
    ts = time.time()
    iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    return ts, iso

def is_num(s: str) -> bool:
    return bool(NUM.match((s or "").strip()))

def parse_csv_line(line: str):
    """
    Expected CSV columns (sender prints):
    iso_time_ms, ms, temp_c, temp_f, humidity, heat_index_c, heat_index_f, light_raw, water_mm

    We only need: temp_c, humidity, light_raw, water_mm
    """
    parts = [p.strip() for p in line.split(",")]
    if not parts:
        return None

    # Ignore header line
    if parts[0].lower().startswith("iso_time"):
        return None

    # Quick shape & type checks to avoid mis-parsing boot logs
    if len(parts) < 8:
        return None
    # columns we care about must be numeric
    # idx: 1=ms, 2=temp_c, 4=humidity, 7=light_raw, 8=water_mm (optional)
    must_num = (is_num(parts[1]) and is_num(parts[2]) and is_num(parts[4]) and is_num(parts[7]))
    if not must_num:
        return None

    # Cast
    # _ms_since_boot = int(float(parts[1]))  # available if you want it
    temp_c   = float(parts[2])
    humidity = float(parts[4])
    light    = int(float(parts[7]))
    water_mm = float(parts[8]) if len(parts) >= 9 and is_num(parts[8]) else None

    ts, iso = now_ts_iso()
    return {
        "ts": ts,
        "iso": iso,
        "node_id": NODE_ID,
        "temp_c": temp_c,
        "humidity": humidity,
        "lux": light,       # keep key 'lux' for the backend
        "water_mm": water_mm,
        "rssi": None,
    }

def parse_line(line: str):
    line = line.strip()
    if not line:
        return None

    # If firmware ever switches to JSON, accept it
    if line[0] in "{[":
        obj = json.loads(line)
        ts, iso = now_ts_iso()
        obj.setdefault("ts", ts)
        obj.setdefault("iso", iso)
        obj.setdefault("node_id", NODE_ID)
        obj.setdefault("rssi", None)
        # Normalize possible key name
        if "lux" not in obj and "light_raw" in obj:
            obj["lux"] = obj.pop("light_raw")
        return obj

    # Otherwise, try CSV
    return parse_csv_line(line)

def main():
    # Open serial and flush one-time boot chatter
    with serial.Serial(PORT, BAUD, timeout=2) as ser:
        time.sleep(0.5)           # let early boot logs finish
        ser.reset_input_buffer()  # drop them

        started = False
        while True:
            try:
                raw = ser.readline().decode("utf-8", errors="ignore")
            except Exception as e:
                print(f"ERR: serial read: {e}", file=sys.stderr, flush=True)
                continue
            if not raw:
                continue

            try:
                obj = parse_line(raw)
            except json.JSONDecodeError:
                obj = None
            except Exception:
                obj = None

            if obj is None:
                # ignore non-data lines silently (boot messages, headers, debug)
                continue

            # First good packet locks "started". Before that, we print nothing.
            if not started:
                started = True

            print(json.dumps(obj), flush=True)

if __name__ == "__main__":
    main()
