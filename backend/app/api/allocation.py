"""
Allocation API — POST /allocate
"""

import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator

from backend.app.core.scoring import rank_stations
from backend.app.core.pricing import calculate_all_prices

router = APIRouter()


class AllocateRequest(BaseModel):
    ev_id: str = "DRIVER01"
    current_soc: int = Field(25, ge=0, le=100)
    target_soc: int = Field(90, ge=0, le=100)
    max_charge_rate_kw: int = Field(60, gt=0, le=400)
    latitude: float = Field(13.060, ge=-90, le=90)
    longitude: float = Field(80.260, ge=-180, le=180)
    deadline: str | None = None  # accepted for the UI; not used in scoring yet

    @model_validator(mode="after")
    def _target_above_current(self):
        if self.target_soc <= self.current_soc:
            raise ValueError("target_soc must be greater than current_soc")
        return self


@router.post("/allocate")
def allocate(req: AllocateRequest):
    from backend.app.api.stations import get_state

    state = get_state()

    ev = {
        "ev_id": req.ev_id,
        "current_soc": req.current_soc,
        "target_soc": req.target_soc,
        "max_charge_rate_kw": req.max_charge_rate_kw,
        "latitude": req.latitude,
        "longitude": req.longitude,
        "deadline": req.deadline,
    }

    # Score and rank all stations
    rankings = rank_stations(state.stations, ev, state.predictions)

    # Attach pricing
    prices = calculate_all_prices(state.stations, state.predictions)
    price_map = {p["station_id"]: p for p in prices}

    for r in rankings:
        r["pricing"] = price_map.get(r["station_id"], {})

    recommended = rankings[0] if rankings else None
    alternatives = rankings[1:] if len(rankings) > 1 else []

    return {
        "ev_id": req.ev_id,
        "recommended": recommended,
        "alternatives": alternatives,
        "total_stations_evaluated": len(rankings),
    }
