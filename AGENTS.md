# AGENTS.md — חוזה עבודה לסוכני כותבי קוד (The Trip Quest)

קובץ זה מגדיר את כללי הברזל, הארכיטקטורה ושיטת העבודה עבור כל סוכן AI שכותב קוד או מסמכים בריפו הזה.

---

## 1. גבולות ברזל (Non-Negotiable Guardrails)
1. **אסור לשנות את `instructions_and_data/`:** התיקייה היא לקריאה בלבד. כל הפתרון נכתב תחת `your_solution/` (וכן `PLAN.md`, `AGENTS.md`, `README.md`, `.gitignore`).
2. **אבטחת מפתחות (Public Repo):** הריפו ציבורי. לעולם אין לכתוב מפתחות API בקוד, בתיעוד, בלוגים או בקובצי בדיקה. טוענים את `GEMINI_API_KEY` אך ורק מ-`.env` (שמוחרג ב-`.gitignore`), ומעדכנים רק שמות משתנים ב-`your_solution/yourProjectCode/.env.example`.
3. **שמירה על טוקנים:**
   * מודל ברירת מחדל: **`gemini-3.5-flash`** (ניתן להחלפה דרך משתנה סביבה `GEMINI_MODEL`).
   * אין לשלוח ל-LLM קבצי JSON גולמיים גדולים מהנתונים כשקיים Tool דטרמיניסטי שמסנן אותם.
   * לפני כל הרצת LLM משמעותית (או שינוי שמגדיל מספר קריאות), לוודא שהשינוי מוצדק ומינימלי.
4. **תכנון לפני ביצוע:** מתיישרים תמיד עם [PLAN.md](PLAN.md). לפני שינוי ארכיטקטוני מהותי — מתייעצים קצר עם המשתמש.

---

## 2. ארכיטקטורת המערכת (LangGraph + Gemini)
* **שכבת הכלים הדטרמיניסטיים (`your_solution/yourProjectCode/tools/`):**
  * 7 כלים טהורים ב-Python עם חתימות Pydantic ותיאורים חדים (כולל "מתי להשתמש" ו"מתי לא להשתמש"):
    `get_destination_rules`, `check_traveler_eligibility`, `search_transport`, `search_hotels`, `search_activities`, `calculate_budget`, `validate_plan`.
  * **ה-LLM לא מחשב תקציבים, לא בודק תאריכים בראש, ולא ממציא `id`.**
  * חובה לתמוך בפיצול קבוצה (מלונות שונים, חדרים שונים, טיסות/פעילויות לתתי-קבוצות).
* **שכבת הסוכנים (`LangGraph StateGraph`, Hub-and-Spoke):**
  * 4 סוכנים בלבד עם **Tool & Skill Isolation** (`get_langchain_tools(tool_names)`):
    1. `travel_agent` (Orchestrator) → `validate_plan`
    2. `compliance_agent` (Fail-Fast + Veto) → `get_destination_rules`, `check_traveler_eligibility`
    3. `logistics_budget_agent` (Veto) → `search_transport`, `search_hotels`, `calculate_budget`
    4. `itinerary_agent` (Veto) → `search_activities`
  * **וטו מבוסס-DB בלבד:** כל `veto` חייב להתבסס על פלט דטרמיניסטי של Tool.
  * **לולאת תיקון:** עד 3 סבבים (`round <= 3`). אם אין פתרון חוקי — עוצרים ומחזירים `status: infeasible` עם `violated_constraints` (בעברית), `question_for_human`, ולפחות 2 חלופות מלאות עם `relaxes` שעוברות את `validate_plan`.
  * **Trace אוטומטי:** כל צומת ב-LangGraph מוסיף רשומה ל-`state["trace"]` (`step`, `agent`, `action`, `summary`, `round`).

---

## 3. מבנה Spec לסוכנים (לפי מצגת ההכנה)
כל קובץ `agent.md` ב-`your_solution/stage3-agents/` (ו-`travel-agent.md` ב-`stage4`) יכלול 5 חלקים ברורים:
1. **Role & Goal** (כולל הגדרה ברורה של מה זה Done).
2. **Rules, Limits & Guardrails** (כולל Grounding לפי `id` וזכות הווטו).
3. **Tool Guidance** (מתי לקרוא לכל כלי, ומה לעשות כשכלי מחזיר שגיאה או רשימה ריקה).
4. **Output Format** (מבנה JSON צפוי).
5. **Examples** (2 דוגמאות תקינות + דוגמת קצה / פסילה אחת).

---

## 4. בדיקות ואימות חובה (Verification)
* לאחר כל שינוי ב-Tools או בקוד: להריץ `python -m pytest your_solution/yourProjectCode/tests/ -v`.
* לאחר הפקת תוצרים ב-`your_solution/outputs/`: להריץ `python instructions_and_data/selfValidationTool/validate.py` ולוודא 0 שגיאות.
* לתעד כשלים ותיקונים אמיתיים (בפרט ב-`your_solution/stage1-single-agent/failure-log.md`).
