"""
Simulation API — POST /simulate/peak, POST /simulate/reset, POST /simulate/optimize,
                  GET /simulation/state, GET /metrics
"""

import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import APIRouter

from backend.app.core.pricing import calculate_all_prices
from simulation.strategies import compare, compute_metrics, run_chargeflow

router = APIRouter()


def _refresh_predictions(state) -> None:
    """Forecast every station at the simulation clock; leave them empty if the model is unavailable."""
    try:
        from ml.predict import predict_all_stations
        state.predictions = predict_all_stations(state.stations, state.sim_time)
    except Exception:
        state.predictions = {}


@router.post("/simulate/peak")
def simulate_peak():
    from backend.app.api.stations import get_state

    state = get_state()
    state.inject_peak_demand()

    _refresh_predictions(state)

    prices = calculate_all_prices(state.stations, state.predictions)

    return {
        "message": "Peak demand injected. 12 EVs burst near Central Chennai (ST01).",
        "scenario": state.scenario,
        "sim_time": state.sim_time.isoformat(),
        "pending_evs": len(state.pending_evs),
        "congestion_alerts": state.congestion_alerts,
        "baseline_metrics": state.baseline_metrics,
        "stations": state.stations,
        "prices": prices,
        "predictions": state.predictions,
    }


@router.post("/simulate/grid-constraint")
def simulate_grid_constraint():
    from backend.app.api.stations import get_state

    state = get_state()
    state.inject_grid_constraint()

    _refresh_predictions(state)

    prices = calculate_all_prices(state.stations, state.predictions)

    return {
        "message": "Grid constraint active. Transformer limits reduced at ST01 and ST03.",
        "scenario": state.scenario,
        "sim_time": state.sim_time.isoformat(),
        "pending_evs": len(state.pending_evs),
        "congestion_alerts": state.congestion_alerts,
        "baseline_metrics": state.baseline_metrics,
        "stations": state.stations,
        "prices": prices,
        "predictions": state.predictions,
    }


@router.post("/simulate/optimize")
def simulate_optimize():
    from backend.app.api.stations import get_state

    state = get_state()

    if not state.pending_evs:
        return {
            "message": "No pending EVs to optimise. Run a peak or grid-constraint simulation first.",
            "optimised_metrics": None,
        }

    # Allocate with scoring, schedule with the grid-aware MILP, apply the result.
    # The baseline was scored by the same compute_metrics(), so the numbers compare.
    allocations, schedule_result, outcomes, final_stations = run_chargeflow(
        state.stations, state.pending_evs, state.predictions
    )
    n = len(state.pending_evs)
    optimised_metrics = compute_metrics("ChargeFlow AI", outcomes, final_stations)
    optimised_metrics["schedule_summary"] = {
        "active_evs": schedule_result["active_evs"],
        "delayed_evs": schedule_result["delayed_evs"],
        "avg_delay_min": schedule_result["avg_delay_min"],
        "total_cost_rs": schedule_result["total_cost_rs"],
        "solver": schedule_result["solver"],
    }
    if schedule_result["feasibility_issues"]:
        optimised_metrics["feasibility_issues"] = schedule_result["feasibility_issues"]

    state.stations = final_stations
    state.optimised_metrics = optimised_metrics
    state.allocated_evs = allocations
    state.pending_evs = []  # handled; a second optimise must not apply them again
    state.is_optimised = True

    comparison = compare(state.baseline_metrics, optimised_metrics) if state.baseline_metrics else None

    # Prices after optimisation
    prices = calculate_all_prices(state.stations, state.predictions)

    return {
        "message": f"ChargeFlow AI optimised {n} EVs across {len(state.stations)} stations.",
        "allocations": allocations,
        "schedule": schedule_result,
        "optimised_metrics": optimised_metrics,
        "baseline_metrics": state.baseline_metrics,
        "comparison": comparison,
        "stations": state.stations,
        "prices": prices,
        "congestion_alerts": state.congestion_alerts,
    }


@router.post("/simulate/reset")
def simulate_reset():
    from backend.app.api.stations import get_state

    state = get_state()
    state.reset()
    _refresh_predictions(state)

    return {
        "message": "Simulation reset to normal state.",
        "scenario": state.scenario,
        "stations": state.stations,
    }


@router.get("/simulation/state")
def simulation_state():
    from backend.app.api.stations import get_state

    state = get_state()

    prices = calculate_all_prices(state.stations, state.predictions)

    return {
        **state.to_dict(),
        "prices": prices,
    }


@router.get("/metrics")
def metrics():
    from backend.app.api.stations import get_state

    state = get_state()

    # KPI calculations from live state
    total_chargers = sum(s["total_chargers"] for s in state.stations)
    active_chargers = total_chargers - sum(s["available_chargers"] for s in state.stations)
    total_queue = sum(s["queue_length"] for s in state.stations)

    # Calculate live average wait time across all stations using exact station queue estimates
    prices = calculate_all_prices(state.stations, state.predictions)
    avg_wait = sum(p["estimated_wait_min"] for p in prices) / max(len(prices), 1)

    station_utils = [s["current_load_kw"] / s["grid_limit_kw"] for s in state.stations]
    avg_grid_load = sum(station_utils) / max(len(station_utils), 1) * 100
    congested = sum(1 for u in station_utils if u > 0.8)

    kpis = {
        "active_evs": total_queue + active_chargers,
        "charging_evs": active_chargers,
        "avg_wait_min": round(avg_wait, 1),
        "avg_grid_load_pct": round(avg_grid_load, 1),
        "congested_stations": congested,
        "total_stations": len(state.stations),
        "total_chargers": total_chargers,
        "available_chargers": sum(s["available_chargers"] for s in state.stations),
        "total_queue": total_queue,
    }

    # Model metrics
    model_metrics = None
    try:
        from ml.predict import get_model_metrics
        model_metrics = get_model_metrics()
    except Exception:
        pass

    return {
        "kpis": kpis,
        "scenario": state.scenario,
        "is_peak": state.is_peak,
        "is_optimised": state.is_optimised,
        "baseline_metrics": state.baseline_metrics,
        "optimised_metrics": state.optimised_metrics,
        "model_metrics": model_metrics,
    }
