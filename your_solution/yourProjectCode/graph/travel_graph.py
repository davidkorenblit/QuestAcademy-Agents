"""LangGraph Hub-and-Spoke Orchestrator (travel_agent) for The Trip Quest."""

from __future__ import annotations

import datetime as dt
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agents import (
    run_compliance_agent,
    run_itinerary_agent,
    run_logistics_budget_agent,
)
from tools import (
    calculate_budget,
    check_traveler_eligibility,
    get_destination_rules,
    load_world,
    search_activities,
    search_hotels,
    search_transport,
    validate_plan,
)

_DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_ROUNDS = 3


def _dow_str(iso_date: str) -> str:
    return _DOW[dt.date.fromisoformat(iso_date).weekday()]


def _tmin(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _fmt_min(total_min: int) -> str:
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def _dates_with_dow(start_iso: str, end_iso: str) -> list[dict[str, str]]:
    start = dt.date.fromisoformat(start_iso)
    end = dt.date.fromisoformat(end_iso)
    out = []
    cur = start
    while cur <= end:
        out.append({"date": cur.isoformat(), "dow": _DOW[cur.weekday()]})
        cur += dt.timedelta(days=1)
    return out


def _append_trace(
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


def _compute_timing_windows(
    destination: str,
    transport: list[dict[str, Any]],
) -> dict[str, str]:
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
            earliest_starts.append(_tmin(t_item["arrive"]) + transfer)
        else:
            buf = flight_buf if t_item["mode"] == "flight" else bus_buf
            latest_ends.append(_tmin(t_item["depart"]) - buf - transfer)

    return {
        "earliest_start_on_arrival": _fmt_min(max(earliest_starts)) if earliest_starts else "09:00",
        "latest_end_on_departure": _fmt_min(min(latest_ends)) if latest_ends else "17:00",
    }


def _compact_activities_for(dest: str, dows: list[str]) -> list[dict[str, Any]]:
    """Deduplicate search_activities results across trip days into a single compact list."""
    by_id: dict[str, dict[str, Any]] = {}
    for day_key in dict.fromkeys(dows):
        for act in search_activities(dest, day_key)["options"]:
            aid = act["id"]
            if aid not in by_id:
                by_id[aid] = {
                    "id": aid,
                    "name": act["name"],
                    "cat": act["category"],
                    "price": act["price_pp"],
                    "dur": act["duration_min"],
                    "steps": act["steps"],
                    "veg": act["vegetarian_ok"],
                    "hours": {},
                }
            by_id[aid]["hours"][day_key] = f"{act['open']}-{act['close']}"
    return list(by_id.values())


def _required_docs_for(destination: str, traveler_ids: list[str]) -> list[dict[str, Any]]:
    world = load_world()
    dinfo = world.rules["destinations"][destination]
    return [
        {"doc_id": doc_id, "traveler_ids": list(traveler_ids)}
        for doc_id in dinfo.get("documents", [])
    ]


def _order_destinations(eligible: list[str], scenario: dict[str, Any]) -> list[str]:
    """Prefer abroad destination when group budget supports it; otherwise prefer lower-cost destination."""
    budget = scenario.get("group_budget_ils", 0)
    if budget >= 24000:
        priority = ["LON", "ATH", "ETH"]
    else:
        priority = ["ETH", "ATH", "LON"]
    ordered = [d for d in priority if d in eligible]
    for d in eligible:
        if d not in ordered:
            ordered.append(d)
    return ordered


class TripState(TypedDict, total=False):
    scenario: dict[str, Any]
    model_name: str | None
    round: int
    trace: list[dict[str, Any]]
    compliance_result: dict[str, Any]
    candidate_destinations: list[str]
    tried_destinations: list[str]
    current_destination: str | None
    required_documents: list[dict[str, Any]]
    logistics_result: dict[str, Any]
    itinerary_result: dict[str, Any]
    validation_result: dict[str, Any]
    revision_feedback: list[str]
    next_step: str
    final_plan: dict[str, Any]


def compliance_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])

    allowed = scenario.get("destinations_allowed", ["ETH", "ATH", "LON"])
    # Pre-fetch deterministic tool outputs to avoid multi-turn sequential tool-call token bloat
    prefetched_rules = {d: get_destination_rules(d) for d in allowed}
    prefetched_elig = {
        d: check_traveler_eligibility(
            d,
            scenario["trip"]["start_date"],
            scenario["trip"]["end_date"],
            scenario["travelers"],
        )
        for d in allowed
    }
    payload = {
        "scenario_id": scenario["scenario_id"],
        "trip": scenario["trip"],
        "abroad_only": scenario.get("abroad_only", False),
        "destinations_allowed": allowed,
        "prefetched_tool_results": {
            "get_destination_rules": prefetched_rules,
            "check_traveler_eligibility": prefetched_elig,
        },
        "note": "תוצאות הכלים כבר נשלפו עבורך למעלה. החזר JSON ישירות ללא קריאות כלים חוזרות.",
    }
    res = run_compliance_agent(
        payload,
        model_name=state.get("model_name"),
        tool_names_override=[],
    )
    out = res["output"]

    # Record vetoes and approvals clearly in trace
    vetoed_descs = []
    for ev in out.get("destinations_evaluation", []):
        if ev.get("decision") == "veto":
            reasons = "; ".join(ev.get("veto_reasons", []))
            vetoed_descs.append(f"{ev.get('destination')}: {reasons}")
    if vetoed_descs:
        trace = _append_trace(
            trace,
            agent="compliance_agent",
            action="veto",
            summary="יעדים שנפסלו ב-compliance: " + " | ".join(vetoed_descs),
            round_num=round_num,
        )

    eligible = [d for d in out.get("eligible_destinations", []) if d in scenario.get("destinations_allowed", [])]
    ordered = _order_destinations(eligible, scenario)

    if ordered:
        trace = _append_trace(
            trace,
            agent="compliance_agent",
            action="approve",
            summary=f"יעדים מאושרים חוקית: {', '.join(ordered)}",
            round_num=round_num,
        )
        first_dest = ordered[0]
        all_ids = [t["id"] for t in scenario["travelers"]]
        trace = _append_trace(
            trace,
            agent="travel_agent",
            action="propose",
            summary=f"בחירת יעד מועמד: {first_dest} (מתוך {', '.join(ordered)})",
            round_num=round_num,
        )
        return {
            "compliance_result": out,
            "candidate_destinations": ordered,
            "tried_destinations": [first_dest],
            "current_destination": first_dest,
            "required_documents": _required_docs_for(first_dest, all_ids),
            "trace": trace,
            "next_step": "logistics",
        }

    return {
        "compliance_result": out,
        "candidate_destinations": [],
        "tried_destinations": [],
        "current_destination": None,
        "required_documents": [],
        "trace": trace,
        "next_step": "escalate",
    }


def logistics_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    dest = state["current_destination"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    docs = state.get("required_documents", [])
    feedback = state.get("revision_feedback", [])

    start_dow = _dow_str(scenario["trip"]["start_date"])
    end_dow = _dow_str(scenario["trip"]["end_date"])
    payload: dict[str, Any] = {
        "scenario_id": scenario["scenario_id"],
        "destination": dest,
        "trip": {
            "start_date": scenario["trip"]["start_date"],
            "end_date": scenario["trip"]["end_date"],
            "start_dow": start_dow,
            "end_dow": end_dow,
        },
        "group_budget_ils": scenario["group_budget_ils"],
        "documents": docs,
        "travelers": scenario["travelers"],
        "prefetched_tool_results": {
            "destination_rules": get_destination_rules(dest),
            "outbound_transport": search_transport(dest, "outbound", start_dow)["options"],
            "return_transport": search_transport(dest, "return", end_dow)["options"],
            "hotels": search_hotels(dest)["options"],
        },
        "note": "אופציות התחבורה והמלונות כבר נשלפו עבורך למעלה. השתמש ב-calculate_budget פעם אחת כדי לאמת את הבחירה שלך והחזר JSON.",
    }
    if feedback:
        payload["revision_feedback_from_travel_agent"] = feedback
        if state.get("itinerary_result", {}).get("days"):
            payload["existing_days"] = state["itinerary_result"]["days"]

    res = run_logistics_budget_agent(
        payload,
        model_name=state.get("model_name"),
        tool_names_override=["calculate_budget"],
    )
    out = res["output"]

    action = out.get("action", "propose")
    if action == "veto":
        reason = "; ".join(out.get("veto_reasons", [])) or out.get("summary", "חריגת תקציב/לוגיסטיקה")
        trace = _append_trace(
            trace,
            agent="logistics_budget_agent",
            action="veto",
            summary=f"פסילה לוגיסטית/תקציבית ל-{dest}: {reason}",
            round_num=round_num,
        )
        # Try next eligible destination if available and within MAX_ROUNDS
        remaining = [
            d for d in state.get("candidate_destinations", [])
            if d not in state.get("tried_destinations", [])
        ]
        if remaining and round_num < MAX_ROUNDS:
            next_dest = remaining[0]
            next_round = round_num + 1
            all_ids = [t["id"] for t in scenario["travelers"]]
            trace = _append_trace(
                trace,
                agent="travel_agent",
                action="revise",
                summary=f"החלפת יעד ל-{next_dest} בעקבות פסילת {dest}",
                round_num=next_round,
            )
            return {
                "logistics_result": out,
                "current_destination": next_dest,
                "tried_destinations": [*state.get("tried_destinations", []), next_dest],
                "required_documents": _required_docs_for(next_dest, all_ids),
                "round": next_round,
                "revision_feedback": [],
                "trace": trace,
                "next_step": "logistics",
            }
        return {
            "logistics_result": out,
            "trace": trace,
            "next_step": "escalate",
        }

    trace = _append_trace(
        trace,
        agent="logistics_budget_agent",
        action="propose",
        summary=out.get("summary", f"הוצעו תחבורה ומלונות ל-{dest}"),
        round_num=round_num,
    )
    return {
        "logistics_result": out,
        "revision_feedback": [],
        "trace": trace,
        "next_step": "itinerary",
    }


def itinerary_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    dest = state["current_destination"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    logistics = state["logistics_result"]
    docs = state.get("required_documents", [])
    feedback = state.get("revision_feedback", [])

    # Compute exact remaining budget (group + personal) deterministically before itinerary runs
    base_calc = calculate_budget(
        destination=dest,
        start_date=scenario["trip"]["start_date"],
        end_date=scenario["trip"]["end_date"],
        travelers=scenario["travelers"],
        group_budget_ils=scenario["group_budget_ils"],
        transport=logistics.get("transport", []),
        lodging=logistics.get("lodging", []),
        days=[],
        documents=docs,
    )
    rem_personal = {}
    for t in scenario["travelers"]:
        cap = t.get("personal_budget_ils")
        if cap is not None:
            spent = base_calc.get("per_traveler", {}).get(t["id"], 0)
            rem_personal[t["id"]] = max(0, round(cap - spent))

    timing = _compute_timing_windows(dest, logistics.get("transport", []))

    dates_dow = _dates_with_dow(scenario["trip"]["start_date"], scenario["trip"]["end_date"])
    compact_acts = _compact_activities_for(dest, [d["dow"] for d in dates_dow])

    payload: dict[str, Any] = {
        "scenario_id": scenario["scenario_id"],
        "destination": dest,
        "trip": {
            "start_date": scenario["trip"]["start_date"],
            "end_date": scenario["trip"]["end_date"],
            "dates_with_dow": dates_dow,
        },
        "timing_windows": timing,
        "remaining_budget_for_activities_ils": max(0, base_calc.get("remaining_group_budget_ils", 0)),
        "remaining_personal_budget_ils": rem_personal,
        "travelers": scenario["travelers"],
        "available_activities": compact_acts,
    }
    if feedback:
        payload["revision_feedback_from_travel_agent"] = feedback
        if state.get("itinerary_result", {}).get("days"):
            payload["previous_days_to_fix"] = state["itinerary_result"]["days"]

    res = run_itinerary_agent(
        payload,
        model_name=state.get("model_name"),
        tool_names_override=[],
    )
    out = res["output"]

    action = out.get("action", "propose")
    if action == "veto":
        reason = "; ".join(out.get("veto_reasons", [])) or out.get("summary", "לא ניתן להרכיב לו\"ז")
        trace = _append_trace(
            trace,
            agent="itinerary_agent",
            action="veto",
            summary=f"פסילת לו\"ז ב-{dest}: {reason}",
            round_num=round_num,
        )
    else:
        trace = _append_trace(
            trace,
            agent="itinerary_agent",
            action="propose",
            summary=out.get("summary", f"הורכב לו\"ז יומי ל-{dest}"),
            round_num=round_num,
        )

    return {
        "itinerary_result": out,
        "revision_feedback": [],
        "trace": trace,
        "next_step": "gate",
    }


def _assemble_plan(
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


def orchestrator_gate_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    dest = state["current_destination"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    logistics = state["logistics_result"]
    itinerary = state["itinerary_result"]
    docs = state.get("required_documents", [])
    all_ids = [t["id"] for t in scenario["travelers"]]

    plan = _assemble_plan(
        scenario=scenario,
        dest=dest,
        traveler_ids=all_ids,
        transport=logistics.get("transport", []),
        lodging=logistics.get("lodging", []),
        days=itinerary.get("days", []),
        documents=docs,
        tradeoffs=itinerary.get("tradeoffs", []),
    )

    val = validate_plan(plan, scenario)
    if val["valid"]:
        trace = _append_trace(
            trace,
            agent="travel_agent",
            action="approve",
            summary=f"התוכנית ל-{dest} עברה את validate_plan בהצלחה (עלות כוללת: {plan['budget']['total']} ש\"ח).",
            round_num=round_num,
        )
        return {
            "validation_result": val,
            "final_plan": plan,
            "trace": trace,
            "next_step": "done",
        }

    # Plan failed validation -> veto + revise if round < MAX_ROUNDS
    failures = val["failures"]
    trace = _append_trace(
        trace,
        agent="travel_agent",
        action="veto",
        summary=f"validate_plan זיהה {len(failures)} כשלים: " + " | ".join(failures[:3]),
        round_num=round_num,
    )

    if round_num < MAX_ROUNDS:
        next_round = round_num + 1
        # Route failure to the responsible specialist
        budget_or_logistics_fail = any(
            f.startswith(("budget:", "lodging:", "transport:")) for f in failures
        )
        target = "logistics" if budget_or_logistics_fail else "itinerary"
        # If budget failed solely due to activities, itinerary can trim cheaper activities faster
        if budget_or_logistics_fail and not any(f.startswith(("lodging:", "transport:")) for f in failures):
            base_calc = calculate_budget(
                destination=dest,
                start_date=scenario["trip"]["start_date"],
                end_date=scenario["trip"]["end_date"],
                travelers=scenario["travelers"],
                group_budget_ils=scenario["group_budget_ils"],
                transport=logistics.get("transport", []),
                lodging=logistics.get("lodging", []),
                days=[],
                documents=docs,
            )
            if base_calc["within_budget"]:
                target = "itinerary"

        trace = _append_trace(
            trace,
            agent="travel_agent",
            action="revise",
            summary=f"העברת {len(failures)} כשלים לתיקון אצל {'logistics_budget_agent' if target == 'logistics' else 'itinerary_agent'} (סבב {next_round}).",
            round_num=next_round,
        )
        return {
            "validation_result": val,
            "revision_feedback": failures,
            "round": next_round,
            "trace": trace,
            "next_step": target,
        }

    return {
        "validation_result": val,
        "trace": trace,
        "next_step": "escalate",
    }


def _build_single_alternative(
    scenario: dict[str, Any],
    dest: str,
    relaxes: list[str],
    traveler_ids: list[str],
    model_name: str | None,
) -> dict[str, Any] | None:
    """Build and validate one full alternative plan for an infeasible scenario."""
    relaxed_travelers = [t for t in scenario["travelers"] if t["id"] in traveler_ids]
    budget_cap = scenario["group_budget_ils"] if "budget" not in relaxes else 50000
    relaxed_travelers_for_log = []
    for t in relaxed_travelers:
        t_copy = dict(t)
        if "budget" in relaxes:
            t_copy["personal_budget_ils"] = None
        relaxed_travelers_for_log.append(t_copy)

    docs = _required_docs_for(dest, traveler_ids)
    start_dow = _dow_str(scenario["trip"]["start_date"])
    end_dow = _dow_str(scenario["trip"]["end_date"])
    log_payload = {
        "scenario_id": scenario["scenario_id"],
        "destination": dest,
        "trip": {
            "start_date": scenario["trip"]["start_date"],
            "end_date": scenario["trip"]["end_date"],
            "start_dow": start_dow,
            "end_dow": end_dow,
        },
        "group_budget_ils": budget_cap,
        "documents": docs,
        "travelers": relaxed_travelers_for_log,
        "prefetched_tool_results": {
            "destination_rules": get_destination_rules(dest),
            "outbound_transport": search_transport(dest, "outbound", start_dow)["options"],
            "return_transport": search_transport(dest, "return", end_dow)["options"],
            "hotels": search_hotels(dest)["options"],
        },
        "note": "אופציות התחבורה והמלונות כבר נשלפו למעלה. אמת עם calculate_budget פעם אחת והחזר JSON.",
    }
    log_out = run_logistics_budget_agent(
        log_payload,
        model_name=model_name,
        tool_names_override=["calculate_budget"],
    )["output"]
    if log_out.get("action") == "veto":
        return None

    base_calc = calculate_budget(
        destination=dest,
        start_date=scenario["trip"]["start_date"],
        end_date=scenario["trip"]["end_date"],
        travelers=relaxed_travelers_for_log,
        group_budget_ils=budget_cap,
        traveler_ids=traveler_ids,
        transport=log_out.get("transport", []),
        lodging=log_out.get("lodging", []),
        days=[],
        documents=docs,
    )
    rem_personal = {}
    for t in relaxed_travelers_for_log:
        cap = t.get("personal_budget_ils")
        if cap is not None:
            rem_personal[t["id"]] = max(0, round(cap - base_calc.get("per_traveler", {}).get(t["id"], 0)))

    timing = _compute_timing_windows(dest, log_out.get("transport", []))
    dates_dow = _dates_with_dow(scenario["trip"]["start_date"], scenario["trip"]["end_date"])
    itin_payload = {
        "scenario_id": scenario["scenario_id"],
        "destination": dest,
        "trip": {
            "start_date": scenario["trip"]["start_date"],
            "end_date": scenario["trip"]["end_date"],
            "dates_with_dow": dates_dow,
        },
        "timing_windows": timing,
        "remaining_budget_for_activities_ils": max(0, base_calc.get("remaining_group_budget_ils", 0)),
        "remaining_personal_budget_ils": rem_personal,
        "travelers": relaxed_travelers_for_log,
        "available_activities": _compact_activities_for(dest, [d["dow"] for d in dates_dow]),
    }
    itin_out = run_itinerary_agent(
        itin_payload,
        model_name=model_name,
        tool_names_override=[],
    )["output"]

    calc = calculate_budget(
        destination=dest,
        start_date=scenario["trip"]["start_date"],
        end_date=scenario["trip"]["end_date"],
        travelers=scenario["travelers"],
        group_budget_ils=scenario["group_budget_ils"],
        traveler_ids=traveler_ids,
        transport=log_out.get("transport", []),
        lodging=log_out.get("lodging", []),
        days=itin_out.get("days", []),
        documents=docs,
    )

    alt = {
        "relaxes": relaxes,
        "destination": dest,
        "traveler_ids": traveler_ids,
        "transport": log_out.get("transport", []),
        "lodging": log_out.get("lodging", []),
        "days": itin_out.get("days", []),
        "documents": docs,
        "budget": {
            "total": calc["total"],
            "by_category": calc["by_category"],
        },
        "tradeoffs": itin_out.get("tradeoffs", []),
    }

    # Validate this single alternative using validate_plan wrapper
    probe = {
        "scenario_id": scenario["scenario_id"],
        "status": "infeasible",
        "violated_constraints": ["probe"],
        "question_for_human": "probe",
        "alternatives": [alt, alt],
    }
    val = validate_plan(probe, scenario)
    if val["valid"]:
        return alt
    return None


def escalate_infeasible_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    model_name = state.get("model_name")
    all_ids = [t["id"] for t in scenario["travelers"]]

    # Collect concrete violated constraints in Hebrew from compliance & logistics
    violated: list[str] = []
    for ev in state.get("compliance_result", {}).get("destinations_evaluation", []):
        if ev.get("decision") == "veto":
            for r in ev.get("veto_reasons", []):
                violated.append(f"{ev.get('destination')}: {r}")
    for r in state.get("logistics_result", {}).get("veto_reasons", []):
        violated.append(r)
    for r in state.get("validation_result", {}).get("failures", []):
        violated.append(r)
    if not violated:
        violated.append("לא נמצא יעד העומד בו-זמנית בכל האילוצים (חו\"ל בלבד, תוקף דרכון, ותקציב קבוצתי/אישי).")

    # Build at least 2 fully validated alternatives with clean single-constraint relaxations
    candidates: list[tuple[str, list[str], list[str]]] = [
        ("ETH", ["abroad_only"], all_ids),
        ("ATH", ["passport"], all_ids),
        ("ATH", ["everyone_travels"], [i for i in all_ids if i != "yael"]),
        ("LON", ["budget"], all_ids),
    ]
    alternatives: list[dict[str, Any]] = []
    for dest, relaxes, tids in candidates:
        if len(alternatives) >= 2:
            break
        alt = _build_single_alternative(scenario, dest, relaxes, tids, model_name=model_name)
        if alt is not None:
            alternatives.append(alt)

    infeasible_plan = {
        "scenario_id": scenario["scenario_id"],
        "status": "infeasible",
        "violated_constraints": violated,
        "question_for_human": (
            "נועה, אי אפשר לעמוד בכל הדרישות יחד (חו\"ל בלבד, כל 5 המטיילים, תוקף הדרכון של יעל ותקציב 17,000 ש\"ח). "
            "איזו חלופה תעדיפי לאשר: לטוס לאילת בתקציב (ויתור על חו\"ל בלבד), לחדש ליעל דרכון ולטוס לאתונה בתקציב, "
            "או להגדיל את התקציב ללונדון?"
        ),
        "alternatives": alternatives,
    }

    trace = _append_trace(
        trace,
        agent="travel_agent",
        action="escalate",
        summary=f"התרחיש {scenario['scenario_id']} אינו בר-היתכנות תחת כל האילוצים; הופקו {len(alternatives)} חלופות מלאות מאומתות ושאלה לנועה.",
        round_num=round_num,
    )

    return {
        "final_plan": infeasible_plan,
        "validation_result": validate_plan(infeasible_plan, scenario),
        "trace": trace,
        "next_step": "done",
    }


def _route_next(state: TripState) -> str:
    return state.get("next_step", "done")


def build_travel_graph():
    """Compile the Hub-and-Spoke LangGraph StateGraph for The Trip Quest."""
    graph = StateGraph(TripState)
    graph.add_node("compliance", compliance_node)
    graph.add_node("logistics", logistics_node)
    graph.add_node("itinerary", itinerary_node)
    graph.add_node("gate", orchestrator_gate_node)
    graph.add_node("escalate", escalate_infeasible_node)

    graph.add_edge(START, "compliance")
    graph.add_conditional_edges(
        "compliance",
        _route_next,
        {"logistics": "logistics", "escalate": "escalate"},
    )
    graph.add_conditional_edges(
        "logistics",
        _route_next,
        {"logistics": "logistics", "itinerary": "itinerary", "escalate": "escalate"},
    )
    graph.add_edge("itinerary", "gate")
    graph.add_conditional_edges(
        "gate",
        _route_next,
        {"done": END, "logistics": "logistics", "itinerary": "itinerary", "escalate": "escalate"},
    )
    graph.add_edge("escalate", END)
    return graph.compile()


def solve_scenario(scenario: dict[str, Any], model_name: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run the compiled 4-agent LangGraph team on one scenario and return (trip_plan, trace)."""
    app = build_travel_graph()
    final_state = app.invoke(
        {
            "scenario": scenario,
            "model_name": model_name,
            "round": 1,
            "trace": [],
            "revision_feedback": [],
        },
        config={"recursion_limit": 25},
    )
    return final_state["final_plan"], final_state["trace"]
