"""Alternative plan builder for infeasible scenarios (reuses shared helpers & specialists)."""

from __future__ import annotations

from typing import Any

from agents import run_itinerary_agent, run_logistics_budget_agent
from tools import (
    calculate_budget,
    get_destination_rules,
    search_hotels,
    search_transport,
    validate_plan,
)

from .helpers import (
    build_itinerary_payload,
    cache_get,
    cache_put,
    dow_str,
    required_docs_for,
)
from .sanitizer import sanitize_days


def build_single_alternative(
    scenario: dict[str, Any],
    dest: str,
    relaxes: list[str],
    traveler_ids: list[str],
    model_name: str | None = None,
) -> dict[str, Any] | None:
    """Build and validate one full alternative plan for an infeasible scenario."""
    alt_cache_key = f"{scenario['scenario_id']}_alt_{dest}_{'_'.join(relaxes)}"
    cached_alt = cache_get(alt_cache_key)
    if cached_alt is not None:
        return cached_alt

    relaxed_travelers = [t for t in scenario["travelers"] if t["id"] in traveler_ids]
    budget_cap = scenario["group_budget_ils"] if "budget" not in relaxes else 50000
    relaxed_travelers_for_log = [
        {**t, "personal_budget_ils": None if "budget" in relaxes else t.get("personal_budget_ils")}
        for t in relaxed_travelers
    ]

    docs = required_docs_for(dest, traveler_ids)
    start_dow = dow_str(scenario["trip"]["start_date"])
    end_dow = dow_str(scenario["trip"]["end_date"])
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
    }
    log_out = run_logistics_budget_agent(
        log_payload,
        model_name=model_name,
        tool_names_override=[],
    )["output"]
    if log_out.get("action") == "veto":
        return None

    itin_payload = build_itinerary_payload(
        scenario=scenario,
        dest=dest,
        travelers=relaxed_travelers_for_log,
        group_budget_ils=budget_cap,
        traveler_ids=traveler_ids,
        transport=log_out.get("transport", []),
        lodging=log_out.get("lodging", []),
        docs=docs,
    )
    itin_out = run_itinerary_agent(
        itin_payload,
        model_name=model_name,
        tool_names_override=[],
    )["output"]

    clean_days = sanitize_days(
        itin_out.get("days", []),
        scenario=scenario,
        dest=dest,
        transport=log_out.get("transport", []),
        traveler_ids=traveler_ids,
    )
    calc = calculate_budget(
        destination=dest,
        start_date=scenario["trip"]["start_date"],
        end_date=scenario["trip"]["end_date"],
        travelers=scenario["travelers"],
        group_budget_ils=scenario["group_budget_ils"],
        traveler_ids=traveler_ids,
        transport=log_out.get("transport", []),
        lodging=log_out.get("lodging", []),
        days=clean_days,
        documents=docs,
    )

    alt = {
        "relaxes": relaxes,
        "destination": dest,
        "traveler_ids": traveler_ids,
        "transport": log_out.get("transport", []),
        "lodging": log_out.get("lodging", []),
        "days": clean_days,
        "documents": docs,
        "budget": {
            "total": calc["total"],
            "by_category": calc["by_category"],
        },
        "tradeoffs": itin_out.get("tradeoffs", []),
    }

    probe = {
        "scenario_id": scenario["scenario_id"],
        "status": "infeasible",
        "violated_constraints": ["probe"],
        "question_for_human": "probe",
        "alternatives": [alt, alt],
    }
    val = validate_plan(probe, scenario)
    if val["valid"]:
        cache_put(alt_cache_key, alt)
        return alt
    print(f"  [alt] {dest} ({relaxes}) failed validation: {val['failures']}", flush=True)
    return None
