"""Stage 3 standalone test runner: executes each specialist agent on its test_input.json and writes test_output.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECT_CODE = REPO_ROOT / "your_solution" / "yourProjectCode"
STAGE3_DIR = REPO_ROOT / "your_solution" / "stage3-agents"

if str(PROJECT_CODE) not in sys.path:
    sys.path.insert(0, str(PROJECT_CODE))

from agents import (  # noqa: E402
    run_compliance_agent,
    run_itinerary_agent,
    run_logistics_budget_agent,
)

SPECIALISTS = {
    "compliance-agent": run_compliance_agent,
    "logistics-budget-agent": run_logistics_budget_agent,
    "itinerary-agent": run_itinerary_agent,
}


def main(targets: list[str]) -> None:
    for folder in targets:
        runner = SPECIALISTS[folder]
        agent_dir = STAGE3_DIR / folder
        in_path = agent_dir / "test_input.json"
        out_path = agent_dir / "test_output.json"

        payload = json.loads(in_path.read_text(encoding="utf-8"))
        print(f"\n=== Running standalone Stage 3 test: {folder} ===", flush=True)
        res = runner(payload)
        out_path.write_text(
            json.dumps(res["output"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Tools called ({len(res['tool_calls'])}): {res['tool_calls']}", flush=True)
        print(f"Saved -> {out_path.relative_to(REPO_ROOT)}", flush=True)


if __name__ == "__main__":
    chosen = sys.argv[1:] if len(sys.argv) > 1 else list(SPECIALISTS.keys())
    main(chosen)
