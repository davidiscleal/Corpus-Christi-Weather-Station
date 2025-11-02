# ============================================================
# backend/ml/nowcast.py
# Lightweight slope-based nowcast (finite; fast; no deps)
# ============================================================

from __future__ import annotations
from typing import Dict, Any, List, Optional, Iterable
import time
from datetime import datetime, timezone
from statistics import mean

from sqlalchemy import select, desc

from backend.db import SessionLocal
from backend.models import ReadingIn


# ---------- helpers ----------

def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _finite(x: Optional[float]) -> bool:
    return isinstance(x, (int, float))


def _moving_mean(xs: Iterable[float], k: int) -> List[float]:
    """Simple trailing moving average with window k >= 1."""
    xs = list(xs)
    if k <= 1 or len(xs) <= 2:
        return xs
    out: List[float] = []
    s = 0.0
    q: List[float] = []
    for v in xs:
        q.append(v); s += v
        if len(q) > k:
            s -= q.pop(0)
        out.append(s / len(q))
    return out


def _slope_linreg(ts: List[float], ys: List[float]) -> float:
    """
    Least-squares slope dY/dt. Robust to uneven sampling.
    Returns 0.0 if <2 points or degenerate variance.
    """
    n = min(len(ts), len(ys))
    if n < 2:
        return 0.0
    xbar = mean(ts)
    ybar = mean(ys)
    num = den = 0.0
    for i in range(n):
        dx = ts[i] - xbar
        num += dx * (ys[i] - ybar)
        den += dx * dx
    return num / den if den != 0.0 else 0.0


def _clip(name: str, v: Optional[float]) -> Optional[float]:
    if v is None:
        return None
    if name == "humidity":
        return max(0.0, min(100.0, v))
    if name in ("lux", "water_mm"):
        return max(0.0, v)
    return v


# ---------- data access ----------

def _latest_series(
    node_id: str,
    max_rows: int = 240,              # ~last minutes of data depending on sample rate
    fields: List[str] | None = None,
) -> List[ReadingIn]:
    if fields is None:
        fields = ["temp_c", "humidity", "lux", "water_mm"]
    with SessionLocal() as db:
        rows = (
            db.execute(
                select(ReadingIn)
                .where(ReadingIn.node_id == node_id)
                .order_by(desc(ReadingIn.id))
                .limit(max_rows)
            )
            .scalars()
            .all()
        )
    # newest->oldest -> oldest->newest
    rows.reverse()
    return rows


# ---------- core model ----------

def _forecast_field(
    ts_hist: List[float],
    y_hist_raw: List[Optional[float]],
    t0: float,
    future_ts: List[float],
    smooth_k: int = 5,
    min_pts: int = 3,
) -> List[Optional[float]]:
    """
    For one field, compute linear trend on smoothed history and project.
    If insufficient history, hold last value. Missing -> None.
    """
    # keep only finite points
    xy = [(ts_hist[i], float(y)) for i, y in enumerate(y_hist_raw) if _finite(y)]
    if not xy:
        return [None for _ in future_ts]

    xs, ys = zip(*xy)
    xs = list(xs); ys = list(ys)
    # optional smoothing
    ys_s = _moving_mean(ys, k=smooth_k) if smooth_k > 1 else ys

    if len(ys_s) >= min_pts:
        m = _slope_linreg(xs, ys_s)
        y0 = ys_s[-1]
        return [y0 + m * (tf - t0) for tf in future_ts]
    else:
        # not enough samples, persist last
        y0 = ys_s[-1]
        return [y0 for _ in future_ts]


def _build_nowcast(
    rows: List[ReadingIn],
    horizon_min: int,
    step_min: int,
    fields: List[str],
) -> Dict[str, Any]:
    if not rows:
        return {
            "generated_at": _utc_iso(time.time()),
            "steps_min": step_min,
            "horizon_min": horizon_min,
            "last_observation": None,
            "points": [],
            "note": "no history rows",
        }

    # history arrays
    ts_hist: List[float] = [float(getattr(r, "ts", time.time())) for r in rows]
    t0 = ts_hist[-1]
    last_row = rows[-1]

    series_hist: Dict[str, List[Optional[float]]] = {f: [] for f in fields}
    for r in rows:
        for f in fields:
            series_hist[f].append(getattr(r, f, None))

    # future times
    num_steps = max(1, int(horizon_min // step_min))
    future_ts = [t0 + (i + 1) * (step_min * 60.0) for i in range(num_steps)]

    # forecast each field
    forecasts: Dict[str, List[Optional[float]]] = {}
    for f in fields:
        forecasts[f] = _forecast_field(
            ts_hist=ts_hist,
            y_hist_raw=series_hist[f],
            t0=t0,
            future_ts=future_ts,
            smooth_k=5,          # light smoothing; tweak if desired
            min_pts=3,
        )

    # build points, apply domain clips
    points: List[Dict[str, Optional[float]]] = []
    for i, tf in enumerate(future_ts):
        item: Dict[str, Optional[float]] = {
            "ts": tf,
            "iso": _utc_iso(tf),
        }
        for f in fields:
            item[f] = _clip(f, forecasts[f][i])
        points.append(item)

    return {
        "generated_at": _utc_iso(time.time()),
        "steps_min": step_min,
        "horizon_min": horizon_min,
        "last_observation": {
            "ts": float(getattr(last_row, "ts", t0)),
            "iso": getattr(last_row, "iso", _utc_iso(t0)),
            "node_id": getattr(last_row, "node_id", None),
        },
        "points": points,
    }


# ---------- public API ----------

def make_nowcast(
    node_id: str,
    horizon_min: int = 60,
    step_min: int = 5,
    fields: Optional[List[str]] = None,
    max_rows: int = 240,
) -> Dict[str, Any]:
    """
    Generate a short-term forecast for the given node.
    - horizon_min: how far ahead (minutes)
    - step_min: spacing between points (minutes)
    """
    if fields is None:
        fields = ["temp_c", "humidity", "lux", "water_mm"]

    rows = _latest_series(node_id=node_id, max_rows=max_rows, fields=fields)
    return _build_nowcast(rows, horizon_min=horizon_min, step_min=step_min, fields=fields)
