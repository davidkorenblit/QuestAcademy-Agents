"""Deterministic schedule sanitizer enforcing clock math, buffers, steps, dietary, and non-overlap."""

from __future__ import annotations

import datetime as dt
from typing import Any

from tools import load_world

from .helpers import DOW, fmt_min, tmin


def sanitize_days(
    days: list[dict[str, Any]],
    scenario: dict[str, Any],
    dest: str,
    transport: list[dict[str, Any]],
    traveler_ids: list[str],
) -> list[dict[str, Any]]:
    """Deterministically enforce clock arithmetic, buffers, steps, dietary, and non-overlap on LLM schedule."""
    world = load_world()
    dinfo = world.rules["destinations"][dest]
    start = dt.date.fromisoformat(scenario["trip"]["start_date"])
    end = dt.date.fromisoformat(scenario["trip"]["end_date"])
    tmap = {t["id"]: t for t in scenario["travelers"]}
    valid_tids = set(traveler_ids)

    arrive: dict[str, int] = {}
    depart: dict[str, int] = {}
    flight_buf = world.rules["timing"]["flight_checkin_buffer_min"]
    bus_buf = world.rules["timing"]["bus_buffer_min"]
    for leg in transport:
        t_item = world.transport_by_id.get(leg.get("transport_id", ""))
        if not t_item:
            continue
        for tid in leg.get("traveler_ids", []):
            if t_item["direction"] == "outbound":
                arrive[tid] = tmin(t_item["arrive"]) + dinfo["transfer_min"]
            else:
                buf = flight_buf if t_item["mode"] == "flight" else bus_buf
                depart[tid] = tmin(t_item["depart"]) - buf - dinfo["transfer_min"]

    sanitized_days: list[dict[str, Any]] = []
    for day in days:
        try:
            d_obj = dt.date.fromisoformat(day["date"])
        except Exception:
            continue
        if not (start <= d_obj <= end):
            continue
        day_key = DOW[d_obj.weekday()]
        busy: dict[str, list[tuple[int, int]]] = {}
        clean_items: list[dict[str, Any]] = []

        for item in day.get("items", []):
            act = world.activities_by_id.get(item.get("activity_id", ""))
            if not act or act["city"] != dest or day_key not in act["days"]:
                continue
            override = act.get("hours_override", {}).get(day_key)
            open_s, close_s = (override[0], override[1]) if override else (act["open"], act["close"])
            open_m, close_m = tmin(open_s), tmin(close_s)
            dur = act["duration_min"]

            try:
                s_m, e_m = tmin(item["start"]), tmin(item["end"])
            except Exception:
                continue

            # Clamp within opening hours & enforce minimum duration
            s_m = max(s_m, open_m)
            if e_m - s_m < dur:
                e_m = s_m + dur
            if e_m > close_m:
                e_m = close_m
                s_m = e_m - dur
            if s_m < open_m or e_m > close_m or e_m - s_m < dur:
                continue

            ok_tids: list[str] = []
            for tid in item.get("traveler_ids", []):
                if tid not in valid_tids or tid not in tmap:
                    continue
                trav = tmap[tid]
                if trav.get("max_steps") is not None and act["steps"] > trav["max_steps"]:
                    continue
                if trav.get("dietary") == "vegetarian" and act["category"] == "food" and not act.get("vegetarian_ok"):
                    continue
                if d_obj == start and tid in arrive and s_m < arrive[tid]:
                    continue
                if d_obj == end and tid in depart and e_m > depart[tid]:
                    continue
                if any(s_m < be and bs < e_m for (bs, be) in busy.get(tid, [])):
                    continue
                ok_tids.append(tid)

            if not ok_tids:
                continue
            for tid in ok_tids:
                busy.setdefault(tid, []).append((s_m, e_m))
            clean_items.append(
                {
                    "activity_id": act["id"],
                    "start": fmt_min(s_m),
                    "end": fmt_min(e_m),
                    "traveler_ids": ok_tids,
                }
            )

        sanitized_days.append({"date": day["date"], "items": clean_items})
    return sanitized_days
