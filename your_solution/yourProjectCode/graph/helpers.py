"""Shared deterministic helpers, step cache, and plan assembly for the LangGraph workflow."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from tools import calculate_budget, load_world, search_activities

DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_ROUNDS = 3
STEP_CACHE_DIR = Path(__file__).resolve().parents[1] / ".step_cache"


def dow_str(iso_date: str) -> str:
    return DOW[dt.date.fromisoformat(iso_date).weekday()]


def tmin(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def fmt_min(total_min: int) -> str:
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def dates_with_dow(start_iso: str, end_iso: str) -> list[dict[str, str]]:
    start = dt.date.fromisoformat(start_iso)
    end = dt.date.fromisoformat(end_iso)
    out = []
    cur = start
    while cur <= end:
        out.append({"date": cur.isoformat(), "dow": DOW[cur.weekday()]})
        cur += dt.timedelta(days=1)
    return out


def cache_get(key: str) -> dict[str, Any] | None:
    path = STEP_CACHE_DIR / f"{key}.json"
    if path.exists():
        print(f"  [cache] hit: {key} (0 tokens)", flush=True)
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def cache_put(key: str, data: dict[str, Any]) -> None:
    STEP_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = STEP_CACHE_DIR / f"{key}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def append_trace(
    trace: list[dict[str, Any]],
    agent: str,
    action: str,
    summary: str,
    round_num: int,
) -> list[dict[str, Any]]:
    new_trace = list(trace)
    new_trace.append(
        {
            "step": len(new_trace) + 1,
            "agent": agent,
            "action": action,
            "summary": summary,
            "round": min(round_num, MAX_ROUNDS),
        }
    )
    return new_trace


def compute_timing_windows(destination: str, transport: list[dict[str, Any]]) -> dict[str, str]:
    """Compute exact earliest arrival start & latest departure end across all travelers."""
    world = load_world()
    dinfo = world.rules["destinations"][destination]
    transfer = dinfo["transfer_min"]
    flight_buf = world.rules["timing"]["flight_checkin_buffer_min"]
    bus_buf = world.rules["timing"]["bus_buffer_min"]

    earliest_starts: list[int] = []
    latest_ends: list[int] = []
    for leg in transport:
        t_item = world.transport_by_id.get(leg.get("transport_id", ""))
        if not t_item:
            continue
        if t_item["direction"] == "outbound":
            earliest_starts.append(tmin(t_item["arrive"]) + transfer)
        else:
            buf = flight_buf if t_item["mode"] == "flight" else bus_buf
            latest_ends.append(tmin(t_item["depart"]) - buf - transfer)

    return {
        "earliest_start_on_arrival": fmt_min(max(earliest_starts)) if earliest_starts else "09:00",
        "latest_end_on_departure": fmt_min(min(latest_ends)) if latest_ends else "17:00",
    }


def compact_activities_for(
    dest: str,
    dows: list[str],
    travelers: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Deduplicate search_activities results across trip days into a single compact list."""
    by_id: dict[str, dict[str, Any]] = {}
    for day_key in dict.fromkeys(dows):
        for act in search_activities(dest, day_key)["options"]:
            aid = act["id"]
            if aid not in by_id:
                exclude: list[str] = []
                for t in travelers or []:
                    if t.get("max_steps") is not None and act["steps"] > t["max_steps"]:
                        exclude.append(t["id"])
                    elif t.get("dietary") == "vegetarian" and act["category"] == "food" and not act.get("vegetarian_ok"):
                        exclude.append(t["id"])
                entry: dict[str, Any] = {
                    "id": aid,
                    "name": act["name"],
                    "cat": act["category"],
                    "price": act["price_pp"],
                    "dur": act["duration_min"],
                    "steps": act["steps"],
                    "veg": act["vegetarian_ok"],
                    "hours": {},
                }
                if exclude:
                    entry["exclude_travelers"] = exclude
                by_id[aid] = entry
            by_id[aid]["hours"][day_key] = f"{act['open']}-{act['close']}"
    return list(by_id.values())


def required_docs_for(destination: str, traveler_ids: list[str]) -> list[dict[str, Any]]:
    world = load_world()
    dinfo = world.rules["destinations"][destination]
    return [{"doc_id": doc_id, "traveler_ids": list(traveler_ids)} for doc_id in dinfo.get("documents", [])]


def order_destinations(eligible: list[str], scenario: dict[str, Any]) -> list[str]:
    """Prefer abroad destination when group budget supports it; otherwise lower-cost destination."""
    priority = ["LON", "ATH", "ETH"] if scenario.get("group_budget_ils", 0) >= 24000 else ["ETH", "ATH", "LON"]
    ordered = [d for d in priority if d in eligible]
    for d in eligible:
        if d not in ordered:
            ordered.append(d)
    return ordered


def build_itinerary_payload(
    scenario: dict[str, Any],
    dest: str,
    travelers: list[dict[str, Any]],
    group_budget_ils: float,
    traveler_ids: list[str],
    transport: list[dict[str, Any]],
    lodging: list[dict[str, Any]],
    docs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a compact, pre-fetched itinerary payload shared by main flow & alternatives."""
    base_calc = calculate_budget(
        destination=dest,
        start_date=scenario["trip"]["start_date"],
        end_date=scenario["trip"]["end_date"],
        travelers=travelers,
        group_budget_ils=group_budget_ils,
        traveler_ids=traveler_ids,
        transport=transport,
        lodging=lodging,
        days=[],
        documents=docs,
    )
    rem_personal = {}
    for t in travelers:
        cap = t.get("personal_budget_ils")
        if cap is not None:
            spent = base_calc.get("per_traveler", {}).get(t["id"], 0)
            rem_personal[t["id"]] = max(0, round(cap - spent))

    dates_dow = dates_with_dow(scenario["trip"]["start_date"], scenario["trip"]["end_date"])
    return {
        "scenario_id": scenario["scenario_id"],
        "destination": dest,
        "trip": {
            "start_date": scenario["trip"]["start_date"],
            "end_date": scenario["trip"]["end_date"],
            "dates_with_dow": dates_dow,
        },
        "timing_windows": compute_timing_windows(dest, transport),
        "remaining_budget_for_activities_ils": max(0, base_calc.get("remaining_group_budget_ils", 0)),
        "remaining_personal_budget_ils": rem_personal,
        "travelers": travelers,
        "available_activities": compact_activities_for(dest, [d["dow"] for d in dates_dow], travelers),
    }


def assemble_plan(
    scenario: dict[str, Any],
    dest: str,
    traveler_ids: list[str],
    transport: list[dict[str, Any]],
    lodging: list[dict[str, Any]],
    days: list[dict[str, Any]],
    documents: list[dict[str, Any]],
    tradeoffs: list[dict[str, Any]],
) -> dict[str, Any]:
    calc = calculate_budget(
        destination=dest,
        start_date=scenario["trip"]["start_date"],
        end_date=scenario["trip"]["end_date"],
        travelers=scenario["travelers"],
        group_budget_ils=scenario["group_budget_ils"],
        traveler_ids=traveler_ids,
        transport=transport,
        lodging=lodging,
        days=days,
        documents=documents,
    )
    return {
        "scenario_id": scenario["scenario_id"],
        "status": "feasible",
        "destination": dest,
        "traveler_ids": traveler_ids,
        "transport": transport,
        "lodging": lodging,
        "days": days,
        "documents": documents,
        "budget": {
            "total": calc["total"],
            "by_category": calc["by_category"],
        },
        "tradeoffs": tradeoffs,
    }
