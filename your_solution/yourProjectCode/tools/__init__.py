"""Deterministic travel-world tools for The Trip Quest LangGraph agents."""

from __future__ import annotations

from typing import Any, Callable

from .compliance_tools import check_traveler_eligibility, get_destination_rules
from .data_loader import TravelWorld, load_world
from .search_tools import search_activities, search_hotels, search_transport
from .validation_tools import calculate_budget, validate_plan

ALL_TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "get_destination_rules": get_destination_rules,
    "check_traveler_eligibility": check_traveler_eligibility,
    "search_transport": search_transport,
    "search_hotels": search_hotels,
    "search_activities": search_activities,
    "calculate_budget": calculate_budget,
    "validate_plan": validate_plan,
}


def get_langchain_tools(tool_names: list[str] | None = None) -> list[Any]:
    """Wrap selected deterministic tools as LangChain StructuredTools for LangGraph binding.

    Supports tool isolation: pass only the subset of tool_names an agent is allowed to use.
    """
    from langchain_core.tools import StructuredTool

    names = tool_names if tool_names is not None else list(ALL_TOOLS.keys())
    wrapped = []
    for name in names:
        fn = ALL_TOOLS[name]
        wrapped.append(
            StructuredTool.from_function(
                func=fn,
                name=name,
                description=(fn.__doc__ or "").strip(),
                args_schema=getattr(fn, "args_schema", None),
            )
        )
    return wrapped


__all__ = [
    "ALL_TOOLS",
    "TravelWorld",
    "load_world",
    "get_destination_rules",
    "check_traveler_eligibility",
    "search_transport",
    "search_hotels",
    "search_activities",
    "calculate_budget",
    "validate_plan",
    "get_langchain_tools",
]
