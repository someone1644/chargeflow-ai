"""
ChargeFlow AI — Feature Engineering for Demand Forecasting
============================================================
Builds one row per station per hour from charging_sessions.csv.

Hours with no sessions are kept as demand 0 (a complete station x hour grid),
so "1 row earlier" always means "1 hour earlier" and lags are true time lags.
The first WARMUP_H hours per station are dropped because their lags are unknown.
"""

import os
import sys

import numpy as np
import pandas as pd

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from ml.feature_spec import FEATURE_COLS, LAGS_H, ROLLING_WINDOWS_H, WARMUP_H  # noqa: E402

DATA_DIR = os.path.join(PROJECT_ROOT, "data")


def station_ids() -> list[str]:
    return sorted(pd.read_csv(os.path.join(DATA_DIR, "stations.csv"))["station_id"])


def hourly_demand_grid(sessions: pd.DataFrame, stations: list[str]) -> pd.DataFrame:
    """Sessions started per station per hour, with zero-session hours filled in."""
    slot = sessions["timestamp"].dt.floor("h")
    counts = sessions.assign(slot=slot).groupby(["station_id", "slot"]).size()
    first = slot.min().normalize()
    last = slot.max().normalize() + pd.Timedelta(hours=23)
    slots = pd.date_range(first, last, freq="h")
    index = pd.MultiIndex.from_product([stations, slots], names=["station_id", "timestamp"])
    return counts.reindex(index, fill_value=0).rename("demand").reset_index()


def generate_features(save: bool = True) -> pd.DataFrame:
    sessions = pd.read_csv(os.path.join(DATA_DIR, "charging_sessions.csv"), parse_dates=["timestamp"])
    stations = station_ids()
    hourly = hourly_demand_grid(sessions, stations)  # sorted by station, then time

    ts = hourly["timestamp"]
    hourly["date"] = ts.dt.date
    hourly["hour"] = ts.dt.hour
    hourly["day_of_week"] = ts.dt.dayofweek
    hourly["is_weekend"] = (hourly["day_of_week"] >= 5).astype(int)
    hourly["station_num"] = hourly["station_id"].map({sid: i for i, sid in enumerate(stations)})

    by_station = hourly.groupby("station_id")["demand"]
    for w in ROLLING_WINDOWS_H:
        hourly[f"rolling_demand_{w}h"] = by_station.transform(lambda x, w=w: x.shift(1).rolling(w).mean())
    for lag in LAGS_H:
        hourly[f"demand_lag_{lag}h"] = by_station.shift(lag)

    hourly["is_morning_peak"] = hourly["hour"].between(8, 10).astype(int)
    hourly["is_evening_peak"] = hourly["hour"].between(17, 20).astype(int)
    hourly["hour_sin"] = np.sin(2 * np.pi * hourly["hour"] / 24)
    hourly["hour_cos"] = np.cos(2 * np.pi * hourly["hour"] / 24)
    hourly["dow_sin"] = np.sin(2 * np.pi * hourly["day_of_week"] / 7)
    hourly["dow_cos"] = np.cos(2 * np.pi * hourly["day_of_week"] / 7)

    # Drop the warm-up hours instead of pretending their history was zero
    start = hourly["timestamp"].min() + pd.Timedelta(hours=WARMUP_H)
    hourly = hourly[hourly["timestamp"] >= start].reset_index(drop=True)
    assert not hourly[FEATURE_COLS].isna().any().any(), "feature generation left gaps"

    if save:
        out_path = os.path.join(DATA_DIR, "features.csv")
        hourly.to_csv(out_path, index=False)
        print(f"  features.csv: {len(hourly)} rows, {len(hourly.columns)} columns")
    return hourly


if __name__ == "__main__":
    print("Generating features…")
    df = generate_features()
    print(df[FEATURE_COLS + ["demand"]].describe())
