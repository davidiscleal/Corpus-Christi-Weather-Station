# backend/models.py
from sqlalchemy.orm import declarative_base, Mapped, mapped_column
from sqlalchemy import Float, Integer, String, Text

# Base class for all tables
Base = declarative_base()

# ---- Table for weather readings ----
class ReadingIn(Base):
    __tablename__ = "readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[float] = mapped_column(Float)            # Epoch timestamp
    iso: Mapped[str] = mapped_column(String(40))        # ISO-formatted time
    node_id: Mapped[str] = mapped_column(String(32))    # e.g., "tx-01"
    temp_c: Mapped[float] = mapped_column(Float)        # Temperature in °C
    humidity: Mapped[float] = mapped_column(Float)      # Relative humidity %
    lux: Mapped[float] = mapped_column(Float)           # Light intensity (lux)
    water_mm: Mapped[float] = mapped_column(Float)      # Ultrasonic water level (mm)
    rssi: Mapped[float] = mapped_column(Float)          # Signal strength (dBm)
    flags: Mapped[str | None] = mapped_column(Text, nullable=True)  # Reserved / alerts

    def __repr__(self):
        return (
            f"<ReadingIn id={self.id} node={self.node_id} "
            f"temp={self.temp_c:.2f}C hum={self.humidity:.2f}% water={self.water_mm:.1f}mm>"
        )
# ---- Table for alerts ----
class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int]         = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[float]       = mapped_column(Float)          # epoch seconds
    iso: Mapped[str]        = mapped_column(String(40))     # ISO8601
    node_id: Mapped[str]    = mapped_column(String(32))
    kind: Mapped[str]       = mapped_column(String(32))     # e.g., 'heat', 'flood_rise', 'dark_humid'
    severity: Mapped[str]   = mapped_column(String(16))     # 'info'|'warn'|'danger'
    message: Mapped[str]    = mapped_column(Text)           # human-readable summary
    reading_id: Mapped[int] = mapped_column(Integer)        # FK-ish to readings.id (not enforced)
    meta: Mapped[str | None]= mapped_column(Text, nullable=True)  # JSON string of extras
    acknowledged: Mapped[int]= mapped_column(Integer, default=0)  # 0/1
