# תוכנית עבודה וארכיטקטורה — The Trip Quest (LangGraph + Gemini)

> קובץ תכנון מרכזי לפרויקט. מתעד את ההחלטות שננעלו, מה כבר הושלם, ומה נותר לביצוע שלב אחר שלב.

---

## 1. סטאק ועקרונות עבודה
* **פריימוורק:** **LangGraph** (`StateGraph`, Hub-and-Spoke) + **Gemini API** (`gemini-3.5-flash` לחיסכון בטוקנים) + **Pydantic**.
* **עקרונות מפתח:**
  1. **הפרדה קשיחה בין Tools דטרמיניסטיים ל-LLM:** ה-LLM לעולם לא מחשב מחירים/תאריכים בראש ולא מקבל קבצי JSON גולמיים גדולים.
  2. **Tool & Skill Isolation:** כל סוכן מקבל רק את ה-Tools וההנחיות שבתחום האחריות שלו.
  3. **Grounding מלא:** שימוש אך ורק ב-`id` קיימים מ-`instructions_and_data/data/` (אפס הזיות).
  4. **וטו מבוסס-DB בלבד:** כל `veto` נשען על פלט דטרמיניסטי של Tool (`check_traveler_eligibility`, `calculate_budget`, `validate_plan`).
  5. **חיסכון בטוקנים:** Fail-Fast ב-Compliance, סינון מוקדם ב-Tools, ו-2 קריאות בלבד בשלב 1 (`s2`, `s3`).

---

## 2. סטטוס המשימות

| משימה | תיאור | סטטוס |
|---|---|---|
| **משימה 1** | מיפוי הנתונים, `rules.json`, סכמת הפלט (`trip_plan.schema.json`) ו-`validate.py` | הושלם |
| **משימה 2** | בניית 7 ה-Tools הדטרמיניסטיים + בדיקות יחידה מקומיות (`8/8 passed`) | הושלם |
| **משימה 3** | תכנון 4 הסוכנים, Tool Isolation, זכויות וטו וגרף LangGraph | מתוכנן ונעול (טרם מומש) |
| **משימה 4** | כתיבת `AGENTS.md`, עדכון `.gitignore`, התקנת `langgraph` + `langchain-google-genai` ווידוא `.env` | הושלם |
| **משימה 5** | שלבים 1, 2, 3 + קוד ותיעוד שלב 4 + אופטימיזציית טוקנים (`55K → 16K`) הושלמו ✅ | נשאר מחר (אחרי איפוס מכסה יומית): הרצת `s1`–`s4`, `validate.py`, ועדכון `README.md` הראשי |

---

## 3. מה שכבר מומש (משימה 2 — 7 Tools)
תחת `your_solution/yourProjectCode/tools/` (עם חתימות Pydantic, תיאורים חדים ו-`get_langchain_tools(tool_names)`):
1. `data_loader.py` — טעינה חד-פעמית (cache) של `rules`, `transport`, `hotels`, `activities`.
2. `compliance_tools.py` — `get_destination_rules`, `check_traveler_eligibility` (שנגן 3 חודשים, תוקף בבריטניה, `DOC-UK-ETA`).
3. `search_tools.py` — `search_transport` (כולל שבת), `search_hotels` (מדרגות/שקט + תמיכה בפיצול קבוצה), `search_activities` (כולל `hours_override` וצמחונות).
4. `validation_tools.py` — `calculate_budget` (ריבוי מלונות/חדרים, חלוקת חדר לתקציב אישי, תחבורה מקומית ו-ETA), `validate_plan` (Grounding, באפרים 180/30 דק' + `transfer_min`, שעות, חפיפות, וחלופות `infeasible`).
5. `tests/test_tools.py` — 8 בדיקות יחידה שעוברות מקומית ב-0 טוקנים.

---

## 4. ארכיטקטורת הצוות והגרף (משימה 3 — נעול לביצוע עתידי)

### 4 סוכנים (Orchestrator + 3 מומחים)
| סוכן | תפקיד | Tools מבודדים | זכות וטו (מבוססת Tool) |
|---|---|---|---|
| **`travel_agent`** *(Orchestrator)* | מנהל Hub-and-Spoke, בוחר יעד מועמד, מאחד ל-`trip_plan`, מנהל עד **3 סבבים**, ומפיק `infeasible` + לפחות 2 חלופות ו-`question_for_human` | `validate_plan` | שער סופי (`approve` / `escalate`) |
| **`compliance_agent`** | בודק היתכנות חוקית: `abroad_only`, דרכונים (שנגן/בריטניה), `DOC-UK-ETA`, שבת, מדרגות וצמחונות | `get_destination_rules`, `check_traveler_eligibility` | **וטו** על דרכון, חוסר ETA, מדרגות, תזונה או שבת |
| **`logistics_budget_agent`** | בוחר תחבורה ומלונות/חדרים (כולל פיצול מלונות לשקט/נגישות/תקציב אישי) ומחשב תקציב מלא | `search_transport`, `search_hotels`, `calculate_budget` | **וטו** על חריגה מתקציב קבוצתי/אישי או חוסר מיטה/כרטיס |
| **`itinerary_agent`** | מרכיב לו"ז יומי (כולל פיצול פעילויות), מאזן רצונות (טבע/חיי לילה) ומנסח `tradeoffs` | `search_activities` | **וטו** על חפיפת שעות, פעילות סגורה (`hours_override`) או הפרת באפר |

### זרימת ה-`StateGraph` ב-LangGraph
* **State מרכזי:** `scenario`, `candidate_destination`, `compliance_report`, `logistics_draft`, `itinerary_draft`, `plan_draft`, `vetoes`, `round` (1..3), `trace` (רשומות אוטומטיות בכל צומת: `step`, `agent`, `action`, `summary`, `round`).
* **זרימה:**
  1. `travel_agent` בוחר יעד מועמד → מפעיל **`compliance_agent` ראשון (Fail-Fast)**.
  2. אם היעד חוקי → `logistics_budget_agent` → `itinerary_agent` → `travel_agent` מאחד ומריץ `validate_plan`.
  3. אם יש `veto` (או כשל ב-`validate_plan`) ו-`round < 3` → מעבר לסבב תיקון (`revise`) ממוקד בסיבת הפסילה (או החלפת יעד).
  4. אם עבר → `approve` ופלט `status: feasible`.
  5. אם מוצו 3 סבבים / אין יעד אפשרי → `escalate` ופלט `status: infeasible` עם `violated_constraints`, `question_for_human`, ולפחות 2 חלופות מלאות שעוברות את `validate_plan`.

---

## 5. הצעדים הבאים (כשנחליט להמשיך)
1. **משימה 4 (סביבה וכללים):**
   * כתיבת `AGENTS.md` בשורש הפרויקט (חוזה עבודה לסוכן כותב הקוד).
   * הוספת `building-scaling-ai-agents-v8-fixed.pptx.pdf` (ולפי הצורך קבצי טיוטה) ל-`.gitignore` לפני push.
   * התקנת `langgraph` ו-`langchain-google-genai`, ווידוא `GEMINI_API_KEY` ב-`.env`.
2. **משימה 5 (תוצרי ההגשה):**
   * **שלב 1 (`your_solution/stage1-single-agent/`):** כתיבת `prompt.md`, הרצה אחת על `s2` ואחת על `s3` (2 קריאות API בלבד), אימות ב-`validate.py` ותיעוד כשלים אמיתיים עם ציטוטים ב-`failure-log.md`.
   * **שלב 2 (`your_solution/stage2-team-design/`):** `roles.md` ו-`team-diagram.md` (Mermaid) לפי הארכיטקטורה למעלה.
   * **שלב 3 (`your_solution/stage3-agents/`):** תיקייה לכל אחד מהסוכנים עם `agent.md` (5 חלקים לפי המצגת), `test_input.json` ו-`test_output.json`.
   * **שלב 4 (`your_solution/stage4-travel-agent/` + `outputs/`):** `travel-agent.md`, `flow.md`, `rules.md`, מימוש גרף ה-LangGraph, הרצה על `s1`–`s4`, ואימות מלא עם `python instructions_and_data/selfValidationTool/validate.py`.
   * **סגירה להגשה:** עדכון `README.md` הראשי ו-`your_solution/yourProjectCode/README.md` + בדיקת ניקיון הריפו לפני `git push`.
