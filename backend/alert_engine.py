import os, time, json
from collections import defaultdict, deque
from datetime import datetime, timezone

from dotenv import load_dotenv
from sqlalchemy import select, desc

from backend.db import SessionLocal, DB_PATH
from backend.models import ReadingIn, Alert

load_dotenv()

# -------- Thresholds (env overrides) --------
TEMP_C_WARN   = float(os.getenv("TEMP_C_WARN",   "30"))   # °C
TEMP_C_DANGER = float(os.getenv("TEMP_C_DANGER", "35"))   # °C

# Consider flood if water level rises faster than this over window
RISE_WINDOW_SEC        = int(os.getenv("RISE_WINDOW_SEC", "120"))    # lookback window
FLOOD_RISE_MM_PER_MIN  = float(os.getenv("FLOOD_RISE_MM_PER_MIN", "10"))

LUX_DARK_THRESH = float(os.getenv("LUX_DARK_THRESH", "100"))  # lux
HUMID_HIGH      = float(os.getenv("HUMID_HIGH", "70"))        # %

# Avoid spamming same alert kind too frequently per node
ALERT_COOLDOWN_SEC = int(os.getenv("ALERT_COOLDOWN_SEC", "120"))

print(f"[alerts] DB at: {DB_PATH}")
print(f"[alerts] thresholds: heat warn={TEMP_C_WARN} danger={TEMP_C_DANGER}, "
      f"rise>{FLOOD_RISE_MM_PER_MIN}mm/min over {RISE_WINDOW_SEC}s, "
      f"dark<{LUX_DARK_THRESH}lux & humid>{HUMID_HIGH}%")

def iso_now():
    return datetime.now(tz=timezone.utc).isoformat()

def insert_alert(db, *, node_id: str, kind: str, severity: str, message: str, reading_id: int, meta: dict | None = None):
    a = Alert(
        ts=time.time(),
        iso=iso_now(),
        node_id=node_id,
        kind=kind,
        severity=severity,
        message=message,
        reading_id=reading_id,
        meta=json.dumps(meta or {}),
        acknowledged=0,
    )
    db.add(a)
    db.commit()
    print(f"[alert] {node_id} {kind}/{severity}: {message}")

def main():
    # Track last seen reading id and per-node history for water rise
    last_id = 0
    water_hist: dict[str, deque[tuple[float, float]]] = defaultdict(lambda: deque())  # node -> deque[(ts, water_mm)]
    last_emit: dict[tuple[str, str], float] = {}  # (node, kind) -> last alert ts

    with SessionLocal() as db:
        # init last_id to current top so we start from "now"
        row = db.execute(select(ReadingIn.id).order_by(desc(ReadingIn.id)).limit(1)).scalar()
        last_id = row or 0
        print(f"[alerts] starting at readings.id > {last_id}")

    while True:
        time.sleep(1.0)
        with SessionLocal() as db:
            rows = db.execute(
                select(ReadingIn).where(ReadingIn.id > last_id).order_by(ReadingIn.id)
            ).scalars().all()

            for r in rows:
                last_id = r.id
                node = r.node_id or "tx-01"
                now = r.ts or time.time()

                # ---- Rule 1: Heat alerts by absolute temperature ----
                if r.temp_c is not None:
                    if r.temp_c >= TEMP_C_DANGER:
                        if now - last_emit.get((node, "heat_danger"), 0) >= ALERT_COOLDOWN_SEC:
                            insert_alert(
                                db, node_id=node, kind="heat_danger", severity="danger",
                                message=f"Temperature {r.temp_c:.1f}°C ≥ danger {TEMP_C_DANGER:.1f}°C",
                                reading_id=r.id, meta={"temp_c": r.temp_c}
                            )
                            last_emit[(node, "heat_danger")] = now
                    elif r.temp_c >= TEMP_C_WARN:
                        if now - last_emit.get((node, "heat_warn"), 0) >= ALERT_COOLDOWN_SEC:
                            insert_alert(
                                db, node_id=node, kind="heat_warn", severity="warn",
                                message=f"Temperature {r.temp_c:.1f}°C ≥ warn {TEMP_C_WARN:.1f}°C",
                                reading_id=r.id, meta={"temp_c": r.temp_c}
                            )
                            last_emit[(node, "heat_warn")] = now

                # ---- Rule 2: Rapid water rise over window ----
                if r.water_mm is not None:
                    dq = water_hist[node]
                    dq.append((now, r.water_mm))
                    # drop old points outside window
                    while dq and now - dq[0][0] > RISE_WINDOW_SEC:
                        dq.popleft()
                    if len(dq) >= 2:
                        dt = dq[-1][0] - dq[0][0]
                        if dt > 0:
                            rise_mm = dq[-1][1] - dq[0][1]
                            slope_mm_per_min = (rise_mm / dt) * 60.0
                            if slope_mm_per_min >= FLOOD_RISE_MM_PER_MIN:
                                if now - last_emit.get((node, "flood_rise"), 0) >= ALERT_COOLDOWN_SEC:
                                    insert_alert(
                                        db, node_id=node, kind="flood_rise", severity="warn",
                                        message=f"Water rising ~{slope_mm_per_min:.1f} mm/min (≥ {FLOOD_RISE_MM_PER_MIN:.1f})",
                                        reading_id=r.id, meta={"slope_mm_per_min": slope_mm_per_min, "window_sec": dt}
                                    )
                                    last_emit[(node, "flood_rise")] = now

                # ---- Rule 3: Dark + humid (storm proxy) ----
                if r.lux is not None and r.humidity is not None:
                    if r.lux < LUX_DARK_THRESH and r.humidity > HUMID_HIGH:
                        if now - last_emit.get((node, "dark_humid"), 0) >= ALERT_COOLDOWN_SEC:
                            insert_alert(
                                db, node_id=node, kind="dark_humid", severity="info",
                                message=f"Low light ({r.lux:.0f} lux) + high humidity ({r.humidity:.0f}%)",
                                reading_id=r.id, meta={"lux": r.lux, "humidity": r.humidity}
                            )
                            last_emit[(node, "dark_humid")] = now

if __name__ == "__main__":
    main()
