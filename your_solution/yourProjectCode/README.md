# The Trip Quest — קוד הפרויקט (LangGraph + Gemini)

צוות של 4 סוכני AI ב-**LangGraph** (`StateGraph`, Hub-and-Spoke) עם 7 כלים דטרמיניסטיים (Pydantic + Python) ומודל **`gemini-3.5-flash`** (עם Sticky Circuit Breaker ל-`gemini-3.5-flash-lite` ו-`gemini-3.6-flash` במקרה 503/429).

## איך מריצים
1. יוצרים `.env` בשורש הריפו לפי `.env.example` ומזינים `GEMINI_API_KEY`.
2. מתקינים תלויות: `pip install -r your_solution/yourProjectCode/requirements.txt`.
3. מריצים בדיקות יחידה (0 טוקנים): `python -m pytest your_solution/yourProjectCode/tests/ -v`.
4. מריצים את כל 4 התרחישים: `python your_solution/yourProjectCode/run_all_scenarios.py s1 s2 s3 s4`.
5. מאמתים את התוצרים מול הבודק הרשמי: `python instructions_and_data/selfValidationTool/validate.py`.

## לוג הנדסי: אופטימיזציית טוקנים ו-Guardrails (מה נשבר ומה תוקן)
במהלך בדיקות ההרצה על `s1` ביצענו לולאת מדידה ושיפור הנדסית מתועדת:

1. **זיהוי עומס (`503 UNAVAILABLE`) ו-Fallback חוזר:**
   * **מה קרה:** `gemini-3.5-flash` חווה עומס רגעי (`503`), ו-`gemini-2.5-flash` החזיר `404` למשתמשים חדשים. בנוסף, מעבר חד-פעמי ל-Fallback גרם לניסיונות 503 חוזרים בכל צעד.
   * **התיקון:** הוספנו **Sticky Circuit Breaker** עם Retry/Backoff על שרשרת מודלים (`gemini-3.5-flash` → `gemini-3.5-flash-lite` → `gemini-3.6-flash`) ב-`agents/base.py`.
2. **פיילוט מדידה מבוקר (`8K` טוקנים) ותפיסת "כדור שלג של ReAct":**
   * **מה קרה:** הוספנו `TokenBudgetTracker` קשיח (`TokenBudgetExceeded`) ו-`max_output_tokens`. בפיילוט `8K` ובהרצת `50K` על `s1` התגלה שהסוכן קרא לכלים **בטור** (12 קריאות) ושכפל את כל הפעילויות × 5 ימים ב-JSON מפורמט (`indent=2`) — מה שצרך **`55,944` טוקנים** (`in=48,912`) בסבב אחד בלבד!
   * **התיקון:**
     * **Pre-fetch דטרמיניסטי** בתוך צמתי ה-LangGraph (מריץ את הכלים ב-Python ב-0 טוקנים) + הסרת קריאות כלים כפולות (`tool_names_override=[]` ב-`compliance` ו-`itinerary`, ורק `calculate_budget` ב-`logistics`).
     * **דדופליקציה + JSON קומפקטי** (`separators=(',', ':')`) לפעילויות.
   * **התוצאה שנמדדה:** ירידה מ-**`55,944` טוקנים** ל-**`16,433` טוקנים בלבד** לכל סבב 1 של `s1` ב-4 קריאות (`compliance`: 2,787 | `logistics`: 8,759 | `itinerary`: 4,887) — **חיסכון של ~70% (פי 3.4 פחות טוקנים)!**
3. **תקינות JSON בעברית ו-Thinking Budget (`gemini-3.5-flash`):**
   * **מה קרה:** מודל `gemini-3.5-flash` הוא Thinking model ושרף ~2,800 טוקנים על חשיבה פנימית מתוך `max_output_tokens`, מה שחתך JSON באמצע (`JSONDecodeError`), ומודל `lite` לפעמים לא ביצע escape למירכאות בעברית (`לו"ז`, `ש"ח`).
   * **התיקון:** `thinking_budget=512` + `max_output_tokens=4096` + `response_mime_type="application/json"` + Step Cache (`.step_cache/`) + סניטייזר דטרמיניסטי (`graph/sanitizer.py`) ופיצול מודולרי של הגרף (`helpers.py`, `sanitizer.py`, `alternatives.py`, `travel_graph.py`) עם 12/12 בדיקות `pytest`.
4. **תוצאה סופית שנמדדה (כל 4 התרחישים על `gemini-3.5-flash`):**
   * `s1` (`LON`, `feasible`): `8,203` טוקנים (כולל Cache Hit) · `s2` (`ETH`, `feasible`): `11,034` טוקנים · `s3` (`LON`, `feasible`): `11,164` טוקנים · `s4` (`infeasible` + 2 חלופות מאומתות): `25,015` טוקנים.
   * **סה"כ לכל 4 התרחישים יחד: `55,416` טוקנים (`14` קריאות)** — פחות מתרחיש אחד לפני האופטימיזציה, ו-**4/4 עברו את `validate.py` עם 0 שגיאות!**
