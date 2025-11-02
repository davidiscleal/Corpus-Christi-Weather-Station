# ============================================================
# backend/app.py
# Corpus Weather Station – FastAPI Backend
# ============================================================

from typing import List, Optional, AsyncGenerator
import asyncio
import logging
import sqlite3
import json
import contextlib
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from time import monotonic

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, desc

from backend.db import SessionLocal, DB_PATH
from backend.models import ReadingIn, Alert
from backend.ml.nowcast import make_nowcast

from pathlib import Path

# ------------------------------------------------------------
# App setup
# ------------------------------------------------------------
app = FastAPI(title="Corpus Weather Backend")
print(f"[app] Using DB at: {DB_PATH}")

# --- NEW: robust absolute path for the frontend mount ---
ROOT_DIR = Path(__file__).resolve().parents[1]         # project root (contains backend/, frontend/)
FRONTEND_DIR = ROOT_DIR / "frontend"
if not FRONTEND_DIR.exists():
    print(f"[front] ERROR: frontend folder not found at {FRONTEND_DIR}")
else:
    print(f"[front] Serving static from: {FRONTEND_DIR}")

# Serve frontend at /front (works regardless of working directory)
app.mount("/front", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="front")

# Optional: redirect "/" to the app (avoids confusion)
from fastapi.responses import RedirectResponse
@app.get("/")
def root():
    return RedirectResponse(url="/front/")

# CORS (dev-friendly)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO)

# ------------------------------------------------------------
# Pydantic models (v2)
# ------------------------------------------------------------
class ReadingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ts: float
    iso: str
    node_id: str
    temp_c: Optional[float] = None
    humidity: Optional[float] = None
    lux: Optional[float] = None
    water_mm: Optional[float] = None
    rssi: Optional[float] = None
    flags: Optional[str] = None


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ts: float
    level: str
    message: str
    node_id: Optional[str] = None


# ------------------------------------------------------------
# Health
# ------------------------------------------------------------
@app.get("/ping")
def ping():
    return {"ok": True, "message": "Corpus Weather backend is alive"}


# ------------------------------------------------------------
# Latest readings (ORM -> Pydantic)
# ------------------------------------------------------------
@app.get("/api/latest", response_model=List[ReadingOut])
def get_latest(limit: int = 50):
    """
    Return the latest N readings via SQLAlchemy ORM.
    """
    with SessionLocal() as db:
        rows = (
            db.execute(select(ReadingIn).order_by(desc(ReadingIn.id)).limit(limit))
            .scalars()
            .all()
        )
        return [ReadingOut.model_validate(r) for r in rows]


# --- ADDED: Compatibility endpoints expected by the frontend ---
@app.get("/api/readings", response_model=List[ReadingOut])
def api_readings(limit: int = 500):
    """Alias to /api/latest so the frontend can seed charts."""
    return get_latest(limit)

@app.get("/api/history", response_model=List[ReadingOut])
def api_history(limit: int = 500):
    """Another alias used by some frontends."""
    return get_latest(limit)
# --- END ADDED ---


# ------------------------------------------------------------
# Streaming updates (SSE) — controllable lifetime
# ------------------------------------------------------------
async def _event_generator(
    node_id: Optional[str] = None,
    once: bool = False,
    timeout_s: int = 0,
    poll_s: float = 1.2,
) -> AsyncGenerator[bytes, None]:
    """
    Shared SSE generator for both /stream and /api/stream.
    Polls DB for the newest row and emits it when id increases.
    """
    last_id = 0
    t0 = monotonic()
    sent = 0
    while True:
        try:
            with SessionLocal() as db:
                stmt = select(ReadingIn).order_by(desc(ReadingIn.id)).limit(1)
                if node_id:
                    stmt = stmt.where(ReadingIn.node_id == node_id)
                row = db.execute(stmt).scalars().first()
                if row and row.id > last_id:
                    last_id = row.id
                    payload = ReadingOut.model_validate(row).model_dump()
                    yield (
                        f"id: {last_id}\n"
                        f"event: reading\n"
                        f"data: {json.dumps(payload)}\n\n"
                    ).encode("utf-8")
                    sent += 1
                    if once and sent >= 1:
                        yield b"event: bye\ndata: closing\n\n"
                        return
        except Exception as e:
            logging.error(f"[stream] Error: {e}")

        if timeout_s > 0 and (monotonic() - t0) >= timeout_s:
            yield b"event: bye\ndata: timeout\n\n"
            return

        await asyncio.sleep(poll_s)

# Original stream path (kept)
@app.get("/stream")
async def stream(
    node_id: Optional[str] = None,
    once: bool = False,
    timeout_s: int = 0,
    poll_s: float = 1.2,
):
    return StreamingResponse(
        _event_generator(node_id=node_id, once=once, timeout_s=timeout_s, poll_s=poll_s),
        media_type="text/event-stream",
    )

# --- ADDED: API-prefixed stream path expected by the frontend ---
@app.get("/api/stream")
async def api_stream(
    node_id: Optional[str] = None,
    once: bool = False,
    timeout_s: int = 0,
    poll_s: float = 1.2,
):
    return StreamingResponse(
        _event_generator(node_id=node_id, once=once, timeout_s=timeout_s, poll_s=poll_s),
        media_type="text/event-stream",
    )
# --- END ADDED ---


# ------------------------------------------------------------
# Machine Learning Nowcast (finite; soft timeout)
# ------------------------------------------------------------
_executor = ThreadPoolExecutor(max_workers=2)

@app.get("/ml/nowcast")
def ml_nowcast(
    node_id: str = Query("tx-01", description="Sensor node ID"),
    horizon_min: int = Query(60, description="Forecast horizon in minutes"),
    step_min: int = Query(5, description="Step interval in minutes"),
    max_seconds: int = Query(10, description="Max seconds to run the model"),
):
    """
    Runs nowcast with a soft timeout (max_seconds). Always returns a finite JSON.
    """
    try:
        fut = _executor.submit(
            make_nowcast,
            node_id=node_id,
            horizon_min=horizon_min,
            step_min=step_min,
        )
        resp = fut.result(timeout=max_seconds)
        return JSONResponse(content=resp, headers={"Connection": "close"})
    except FutTimeout:
        logging.exception("Nowcast timed out")
        raise HTTPException(status_code=504, detail="nowcast timed out")
    except Exception as e:
        logging.exception("Nowcast failed")
        raise HTTPException(status_code=500, detail=str(e))


# ------------------------------------------------------------
# Alerts (optional table)
# ------------------------------------------------------------
@app.get("/api/alerts")
def get_alerts(limit: int = 20):
    """
    Return the most recent alerts if available.
    """
    try:
        with SessionLocal() as db:
            rows = (
                db.execute(select(Alert).order_by(desc(Alert.id)).limit(limit))
                .scalars()
                .all()
            )
            return {
                "count": len(rows),
                "alerts": [AlertOut.model_validate(a).model_dump() for a in rows],
            }
    except Exception as e:
        logging.warning(f"[alerts] No alerts table or failed to fetch: {e}")
        return {"count": 0, "alerts": []}


# ------------------------------------------------------------
# Root
# ------------------------------------------------------------
@app.get("/")
def index():
    return {
        "message": "Welcome to the Corpus Weather Station API",
        "db_path": str(DB_PATH),
    }


# ------------------------------------------------------------
# Raw-SQLite fallback/inspector (finite; always closes)
# ------------------------------------------------------------
def _db_connect(db_path: str):
    return sqlite3.connect(db_path, timeout=5.0)

def _find_table(con: sqlite3.Connection):
    cur = con.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    names = {r[0] for r in cur.fetchall()}
    for candidate in ("readings", "reading", "Reading", "ReadingIn"):
        if candidate in names:
            return candidate
    return None

def _get_columns(con: sqlite3.Connection, table: str):
    cur = con.cursor()
    cur.execute(f"PRAGMA table_info({table});")
    return [r[1] for r in cur.fetchall()]

@app.get("/api/latest_fallback")
def api_latest_fallback(limit: int = 50):
    """
    Raw-SQLite view of the latest rows (for debugging schema issues).
    Ensures cleanup + explicit close header.
    """
    con = None
    try:
        con = _db_connect(str(DB_PATH))
        con.row_factory = sqlite3.Row

        table = _find_table(con)
        if not table:
            return Response(
                content=json.dumps({"error": "No readings table found in SQLite (tried: readings, reading, Reading, ReadingIn)."}),
                media_type="application/json", status_code=500,
                headers={"Connection": "close"}
            )

        cols = _get_columns(con, table)
        preferred = ["id","ts","iso","node_id","temp_c","humidity","lux","water_mm","rssi","flags"]
        sel_cols = [c for c in preferred if c in cols]
        if not sel_cols:
            return Response(
                content=json.dumps({"error": f"Table '{table}' exists but no expected columns were found.", "columns_present": cols}),
                media_type="application/json", status_code=500,
                headers={"Connection": "close"}
            )

        order_col = "id" if "id" in cols else ("ts" if "ts" in cols else sel_cols[0])
        sql = f"SELECT {', '.join(sel_cols)} FROM {table} ORDER BY {order_col} DESC LIMIT ?"
        rows = con.execute(sql, (limit,)).fetchall()
        payload = [dict(r) for r in rows]
        return JSONResponse(content=payload, headers={"Connection": "close"})

    except Exception as e:
        return Response(
            content=json.dumps({"error": str(e)}),
            media_type="application/json", status_code=500,
            headers={"Connection": "close"}
        )
    finally:
        with contextlib.suppress(Exception):
            if con is not None:
                con.close()


# ============================================================
# Run: py -m uvicorn backend.app:app --reload --port 8000
# ============================================================
