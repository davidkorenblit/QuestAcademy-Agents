"""Compliance specialist agent (Fail-Fast rules, passports, ETA, Shabbat, accessibility)."""

from __future__ import annotations

from typing import Any

from .base import invoke_specialist

AGENT_NAME = "compliance_agent"
AGENT_FOLDER = "compliance-agent"
ALLOWED_TOOLS = ["get_destination_rules", "check_traveler_eligibility"]


def run_compliance_agent(
    payload: dict[str, Any],
    model_name: str | None = None,
    tool_names_override: list[str] | None = None,
) -> dict[str, Any]:
    """Run compliance_agent in isolation with only its compliance tools."""
    return invoke_specialist(
        agent_folder=AGENT_FOLDER,
        tool_names=ALLOWED_TOOLS if tool_names_override is None else tool_names_override,
        payload=payload,
        model_name=model_name,
    )
