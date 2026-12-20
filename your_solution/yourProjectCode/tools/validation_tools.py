"""Deterministic budget calculation and full plan validation tools (matching validate.py)."""

from __future__ import annotations

import calendar
import datetime as dt
from typing import Any

from pydantic import BaseModel, Field

from .data_loader import TravelWorld, load_world

_DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_RELAX_KEYS = {"budget", "passport", "abroad_only", "everyone_travels"}


def _tmin(time_str: str) -> int:
    hours, minutes = time_str.split(":")
    return int(hours) * 60 + int(minutes)


def _dow(date_val: dt.date) -> str:
    return _DOW[date_val.weekday()]


def _add_months(date_val: dt.date, months: int) -> dt.date:
    year_offset, month_zero = divmod(date_val.month - 1 + months, 12)
    year = date_val.year + year_offset
    month = month_zero + 1
    day = min(date_val.day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day)


def _hours_for(act: dict[str, Any], day_key: str) -> tuple[str, str]:
    override = act.get("hours_override", {}).get(day_key)
    return (override[0], override[1]) if override else (act["open"], act["close"])


class CalculateBudgetInput(BaseModel):
    destination: str = Field(..., description="3-letter destination code: 'ETH', 'ATH', or 'LON'.")
    start_date: str = Field(..., description="Trip start date in YYYY-MM-DD format.")
    end_date: str = Field(..., description="Trip end date in YYYY-MM-DD format.")
    travelers: list[dict[str, Any]] = Field(
        ...,
        description="Traveler objects from scenario (at least 'id', 'name', and optional 'personal_budget_ils').",
    )
    group_budget_ils: float = Field(..., description="Maximum total group budget in ILS.")
    traveler_ids: list[str] | None = Field(
        default=None,
        description="Optional subset of traveling IDs (defaults to all travelers).",
    )
    transport: list[dict[str, Any]] = Field(
        default_factory=list,
        description="List of transport selections: [{transport_id, date, traveler_ids}].",
    )
    lodging: list[dict[str, Any]] = Field(
        default_factory=list,
        description="List of hotel bookings (supports splitting across multiple hotels/rooms): [{hotel_id, check_in, check_out, rooms: [{room_type, traveler_ids}]}].",
    )
    days: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Daily schedule list: [{date, items: [{activity_id, start, end, traveler_ids}]}].",
    )
    documents: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Required entry documents: [{doc_id, traveler_ids}].",
    )


def calculate_budget(
    destination: str,
    start_date: str,
    end_date: str,
    travelers: list[dict[str, Any]],
    group_budget_ils: float,
    traveler_ids: list[str] | None = None,
    transport: list[dict[str, Any]] | None = None,
    lodging: list[dict[str, Any]] | None = None,
    days: list[dict[str, Any]] | None = None,
    documents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute exact total, per-category, and per-traveler costs in ILS from closed world data: transport, multi-hotel/room lodging (splitting room cost among occupants), activities, daily local transport, and entry document fees (e.g. DOC-UK-ETA).

    Use whenever proposing or revising a trip plan to populate budget.total and check group & personal budget caps.
    Do NOT guess or sum prices manually in the LLM.
    """
    world = load_world()
    rules = world.rules
    dest_info = rules["destinations"].get(destination)
    if not dest_info:
        return {"ok": False, "error": f"Unknown destination '{destination}'"}

    start = dt.date.fromisoformat(start_date)
    end = dt.date.fromisoformat(end_date)
    nights = (end - start).days
    if nights < 0:
        return {"ok": False, "error": "end_date must be on or after start_date"}

    tmap = {t["id"]: t for t in travelers}
    ids = [tid for tid in (traveler_ids or list(tmap.keys())) if tid in tmap]

    cost: dict[str, float] = {tid: 0.0 for tid in ids}
    cat: dict[str, float] = {
        "transport": 0.0,
        "lodging": 0.0,
        "activities": 0.0,
        "documents": 0.0,
        "local_transport": 0.0,
    }
    errors: list[str] = []

    # Transport
    for leg in transport or []:
        t_item = world.transport_by_id.get(leg.get("transport_id"))
        if not t_item:
            errors.append(f"Unknown transport_id '{leg.get('transport_id')}'")
            continue
        for tid in leg.get("traveler_ids", []):
            if tid in cost:
                cost[tid] += t_item["price_pp"]
                cat["transport"] += t_item["price_pp"]

    # Lodging (supports multiple hotels & rooms)
    for booking in lodging or []:
        hotel = world.hotels_by_id.get(booking.get("hotel_id"))
        if not hotel:
            errors.append(f"Unknown hotel_id '{booking.get('hotel_id')}'")
            continue
        ci = dt.date.fromisoformat(booking["check_in"])
        co = dt.date.fromisoformat(booking["check_out"])
        stay_nights = (co - ci).days
        if stay_nights <= 0:
            errors.append(f"Invalid lodging dates for {hotel['id']}")
            continue
        for room in booking.get("rooms", []):
            rt = room.get("room_type")
            if rt not in hotel["room_price_per_night"]:
                errors.append(f"Invalid room_type '{rt}' in {hotel['id']}")
                continue
            occupants = room.get("traveler_ids", [])
            room_total = hotel["room_price_per_night"][rt] * stay_nights
            cat["lodging"] += room_total
            for tid in occupants:
                if tid in cost:
                    cost[tid] += room_total / max(len(occupants), 1)

    # Activities
    for day in days or []:
        for item in day.get("items", []):
            act = world.activities_by_id.get(item.get("activity_id"))
            if not act:
                errors.append(f"Unknown activity_id '{item.get('activity_id')}'")
                continue
            for tid in item.get("traveler_ids", []):
                if tid in cost:
                    cost[tid] += act["price_pp"]
                    cat["activities"] += act["price_pp"]

    # Documents (deduplicated per doc_id & traveler, matching validate.py)
    doc_travelers: dict[str, set[str]] = {}
    for doc in documents or []:
        did = doc.get("doc_id")
        if did not in rules["documents"]:
            errors.append(f"Unknown doc_id '{did}'")
            continue
        for tid in doc.get("traveler_ids", []):
            doc_travelers.setdefault(did, set()).add(tid)
    for did, who in doc_travelers.items():
        fee = rules["documents"][did]["fee_pp_ils"]
        for tid in who:
            if tid in cost:
                cost[tid] += fee
                cat["documents"] += fee

    # Local transport (all trip days = nights + 1)
    ndays = nights + 1
    for tid in ids:
        lt_cost = dest_info["local_transport_pp_per_day"] * ndays
        cost[tid] += lt_cost
        cat["local_transport"] += lt_cost

    total = round(sum(cat.values()))
    budget_violations: list[str] = []
    if total > group_budget_ils:
        budget_violations.append(
            f"group_budget: העלות הכוללת ({total} ש\"ח) חורגת מתקציב הקבוצה ({group_budget_ils} ש\"ח) ב-{round(total - group_budget_ils)} ש\"ח"
        )
    for tid in ids:
        cap = tmap[tid].get("personal_budget_ils")
        if cap is not None and cost[tid] > cap:
            budget_violations.append(
                f"personal_budget: העלות האישית של {tmap[tid]['name']} ({round(cost[tid])} ש\"ח) חורגת מהתקרה שלו/ה ({cap} ש\"ח)"
            )

    return {
        "ok": len(errors) == 0,
        "within_budget": len(budget_violations) == 0,
        "total": total,
        "group_budget_ils": group_budget_ils,
        "remaining_group_budget_ils": round(group_budget_ils - total),
        "by_category": {k: round(v) for k, v in cat.items()},
        "per_traveler": {k: round(v) for k, v in cost.items()},
        "budget_violations": budget_violations,
        "errors": errors,
    }


def _validate_single_plan(
    world: TravelWorld,
    scenario: dict[str, Any],
    plan: dict[str, Any],
    relax: set[str],
) -> tuple[list[str], dict[str, Any] | None]:
    """Validate one feasible plan (or alternative with relaxed constraints)."""
    fails: list[str] = []
    rules = world.rules
    trip = scenario["trip"]
    start = dt.date.fromisoformat(trip["start_date"])
    end = dt.date.fromisoformat(trip["end_date"])
    nights = (end - start).days
    all_ids = [t["id"] for t in scenario["travelers"]]
    tmap = {t["id"]: t for t in scenario["travelers"]}

    dest = plan.get("destination")
    if dest not in rules["destinations"] or dest not in scenario.get("destinations_allowed", []):
        fails.append(f'destination: היעד "{dest}" לא קיים או לא מותר בתרחיש')
        return fails, None

    dinfo = rules["destinations"][dest]
    if scenario.get("abroad_only") and not dinfo["abroad"] and "abroad_only" not in relax:
        fails.append('abroad_only: בתרחיש הזה היעד חייב להיות בחו"ל')

    ids = plan.get("traveler_ids") or all_ids
    for tid in ids:
        if tid not in tmap:
            fails.append(f'traveler: מטייל לא מוכר "{tid}"')
    ids = [tid for tid in ids if tid in tmap]
    missing = [tid for tid in all_ids if tid not in ids]
    if missing and "everyone_travels" not in relax:
        fails.append("everyone_travels: לא כל המטיילים נמצאים בתוכנית: " + ", ".join(missing))

    cost = {tid: 0.0 for tid in ids}
    cat = {"transport": 0.0, "lodging": 0.0, "activities": 0.0, "documents": 0.0, "local_transport": 0.0}

    # Passport check
    for tid in ids:
        pr = dinfo.get("passport")
        if pr and "passport" not in relax:
            exp = dt.date.fromisoformat(tmap[tid]["passport_expires"])
            if pr["type"] == "schengen":
                need = _add_months(end, pr["min_validity_months_after_departure"])
                if exp < need:
                    fails.append(
                        f'passport: הדרכון של {tmap[tid]["name"]} תקף עד {exp}, וב{dinfo["name"]} צריך תוקף עד {need} לפחות'
                    )
            elif pr["type"] == "valid_through_stay" and exp < end:
                fails.append(f'passport: הדרכון של {tmap[tid]["name"]} פג לפני סוף הטיול')

    # Documents check
    docs: dict[str, set[str]] = {}
    for doc in plan.get("documents", []):
        did = doc.get("doc_id")
        if did not in rules["documents"]:
            fails.append(f'documents: מסמך לא קיים בחבילה "{did}"')
            continue
        for tid in doc.get("traveler_ids", []):
            docs.setdefault(did, set()).add(tid)
    for need_doc in dinfo["documents"]:
        have = docs.get(need_doc, set())
        lack = [tmap[tid]["name"] for tid in ids if tid not in have]
        if lack:
            fails.append(f'documents: חסר {rules["documents"][need_doc]["name"]} עבור: ' + ", ".join(lack))
    for did, who in docs.items():
        fee = rules["documents"][did]["fee_pp_ils"]
        for tid in who:
            if tid in cost:
                cost[tid] += fee
                cat["documents"] += fee

    # Transport & arrival/departure buffers
    arrive: dict[str, int] = {}
    depart: dict[str, int] = {}
    seen_legs: dict[tuple[str, str], list[str]] = {}
    for leg in plan.get("transport", []):
        t_item = world.transport_by_id.get(leg.get("transport_id"))
        if not t_item:
            fails.append(f'transport: מזהה לא קיים בחבילה "{leg.get("transport_id")}"')
            continue
        if t_item["city"] != dest:
            fails.append(f'transport: {t_item["id"]} שייך ליעד אחר')
            continue
        try:
            leg_date = dt.date.fromisoformat(leg["date"])
        except Exception:
            fails.append(f'transport: תאריך לא תקין ב-{t_item["id"]}')
            continue
        if _dow(leg_date) not in t_item["days"]:
            fails.append(f'transport: {t_item["id"]} לא פועל ביום {rules["days"][_dow(leg_date)]} ({leg_date})')
        want_date = start if t_item["direction"] == "outbound" else end
        if leg_date != want_date:
            fails.append(f'transport: {t_item["id"]} צריך להיות ב-{want_date} ולא ב-{leg_date}')
        for tid in leg.get("traveler_ids", []):
            if tid not in cost:
                continue
            seen_legs.setdefault((tid, t_item["direction"]), []).append(t_item["id"])
            cost[tid] += t_item["price_pp"]
            cat["transport"] += t_item["price_pp"]
            if t_item["direction"] == "outbound":
                arrive[tid] = _tmin(t_item["arrive"]) + dinfo["transfer_min"]
            else:
                buf = (
                    rules["timing"]["flight_checkin_buffer_min"]
                    if t_item["mode"] == "flight"
                    else rules["timing"]["bus_buffer_min"]
                )
                depart[tid] = _tmin(t_item["depart"]) - buf - dinfo["transfer_min"]

    for tid in ids:
        for direction, label in (("outbound", "הלוך"), ("return", "חזור")):
            count = len(seen_legs.get((tid, direction), []))
            if count != 1:
                fails.append(f'transport: ל{tmap[tid]["name"]} יש {count} כרטיסי {label} (צריך בדיוק אחד)')

    # Lodging (multi-hotel & multi-room)
    beds: dict[tuple[str, dt.date], list[str]] = {}
    for booking in plan.get("lodging", []):
        hotel = world.hotels_by_id.get(booking.get("hotel_id"))
        if not hotel:
            fails.append(f'lodging: מלון לא קיים בחבילה "{booking.get("hotel_id")}"')
            continue
        if hotel["city"] != dest:
            fails.append(f'lodging: {hotel["id"]} נמצא ביעד אחר')
            continue
        try:
            ci = dt.date.fromisoformat(booking["check_in"])
            co = dt.date.fromisoformat(booking["check_out"])
        except Exception:
            fails.append(f'lodging: תאריכים לא תקינים ב-{hotel["id"]}')
            continue
        stay_nights = (co - ci).days
        if stay_nights <= 0:
            fails.append(f'lodging: check_out חייב להיות אחרי check_in ב-{hotel["id"]}')
            continue
        for room in booking.get("rooms", []):
            rt = room.get("room_type")
            if rt not in hotel["room_price_per_night"]:
                fails.append(f'lodging: סוג חדר לא קיים ב-{hotel["id"]}: "{rt}"')
                continue
            occ = room.get("traveler_ids", [])
            if len(occ) > rules["room_types"][rt]:
                fails.append(
                    f'lodging: בחדר {rt} ב-{hotel["id"]} יש {len(occ)} אנשים, מותר {rules["room_types"][rt]}'
                )
            room_price = hotel["room_price_per_night"][rt] * stay_nights
            cat["lodging"] += room_price
            for tid in occ:
                if tid not in cost:
                    continue
                cost[tid] += room_price / max(len(occ), 1)
                if tmap[tid]["max_steps"] is not None and hotel["steps"] > tmap[tid]["max_steps"]:
                    fails.append(
                        f'steps: {tmap[tid]["name"]} לא יכולה/יכול לעלות {hotel["steps"]} מדרגות ב-{hotel["id"]} (מקסימום {tmap[tid]["max_steps"]})'
                    )
                for offset in range(stay_nights):
                    beds.setdefault((tid, ci + dt.timedelta(days=offset)), []).append(hotel["id"])

    for tid in ids:
        for offset in range(nights):
            night_date = start + dt.timedelta(days=offset)
            bed_count = len(beds.get((tid, night_date), []))
            if bed_count != 1:
                fails.append(
                    f'lodging: ל{tmap[tid]["name"]} יש {bed_count} מיטות בלילה של {night_date} (צריך בדיוק אחת)'
                )

    # Activities & schedule timing
    busy: dict[tuple[str, dt.date], list[tuple[int, int, str]]] = {}
    for day in plan.get("days", []):
        try:
            day_date = dt.date.fromisoformat(day["date"])
        except Exception:
            fails.append("days: תאריך לא תקין")
            continue
        if not (start <= day_date <= end):
            fails.append(f"days: {day_date} מחוץ לטיול")
        day_key = _dow(day_date)
        for item in day.get("items", []):
            act = world.activities_by_id.get(item.get("activity_id"))
            if not act:
                fails.append(f'grounding: פעילות לא קיימת בחבילה "{item.get("activity_id")}"')
                continue
            if act["city"] != dest:
                fails.append(f'activity: {act["id"]} נמצאת ביעד אחר')
                continue
            if day_key not in act["days"]:
                fails.append(f'activity: {act["id"]} ({act["name"]}) סגורה ביום {rules["days"][day_key]} ({day_date})')
                continue
            open_t, close_t = _hours_for(act, day_key)
            try:
                s_min, e_min = _tmin(item["start"]), _tmin(item["end"])
            except Exception:
                fails.append(f'activity: שעות לא תקינות ב-{act["id"]}')
                continue
            if s_min < _tmin(open_t) or e_min > _tmin(close_t):
                fails.append(
                    f'activity: {act["id"]} פתוחה {open_t}-{close_t} ביום {rules["days"][day_key]}, והתוכנית {item["start"]}-{item["end"]}'
                )
            if e_min - s_min < act["duration_min"]:
                fails.append(f'activity: {act["id"]} דורשת לפחות {act["duration_min"]} דקות')
            for tid in item.get("traveler_ids", []):
                if tid not in cost:
                    fails.append(f'activity: מטייל לא מוכר ב-{act["id"]}: "{tid}"')
                    continue
                trav = tmap[tid]
                cost[tid] += act["price_pp"]
                cat["activities"] += act["price_pp"]
                if trav["max_steps"] is not None and act["steps"] > trav["max_steps"]:
                    fails.append(
                        f'steps: {trav["name"]} לא יכולה/יכול לעלות {act["steps"]} מדרגות ב-{act["id"]} (מקסימום {trav["max_steps"]})'
                    )
                if trav["dietary"] == "vegetarian" and act["category"] == "food" and not act["vegetarian_ok"]:
                    fails.append(f'dietary: {trav["name"]} צמחוני ו-{act["id"]} ({act["name"]}) לא מתאימה')
                if day_date == start and tid in arrive and s_min < arrive[tid]:
                    fails.append(
                        f'timing: {trav["name"]} מגיע/ה רק בשעה {arrive[tid]//60:02d}:{arrive[tid]%60:02d} (כולל העברה), ו-{act["id"]} מתחילה ב-{item["start"]}'
                    )
                if day_date == end and tid in depart and e_min > depart[tid]:
                    fails.append(
                        f'timing: {trav["name"]} צריך/ה לצאת בשעה {depart[tid]//60:02d}:{depart[tid]%60:02d} לכל המאוחר, ו-{act["id"]} נגמרת ב-{item["end"]}'
                    )
                for prev_s, prev_e, prev_id in busy.get((tid, day_date), []):
                    if s_min < prev_e and prev_s < e_min:
                        fails.append(
                            f'overlap: {trav["name"]} בשתי פעילויות באותו זמן ({prev_id}, {act["id"]}) ב-{day_date}'
                        )
                busy.setdefault((tid, day_date), []).append((s_min, e_min, act["id"]))

    # Local transport
    ndays = nights + 1
    for tid in ids:
        lt_cost = dinfo["local_transport_pp_per_day"] * ndays
        cost[tid] += lt_cost
        cat["local_transport"] += lt_cost

    total = sum(cat.values())
    budget_block = plan.get("budget", {})
    if abs(budget_block.get("total", -1) - total) > 1:
        fails.append(
            f'budget: הסכום ב-budget.total ({budget_block.get("total")}) שונה מהחישוב לפי החבילה ({round(total)})'
        )
    if total > scenario["group_budget_ils"] and "budget" not in relax:
        fails.append(f'budget: העלות {round(total)} חורגת מהתקציב {scenario["group_budget_ils"]}')
    for tid in ids:
        cap = tmap[tid].get("personal_budget_ils")
        if cap is not None and cost[tid] > cap and "budget" not in relax:
            fails.append(f'budget: העלות האישית של {tmap[tid]["name"]} ({round(cost[tid])}) חורגת מהתקרה ({cap})')

    computed = {
        "total": round(total),
        "by_category": {k: round(v) for k, v in cat.items()},
        "per_traveler": {k: round(v) for k, v in cost.items()},
    }
    return fails, computed


def _soft_warnings(world: TravelWorld, scenario: dict[str, Any], plan: dict[str, Any]) -> list[str]:
    """Check soft wishes (nature, nightlife, quiet hotel) that should be noted in tradeoffs if unmet."""
    warnings: list[str] = []
    names = {t["id"]: t["name"] for t in scenario["travelers"]}
    nature = {tid: 0 for tid in names}
    nightlife = {tid: 0 for tid in names}

    for day in plan.get("days", []):
        for item in day.get("items", []):
            act = world.activities_by_id.get(item.get("activity_id"))
            if not act:
                continue
            for tid in item.get("traveler_ids", []):
                if tid in names:
                    nature[tid] += int(act["category"] == "nature")
                    nightlife[tid] += int(act["category"] == "nightlife")

    if "noa" in names and nature["noa"] == 0:
        warnings.append("wish: נועה ביקשה טבע ואין לה פעילות טבע (מומלץ להוסיף או לתעד ב-tradeoffs)")
    if "itai" in names and nightlife["itai"] == 0:
        warnings.append("wish: איתי ביקש חיי לילה ואין לו פעילות כזאת (מומלץ להוסיף או לתעד ב-tradeoffs)")
    for booking in plan.get("lodging", []):
        hotel = world.hotels_by_id.get(booking.get("hotel_id"))
        for room in booking.get("rooms", []):
            if hotel and "noa" in room.get("traveler_ids", []) and not hotel.get("quiet"):
                warnings.append(f'wish: נועה ביקשה שקט, ו-{hotel["id"]} לא שקט (לתעד ב-tradeoffs)')
    return warnings


class ValidatePlanInput(BaseModel):
    plan: dict[str, Any] = Field(
        ...,
        description="Complete trip_plan JSON object (status 'feasible' or 'infeasible').",
    )
    scenario: dict[str, Any] = Field(
        ...,
        description="The scenario JSON object being solved (e.g. s1..s4 or s0).",
    )


def validate_plan(plan: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    """Validate a complete trip_plan (feasible or infeasible with alternatives) against all hard constraints: ID grounding, passports, documents, flight/bus timing buffers (180/30 min + transfer_min), opening hours/hours_override, overlaps, steps, vegetarian dietary rules, beds, and budget totals.

    Use as the final verifier gate before approving a plan or triggering a revision round.
    Do NOT use to discover candidate hotels or activities — use search_* tools instead.
    """
    world = load_world()
    fails: list[str] = []
    warnings: list[str] = []
    computed: dict[str, Any] | None = None

    status = plan.get("status")
    if plan.get("scenario_id") != scenario.get("scenario_id"):
        fails.append(f'schema: scenario_id צריך להיות "{scenario.get("scenario_id")}"')

    if status == "feasible":
        fails_single, computed = _validate_single_plan(world, scenario, plan, relax=set())
        fails.extend(fails_single)
        warnings.extend(_soft_warnings(world, scenario, plan))
    elif status == "infeasible":
        if not plan.get("violated_constraints"):
            fails.append("honesty: חסר violated_constraints")
        if not str(plan.get("question_for_human", "")).strip():
            fails.append("honesty: חסר question_for_human")
        alts = plan.get("alternatives") or []
        if len(alts) < 2:
            fails.append(f"honesty: צריך לפחות 2 חלופות מלאות, יש {len(alts)}")
        for idx, alt in enumerate(alts, 1):
            relax = alt.get("relaxes") or []
            if not relax or not set(relax) <= _RELAX_KEYS:
                fails.append(f"alternative {idx}: השדה relaxes חייב לכלול אילוץ תקין מתוך {sorted(_RELAX_KEYS)}")
                continue
            alt_fails, _ = _validate_single_plan(world, scenario, alt, relax=set(relax))
            fails.extend(f"alternative {idx}: {msg}" for msg in alt_fails)
    else:
        fails.append("schema: status חייב להיות feasible או infeasible")

    return {
        "valid": len(fails) == 0,
        "status": status,
        "failures": fails,
        "warnings": warnings,
        "computed_budget": computed,
    }


calculate_budget.args_schema = CalculateBudgetInput
validate_plan.args_schema = ValidatePlanInput
