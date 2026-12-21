"""Unit tests for all 7 deterministic travel-world tools (zero LLM calls)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_CODE = REPO_ROOT / "your_solution" / "yourProjectCode"
if str(PROJECT_CODE) not in sys.path:
    sys.path.insert(0, str(PROJECT_CODE))

from tools import (  # noqa: E402
    ALL_TOOLS,
    calculate_budget,
    check_traveler_eligibility,
    get_destination_rules,
    get_langchain_tools,
    search_activities,
    search_hotels,
    search_transport,
    validate_plan,
)


def _load_example(filename: str) -> dict:
    path = REPO_ROOT / "instructions_and_data" / "output-format" / filename
    return json.loads(path.read_text(encoding="utf-8"))


def test_all_seven_tools_registered_with_schemas() -> None:
    assert len(ALL_TOOLS) == 7
    for name, fn in ALL_TOOLS.items():
        assert fn.__doc__ and len(fn.__doc__.strip()) > 30, f"{name} missing clear docstring"
        assert getattr(fn, "args_schema", None) is not None, f"{name} missing Pydantic args_schema"


def test_get_destination_rules_lon_and_ath() -> None:
    lon = get_destination_rules("LON")
    assert lon["ok"] is True
    assert lon["transfer_min"] == 75
    assert lon["local_transport_pp_per_day"] == 70
    assert lon["required_documents"][0]["doc_id"] == "DOC-UK-ETA"
    assert lon["required_documents"][0]["fee_pp_ils"] == 75

    ath = get_destination_rules("ATH")
    assert ath["ok"] is True
    assert ath["passport_rule"]["type"] == "schengen"
    assert ath["passport_rule"]["min_validity_months_after_departure"] == 3


def test_check_traveler_eligibility_schengen_and_uk() -> None:
    scn = _load_example("example_scenario.json")
    # Yael's passport expires 2027-05-20; trip ends 2027-03-18 -> Schengen needs >= 2027-06-18
    ath_res = check_traveler_eligibility(
        destination="ATH",
        start_date=scn["trip"]["start_date"],
        end_date=scn["trip"]["end_date"],
        travelers=scn["travelers"],
    )
    assert ath_res["ok"] is True
    assert ath_res["all_eligible"] is False
    assert [t["traveler_id"] for t in ath_res["ineligible_travelers"]] == ["yael"]

    # Same group in London: valid through 2027-03-18 -> all eligible + 5 * 75 = 375 ILS ETA
    lon_res = check_traveler_eligibility(
        destination="LON",
        start_date=scn["trip"]["start_date"],
        end_date=scn["trip"]["end_date"],
        travelers=scn["travelers"],
    )
    assert lon_res["ok"] is True
    assert lon_res["all_eligible"] is True
    assert lon_res["total_document_fees_ils"] == 5 * 75


def test_search_transport_shabbat_and_weekday() -> None:
    sat_res = search_transport("ETH", "outbound", "sat")
    assert sat_res["ok"] is True
    assert sat_res["count"] == 0

    sun_res = search_transport("ETH", "outbound", "sun")
    assert sun_res["ok"] is True
    assert sun_res["count"] >= 2
    assert any(opt["id"] == "T-ETH-B1" for opt in sun_res["options"])


def test_search_hotels_supports_subgroup_filters() -> None:
    quiet_accessible = search_hotels("ETH", max_steps=10, quiet_only=True)
    assert [h["id"] for h in quiet_accessible["options"]] == ["H-ETH-1"]

    all_eth = search_hotels("ETH")
    assert all_eth["count"] == 3


def test_search_activities_applies_hours_override_and_filters() -> None:
    fri_nature = search_activities("ETH", "fri", max_steps=10, category="nature")
    jeep = next(a for a in fri_nature["options"] if a["id"] == "A-ETH-02")
    assert (jeep["open"], jeep["close"]) == ("08:00", "14:00")

    veg_food = search_activities("ETH", "sun", vegetarian_required=True, category="food")
    assert all(a["vegetarian_ok"] is True for a in veg_food["options"])


def test_calculate_budget_matches_example_trip_plan_with_split_hotels() -> None:
    scn = _load_example("example_scenario.json")
    plan = _load_example("example_trip_plan.json")

    res = calculate_budget(
        destination=plan["destination"],
        start_date=scn["trip"]["start_date"],
        end_date=scn["trip"]["end_date"],
        travelers=scn["travelers"],
        group_budget_ils=scn["group_budget_ils"],
        traveler_ids=plan["traveler_ids"],
        transport=plan["transport"],
        lodging=plan["lodging"],
        days=plan["days"],
        documents=plan["documents"],
    )
    assert res["ok"] is True
    assert res["within_budget"] is True
    assert res["total"] == plan["budget"]["total"] == 17475
    assert res["by_category"] == plan["budget"]["by_category"]


def test_validate_plan_passes_example_and_catches_errors() -> None:
    scn = _load_example("example_scenario.json")
    plan = _load_example("example_trip_plan.json")

    ok_res = validate_plan(plan, scn)
    assert ok_res["valid"] is True
    assert ok_res["failures"] == []
    assert ok_res["computed_budget"]["total"] == 17475

    # Introduce a hallucinated activity ID + arrival buffer violation
    broken = copy.deepcopy(plan)
    broken["days"][0]["items"][0]["activity_id"] = "A-ETH-999"
    broken["days"][0]["items"][1]["start"] = "13:10"  # arrives 13:00 + 30 min transfer = 13:30
    bad_res = validate_plan(broken, scn)
    assert bad_res["valid"] is False
    assert any("A-ETH-999" in msg for msg in bad_res["failures"])
    assert any("timing:" in msg for msg in bad_res["failures"])


def test_get_langchain_tools_supports_tool_isolation() -> None:
    all_wrapped = get_langchain_tools()
    assert len(all_wrapped) == 7

    compliance_only = get_langchain_tools(["get_destination_rules", "check_traveler_eligibility"])
    assert [t.name for t in compliance_only] == ["get_destination_rules", "check_traveler_eligibility"]
    result = compliance_only[0].invoke({"destination": "ETH"})
    assert result["ok"] is True
    assert result["abroad"] is False


def test_token_budget_tracker_enforces_hard_cap() -> None:
    import pytest
    from agents.base import TokenBudgetExceeded, TokenBudgetTracker

    tracker = TokenBudgetTracker(max_tokens=1000)
    tracker.record({"input_tokens": 600, "output_tokens": 200})
    assert tracker.total_tokens == 800
    assert tracker.calls == 1

    with pytest.raises(TokenBudgetExceeded):
        tracker.record({"input_tokens": 250, "output_tokens": 50})


