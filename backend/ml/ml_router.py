# backend/ml/ml_router.py
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(tags=["ml"])

@router.get("/nowcast")
def get_nowcast(
    node_id: str = Query(..., description="e.g., 'tx-01'"),
    horizon_min: int = Query(60, ge=5, le=240),
    step_min: int = Query(5, ge=1, le=60),
    history_hours: int = Query(6, ge=1, le=48),
):
    try:
        from backend.ml.nowcast import make_nowcast
        res = make_nowcast(node_id=node_id, horizon_min=horizon_min, step_min=step_min, history_hours=history_hours)
        if not res.get("ok"):
            # Prefer 404 for “no data” so it’s obvious in the client
            raise HTTPException(status_code=404, detail=res.get("reason", "failed"))
        return res
    except HTTPException:
        raise
    except Exception as e:
        # During dev this helps you see the exact error in the client
        raise HTTPException(status_code=500, detail=f"ml/nowcast error: {type(e).__name__}: {e}")

@router.get("/alerts")
def get_alerts(node_id: str = Query(..., description="e.g., 'tx-01'")):
    try:
        from backend.ml.alerts import evaluate_alerts
        res = evaluate_alerts(node_id)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("reason", "failed"))
        return res
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"ml/alerts error: {type(e).__name__}: {e}")
