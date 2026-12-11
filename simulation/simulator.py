"""
ChargeFlow AI — Simulation Engine
===================================
Manages simulation state, peak demand injection, and baseline comparison.
All metrics are calculated, never hardcoded.
"""

import csv
import os
import random
from datetime import datetime, timedelta

from backend.app.core.scoring import haversine_km  # noqa: F401  (re-exported for simulation.baseline)
from simulation.strategies import compute_metrics, run_baseline

SEED = 42
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
SCENARIOS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scenarios")

# Simulated clock: forecasts use this, never the wall clock
SIM_NORMAL_TIME = datetime(2026, 8, 19, 8, 0, 0)   # demo day morning (matches ev_requests.csv)
SIM_PEAK_TIME = datetime(2026, 8, 19, 17, 30, 0)    # evening rush
GRID_CONSTRAINT_LIMITS_KW = {"ST01": 400.0, "ST03": 280.0}  # derated from 500 / 350


def _load_stations() -> list[dict]:
    path = os.path.join(DATA_DIR, "stations.csv")
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        rows = []
        for r in reader:
            rows.append({
                "station_id": r["station_id"],
                "name": r["name"],
                "latitude": float(r["latitude"]),
                "longitude": float(r["longitude"]),
                "total_chargers": int(r["total_chargers"]),
                "available_chargers": int(r["available_chargers"]),
                "max_power_kw": float(r["max_power_kw"]),
                "current_load_kw": float(r["current_load_kw"]),
                "grid_limit_kw": float(r["grid_limit_kw"]),
                "queue_length": int(r["queue_length"]),
                "price_per_kwh": float(r["price_per_kwh"]),
            })
        return rows


def _load_ev_requests() -> list[dict]:
    path = os.path.join(DATA_DIR, "ev_requests.csv")
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        return [
            {
                "ev_id": r["ev_id"],
                "current_soc": int(r["current_soc"]),
                "target_soc": int(r["target_soc"]),
                "max_charge_rate_kw": int(r["max_charge_rate_kw"]),
                "arrival_time": r["arrival_time"],
                "deadline": r["deadline"],
                "latitude": float(r["latitude"]),
                "longitude": float(r["longitude"]),
            }
            for r in reader
        ]


class SimulationState:
    """Holds live mutable state for the simulation."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.stations = _load_stations()
        self.ev_requests = _load_ev_requests()
        self.pending_evs: list[dict] = []
        self.allocated_evs: list[dict] = []
        self.baseline_metrics: dict | None = None
        self.optimised_metrics: dict | None = None
        self.scenario = "normal"
        self.sim_time = SIM_NORMAL_TIME
        self.congestion_alerts: list[str] = []
        self.is_peak = False
        self.is_optimised = False
        self.predictions: dict[str, dict] = {}  # station_id -> prediction

    def get_station(self, station_id: str) -> dict | None:
        for s in self.stations:
            if s["station_id"] == station_id:
                return s
        return None

    def inject_peak_demand(self):
        """Simulate a peak demand burst targeting ST01, starting from a fresh station snapshot."""
        self._setup_peak()
        self.scenario = "peak"
        self._finish_scenario()

    def inject_grid_constraint(self):
        """Peak burst plus derated transformers at ST01 and ST03."""
        self._setup_peak()
        self.scenario = "grid_constraint"
        for sid, limit in GRID_CONSTRAINT_LIMITS_KW.items():
            st = self.get_station(sid)
            if st:
                st["grid_limit_kw"] = limit
        self._finish_scenario()
        self.congestion_alerts.append(
            "🔴 Grid constraint active: Transformer limits reduced at ST01 and ST03"
        )

    def _setup_peak(self):
        # Every scenario starts from the CSV snapshot so runs never stack on each other
        self.reset()
        self.is_peak = True
        self.sim_time = SIM_PEAK_TIME
        rng = random.Random(SEED + 1)  # local RNG: same burst every time, global RNG untouched

        # Overload ST01
        st01 = self.get_station("ST01")
        if st01:
            st01["current_load_kw"] = st01["grid_limit_kw"] * 0.95  # Near grid limit
            st01["available_chargers"] = 1
            st01["queue_length"] = 8

        # Moderate load on ST03
        st03 = self.get_station("ST03")
        if st03:
            st03["current_load_kw"] = st03["grid_limit_kw"] * 0.78
            st03["available_chargers"] = 1
            st03["queue_length"] = 5

        # Generate burst EVs — 12 EVs near ST01
        burst_evs = []
        base_time = SIM_PEAK_TIME
        for i in range(12):
            soc = rng.randint(10, 35)
            target = rng.randint(80, 100)
            rate = rng.choice([50, 60, 120, 150])
            arrival = base_time + timedelta(minutes=rng.randint(0, 30))
            deadline = arrival + timedelta(minutes=rng.randint(40, 90))
            # Cluster near ST01 (Central Chennai)
            lat = 13.0827 + rng.uniform(-0.008, 0.008)
            lon = 80.2707 + rng.uniform(-0.008, 0.008)
            burst_evs.append({
                "ev_id": f"BURST{i + 1:03d}",
                "current_soc": soc,
                "target_soc": target,
                "max_charge_rate_kw": rate,
                "arrival_time": arrival.isoformat(),
                "deadline": deadline.isoformat(),
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
            })

        self.pending_evs = burst_evs

    def _finish_scenario(self):
        """Alerts and baseline are computed after every station change, so they match the state."""
        self.congestion_alerts = []
        for s in self.stations:
            util = s["current_load_kw"] / s["grid_limit_kw"]
            if util > 0.85:
                self.congestion_alerts.append(
                    f"⚠ {s['name']} ({s['station_id']}): Load at {util * 100:.0f}% of grid limit — CONGESTION RISK"
                )
            elif util > 0.65:
                self.congestion_alerts.append(
                    f"⚡ {s['name']} ({s['station_id']}): Load at {util * 100:.0f}% — Elevated demand"
                )
        self.baseline_metrics = self._run_baseline(self.pending_evs)

    def _run_baseline(self, evs: list[dict]) -> dict:
        """Uncoordinated baseline: nearest station, first come first served."""
        outcomes, final = run_baseline(self.stations, evs)
        return compute_metrics("Uncoordinated Baseline", outcomes, final)

    def to_dict(self) -> dict:
        """Serialize current state for API response."""
        return {
            "scenario": self.scenario,
            "sim_time": self.sim_time.isoformat(),
            "is_peak": self.is_peak,
            "is_optimised": self.is_optimised,
            "stations": self.stations,
            "pending_evs": len(self.pending_evs),
            "allocated_evs": len(self.allocated_evs),
            "congestion_alerts": self.congestion_alerts,
            "baseline_metrics": self.baseline_metrics,
            "optimised_metrics": self.optimised_metrics,
            "predictions": self.predictions,
        }
