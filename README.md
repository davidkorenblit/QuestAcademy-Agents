# The Trip Quest — צוות סוכני AI לתכנון טיולים

**מה בנינו:** צוות של 4 סוכני AI בארכיטקטורת **Hub-and-Spoke** (`travel_agent`, `compliance_agent`, `logistics_budget_agent`, `itinerary_agent`) מעל 7 כלים דטרמיניסטיים ב-Python/Pydantic (Grounding מלא לפי `id`, זכות וטו מבוססת-DB, פיצול קבוצה, לולאת תיקון עד 3 סבבים, וטיפול מלא ב-`infeasible` עם חלופות מאומתות).  
**כלי ומודל:** **LangGraph** (`StateGraph`) + **Gemini API** (`gemini-3.5-flash` עם `thinking_budget=512`, תקרת טוקנים קשיחה, Step Cache ו-Circuit Breaker) + **Pydantic** ו-**pytest** (12/12 בדיקות).  
**איך מריצים:**
1. יוצרים `.env` בשורש הריפו לפי `your_solution/yourProjectCode/.env.example` עם `GEMINI_API_KEY`.
2. מתקינים תלויות: `pip install -r your_solution/yourProjectCode/requirements.txt`.
3. מריצים את כל 4 התרחישים: `python your_solution/yourProjectCode/run_all_scenarios.py s1 s2 s3 s4`.
4. מאמתים מול הבודק העצמי: `python instructions_and_data/selfValidationTool/validate.py` (**4/4 תרחישים עברו — 0 שגיאות**).
