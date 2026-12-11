"""
ChargeFlow AI — Strategies and Shared Benchmark Metrics
========================================================
Both strategies are run on the same station snapshot and EV burst, follow the
same physical rules, and are scored by the same compute_metrics():

- An EV that starts charging occupies one free charger and draws power.
- An EV that cannot start joins its station's queue; it draws no power.
- A queued EV waits WAIT_PER_QUEUE_POSITION_MIN for each place up to its own.

They differ only in decisions:
- Uncoordinated baseline: go to the nearest station; start at full power
  if a charger is free, ignoring the grid limit; otherwise queue.
- ChargeFlow AI: rank stations with the multi-factor score, then let the
  grid-aware scheduler decide who starts now and at what power.
"""

import copy

from backend.app.core.optimizer import per_charger_limit_kw, schedule_charging
from backend.app.core.pricing import WAIT_PER_QUEUE_POSITION_MIN
from backend.app.core.scoring import haversine_km, rank_stations


def _start_charging(station: dict, power_kw: float) -> None:
    station["current_load_kw"] = round(station["current_load_kw"] + power_kw, 1)
    station["available_chargers"] -= 1


def _join_queue(station: dict) -> int:
    station["queue_length"] += 1
    return station["queue_length"]


def run_baseline(stations: list[dict], evs: list[dict]) -> tuple[list[dict], list[dict]]:
    """Nearest station, first come first served. Returns (outcomes, final_stations)."""
    final = copy.deepcopy(stations)
    outcomes = []
    for ev in evs:
        dists = [
            (haversine_km(ev["latitude"], ev["longitude"], s["latitude"], s["longitude"]), s)
            for s in final
        ]
        dist, station = min(dists, key=lambda x: x[0])

        if station["available_chargers"] > 0:
            power = min(ev["max_charge_rate_kw"], per_charger_limit_kw(station))
            _start_charging(station, power)
            outcome = {"status": "charging", "power_kw": power, "queue_position": None, "wait_min": 0}
        else:
            pos = _join_queue(station)
            outcome = {"status": "queued", "power_kw": 0.0, "queue_position": pos,
                       "wait_min": pos * WAIT_PER_QUEUE_POSITION_MIN}

        outcomes.append({"ev_id": ev["ev_id"], "station_id": station["station_id"],
                         "distance_km": round(dist, 2), **outcome})
    return outcomes, final


def run_chargeflow(
    stations: list[dict], evs: list[dict], predictions: dict | None = None
) -> tuple[list[dict], dict, list[dict], list[dict]]:
    """Score-based assignment + grid-aware scheduling.

    Returns (allocations, schedule_result, outcomes, final_stations).
    """
    # Step 1: assign EVs one by one, updating a working copy so later EVs see earlier choices
    working = copy.deepcopy(stations)
    working_by_id = {s["station_id"]: s for s in working}
    allocations = []
    for ev in evs:
        best = rank_stations(working, ev, predictions)[0]
        allocations.append({
            "ev_id": ev["ev_id"],
            "station_id": best["station_id"],
            "score": best["final_score"],
            "scores": best["scores"],
            "distance_km": best["distance_km"],
        })
        ws = working_by_id[best["station_id"]]
        if ws["available_chargers"] > 0:
            _start_charging(ws, min(ev["max_charge_rate_kw"], per_charger_limit_kw(ws)))
        else:
            _join_queue(ws)

    # Step 2: decide power / queueing per station against the real snapshot
    schedule_result = schedule_charging(evs, stations, allocations)

    # Step 3: apply the schedule
    final = copy.deepcopy(stations)
    final_by_id = {s["station_id"]: s for s in final}
    distance = {a["ev_id"]: a["distance_km"] for a in allocations}
    outcomes = []
    for sched in schedule_result["schedules"]:
        st = final_by_id[sched["station_id"]]
        if sched["status"] == "charging":
            _start_charging(st, sched["charging_power_kw"])
        elif sched["status"] == "queued":
            _join_queue(st)
        outcomes.append({
            "ev_id": sched["ev_id"],
            "station_id": sched["station_id"],
            "distance_km": distance.get(sched["ev_id"]),
            "status": sched["status"],
            "power_kw": sched["charging_power_kw"],
            "queue_position": sched["queue_position"],
            "wait_min": sched["delay_min"],
        })
    return allocations, schedule_result, outcomes, final


def compute_metrics(strategy: str, outcomes: list[dict], final_stations: list[dict]) -> dict:
    """One scoring function for every strategy."""
    n = len(outcomes)
    utils = [s["current_load_kw"] / s["grid_limit_kw"] for s in final_stations]
    return {
        "strategy": strategy,
        "total_evs": n,
        "evs_charging_now": sum(1 for o in outcomes if o["status"] == "charging"),
        "evs_queued": sum(1 for o in outcomes if o["status"] == "queued"),
        "avg_wait_min": round(sum(o["wait_min"] for o in outcomes) / n, 1) if n else 0.0,
        "max_wait_min": max((o["wait_min"] for o in outcomes), default=0),
        "avg_distance_km": round(
            sum(o["distance_km"] or 0 for o in outcomes) / n, 2) if n else 0.0,
        "avg_queue_length": round(
            sum(s["queue_length"] for s in final_stations) / len(final_stations), 1),
        "peak_grid_utilisation": round(max(utils) * 100, 1),
        "grid_overload_events": sum(1 for u in utils if u > 1.0),  # stations over their limit
        "load_imbalance": round((max(utils) - min(utils)) * 100, 1),
        "assignments": outcomes,
        "station_states": [
            {
                "station_id": s["station_id"],
                "current_load_kw": round(s["current_load_kw"], 1),
                "grid_limit_kw": s["grid_limit_kw"],
                "utilisation_pct": round(s["current_load_kw"] / s["grid_limit_kw"] * 100, 1),
                "queue_length": s["queue_length"],
                "available_chargers": s["available_chargers"],
            }
            for s in final_stations
        ],
    }


def _pct_reduction(before: float, after: float) -> float | None:
    if before == 0:
        return None  # undefined; avoids fake percentages from a zero baseline
    return round((before - after) / before * 100, 1)


def compare(baseline: dict, optimised: dict) -> dict:
    return {
        "wait_reduction_pct": _pct_reduction(baseline["avg_wait_min"], optimised["avg_wait_min"]),
        "queue_reduction_pct": _pct_reduction(baseline["avg_queue_length"], optimised["avg_queue_length"]),
        "peak_load_reduction_pct": _pct_reduction(
            baseline["peak_grid_utilisation"], optimised["peak_grid_utilisation"]),
        "overload_reduction": baseline["grid_overload_events"] - optimised["grid_overload_events"],
        "imbalance_reduction_pct": _pct_reduction(baseline["load_imbalance"], optimised["load_imbalance"]),
    }
