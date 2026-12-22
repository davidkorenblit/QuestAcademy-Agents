"""Unit tests for schedule sanitizer and LangGraph StateGraph routing (0 LLM calls)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_CODE = REPO_ROOT / "your_solution" / "yourProjectCode"
if str(PROJECT_CODE) not in sys.path:
    sys.path.insert(0, str(PROJECT_CODE))

from graph import travel_graph  # noqa: E402
from graph.sanitizer import sanitize_days  # noqa: E402
from tools import validate_plan  # noqa: E402


def _load_example(filename: str) -> dict:
    return json.loads((REPO_ROOT / "instructions_and_data" / "output-format" / filename).read_text(encoding="utf-8"))


def test_sanitize_days_fixes_duration_steps_and_buffers() -> None:
    scn = _load_example("example_scenario.json")
    plan = _load_example("example_trip_plan.json")
    all_ids = [t["id"] for t in scn["travelers"]]

    dirty_days = [
        {
            "date": "2027-03-14",  # bus arrives 13:00 + 30m transfer = 13:30
            "items": [
                # Too early (13:00 < 13:30) -> should be dropped
                {"activity_id": "A-ETH-06", "start": "13:00", "end": "14:30", "traveler_ids": all_ids},
                # A-ETH-07 requires 180 min; given 120 min -> should expand to 20:30-23:30
                {"activity_id": "A-ETH-07", "start": "20:30", "end": "22:30", "traveler_ids": ["itai", "ran"]},
            ],
        },
        {
            "date": "2027-03-15",
            "items": [
                # A-ETH-03 has 40 steps -> dana (max_steps=10) must be removed, others kept
                {"activity_id": "A-ETH-03", "start": "10:00", "end": "12:00", "traveler_ids": ["noa", "dana"]},
                # Overlapping activity for noa -> noa removed, ran kept
                {"activity_id": "A-ETH-01", "start": "10:30", "end": "13:30", "traveler_ids": ["noa", "ran"]},
            ],
        },
    ]

    cleaned = sanitize_days(dirty_days, scn, "ETH", plan["transport"], all_ids)
    assert len(cleaned[0]["items"]) == 1
    assert cleaned[0]["items"][0]["activity_id"] == "A-ETH-07"
    assert (cleaned[0]["items"][0]["start"], cleaned[0]["items"][0]["end"]) == ("20:30", "23:30")

    day2_items = cleaned[1]["items"]
    assert day2_items[0]["traveler_ids"] == ["noa"]  # dana removed due to 40 steps
    assert day2_items[1]["traveler_ids"] == ["ran"]  # noa removed due to overlap


def test_travel_graph_feasible_flow_with_mocked_specialists(monkeypatch, tmp_path) -> None:
    scn = _load_example("example_scenario.json")
    example_plan = _load_example("example_trip_plan.json")

    # Isolate step cache into tmp_path so test doesn't touch real cache
    monkeypatch.setattr("graph.helpers.STEP_CACHE_DIR", tmp_path)

    monkeypatch.setattr(
        travel_graph,
        "run_compliance_agent",
        lambda payload, **kw: {
            "output": {
                "agent": "compliance_agent",
                "overall_status": "approve",
                "eligible_destinations": ["ETH"],
                "destinations_evaluation": [
                    {"destination": "ATH", "decision": "veto", "veto_reasons": ["דרכון יעל"]},
                    {"destination": "ETH", "decision": "approve", "veto_reasons": []},
                ],
                "summary": "ETH אושר, ATH נפסל",
            }
        },
    )
    monkeypatch.setattr(
        travel_graph,
        "run_logistics_budget_agent",
        lambda payload, **kw: {
            "output": {
                "agent": "logistics_budget_agent",
                "action": "propose",
                "transport": example_plan["transport"],
                "lodging": example_plan["lodging"],
                "summary": "תחבורה ומלונות תקינים",
            }
        },
    )
    monkeypatch.setattr(
        travel_graph,
        "run_itinerary_agent",
        lambda payload, **kw: {
            "output": {
                "agent": "itinerary_agent",
                "action": "propose",
                "days": example_plan["days"],
                "tradeoffs": example_plan["tradeoffs"],
                "summary": "לו\"ז תקין",
            }
        },
    )

    plan, trace = travel_graph.solve_scenario(scn)
    assert plan["status"] == "feasible"
    assert validate_plan(plan, scn)["valid"] is True
    assert any(e["action"] == "veto" for e in trace)
    assert any(e["action"] == "approve" for e in trace)
