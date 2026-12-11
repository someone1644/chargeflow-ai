"""
Forecasting API — POST /forecast
"""

import os
import sys
from datetime import datetime, timedelta

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


class ForecastRequest(BaseModel):
    station_id: str | None = None
    # Optional overrides; otherwise the simulation clock is used
    hour: int | None = Field(None, ge=0, le=23)
    day_of_week: int | None = Field(None, ge=0, le=6)


def _target_time(base: datetime, hour: int | None, dow: int | None) -> datetime:
    """The first time at or after `base` matching the requested hour / weekday."""
    t = base.replace(minute=0, second=0, microsecond=0)
    if hour is None and dow is None:
        return t
    for _ in range(24 * 7):
        if (hour is None or t.hour == hour) and (dow is None or t.weekday() == dow):
            return t
        t += timedelta(hours=1)
    return t


@router.post("/forecast")
def forecast(req: ForecastRequest):
    from backend.app.api.stations import get_state

    state = get_state()

    try:
        from ml.predict import get_model_metrics, predict_all_stations, predict_demand, predict_multi_horizon
        model_metrics = get_model_metrics()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Model not available: {e}")

    at = _target_time(state.sim_time, req.hour, req.day_of_week)

    if req.station_id:
        station = state.get_station(req.station_id)
        if not station:
            raise HTTPException(status_code=404, detail=f"Station {req.station_id} not found")
        return {
            "sim_time": state.sim_time.isoformat(),
            "prediction": predict_demand(station, at),
            "multi_horizon": predict_multi_horizon(station, at),
            "model_metrics": model_metrics,
        }

    # Forecast for all stations. Read-only: the shared simulation predictions are
    # refreshed by the scenario endpoints, not by a query.
    return {
        "sim_time": state.sim_time.isoformat(),
        "predictions": predict_all_stations(state.stations, at),
        "model_metrics": model_metrics,
    }
