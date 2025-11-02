CREATE TABLE IF NOT EXISTS readings (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        REAL NOT NULL,
  node_id   TEXT NOT NULL,
  temp_c    REAL,
  humidity  REAL,
  lux       REAL,
  water_mm  REAL,
  rssi      INTEGER,
  raw       TEXT
);

CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(ts);
CREATE INDEX IF NOT EXISTS idx_readings_node ON readings(node_id);
