"""
ChargeFlow AI — Model Training
================================
Trains LightGBM (or sklearn GradientBoosting if LightGBM is missing) to predict
sessions started per station per hour, and compares it with two simple
baselines on the same time-ordered folds:

- seasonal profile: mean demand for the same station, weekday and hour in the
  training fold
- lag 24h: demand at the same hour the day before

Saves a model bundle (model + everything serving needs) and metrics to ml/models/.
"""

import json
import os
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.model_selection import TimeSeriesSplit

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from ml.feature_spec import FEATURE_COLS  # noqa: E402
from ml.generate_features import DATA_DIR, generate_features, station_ids  # noqa: E402

try:
    import lightgbm as lgb
    HAS_LGBM = True
except ImportError:
    HAS_LGBM = False
from sklearn.ensemble import GradientBoostingRegressor  # noqa: E402

SEED = 42
N_SPLITS = 3
MODELS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
BUNDLE_VERSION = 2


def _new_model():
    if HAS_LGBM:
        return lgb.LGBMRegressor(
            n_estimators=200, max_depth=6, learning_rate=0.05, num_leaves=31,
            min_child_samples=10, random_state=SEED, verbose=-1,
        )
    return GradientBoostingRegressor(n_estimators=200, max_depth=6, learning_rate=0.05, random_state=SEED)


def _scores(y_true, y_pred) -> dict:
    return {
        "mae": float(mean_absolute_error(y_true, y_pred)),
        "rmse": float(np.sqrt(mean_squared_error(y_true, y_pred))),
    }


def seasonal_profile(df: pd.DataFrame) -> pd.Series:
    """Mean demand per (station_id, day_of_week, hour)."""
    return df.groupby(["station_id", "day_of_week", "hour"])["demand"].mean()


def _profile_predict(profile: pd.Series, train: pd.DataFrame, rows: pd.DataFrame) -> np.ndarray:
    keys = pd.MultiIndex.from_frame(rows[["station_id", "day_of_week", "hour"]])
    pred = profile.reindex(keys).to_numpy()
    # Weekday/hour slots unseen in training fall back to the station-hour mean
    fallback = train.groupby(["station_id", "hour"])["demand"].mean()
    fb = fallback.reindex(pd.MultiIndex.from_frame(rows[["station_id", "hour"]])).to_numpy()
    return np.where(np.isnan(pred), fb, pred)


def train():
    df = generate_features()
    df = df.sort_values(["timestamp", "station_id"], kind="stable").reset_index(drop=True)
    print(f"Training data: {len(df)} rows")

    # Split on whole hours so one hour's stations never straddle train and validation
    hours = np.array(sorted(df["timestamp"].unique()))
    fold_scores = {"model": [], "seasonal_profile": [], "lag_24h": []}
    for train_h, val_h in TimeSeriesSplit(n_splits=N_SPLITS).split(hours):
        tr = df[df["timestamp"].isin(hours[train_h])]
        va = df[df["timestamp"].isin(hours[val_h])]
        model = _new_model()
        model.fit(tr[FEATURE_COLS].to_numpy(), tr["demand"].to_numpy())
        y = va["demand"].to_numpy()
        fold_scores["model"].append(_scores(y, model.predict(va[FEATURE_COLS].to_numpy())))
        fold_scores["seasonal_profile"].append(_scores(y, _profile_predict(seasonal_profile(tr), tr, va)))
        fold_scores["lag_24h"].append(_scores(y, va["demand_lag_24h"].to_numpy()))

    cv = {
        name: {k: round(float(np.mean([f[k] for f in folds])), 4) for k in ("mae", "rmse")}
        for name, folds in fold_scores.items()
    }

    final_model = _new_model()
    final_model.fit(df[FEATURE_COLS].to_numpy(), df["demand"].to_numpy())

    # Everything serving needs, so predict.py builds inputs exactly as training did
    sessions = pd.read_csv(os.path.join(DATA_DIR, "charging_sessions.csv"))
    profile = seasonal_profile(df)
    bundle = {
        "bundle_version": BUNDLE_VERSION,
        "model": final_model,
        "feature_cols": FEATURE_COLS,
        "station_map": {sid: i for i, sid in enumerate(station_ids())},
        # station -> {(day_of_week, hour): mean sessions started}
        "profile": {
            sid: {(int(d), int(h)): float(v) for (s, d, h), v in profile.items() if s == sid}
            for sid in station_ids()
        },
        # Mean charging time per session, for expected concurrent sessions (Little's law)
        "mean_session_hours": (sessions.groupby("station_id")["charging_duration_min"].mean() / 60).round(4).to_dict(),
    }

    os.makedirs(MODELS_DIR, exist_ok=True)
    model_path = os.path.join(MODELS_DIR, "demand_model.pkl")
    joblib.dump(bundle, model_path)

    importances = sorted(zip(FEATURE_COLS, final_model.feature_importances_), key=lambda x: x[1], reverse=True)
    metrics = {
        "model_type": "LightGBM" if HAS_LGBM else "GradientBoosting",
        "target": "sessions started per station per hour",
        "n_features": len(FEATURE_COLS),
        "feature_names": FEATURE_COLS,
        "cv_folds": N_SPLITS,
        "mae": cv["model"]["mae"],
        "rmse": cv["model"]["rmse"],
        "baselines": {"seasonal_profile": cv["seasonal_profile"], "lag_24h": cv["lag_24h"]},
        "beats_seasonal_baseline": cv["model"]["mae"] < cv["seasonal_profile"]["mae"],
        "training_samples": int(len(df)),
        "mean_demand": round(float(df["demand"].mean()), 2),
        "std_demand": round(float(df["demand"].std()), 2),
        "feature_importances": {name: round(float(imp), 4) for name, imp in importances},
    }
    metrics_path = os.path.join(MODELS_DIR, "metrics.json")
    with open(metrics_path, "w") as f:
        json.dump(metrics, f, indent=2)

    print(f"\n{'=' * 56}")
    print(f"{'Method':<22} {'CV MAE':>10} {'CV RMSE':>10}")
    print(f"{metrics['model_type']:<22} {cv['model']['mae']:>10.4f} {cv['model']['rmse']:>10.4f}")
    print(f"{'Seasonal profile':<22} {cv['seasonal_profile']['mae']:>10.4f} {cv['seasonal_profile']['rmse']:>10.4f}")
    print(f"{'Lag 24h (naive)':<22} {cv['lag_24h']['mae']:>10.4f} {cv['lag_24h']['rmse']:>10.4f}")
    print(f"{'=' * 56}")
    print(f"Mean demand: {metrics['mean_demand']} +/- {metrics['std_demand']} sessions/hour")
    print(f"\nModel bundle saved: {model_path}\nMetrics saved: {metrics_path}")
    return final_model, metrics


if __name__ == "__main__":
    train()
