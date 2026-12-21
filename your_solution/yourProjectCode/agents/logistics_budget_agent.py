"""Logistics & Budget specialist agent (transport, hotels/room splitting, exact budget)."""

from __future__ import annotations

from typing import Any

from .base import invoke_specialist

AGENT_NAME = "logistics_budget_agent"
AGENT_FOLDER = "logistics-budget-agent"
ALLOWED_TOOLS = ["search_transport", "search_hotels", "calculate_budget"]


def run_logistics_budget_agent(
    payload: dict[str, Any],
    model_name: str | None = None,
    tool_names_override: list[str] | None = None,
) -> dict[str, Any]:
    """Run logistics_budget_agent in isolation with only its logistics/budget tools."""
    return invoke_specialist(
        agent_folder=AGENT_FOLDER,
        tool_names=ALLOWED_TOOLS if tool_names_override is None else tool_names_override,
        payload=payload,
        model_name=model_name,
    )
