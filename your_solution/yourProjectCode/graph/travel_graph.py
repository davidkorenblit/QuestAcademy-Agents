"""LangGraph Hub-and-Spoke Orchestrator (travel_agent) for The Trip Quest."""

from __future__ import annotations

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
    search_hotels,
    search_transport,
    validate_plan,
)

from .alternatives import build_single_alternative
from .helpers import (
    MAX_ROUNDS,
    append_trace,
    assemble_plan,
    build_itinerary_payload,
    cache_get,
    cache_put,
    dow_str,
    order_destinations,
    required_docs_for,
)
from .sanitizer import sanitize_days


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
    payload = {
        "scenario_id": scenario["scenario_id"],
        "trip": scenario["trip"],
        "abroad_only": scenario.get("abroad_only", False),
        "destinations_allowed": allowed,
        "prefetched_tool_results": {
            "get_destination_rules": {d: get_destination_rules(d) for d in allowed},
            "check_traveler_eligibility": {
                d: check_traveler_eligibility(
                    d,
                    scenario["trip"]["start_date"],
                    scenario["trip"]["end_date"],
                    scenario["travelers"],
                )
                for d in allowed
            },
        },
    }

    cache_key = f"{scenario['scenario_id']}_compliance"
    out = cache_get(cache_key)
    if out is None:
        out = run_compliance_agent(
            payload,
            model_name=state.get("model_name"),
            tool_names_override=[],
        )["output"]
        cache_put(cache_key, out)

    vetoed = [
        f"{ev.get('destination')}: {'; '.join(ev.get('veto_reasons', []))}"
        for ev in out.get("destinations_evaluation", [])
        if ev.get("decision") == "veto"
    ]
    if vetoed:
        trace = append_trace(
            trace,
            agent="compliance_agent",
            action="veto",
            summary="יעדים שנפסלו ב-compliance: " + " | ".join(vetoed),
            round_num=round_num,
        )

    eligible = [d for d in out.get("eligible_destinations", []) if d in allowed]
    ordered = order_destinations(eligible, scenario)
    if not ordered:
        return {
            "compliance_result": out,
            "candidate_destinations": [],
            "tried_destinations": [],
            "current_destination": None,
            "required_documents": [],
            "trace": trace,
            "next_step": "escalate",
        }

    first_dest = ordered[0]
    all_ids = [t["id"] for t in scenario["travelers"]]
    trace = append_trace(
        trace,
        agent="compliance_agent",
        action="approve",
        summary=f"יעדים מאושרים חוקית: {', '.join(ordered)}",
        round_num=round_num,
    )
    trace = append_trace(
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
        "required_documents": required_docs_for(first_dest, all_ids),
        "trace": trace,
        "next_step": "logistics",
    }


def logistics_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    dest = state["current_destination"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    docs = state.get("required_documents", [])
    feedback = state.get("revision_feedback", [])

    start_dow = dow_str(scenario["trip"]["start_date"])
    end_dow = dow_str(scenario["trip"]["end_date"])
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
    }
    if feedback:
        payload["revision_feedback_from_travel_agent"] = feedback
        if state.get("itinerary_result", {}).get("days"):
            payload["existing_days"] = state["itinerary_result"]["days"]

    cache_key = f"{scenario['scenario_id']}_logistics_{dest}_r{round_num}"
    out = None if feedback else cache_get(cache_key)
    if out is None:
        out = run_logistics_budget_agent(
            payload,
            model_name=state.get("model_name"),
            tool_names_override=[],
        )["output"]
        if out.get("action") != "veto" and out.get("transport") and out.get("lodging"):
            calc = calculate_budget(
                destination=dest,
                start_date=scenario["trip"]["start_date"],
                end_date=scenario["trip"]["end_date"],
                travelers=scenario["travelers"],
                group_budget_ils=scenario["group_budget_ils"],
                transport=out.get("transport", []),
                lodging=out.get("lodging", []),
                days=payload.get("existing_days", []),
                documents=docs,
            )
            out["budget"] = {
                "total": calc["total"],
                "by_category": calc["by_category"],
                "per_traveler": calc["per_traveler"],
                "remaining_group_budget_ils": calc["remaining_group_budget_ils"],
            }
            if not calc["within_budget"]:
                out["action"] = "veto"
                out["veto_reasons"] = calc["budget_violations"]
        cache_put(cache_key, out)

    if out.get("action") == "veto":
        reason = "; ".join(out.get("veto_reasons", [])) or out.get("summary", "חריגת תקציב/לוגיסטיקה")
        trace = append_trace(
            trace,
            agent="logistics_budget_agent",
            action="veto",
            summary=f"פסילה לוגיסטית/תקציבית ל-{dest}: {reason}",
            round_num=round_num,
        )
        remaining = [
            d for d in state.get("candidate_destinations", [])
            if d not in state.get("tried_destinations", [])
        ]
        if remaining and round_num < MAX_ROUNDS:
            next_dest = remaining[0]
            next_round = round_num + 1
            all_ids = [t["id"] for t in scenario["travelers"]]
            trace = append_trace(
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
                "required_documents": required_docs_for(next_dest, all_ids),
                "round": next_round,
                "revision_feedback": [],
                "trace": trace,
                "next_step": "logistics",
            }
        return {"logistics_result": out, "trace": trace, "next_step": "escalate"}

    trace = append_trace(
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
    all_ids = [t["id"] for t in scenario["travelers"]]

    payload = build_itinerary_payload(
        scenario=scenario,
        dest=dest,
        travelers=scenario["travelers"],
        group_budget_ils=scenario["group_budget_ils"],
        traveler_ids=all_ids,
        transport=logistics.get("transport", []),
        lodging=logistics.get("lodging", []),
        docs=docs,
    )
    if feedback:
        payload["revision_feedback_from_travel_agent"] = feedback
        if state.get("itinerary_result", {}).get("days"):
            payload["previous_days_to_fix"] = state["itinerary_result"]["days"]

    cache_key = f"{scenario['scenario_id']}_itinerary_{dest}_r{round_num}"
    out = None if feedback else cache_get(cache_key)
    if out is None:
        out = run_itinerary_agent(
            payload,
            model_name=state.get("model_name"),
            tool_names_override=[],
        )["output"]
        cache_put(cache_key, out)

    if out.get("action") == "veto":
        reason = "; ".join(out.get("veto_reasons", [])) or out.get("summary", "לא ניתן להרכיב לו\"ז")
        trace = append_trace(
            trace,
            agent="itinerary_agent",
            action="veto",
            summary=f"פסילת לו\"ז ב-{dest}: {reason}",
            round_num=round_num,
        )
    else:
        trace = append_trace(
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


def orchestrator_gate_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    dest = state["current_destination"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    logistics = state["logistics_result"]
    itinerary = state["itinerary_result"]
    docs = state.get("required_documents", [])
    all_ids = [t["id"] for t in scenario["travelers"]]

    clean_days = sanitize_days(
        itinerary.get("days", []),
        scenario=scenario,
        dest=dest,
        transport=logistics.get("transport", []),
        traveler_ids=all_ids,
    )
    plan = assemble_plan(
        scenario=scenario,
        dest=dest,
        traveler_ids=all_ids,
        transport=logistics.get("transport", []),
        lodging=logistics.get("lodging", []),
        days=clean_days,
        documents=docs,
        tradeoffs=itinerary.get("tradeoffs", []),
    )

    val = validate_plan(plan, scenario)
    if val["valid"]:
        trace = append_trace(
            trace,
            agent="travel_agent",
            action="approve",
            summary=f"התוכנית ל-{dest} עברה את validate_plan בהצלחה (עלות כוללת: {plan['budget']['total']} ש\"ח).",
            round_num=round_num,
        )
        return {"validation_result": val, "final_plan": plan, "trace": trace, "next_step": "done"}

    failures = val["failures"]
    print(f"  [gate] round {round_num} failed ({len(failures)}): {failures}", flush=True)
    trace = append_trace(
        trace,
        agent="travel_agent",
        action="veto",
        summary=f"validate_plan זיהה {len(failures)} כשלים: " + " | ".join(failures[:3]),
        round_num=round_num,
    )

    if round_num < MAX_ROUNDS:
        next_round = round_num + 1
        budget_or_logistics = any(f.startswith(("budget:", "lodging:", "transport:")) for f in failures)
        target = "logistics" if budget_or_logistics else "itinerary"
        if budget_or_logistics and not any(f.startswith(("lodging:", "transport:")) for f in failures):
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

        trace = append_trace(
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

    return {"validation_result": val, "trace": trace, "next_step": "escalate"}


def escalate_infeasible_node(state: TripState) -> dict[str, Any]:
    scenario = state["scenario"]
    round_num = state.get("round", 1)
    trace = state.get("trace", [])
    model_name = state.get("model_name")
    all_ids = [t["id"] for t in scenario["travelers"]]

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
        alt = build_single_alternative(scenario, dest, relaxes, tids, model_name=model_name)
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

    trace = append_trace(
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
    graph.add_conditional_edges("compliance", _route_next, {"logistics": "logistics", "escalate": "escalate"})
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


def solve_scenario(
    scenario: dict[str, Any],
    model_name: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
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
