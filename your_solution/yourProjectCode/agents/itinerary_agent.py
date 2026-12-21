"""Itinerary specialist agent (daily schedule, activity splitting, hours_override, tradeoffs)."""

from __future__ import annotations

from typing import Any

from .base import invoke_specialist

AGENT_NAME = "itinerary_agent"
AGENT_FOLDER = "itinerary-agent"
ALLOWED_TOOLS = ["search_activities"]


def run_itinerary_agent(
    payload: dict[str, Any],
    model_name: str | None = None,
    tool_names_override: list[str] | None = None,
) -> dict[str, Any]:
    """Run itinerary_agent in isolation with only search_activities."""
    return invoke_specialist(
        agent_folder=AGENT_FOLDER,
        tool_names=ALLOWED_TOOLS if tool_names_override is None else tool_names_override,
        payload=payload,
        model_name=model_name,
    )
