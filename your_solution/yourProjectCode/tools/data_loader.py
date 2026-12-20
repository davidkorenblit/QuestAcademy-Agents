"""Deterministic data loader with in-memory caching for The Trip Quest world data."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


def _default_data_dir() -> Path:
    """Resolve instructions_and_data/data relative to the repository root."""
    # tools/ -> yourProjectCode/ -> your_solution/ -> <repo_root>
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / "instructions_and_data" / "data"


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


@dataclass(frozen=True)
class TravelWorld:
    """Immutable view of the closed travel world from instructions_and_data/data/."""

    rules: dict[str, Any]
    transport_list: list[dict[str, Any]]
    hotels_list: list[dict[str, Any]]
    activities_list: list[dict[str, Any]]
    transport_by_id: dict[str, dict[str, Any]]
    hotels_by_id: dict[str, dict[str, Any]]
    activities_by_id: dict[str, dict[str, Any]]


@lru_cache(maxsize=4)
def load_world(data_dir: str | None = None) -> TravelWorld:
    """Load and cache all travel world JSON files once per process."""
    base = Path(data_dir) if data_dir else _default_data_dir()
    rules = _load_json(base / "rules.json")
    transport_list = _load_json(base / "transport.json")
    hotels_list = _load_json(base / "hotels.json")
    activities_list = _load_json(base / "activities.json")

    return TravelWorld(
        rules=rules,
        transport_list=transport_list,
        hotels_list=hotels_list,
        activities_list=activities_list,
        transport_by_id={item["id"]: item for item in transport_list},
        hotels_by_id={item["id"]: item for item in hotels_list},
        activities_by_id={item["id"]: item for item in activities_list},
    )
