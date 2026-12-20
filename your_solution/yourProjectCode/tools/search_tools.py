"""Deterministic search & filter tools for transport, hotels, and activities."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .data_loader import load_world

DestinationCode = Literal["ETH", "ATH", "LON"]
DayOfWeek = Literal["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
DirectionType = Literal["outbound", "return"]


class SearchTransportInput(BaseModel):
    destination: DestinationCode = Field(
        ...,
        description="3-letter destination code: 'ETH', 'ATH', or 'LON'.",
    )
    direction: DirectionType = Field(
        ...,
        description="Leg direction: 'outbound' (going to destination) or 'return' (returning to TLV).",
    )
    day_of_week: DayOfWeek = Field(
        ...,
        description="3-letter lowercase weekday: 'sun', 'mon', 'tue', 'wed', 'thu', 'fri', or 'sat'.",
    )
    max_price_pp: int | None = Field(
        default=None,
        description="Optional maximum price per person in ILS, e.g. 500.",
    )


def search_transport(
    destination: str,
    direction: str,
    day_of_week: str,
    max_price_pp: int | None = None,
) -> dict[str, Any]:
    """Return all valid flights and buses from transport.json for a destination, direction, and weekday (automatically enforcing Shabbat/day-of-week availability).

    Use when selecting outbound or return transport IDs.
    Do NOT use to check passport validity or calculate full trip budgets.
    """
    world = load_world()
    day_key = day_of_week.lower()
    matches = []
    for item in world.transport_list:
        if item["city"] != destination:
            continue
        if item["direction"] != direction:
            continue
        if day_key not in item["days"]:
            continue
        if max_price_pp is not None and item["price_pp"] > max_price_pp:
            continue
        matches.append(
            {
                "id": item["id"],
                "name": item["name"],
                "mode": item["mode"],
                "direction": item["direction"],
                "depart": item["depart"],
                "arrive": item["arrive"],
                "price_pp": item["price_pp"],
            }
        )

    matches.sort(key=lambda x: (x["price_pp"], x["depart"]))
    return {
        "ok": True,
        "destination": destination,
        "direction": direction,
        "day_of_week": day_key,
        "count": len(matches),
        "options": matches,
    }


class SearchHotelsInput(BaseModel):
    destination: DestinationCode = Field(
        ...,
        description="3-letter destination code: 'ETH', 'ATH', or 'LON'.",
    )
    max_steps: int | None = Field(
        default=None,
        description="Optional maximum allowed stairs count (e.g. 10 for a traveler with max_steps=10). Leave null for travelers without step limits.",
    )
    quiet_only: bool = Field(
        default=False,
        description="If true, return only hotels marked quiet=true.",
    )
    max_double_room_price: int | None = Field(
        default=None,
        description="Optional maximum nightly price in ILS for a double room.",
    )


def search_hotels(
    destination: str,
    max_steps: int | None = None,
    quiet_only: bool = False,
    max_double_room_price: int | None = None,
) -> dict[str, Any]:
    """Return valid hotels from hotels.json filtered by destination, stair accessibility (max_steps), quiet preference, and optional double-room price cap.

    Supports group splitting: call separately with different filters for subgroups (e.g., accessible/quiet hotel for one subgroup, budget hotel for another).
    Do NOT use to verify total lodging cost across nights — use calculate_budget instead.
    """
    world = load_world()
    matches = []
    for hotel in world.hotels_list:
        if hotel["city"] != destination:
            continue
        if max_steps is not None and hotel["steps"] > max_steps:
            continue
        if quiet_only and not hotel.get("quiet", False):
            continue
        double_price = hotel["room_price_per_night"].get("double")
        if max_double_room_price is not None and double_price is not None and double_price > max_double_room_price:
            continue
        matches.append(
            {
                "id": hotel["id"],
                "name": hotel["name"],
                "stars": hotel.get("stars"),
                "steps": hotel["steps"],
                "elevator": hotel.get("elevator"),
                "quiet": hotel.get("quiet"),
                "room_price_per_night": hotel["room_price_per_night"],
                "notes": hotel.get("notes", ""),
            }
        )

    matches.sort(key=lambda x: x["room_price_per_night"].get("double", 0))
    return {
        "ok": True,
        "destination": destination,
        "count": len(matches),
        "options": matches,
    }


class SearchActivitiesInput(BaseModel):
    destination: DestinationCode = Field(
        ...,
        description="3-letter destination code: 'ETH', 'ATH', or 'LON'.",
    )
    day_of_week: DayOfWeek = Field(
        ...,
        description="3-letter lowercase weekday: 'sun', 'mon', 'tue', 'wed', 'thu', 'fri', or 'sat'.",
    )
    max_steps: int | None = Field(
        default=None,
        description="Optional maximum allowed stairs count for participating travelers, e.g. 10.",
    )
    vegetarian_required: bool = Field(
        default=False,
        description="If true, exclude 'food' activities where vegetarian_ok is not true. Non-food activities are unaffected.",
    )
    category: str | None = Field(
        default=None,
        description="Optional activity category filter, e.g. 'nature', 'culture', 'food', 'nightlife', 'shopping'.",
    )


def search_activities(
    destination: str,
    day_of_week: str,
    max_steps: int | None = None,
    vegetarian_required: bool = False,
    category: str | None = None,
) -> dict[str, Any]:
    """Return activities from activities.json open on a given weekday (with resolved open/close hours applying hours_override), filtered by steps, vegetarian safety for food venues, and optional category.

    Supports subgroup scheduling: call with different filters for subgroups with different step/dietary/interest constraints.
    Do NOT use to check schedule overlaps or flight buffers — use validate_plan instead.
    """
    world = load_world()
    day_key = day_of_week.lower()
    matches = []
    for act in world.activities_list:
        if act["city"] != destination:
            continue
        if day_key not in act["days"]:
            continue
        if max_steps is not None and act["steps"] > max_steps:
            continue
        if category is not None and act.get("category") != category:
            continue
        if vegetarian_required and act.get("category") == "food" and not act.get("vegetarian_ok"):
            continue

        override = act.get("hours_override", {}).get(day_key)
        open_t, close_t = (override[0], override[1]) if override else (act["open"], act["close"])

        matches.append(
            {
                "id": act["id"],
                "name": act["name"],
                "category": act["category"],
                "price_pp": act["price_pp"],
                "duration_min": act["duration_min"],
                "open": open_t,
                "close": close_t,
                "steps": act["steps"],
                "quiet": act.get("quiet"),
                "vegetarian_ok": act.get("vegetarian_ok"),
                "notes": act.get("notes", ""),
            }
        )

    matches.sort(key=lambda x: (x["category"], x["price_pp"], x["id"]))
    return {
        "ok": True,
        "destination": destination,
        "day_of_week": day_key,
        "count": len(matches),
        "options": matches,
    }


search_transport.args_schema = SearchTransportInput
search_hotels.args_schema = SearchHotelsInput
search_activities.args_schema = SearchActivitiesInput
