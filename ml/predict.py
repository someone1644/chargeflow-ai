"""
ChargeFlow AI — Demand Prediction Pipeline
============================================
Loads the model bundle written by ml/train.py and forecasts, for a station
and a point in (simulation) time, how many charging sessions will start in
that hour.

Serving inputs are built with the same feature_spec functions as training:
- calendar features from the target time
- lag / trailing-mean features from demand in the preceding hours. The
  simulation has no live feed of past arrivals, so those preceding hours are
  filled with the station's typical demand for that weekday and hour (the
  seasonal profile saved in the bundle), which is in the training range.

Live queue and charger occupancy are not model inputs; the station scorer
already weighs them separately.

From predicted arrivals, expected concurrent sessions follow from Little's
law (arrivals per hour x mean session hours), which gives the predicted
charger utilisation and congestion risk.
"""

import json
import os
import sys
from datetime import datetime, timedelta

import joblib
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from ml.feature_spec import FEATURE_COLS, calendar_features, history_features  # noqa: E402

MODELS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
HORIZONS_MIN = (60, 120)  # the model is hourly, so nothing shorter than an hour

_bundle = None
_metrics = None


def _load_bundle() -> dict:
    global _bundle, _metrics
    if _bundle is not None:
        return _bundle

    model_path = os.path.join(MODELS_DIR, "demand_model.pkl")
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Model not found at {model_path}. Run `python ml/train.py` first.")

    bundle = joblib.load(model_path)
    if not isinstance(bundle, dict) or bundle.get("feature_cols") != FEATURE_COLS:
        raise RuntimeError(
            "The saved model was trained with a different feature set. Run `python ml/train.py` again."
        )
    _bundle = bundle

    metrics_path = os.path.join(MODELS_DIR, "metrics.json")
    if os.path.exists(metrics_path):
        with open(metrics_path) as f:
            _metrics = json.load(f)
    return _bundle


def _typical_demand(bundle: dict, station_id: str, when: datetime) -> float:
    return bundle["profile"][station_id].get((when.weekday(), when.hour), 0.0)


def build_features(station_id: str, at: datetime, bundle: dict | None = None) -> dict:
    """Model inputs for sessions starting at `station_id` in the hour containing `at`."""
    bundle = bundle or _load_bundle()
    if station_id not in bundle["station_map"]:
        raise ValueError(f"Station {station_id} was not in the training data")
    target = at.replace(minute=0, second=0, microsecond=0)
    feats = {
        **calendar_features(target.hour, target.weekday()),
        **history_features(lambda k: _typical_demand(bundle, station_id, target - timedelta(hours=k))),
        "station_num": bundle["station_map"][station_id],
    }
    return feats


def predict_demand(station: dict, at: datetime | None = None) -> dict:
    """Forecast for one station at time `at` (defaults to the wall clock)."""
    bundle = _load_bundle()
    at = at or datetime.now()
    sid = station["station_id"]
    feats = build_features(sid, at, bundle)
    x = np.array([[feats[c] for c in FEATURE_COLS]])
    arrivals = max(0.0, float(bundle["model"].predict(x)[0]))

    session_hours = bundle["mean_session_hours"].get(sid, 0.5)
    expected_concurrent = arrivals * session_hours
    predicted_utilisation = min(1.0, expected_concurrent / max(station["total_chargers"], 1))
    congestion_risk = min(1.0, max(0.0, (predicted_utilisation - 0.5) / 0.5))
    current_util = station["current_load_kw"] / max(station["grid_limit_kw"], 1)

    return {
        "station_id": sid,
        "forecast_time": at.replace(minute=0, second=0, microsecond=0).isoformat(),
        "hour": feats["hour"],
        "day_of_week": feats["day_of_week"],
        "predicted_demand": round(arrivals, 2),          # sessions starting in the hour
        "expected_concurrent_sessions": round(expected_concurrent, 2),
        "predicted_utilisation": round(predicted_utilisation, 3),  # of chargers
        "congestion_risk": round(congestion_risk, 3),
        "current_utilisation": round(current_util, 3),   # of grid limit, from live state
    }


def predict_multi_horizon(station: dict, at: datetime | None = None) -> dict:
    """Forecasts 60 and 120 minutes after `at`; date and weekday roll over correctly."""
    at = at or datetime.now()
    return {
        "station_id": station["station_id"],
        "base_time": at.isoformat(),
        "horizons": {
            f"{m}min": predict_demand(station, at + timedelta(minutes=m)) for m in HORIZONS_MIN
        },
    }


def predict_all_stations(stations: list[dict], at: datetime | None = None) -> dict[str, dict]:
    """Forecast every station at the same time. Returns a dict keyed by station_id."""
    at = at or datetime.now()
    results = {}
    for s in stations:
        try:
            results[s["station_id"]] = predict_demand(s, at)
        except Exception as e:
            # No utilisation / risk keys: the scorer then treats future load as neutral
            # instead of reading a failed forecast as "no demand"
            results[s["station_id"]] = {"station_id": s["station_id"], "error": str(e)}
    return results


def get_model_metrics() -> dict | None:
    """Return saved model metrics (requires the model bundle to exist)."""
    _load_bundle()
    return _metrics
