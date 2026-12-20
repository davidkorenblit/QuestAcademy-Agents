"""Stage 1: Naive single-agent baseline runner (1 Gemini API call per scenario, no tools/team)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECT_CODE = REPO_ROOT / "your_solution" / "yourProjectCode"
if str(PROJECT_CODE) not in sys.path:
    sys.path.insert(0, str(PROJECT_CODE))

from tools import validate_plan  # noqa: E402

SYSTEM_PROMPT = """אתה סוכן נסיעות יחיד שמתכנן טיול קבוצתי מתוך עולם הנתונים הסגור שמצורף להודעה.
עליך להחזיר אך ורק אובייקט JSON תקין התואם לסכמת trip_plan.
חוקים כלליים:
- השתמש רק במזהים (id) שמופיעים בנתונים (transport, hotels, activities, documents).
- הקפד על כל האילוצים של המטיילים: תקציב קבוצתי ואישי, מדרגות, צמחונות, תוקף דרכונים, מסמכי כניסה, ימי פתיחה ושעות, וזמני העברה/צ'ק-אין.
- חשב את budget.total ואת by_category בהתאם לנתונים.
- מלא tradeoffs במידת הצורך.
החזר JSON בלבד ללא טקסט נוסף."""


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def run_single_agent(scenario_ids: list[str]) -> None:
    load_dotenv(REPO_ROOT / ".env")
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    client = genai.Client()

    data_dir = REPO_ROOT / "instructions_and_data" / "data"
    schema_text = _read_text(REPO_ROOT / "instructions_and_data" / "output-format" / "trip_plan.schema.json")
    world_bundle = {
        "rules": json.loads(_read_text(data_dir / "rules.json")),
        "transport": json.loads(_read_text(data_dir / "transport.json")),
        "hotels": json.loads(_read_text(data_dir / "hotels.json")),
        "activities": json.loads(_read_text(data_dir / "activities.json")),
    }

    out_dir = PROJECT_CODE / "stage1_raw_outputs"
    out_dir.mkdir(parents=True, exist_ok=True)

    for sid in scenario_ids:
        scn_path = REPO_ROOT / "instructions_and_data" / "scenarios" / f"{sid}.json"
        scenario = json.loads(_read_text(scn_path))

        user_prompt = (
            f"תכנן טיול מלא עבור התרחיש הבא:\n{json.dumps(scenario, ensure_ascii=False)}\n\n"
            f"סכמת הפלט הנדרשת:\n{schema_text}\n\n"
            f"עולם הנתונים הסגור:\n{json.dumps(world_bundle, ensure_ascii=False)}"
        )

        print(f"\n=== Running Stage 1 single agent on {sid} ({model_name}) ===")
        response = client.models.generate_content(
            model=model_name,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                temperature=0.2,
            ),
        )

        raw_text = response.text or ""
        raw_path = out_dir / f"trip_plan_{sid}.json"
        raw_path.write_text(raw_text, encoding="utf-8")

        usage = getattr(response, "usage_metadata", None)
        if usage:
            print(
                f"Tokens -> input: {getattr(usage, 'prompt_token_count', '?')}, "
                f"output: {getattr(usage, 'candidates_token_count', '?')}"
            )

        try:
            plan = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            print(f"JSON parse error: {exc}")
            continue

        result = validate_plan(plan, scenario)
        print(f"Valid: {result['valid']} | Status: {result['status']}")
        print(f"Computed budget: {result['computed_budget']}")
        print(f"Failures ({len(result['failures'])}):")
        for fail in result["failures"]:
            print(f"  - {fail}")
        if result["warnings"]:
            print(f"Warnings ({len(result['warnings'])}):")
            for warn in result["warnings"]:
                print(f"  ! {warn}")


if __name__ == "__main__":
    targets = sys.argv[1:] if len(sys.argv) > 1 else ["s2", "s3"]
    run_single_agent(targets)
