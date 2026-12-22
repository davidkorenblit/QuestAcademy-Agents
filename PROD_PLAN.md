# PROD_PLAN.md — מעבר מ-MVP ל-Production בעלות נמוכה והגנה מקסימלית

> מסמך ארכיטקטורה תפעולית: מה הייתי משנה ומוסיף בקוד הקיים (`your_solution/yourProjectCode/`) כדי להעלות את צוות הסוכנים של **The Trip Quest** לפרודקשן אמיתי — במחיר נמוך, באמינות גבוהה, ותוך תפיסת קריסות לפני שהן מגיעות ללקוח.

---

## 1. עלות ומהירות (Cost & Latency)
* **Routing לפי מורכבות (Quick vs. Deep Mode):**
  * תרחישים פשוטים (יעד יחיד, תקציב מרווח) מנותבים למודל קל/זול (`gemini-3.5-flash-lite`) או ל-Cache.
  * תרחישים מורכבים (פיצול קבוצה, תקציב צמוד, `infeasible`) מנותבים ל-`gemini-3.5-flash` עם `thinking_budget` מבוקר (`512`).
* **שמירה על שכבת Pre-fetch + JSON קומפקטי:** כבר הוכחנו בפרויקט ירידה מ-`55,944` טוקנים לתרחיש אחד ל-`55,416` טוקנים לכל 4 התרחישים יחד (פי 3.4+ פחות). בפרודקשן מוסיפים גם **Gemini Context Caching** ל-System Prompts של הסוכנים ולנתוני קטלוג סטטיים.
* **תקציב טוקנים פר-בקשה ופר-לקוח (Per-Tenant Quotas):**
  * החלפת `TOKEN_BUDGET` הגלובלי ב-`agents/base.py` ב-Tracker שמועבר בתוך `RunnableConfig` של כל בקשה בנפרד, + Rate Limiting ב-API Gateway.

---

## 2. אבטחה והגנה (DB + Agent Guardrails)
* **Least Privilege & Read-Only First ב-DB:**
  * כל סוכני התכנון (`compliance`, `logistics_budget`, `itinerary`) מקבלים גישה ל-**Read Replica** עם הרשאות `SELECT` בלבד (אפס הרשאות `INSERT`/`UPDATE`/`DELETE`).
  * כל שאילתה ל-DB עוברת **אך ורק** דרך Tools עם Parameterized Queries וסכמת Pydantic קשיחה (אפס SQL דינמי מה-LLM).
* **Human-in-the-Loop לפני פעולות בלתי הפיכות:**
  * סוכן התכנון רק *מציע* תוכנית מאומתת. פעולות כתיבה/הזמנה/תשלום מופרדות ל-Service אחר ומופעלות **רק** אחרי אישור מפורש של המשתמש (הרחבה של `question_for_human`).
* **הגנה מ-Prompt Injection ו-Data Leakage:**
  * כל קלט חופשי מהמשתמש (בקשות, הערות) או ממקור חיצוני (תיאורי מלונות/ביקורות) מטופל כ-**Untrusted Data** (מופרד מ-System Instructions).
  * **Grounding Allowlist:** ה-Validator הסופי מאמת שכל `id`, מחיר ומסמך קיימים ב-DB האמיתי — לא ניתן להזריק פריט או מחיר פיקטיבי.
  * **Multi-Tenancy Isolation:** כל שאילתת DB וכל `thread_id` ב-Checkpointer מסוננים לפי `tenant_id` / `user_id` מה-JWT של המשתמש (לעולם לא Super-User).
  * **Secrets:** העברת מפתחות API מ-`.env` ל-Secret Manager (GCP Secret Manager / AWS Secrets Manager) עם Rotation.

---

## 3. תפיסת קריסות לפני הלקוח (Pre-flight Evals, CI & Resilience)
* **Golden Eval Suite אוטומטי ב-CI (GitHub Actions):**
  * כל PR שמשנה פרומפט (`agent.md`), Tool או מודל מריץ אוטומטית סט של 30–50 תרחישי קצה (`feasible`, `infeasible`, שבת, שנגן, פיצול מלונות, Prompt Injection, תקציב גבולי).
  * **שער מיזוג (Merge Gate):** מודד **יחד** 3 מדדים — `eval_pass_rate == 100%` (0 הפרות קשיחות ב-`validate_plan`), `p95_latency`, ו-`avg_tokens_per_scenario`. ירידה בדיוק או קפיצה בעלות חוסמת Deploy.
* **Contract & Chaos Tests (0 עלות API):**
  * הרחבת `pytest` (עם Mock LLMs) לבדיקת מקרי קצה: JSON קטוע, `503 UNAVAILABLE`, `429 RESOURCE_EXHAUSTED`, חריגת `TokenBudgetExceeded`, ולוגיקת `sanitizer.py` / `alternatives.py`.
* **Graceful Degradation (אף פעם לא Traceback ללקוח):**
  * Circuit Breaker מבוזר (ב-Redis, לא בזיכרון מקומי) עם שרשרת Fallback (`gemini-3.5-flash` → `gemini-3.5-flash-lite` → מודל גיבוי / תשובה חלקית מבוקרת).
  * אימות סופי חובה (`validate_plan`) לפני שפלט יוצא ללקוח — אם נכשל אחרי `MAX_ROUNDS`, מחזירים תשובת `infeasible` מסודרת עם חלופות במקום תוכנית שבורה.

---

## 4. Concurrency, State & Checkpointing (מעבר מ-CLI לשרת)
* **ביטול Global Mutable State ב-`agents/base.py`:**
  * העברת `TOKEN_BUDGET` ו-`_STICKY_MODEL_OVERRIDE` מתוך משתנים גלובליים ל-`State`/`RunnableConfig` פר-בקשה + Redis Circuit Breaker — כדי לתמוך באלפי בקשות מקביליות ללא התנגשות.
* **LangGraph Persistent Checkpointer:**
  * החלפת `.step_cache/` המקומי ב-**`PostgresSaver` / `RedisSaver`** של LangGraph עם `thread_id` ו-TTL — מאפשר Resume אוטומטי אחרי נפילת Pod/Worker בלי לשרוף טוקנים מחדש.
* **הרצה אסינכרונית + Progress Streaming:**
  * הפעלת הגרף ב-Worker Queue (Celery / Cloud Tasks / PubSub) עם שידור סטטוס ללקוח ב-SSE/WebSocket ("בודק דרכונים..." → "משווה מלונות..." → "מרכיב לו"ז...") — כך שגם תרחיש של 25–60 שניות מרגיש מהיר ואמין.

---

## 5. Observability & Operations (ניטור ו-Rollback)
* **Tracing מלא:** חיבור LangGraph ל-**LangSmith / OpenTelemetry** (המשך טבעי של `trace_*.json`) לניטור כל צומת, Tool Call, `veto`, `revise`, עלות וזמן תגובה.
* **התראות (Alerts):** התראה אוטומטית על עלייה בשיעור `503/429`, עלייה חריגה ב-`veto` או `infeasible`, חריגת `p95 latency`, או חריגת תקציב טוקנים יומי.
* **Prompt Versioning & Canary Rollout:** קובצי `agent.md` מנוהלים כקוד ממוספר; שינויי פרומפט עולים קודם ל-5% תעבורה (Canary) עם יכולת **Rollback מיידי** אם מדד ה-Eval או שיעור השגיאות יורד.
