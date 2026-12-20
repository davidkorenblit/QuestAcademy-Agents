"""Deterministic compliance tools: destination rules, passport validity, and required documents."""

from __future__ import annotations

import calendar
import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, Field

from .data_loader import load_world

DestinationCode = Literal["ETH", "ATH", "LON"]


def _add_months(date_val: dt.date, months: int) -> dt.date:
    year_offset, month_zero = divmod(date_val.month - 1 + months, 12)
    year = date_val.year + year_offset
    month = month_zero + 1
    day = min(date_val.day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day)


class DestinationRulesInput(BaseModel):
    destination: DestinationCode = Field(
        ...,
        description="3-letter destination code from the travel world: 'ETH' (Eilat), 'ATH' (Athens), or 'LON' (London).",
    )


def get_destination_rules(destination: str) -> dict[str, Any]:
    """Return official rules for ONE destination from rules.json: transfer time, daily local transport cost, passport rule, and required entry documents (e.g. DOC-UK-ETA).

    Use when evaluating a destination's fixed costs, timing buffers, or entry requirements.
    Do NOT use to check individual travelers' passport expiration dates — use check_traveler_eligibility instead.
    """
    world = load_world()
    rules = world.rules
    dest_info = rules["destinations"].get(destination)
    if not dest_info:
        return {
            "ok": False,
            "error": f"Unknown destination '{destination}'. Allowed: {list(rules['destinations'].keys())}",
        }

    doc_details = [
        {"doc_id": doc_id, **rules["documents"][doc_id]}
        for doc_id in dest_info.get("documents", [])
        if doc_id in rules["documents"]
    ]

    return {
        "ok": True,
        "destination": destination,
        "name": dest_info["name"],
        "country": dest_info["country"],
        "abroad": dest_info["abroad"],
        "transfer_min": dest_info["transfer_min"],
        "flight_checkin_buffer_min": rules["timing"]["flight_checkin_buffer_min"],
        "bus_buffer_min": rules["timing"]["bus_buffer_min"],
        "local_transport_pp_per_day": dest_info["local_transport_pp_per_day"],
        "passport_rule": dest_info.get("passport"),
        "required_documents": doc_details,
    }


class TravelerEligibilityRecord(BaseModel):
    id: str = Field(..., description="Traveler ID, e.g. 'noa', 'yael'.")
    name: str = Field(..., description="Traveler display name.")
    passport_expires: str = Field(
        ...,
        description="Passport expiration date in ISO format YYYY-MM-DD, e.g. '2027-05-20'.",
    )


class TravelerEligibilityInput(BaseModel):
    destination: DestinationCode = Field(
        ...,
        description="3-letter destination code: 'ETH', 'ATH', or 'LON'.",
    )
    start_date: str = Field(..., description="Trip start date in YYYY-MM-DD format, e.g. '2027-03-14'.")
    end_date: str = Field(..., description="Trip end/departure date in YYYY-MM-DD format, e.g. '2027-03-18'.")
    travelers: list[TravelerEligibilityRecord] = Field(
        ...,
        description="List of travelers to check for passport validity and required entry documents.",
    )


def check_traveler_eligibility(
    destination: str,
    start_date: str,
    end_date: str,
    travelers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Check whether each traveler's passport satisfies destination entry rules (e.g. Schengen 3-month validity after departure for ATH, valid through stay for LON) and list required entry documents (e.g. DOC-UK-ETA) with per-person fees.

    Use before committing to a destination or when checking if a scenario is feasible/infeasible.
    Do NOT use to search flights, hotels, or activities.
    """
    world = load_world()
    rules = world.rules
    dest_info = rules["destinations"].get(destination)
    if not dest_info:
        return {
            "ok": False,
            "error": f"Unknown destination '{destination}'. Allowed: {list(rules['destinations'].keys())}",
        }

    try:
        start = dt.date.fromisoformat(start_date)
        end = dt.date.fromisoformat(end_date)
    except ValueError as exc:
        return {"ok": False, "error": f"Invalid ISO date: {exc}"}

    if end < start:
        return {"ok": False, "error": "end_date must be on or after start_date"}

    passport_rule = dest_info.get("passport")
    eligible_ids: list[str] = []
    ineligible: list[dict[str, Any]] = []

    for raw_traveler in travelers:
        traveler = raw_traveler.model_dump() if hasattr(raw_traveler, "model_dump") else raw_traveler
        tid = traveler["id"]
        name = traveler.get("name", tid)
        exp_str = traveler.get("passport_expires")
        if passport_rule is None:
            eligible_ids.append(tid)
            continue

        try:
            exp_date = dt.date.fromisoformat(exp_str)
        except Exception:
            ineligible.append(
                {
                    "traveler_id": tid,
                    "name": name,
                    "reason": f"Invalid or missing passport_expires '{exp_str}'",
                }
            )
            continue

        if passport_rule["type"] == "schengen":
            min_months = passport_rule["min_validity_months_after_departure"]
            required_until = _add_months(end, min_months)
            if exp_date < required_until:
                ineligible.append(
                    {
                        "traveler_id": tid,
                        "name": name,
                        "passport_expires": exp_str,
                        "required_until": required_until.isoformat(),
                        "reason": (
                            f"הדרכון של {name} תקף עד {exp_str}, וב-{dest_info['name']} "
                            f"נדרש תוקף עד {required_until.isoformat()} לפחות ({min_months} חודשים אחרי {end_date})"
                        ),
                    }
                )
            else:
                eligible_ids.append(tid)
        elif passport_rule["type"] == "valid_through_stay":
            if exp_date < end:
                ineligible.append(
                    {
                        "traveler_id": tid,
                        "name": name,
                        "passport_expires": exp_str,
                        "required_until": end.isoformat(),
                        "reason": f"הדרכון של {name} פג ב-{exp_str}, לפני סוף הטיול ({end_date})",
                    }
                )
            else:
                eligible_ids.append(tid)
        else:
            eligible_ids.append(tid)

    required_docs = []
    total_doc_fees_for_eligible = 0
    for doc_id in dest_info.get("documents", []):
        doc_meta = rules["documents"][doc_id]
        fee_pp = doc_meta["fee_pp_ils"]
        required_docs.append(
            {
                "doc_id": doc_id,
                "name": doc_meta["name"],
                "fee_pp_ils": fee_pp,
                "traveler_ids": list(eligible_ids),
            }
        )
        total_doc_fees_for_eligible += fee_pp * len(eligible_ids)

    return {
        "ok": True,
        "destination": destination,
        "all_eligible": len(ineligible) == 0,
        "eligible_traveler_ids": eligible_ids,
        "ineligible_travelers": ineligible,
        "required_documents": required_docs,
        "total_document_fees_ils": total_doc_fees_for_eligible,
    }


get_destination_rules.args_schema = DestinationRulesInput
check_traveler_eligibility.args_schema = TravelerEligibilityInput
