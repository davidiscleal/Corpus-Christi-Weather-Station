# backend/db.py
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from backend.models import Base

# Project-root SQLite path, regardless of where scripts are launched
DB_PATH = (Path(__file__).resolve().parents[1] / "weather.sqlite3")
print(f"[DB] Using SQLite at: {DB_PATH}")

ENGINE = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=ENGINE, autoflush=False, autocommit=False)

Base.metadata.create_all(bind=ENGINE)
