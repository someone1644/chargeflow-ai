"""
Tests for forecast features, train/serve consistency and simulation-time forecasts.

Skipped when numpy / pandas cannot be imported. The prediction tests also need a
trained model bundle: run `python ml/train.py` first.
"""

import os
import sys
import unittest
from datetime import datetime

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

try:
    import numpy.random  # noqa: F401  (fails on machines where the OS blocks numpy's DLLs)
    import joblib  # noqa: F401
    import pandas as pd
    import sklearn.ensemble  # noqa: F401
    HAVE_PANDAS = True
except Exception:  # ImportError, or a DLL blocked by the OS
    HAVE_PANDAS = False

MODEL_PATH = os.path.join(PROJECT_ROOT, "ml", "models", "demand_model.pkl")


@unittest.skipUnless(HAVE_PANDAS, "numpy/pandas/sklearn not importable")
class FeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ml.generate_features import generate_features
        cls.df = generate_features(save=False)
        cls.demand = {(r.station_id, r.timestamp): r.demand for r in cls.df.itertuples()}

    def test_grid_is_complete(self):
        per_station = self.df.groupby("station_id").size()
        self.assertEqual(per_station.nunique(), 1)  # same number of hours for every station
        hours = self.df.groupby("station_id")["timestamp"].apply(lambda t: t.diff().dropna().unique())
        for diffs in hours:
            self.assertEqual(list(diffs), [pd.Timedelta(hours=1)])
        self.assertGreater((self.df["demand"] == 0).sum(), 0)  # zero-demand hours are kept

    def test_lags_are_true_time_lags(self):
        for r in self.df.sample(300, random_state=0).itertuples():
            for lag, col in ((1, "demand_lag_1h"), (24, "demand_lag_24h")):
                key = (r.station_id, r.timestamp - pd.Timedelta(hours=lag))
                if key in self.demand:
                    self.assertEqual(getattr(r, col), self.demand[key])

    def test_serving_feature_code_matches_training(self):
        """feature_spec (used at serving) reproduces generate_features for real history."""
        from ml.feature_spec import FEATURE_COLS, calendar_features, history_features
        from ml.generate_features import generate_features

        # The full grid, including warm-up hours, to look history up in
        sessions = pd.read_csv(os.path.join(PROJECT_ROOT, "data", "charging_sessions.csv"), parse_dates=["timestamp"])
        from ml.generate_features import hourly_demand_grid, station_ids
        grid = hourly_demand_grid(sessions, station_ids())
        full = {(r.station_id, r.timestamp): r.demand for r in grid.itertuples()}

        for r in self.df.sample(200, random_state=1).itertuples():
            ts = r.timestamp
            feats = {
                **calendar_features(ts.hour, ts.weekday()),
                **history_features(lambda k: full[(r.station_id, ts - pd.Timedelta(hours=k))]),
                "station_num": r.station_num,
            }
            for col in FEATURE_COLS:
                self.assertAlmostEqual(feats[col], getattr(r, col), places=9, msg=col)


@unittest.skipUnless(HAVE_PANDAS and os.path.exists(MODEL_PATH), "needs numpy/pandas and a trained model")
class PredictionTests(unittest.TestCase):
    def setUp(self):
        from simulation.simulator import SimulationState
        self.state = SimulationState()

    def test_forecast_uses_given_time(self):
        from ml.predict import predict_all_stations
        self.state.inject_peak_demand()
        preds = predict_all_stations(self.state.stations, self.state.sim_time)
        for p in preds.values():
            self.assertNotIn("error", p)
            self.assertEqual(p["hour"], 17)
            self.assertEqual(p["day_of_week"], self.state.sim_time.weekday())
            self.assertGreaterEqual(p["predicted_demand"], 0)
            self.assertLessEqual(p["predicted_utilisation"], 1.0)
            self.assertTrue(0.0 <= p["congestion_risk"] <= 1.0)

    def test_horizons_roll_over_midnight_and_weekday(self):
        from ml.predict import predict_multi_horizon
        sunday_late = datetime(2026, 8, 23, 23, 30)  # a Sunday
        m = predict_multi_horizon(self.state.stations[0], sunday_late)["horizons"]
        self.assertEqual((m["60min"]["hour"], m["60min"]["day_of_week"]), (0, 0))
        self.assertEqual((m["120min"]["hour"], m["120min"]["day_of_week"]), (1, 0))

    def test_horizon_inputs_differ_from_base_hour(self):
        """Lags move with the horizon instead of reusing the current hour's inputs."""
        from ml.predict import build_features
        at = datetime(2026, 8, 19, 17, 0)
        f0 = build_features("ST01", at)
        f2 = build_features("ST01", datetime(2026, 8, 19, 19, 0))
        self.assertNotEqual(f0["demand_lag_1h"], f2["demand_lag_1h"])

    def test_unknown_station_reports_error_not_zero_demand(self):
        from ml.predict import predict_all_stations
        bogus = dict(self.state.stations[0], station_id="ST99")
        p = predict_all_stations([bogus], self.state.sim_time)["ST99"]
        self.assertIn("error", p)
        self.assertNotIn("predicted_utilisation", p)


if __name__ == "__main__":
    unittest.main()
