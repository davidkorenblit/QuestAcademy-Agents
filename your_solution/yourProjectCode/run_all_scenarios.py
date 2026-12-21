"""Stage 4 runner: executes the 4-agent LangGraph team on s1..s4 and writes outputs/."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECT_CODE = REPO_ROOT / "your_solution" / "yourProjectCode"
SCENARIOS_DIR = REPO_ROOT / "instructions_and_data" / "scenarios"
OUTPUTS_DIR = REPO_ROOT / "your_solution" / "outputs"

if str(PROJECT_CODE) not in sys.path:
    sys.path.insert(0, str(PROJECT_CODE))

from agents.base import TOKEN_BUDGET  # noqa: E402
from graph import solve_scenario  # noqa: E402
from tools import validate_plan  # noqa: E402


def main(targets: list[str], force: bool = False) -> None:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    per_scenario_cap = int(os.getenv("GEMINI_TOKEN_BUDGET", "50000"))
    total_run_cap = int(os.getenv("GEMINI_TOTAL_TOKEN_BUDGET", "200000"))
    cumulative_tokens = 0

    for sid in targets:
        scn_path = SCENARIOS_DIR / f"{sid}.json"
        scenario = json.loads(scn_path.read_text(encoding="utf-8"))
        plan_path = OUTPUTS_DIR / f"trip_plan_{sid}.json"
        trace_path = OUTPUTS_DIR / f"trace_{sid}.json"

        if not force and plan_path.exists() and trace_path.exists():
            existing = json.loads(plan_path.read_text(encoding="utf-8"))
            if validate_plan(existing, scenario)["valid"]:
                print(f"\n=== Skipping {sid} (already valid in outputs/) ===", flush=True)
                continue

        remaining_total = total_run_cap - cumulative_tokens
        if remaining_total <= 0:
            raise RuntimeError(
                f"Total run token budget reached ({cumulative_tokens:,}/{total_run_cap:,}) before {sid}"
            )
        budget_cap = min(per_scenario_cap, remaining_total)
        TOKEN_BUDGET.reset(max_tokens=budget_cap)

        print(f"\n=== Solving {sid} ({scenario['title']}) [token_budget={budget_cap:,}] ===", flush=True)
        t0 = time.time()
        plan, trace = solve_scenario(scenario)
        elapsed = time.time() - t0
        usage = TOKEN_BUDGET.summary()
        cumulative_tokens += usage["total_tokens"]

        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        trace_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        val = validate_plan(plan, scenario)
        print(
            f"Done {sid} in {elapsed:.1f}s | status={plan.get('status')} | "
            f"dest={plan.get('destination')} | valid={val['valid']} | trace_steps={len(trace)} | "
            f"tokens={usage['total_tokens']:,}/{usage['max_tokens']:,} "
            f"(in={usage['input_tokens']:,}, out={usage['output_tokens']:,}, calls={usage['calls']}) | "
            f"cumulative={cumulative_tokens:,}/{total_run_cap:,}",
            flush=True,
        )
        if val["failures"]:
            print(f"  Failures: {val['failures']}", flush=True)
        if val["warnings"]:
            print(f"  Warnings: {val['warnings']}", flush=True)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--force"]
    force_flag = "--force" in sys.argv[1:]
    chosen = args if args else ["s1", "s2", "s3", "s4"]
    main(chosen, force=force_flag)
