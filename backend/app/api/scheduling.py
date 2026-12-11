"""
Scheduling API — POST /schedule
"""

import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from backend.app.core.optimizer import schedule_charging

router = APIRouter()


class ScheduleRequest(BaseModel):
    ev_id: str = "EV001"
    station_id: str = "ST01"
    current_soc: int = Field(25, ge=0, le=100)
    target_soc: int = Field(90, ge=0, le=100)
    max_charge_rate_kw: int = Field(60, gt=0, le=400)

    @model_validator(mode="after")
    def _target_above_current(self):
        if self.target_soc <= self.current_soc:
            raise ValueError("target_soc must be greater than current_soc")
        return self


@router.post("/schedule")
def schedule(req: ScheduleRequest):
    from backend.app.api.stations import get_state

    state = get_state()
    if state.get_station(req.station_id) is None:
        raise HTTPException(status_code=404, detail=f"Station {req.station_id} not found")

    ev = {
        "ev_id": req.ev_id,
        "current_soc": req.current_soc,
        "target_soc": req.target_soc,
        "max_charge_rate_kw": req.max_charge_rate_kw,
    }

    allocation = {
        "ev_id": req.ev_id,
        "station_id": req.station_id,
    }

    result = schedule_charging([ev], state.stations, [allocation])

    return result
