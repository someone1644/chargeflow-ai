"""
Allocation API — POST /allocate
"""

import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, PROJECT_ROOT)

from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from backend.app.core.scoring import rank_stations
from backend.app.core.pricing import calculate_all_prices
from backend.app.core.optimizer import energy_needed_kwh, per_charger_limit_kw

router = APIRouter()

CITY_SPEED_KMH = 25.0  # assumed average driving speed to a station


def parse_deadline(value: str | None, now: datetime) -> datetime | None:
    """'HH:MM' means the next time the clock shows that, from `now`; ISO datetimes are taken as given."""
    if not value:
        return None
    try:
        if len(value) <= 5 and ":" in value:
            h, m = (int(x) for x in value.split(":"))
            t = now.replace(hour=h, minute=m, second=0, microsecond=0)
            return t if t > now else t + timedelta(days=1)
        return datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Invalid deadline {value!r}: use HH:MM or an ISO datetime")


def station_timing(ev: dict, station: dict, distance_km: float, wait_min: float, now: datetime) -> dict:
    """When the EV would be charged to target at this station: drive + queue + charge."""
    travel = distance_km / CITY_SPEED_KMH * 60
    power = min(ev["max_charge_rate_kw"], per_charger_limit_kw(station))
    charge = energy_needed_kwh(ev) / power * 60
    ready = now + timedelta(minutes=travel + wait_min + charge)
    return {
        "travel_min": round(travel, 1),
        "wait_min": round(wait_min, 1),
        "charge_min": round(charge, 1),
        "charge_power_kw": round(power, 1),
        "ready_at": ready.isoformat(timespec="minutes"),
    }


class AllocateRequest(BaseModel):
    ev_id: str = "DRIVER01"
    current_soc: int = Field(25, ge=0, le=100)
    target_soc: int = Field(90, ge=0, le=100)
    max_charge_rate_kw: int = Field(60, gt=0, le=400)
    latitude: float = Field(13.060, ge=-90, le=90)
    longitude: float = Field(80.260, ge=-180, le=180)
    # Departure time, "HH:MM" (next occurrence after the simulation clock) or ISO datetime
    deadline: str | None = None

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

    now = state.sim_time
    deadline = parse_deadline(req.deadline, now)
    st_map = {s["station_id"]: s for s in state.stations}
    for r in rankings:
        r["pricing"] = price_map.get(r["station_id"], {})
        r["timing"] = station_timing(
            ev, st_map[r["station_id"]], r["distance_km"], r["pricing"].get("estimated_wait_min", 0), now
        )
        if deadline:
            ready = datetime.fromisoformat(r["timing"]["ready_at"])
            r["timing"]["meets_deadline"] = ready <= deadline
            r["timing"]["slack_min"] = round((deadline - ready).total_seconds() / 60, 1)

    deadline_note = None
    if deadline:
        if any(r["timing"]["meets_deadline"] for r in rankings):
            # Stations that get the EV charged in time come first; the score orders each group
            rankings.sort(key=lambda r: not r["timing"]["meets_deadline"])
        else:
            # Nobody makes it: the least-late station is the most useful answer
            rankings.sort(key=lambda r: r["timing"]["ready_at"])
            deadline_note = "No station can charge you to target by your departure time; showing the earliest finish first."
        for i, r in enumerate(rankings):
            r["rank"] = i + 1
            r["recommended"] = i == 0

    recommended = rankings[0] if rankings else None
    alternatives = rankings[1:] if len(rankings) > 1 else []

    return {
        "ev_id": req.ev_id,
        "recommended": recommended,
        "alternatives": alternatives,
        "total_stations_evaluated": len(rankings),
        "sim_time": now.isoformat(timespec="minutes"),
        "deadline": deadline.isoformat(timespec="minutes") if deadline else None,
        "deadline_note": deadline_note,
    }
