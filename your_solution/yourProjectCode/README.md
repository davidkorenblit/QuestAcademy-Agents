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
3. **תקינות JSON בעברית (`לו"ז`, `ש"ח`, `חו"ל`):**
   * **מה קרה:** מודל `lite` פלט מירכאות לא-מוברחות (`"`) ותווי בקרה בתוך מחרוזות עבריות (`JSONDecodeError`).
   * **התיקון:** הפעלת `response_mime_type="application/json"` בקריאות ללא כלים, `strict=False` בפרסר, והעלאת `max_output_tokens=3072`.
4. **תקציב ריצה ומכסת Free Tier:**
   * תקרת ברירת מחדל: `50,000` טוקנים לתרחיש (`GEMINI_TOKEN_BUDGET`) ו-`200,000` לכל 4 התרחישים (`GEMINI_TOTAL_TOKEN_BUDGET`), עם דילוג אוטומטי על תרחישים שכבר עברו `validate_plan`.
   * *ממצא תפעולי:* ב-Free Tier של Gemini יש מגבלה של 20 בקשות/יום למודל; בזכות ההפחתה ל-~4 קריאות לתרחיש, כל 4 התרחישים (`s1`–`s4`) נכנסים בנוחות בתוך המכסה היומית.
