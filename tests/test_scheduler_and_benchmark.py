"""
Regression tests for the scheduler, the shared benchmark metrics and scenario resets.

Run from the project root:  python -m unittest discover -s tests -v
(pytest also collects these.) They need PuLP but not numpy / LightGBM:
the forecasting model is stubbed out so the tests run anywhere.
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)
sys.modules.setdefault("ml.predict", None)  # no forecasts: keeps tests independent of numpy

from backend.app.core import optimizer
from backend.app.core.optimizer import schedule_charging
from backend.app.core.pricing import WAIT_PER_QUEUE_POSITION_MIN
from simulation.benchmark import run_full_benchmark
from simulation.simulator import SimulationState
from simulation.strategies import compute_metrics, run_baseline


def _station(**kw):
    base = {
        "station_id": "S1", "name": "Test", "latitude": 13.0, "longitude": 80.0,
        "grid_limit_kw": 1000.0, "current_load_kw": 0.0, "max_power_kw": 240.0,
        "total_chargers": 4, "available_chargers": 4, "queue_length": 0,
        "price_per_kwh": 16.0,
    }
    base.update(kw)
    return base


def _ev(eid, soc=20, target=80, rate=60):
    return {"ev_id": eid, "current_soc": soc, "target_soc": target,
            "max_charge_rate_kw": rate, "latitude": 13.0, "longitude": 80.0}


def _schedule(evs, station):
    return schedule_charging(evs, [station], [{"ev_id": e["ev_id"], "station_id": station["station_id"]} for e in evs])


class SchedulerTests(unittest.TestCase):
    def test_single_ev_with_headroom_charges(self):
        r = _schedule([_ev("E1")], _station())
        s = r["schedules"][0]
        self.assertEqual(s["status"], "charging")
        self.assertEqual(s["charging_power_kw"], 60.0)  # min(EV rate, 240/4 per charger)
        self.assertEqual(r["feasibility_issues"], [])

    def test_free_chargers_limit_active_evs(self):
        r = _schedule([_ev(f"E{i}") for i in range(5)], _station(available_chargers=2))
        self.assertEqual(r["active_evs"], 2)
        self.assertEqual(r["delayed_evs"], 3)

    def test_grid_headroom_respected(self):
        st = _station(grid_limit_kw=500.0, current_load_kw=400.0)
        r = _schedule([_ev(f"E{i}") for i in range(4)], st)
        total = sum(s["charging_power_kw"] for s in r["schedules"])
        self.assertLessEqual(total, 100.0 + 1e-6)
        self.assertEqual(r["active_evs"], 4)  # 4 x 25 kW fits; serving beats faster charging

    def test_no_headroom_queues_everyone_with_positions(self):
        st = _station(grid_limit_kw=500.0, current_load_kw=500.0, queue_length=3)
        r = _schedule([_ev("A", soc=40), _ev("B", soc=10)], st)
        by_id = {s["ev_id"]: s for s in r["schedules"]}
        self.assertEqual(r["active_evs"], 0)
        # Lower battery goes first in the queue
        self.assertEqual(by_id["B"]["queue_position"], 4)
        self.assertEqual(by_id["A"]["queue_position"], 5)
        self.assertEqual(by_id["B"]["delay_min"], 4 * WAIT_PER_QUEUE_POSITION_MIN)

    def test_most_urgent_served_when_short(self):
        r = _schedule([_ev("High", soc=60), _ev("Low", soc=5)], _station(available_chargers=1))
        by_id = {s["ev_id"]: s for s in r["schedules"]}
        self.assertEqual(by_id["Low"]["status"], "charging")
        self.assertEqual(by_id["High"]["status"], "queued")

    def test_target_below_current_is_not_needed(self):
        r = _schedule([_ev("X", soc=90, target=20)], _station())
        s = r["schedules"][0]
        self.assertEqual(s["status"], "not_needed")
        self.assertEqual(s["energy_needed_kwh"], 0.0)

    def test_unknown_station_reported(self):
        r = schedule_charging([_ev("X")], [_station()], [{"ev_id": "X", "station_id": "NOPE"}])
        self.assertEqual(r["schedules"], [])
        self.assertTrue(any("NOPE" in i for i in r["feasibility_issues"]))

    def test_greedy_fallback_matches_milp(self):
        evs = [_ev(f"E{i}", soc=10 + i) for i in range(6)]
        st = _station(grid_limit_kw=300.0, current_load_kw=150.0, available_chargers=3)
        milp = _schedule(evs, st)
        saved = optimizer.pulp
        optimizer.pulp = None
        try:
            greedy = _schedule(evs, st)
        finally:
            optimizer.pulp = saved
        self.assertEqual(milp["active_evs"], greedy["active_evs"])
        self.assertEqual(
            {s["ev_id"] for s in milp["schedules"] if s["is_active"]},
            {s["ev_id"] for s in greedy["schedules"] if s["is_active"]},
        )


class BenchmarkTests(unittest.TestCase):
    def test_both_strategies_use_same_metric_keys(self):
        r = run_full_benchmark("peak", use_predictions=False, verbose=False)
        self.assertEqual(set(r["baseline"]) , set(r["optimised"]))

    def test_peak_chargeflow_actually_charges_evs(self):
        r = run_full_benchmark("peak", use_predictions=False, verbose=False)
        o = r["optimised"]
        self.assertGreater(o["evs_charging_now"], 0)
        self.assertEqual(o["evs_charging_now"] + o["evs_queued"], 12)
        self.assertEqual(o["grid_overload_events"], 0)

    def test_baseline_queued_evs_draw_no_power(self):
        st = [_station(available_chargers=1, grid_limit_kw=100.0)]
        outcomes, final = run_baseline(st, [_ev("A"), _ev("B"), _ev("C")])
        self.assertEqual(final[0]["current_load_kw"], 60.0)  # only the one charging EV
        self.assertEqual(final[0]["queue_length"], 2)
        m = compute_metrics("x", outcomes, final)
        self.assertEqual(m["avg_wait_min"], round((1 + 2) * WAIT_PER_QUEUE_POSITION_MIN / 3, 1))


class ScenarioTests(unittest.TestCase):
    def test_peak_after_grid_constraint_restores_limits(self):
        s = SimulationState()
        s.inject_grid_constraint()
        self.assertEqual(s.get_station("ST01")["grid_limit_kw"], 400.0)
        s.inject_peak_demand()
        self.assertEqual(s.get_station("ST01")["grid_limit_kw"], 500.0)
        self.assertEqual(s.get_station("ST03")["grid_limit_kw"], 350.0)

    def test_peak_is_repeatable(self):
        a = SimulationState(); a.inject_peak_demand()
        b = SimulationState(); b.inject_peak_demand(); b.inject_peak_demand()
        self.assertEqual(a.stations, b.stations)
        self.assertEqual(a.pending_evs, b.pending_evs)
        self.assertEqual(a.baseline_metrics, b.baseline_metrics)

    def test_grid_constraint_alert_uses_derated_limit(self):
        s = SimulationState()
        s.inject_grid_constraint()
        st01_alert = next(a for a in s.congestion_alerts if "ST01" in a and "%" in a)
        self.assertIn("119%", st01_alert)  # 475 kW / 400 kW, not the old 95%

    def test_optimise_twice_does_not_double_apply(self):
        from backend.app.api import stations as stations_api
        from backend.app.api.simulation import simulate_optimize, simulate_peak

        stations_api._state = None
        simulate_peak()
        first = simulate_optimize()
        loads = [st["current_load_kw"] for st in first["stations"]]
        second = simulate_optimize()
        self.assertIsNone(second["optimised_metrics"])
        self.assertEqual(loads, [st["current_load_kw"] for st in stations_api.get_state().stations])
        stations_api._state = None


if __name__ == "__main__":
    unittest.main()
