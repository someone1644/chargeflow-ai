"""
ChargeFlow AI — Forecast Feature Specification
===============================================
Single source of truth for the model's inputs, shared by feature generation,
training and serving so the three can never drift apart.

Target: number of charging sessions that START at a station in a given hour.

Every feature is known before that hour begins: calendar values, and demand
in earlier hours (lags and trailing means). Per-session averages of the
current hour are deliberately not used — they are only known afterwards.
"""

import math
from typing import Callable

FEATURE_COLS = [
    "hour", "day_of_week", "is_weekend", "station_num",
    "rolling_demand_3h", "rolling_demand_6h", "rolling_demand_12h",
    "demand_lag_1h", "demand_lag_24h",
    "is_morning_peak", "is_evening_peak",
    "hour_sin", "hour_cos", "dow_sin", "dow_cos",
]

ROLLING_WINDOWS_H = (3, 6, 12)
LAGS_H = (1, 24)
WARMUP_H = max(max(ROLLING_WINDOWS_H), max(LAGS_H))  # history needed before a row is usable


def calendar_features(hour: int, dow: int) -> dict:
    return {
        "hour": hour,
        "day_of_week": dow,
        "is_weekend": 1 if dow >= 5 else 0,
        "is_morning_peak": 1 if 8 <= hour <= 10 else 0,
        "is_evening_peak": 1 if 17 <= hour <= 20 else 0,
        "hour_sin": math.sin(2 * math.pi * hour / 24),
        "hour_cos": math.cos(2 * math.pi * hour / 24),
        "dow_sin": math.sin(2 * math.pi * dow / 7),
        "dow_cos": math.cos(2 * math.pi * dow / 7),
    }


def history_features(demand_hours_ago: Callable[[int], float]) -> dict:
    """demand_hours_ago(k) -> sessions started in the hour k hours before the target hour (k >= 1)."""
    feats = {}
    for w in ROLLING_WINDOWS_H:
        feats[f"rolling_demand_{w}h"] = sum(demand_hours_ago(k) for k in range(1, w + 1)) / w
    for lag in LAGS_H:
        feats[f"demand_lag_{lag}h"] = demand_hours_ago(lag)
    return feats
