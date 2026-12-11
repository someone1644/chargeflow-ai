"""
ChargeFlow AI — Grid-Aware Charging Scheduler (PuLP MILP)
==========================================================
For each station, decides which of its assigned EVs start charging now and
at what power, without exceeding the station's grid headroom or its free chargers.

Objective (per station):
    minimise  sum_i defer_penalty_i * (1 - active_i)  -  sum_i power_i

defer_penalty_i (>= 1000) is far larger than any single EV's power (<= 150 kW),
so the solver first starts as many EVs as the grid and free chargers allow,
then spends spare headroom on faster charging. Lower battery means a higher
penalty, so the most urgent EVs are served first when capacity is short.
EVs that cannot start now are queued at the station.

The energy each EV needs is fixed, so its cost (energy * price) does not depend
on the power chosen; cost is reported, not minimised.
"""

from backend.app.core.pricing import WAIT_PER_QUEUE_POSITION_MIN

try:
    import pulp
except ImportError:
    pulp = None

BATTERY_KWH = 60.0          # Assumed usable battery capacity for every EV
MIN_POWER_KW = 10.0         # Smallest useful charging power for an active EV
BASE_DEFER_PENALTY = 1000.0  # Must exceed the largest per-EV power so serving always wins


def energy_needed_kwh(ev: dict) -> float:
    return max(0.0, (ev["target_soc"] - ev["current_soc"]) / 100.0 * BATTERY_KWH)


def per_charger_limit_kw(station: dict) -> float:
    return station["max_power_kw"] / max(station["total_chargers"], 1)


def _defer_penalty(ev: dict) -> float:
    # Lower state of charge -> more urgent -> costlier to defer
    return BASE_DEFER_PENALTY + (100 - ev["current_soc"])


def schedule_charging(
    evs: list[dict],
    stations: list[dict],
    allocations: list[dict],
) -> dict:
    """
    Given EV assignments to stations, decide which EVs charge now and at what power.

    Each allocation dict must have: ev_id, station_id
    Each ev dict must have: ev_id, current_soc, target_soc, max_charge_rate_kw
    Each station dict must have: station_id, grid_limit_kw, current_load_kw,
        max_power_kw, total_chargers, available_chargers, queue_length

    Each returned schedule has a status: "charging", "queued" or "not_needed"
    (already at or above target). Queued EVs get a queue position and delay.
    """
    st_map = {s["station_id"]: s for s in stations}
    ev_map = {e["ev_id"]: e for e in evs}

    station_evs: dict[str, list[dict]] = {}
    feasibility_issues: list[str] = []
    for a in allocations:
        ev = ev_map.get(a["ev_id"])
        if ev is None:
            feasibility_issues.append(f"Unknown EV {a['ev_id']} in allocations")
            continue
        if a["station_id"] not in st_map:
            feasibility_issues.append(f"Unknown station {a['station_id']} for {a['ev_id']}")
            continue
        station_evs.setdefault(a["station_id"], []).append(ev)

    schedules: list[dict] = []
    solver_used = "pulp" if pulp is not None else "greedy"
    if pulp is None:
        feasibility_issues.append("PuLP not available — using greedy fallback")

    for sid, station_ev_list in station_evs.items():
        station = st_map[sid]
        needing = [ev for ev in station_ev_list if energy_needed_kwh(ev) > 0]
        for ev in station_ev_list:
            if energy_needed_kwh(ev) <= 0:
                schedules.append(_entry(ev, station, power=0.0, status="not_needed"))

        if not needing:
            continue

        decisions = None
        if pulp is not None:
            decisions, issue = _solve_station_milp(station, needing)
            if issue:
                feasibility_issues.append(issue)
        if decisions is None:
            decisions = _greedy_station(station, needing)

        schedules.extend(_build_station_schedules(station, needing, decisions))

    active = [s for s in schedules if s["status"] == "charging"]
    queued = [s for s in schedules if s["status"] == "queued"]
    n = len(schedules) or 1
    return {
        "schedules": schedules,
        "total_evs_scheduled": len(schedules),
        "active_evs": len(active),
        "delayed_evs": len(queued),
        "avg_delay_min": round(sum(s["delay_min"] for s in schedules) / n, 1),
        "total_cost_rs": round(sum(s["estimated_cost_rs"] for s in active), 1),
        "feasibility_issues": feasibility_issues,
        "solver": solver_used,
    }


def _caps(station: dict, evs: list[dict]) -> dict[str, float]:
    per_charger = per_charger_limit_kw(station)
    return {ev["ev_id"]: min(ev["max_charge_rate_kw"], per_charger) for ev in evs}


def _solve_station_milp(station: dict, evs: list[dict]) -> tuple[dict | None, str | None]:
    """Returns ({ev_id: power_kw}, issue). power 0 means queued."""
    sid = station["station_id"]
    headroom = max(0.0, station["grid_limit_kw"] - station["current_load_kw"])
    free_chargers = max(0, station["available_chargers"])
    caps = _caps(station, evs)

    prob = pulp.LpProblem(f"ChargeSchedule_{sid}", pulp.LpMinimize)
    power = {}
    active = {}
    for i, ev in enumerate(evs):
        eid = ev["ev_id"]
        power[eid] = pulp.LpVariable(f"power_{i}", lowBound=0, upBound=caps[eid])
        active[eid] = pulp.LpVariable(f"active_{i}", cat="Binary")

    prob += (
        pulp.lpSum(_defer_penalty(ev) * (1 - active[ev["ev_id"]]) for ev in evs)
        - pulp.lpSum(power.values())
    )
    prob += pulp.lpSum(power.values()) <= headroom, "grid_headroom"
    prob += pulp.lpSum(active.values()) <= free_chargers, "free_chargers"
    for i, ev in enumerate(evs):
        eid = ev["ev_id"]
        prob += power[eid] <= caps[eid] * active[eid], f"link_max_{i}"
        prob += power[eid] >= MIN_POWER_KW * active[eid], f"link_min_{i}"

    try:
        prob.solve(pulp.PULP_CBC_CMD(msg=0, timeLimit=5))
    except Exception as e:  # solver binary missing or crashed
        return None, f"Solver error at {sid}: {e} — used greedy fallback"

    if prob.status != pulp.constants.LpStatusOptimal:
        return None, (
            f"Station {sid}: solver status {pulp.LpStatus[prob.status]} — used greedy fallback"
        )

    decisions = {}
    for ev in evs:
        eid = ev["ev_id"]
        is_active = (pulp.value(active[eid]) or 0) > 0.5
        decisions[eid] = round(pulp.value(power[eid]) or 0.0, 1) if is_active else 0.0
    return decisions, None


def _greedy_station(station: dict, evs: list[dict]) -> dict[str, float]:
    """Same rules as the MILP, solved greedily: most urgent first, full cap while headroom lasts."""
    headroom = max(0.0, station["grid_limit_kw"] - station["current_load_kw"])
    free = max(0, station["available_chargers"])
    caps = _caps(station, evs)
    decisions = {}
    for ev in sorted(evs, key=_defer_penalty, reverse=True):
        eid = ev["ev_id"]
        p = min(caps[eid], headroom)
        if free > 0 and p >= MIN_POWER_KW:
            decisions[eid] = round(p, 1)
            headroom -= p
            free -= 1
        else:
            decisions[eid] = 0.0
    return decisions


def _build_station_schedules(station: dict, evs: list[dict], decisions: dict[str, float]) -> list[dict]:
    out = []
    queued = [ev for ev in evs if decisions[ev["ev_id"]] <= 0]
    queued.sort(key=_defer_penalty, reverse=True)  # most urgent at the front of the queue
    position = {ev["ev_id"]: station["queue_length"] + k for k, ev in enumerate(queued, start=1)}
    for ev in evs:
        p = decisions[ev["ev_id"]]
        if p > 0:
            out.append(_entry(ev, station, power=p, status="charging"))
        else:
            out.append(_entry(ev, station, power=0.0, status="queued",
                              queue_position=position[ev["ev_id"]]))
    return out


def _entry(ev: dict, station: dict, power: float, status: str, queue_position: int | None = None) -> dict:
    energy = energy_needed_kwh(ev)
    price = station.get("price_per_kwh", 16.0)
    duration = energy / power * 60 if power > 0 else 0.0
    delay = queue_position * WAIT_PER_QUEUE_POSITION_MIN if queue_position else 0
    return {
        "ev_id": ev["ev_id"],
        "station_id": station["station_id"],
        "status": status,
        "is_active": status == "charging",
        "charging_power_kw": round(power, 1),
        "energy_needed_kwh": round(energy, 1),
        "charging_duration_min": round(duration, 1),
        "queue_position": queue_position,
        "delay_min": delay,
        "estimated_cost_rs": round(energy * price, 1),
        "feasible": status != "queued",
    }
