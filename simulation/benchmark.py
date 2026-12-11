"""
ChargeFlow AI — End-to-End Benchmark Runner
============================================
Runs a scenario through the Uncoordinated Baseline and ChargeFlow AI on the
same station snapshot and EV burst, and scores both with the same function
(simulation.strategies.compute_metrics), so the comparison is like for like.

Usage: python simulation/benchmark.py [peak|grid_constraint]
"""

import os
import sys

# Add project root to path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from simulation.simulator import SimulationState
from simulation.strategies import compare, compute_metrics, run_chargeflow


def run_full_benchmark(scenario: str = "peak", use_predictions: bool = True, verbose: bool = True) -> dict:
    state = SimulationState()
    if scenario == "grid_constraint":
        state.inject_grid_constraint()
    else:
        state.inject_peak_demand()
    baseline = state.baseline_metrics

    if use_predictions:
        try:
            from ml.predict import predict_all_stations
            state.predictions = predict_all_stations(state.stations, state.sim_time)
        except Exception as e:
            if verbose:
                print(f"Prediction notice (running without forecasts): {e}")

    _, schedule_res, outcomes, final = run_chargeflow(state.stations, state.pending_evs, state.predictions)
    optimised = compute_metrics("ChargeFlow AI", outcomes, final)
    improvements = compare(baseline, optimised)

    if verbose:
        _print_table(scenario, baseline, optimised, improvements, schedule_res)

    return {"baseline": baseline, "optimised": optimised, "improvements": improvements}


def _fmt_pct(v):
    return "n/a" if v is None else f"{-v:+.1f}%"


def _print_table(scenario, b, o, imp, sched):
    rows = [
        ("EVs charging now / queued", f"{b['evs_charging_now']} / {b['evs_queued']}",
         f"{o['evs_charging_now']} / {o['evs_queued']}", ""),
        ("Average waiting time", f"{b['avg_wait_min']} min", f"{o['avg_wait_min']} min",
         _fmt_pct(imp["wait_reduction_pct"])),
        ("Longest wait", f"{b['max_wait_min']} min", f"{o['max_wait_min']} min", ""),
        ("Average travel distance", f"{b['avg_distance_km']} km", f"{o['avg_distance_km']} km", ""),
        ("Average station queue", f"{b['avg_queue_length']} EVs", f"{o['avg_queue_length']} EVs",
         _fmt_pct(imp["queue_reduction_pct"])),
        ("Peak grid utilisation", f"{b['peak_grid_utilisation']}%", f"{o['peak_grid_utilisation']}%",
         _fmt_pct(imp["peak_load_reduction_pct"])),
        ("Stations over grid limit", str(b["grid_overload_events"]), str(o["grid_overload_events"]),
         f"{-imp['overload_reduction']:+d}"),
        ("Station load imbalance", f"{b['load_imbalance']}%", f"{o['load_imbalance']}%",
         _fmt_pct(imp["imbalance_reduction_pct"])),
    ]
    width = 92
    print("\n" + "=" * width)
    print(f"  CHARGEFLOW AI - BENCHMARK ({scenario}, solver: {sched['solver']})")
    print("=" * width)
    print(f"{'Metric':<28} | {'Uncoordinated Baseline':<22} | {'ChargeFlow AI':<16} | Change")
    print("-" * width)
    for label, bv, ov, ch in rows:
        print(f"{label:<28} | {bv:<22} | {ov:<16} | {ch}")
    print("=" * width + "\n")


if __name__ == "__main__":
    run_full_benchmark(sys.argv[1] if len(sys.argv) > 1 else "peak")
