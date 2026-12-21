# כללי עצירה, פסילה ופנייה לאדם

## מגבלת סבבים
* מספר הסבבים המקסימלי הוא **3** (`round <= 3`, בהתאם ל-`MAX_ROUNDS = 3` ב-`validate.py`).
* כל החזרה לתיקון בעקבות `veto` או כשל ב-`validate_plan` מעלה את `round` ב-1 ומתועדת ב-`trace` תחת `action: "revise"`.
* בסיום סבב 3, אם אין תוכנית חוקית, הלולאה נעצרת מיד — אין סבב 4.

## מתי התוכנית מוכנה (`feasible`)
התוכנית מאושרת (`action: "approve"`, `status: "feasible"`) רק כאשר **כל** התנאים מתקיימים:
1. `compliance_agent` אישר את היעד (`abroad_only`, תוקף דרכון לכל המטיילים, ומסמכים נדרשים כמו `DOC-UK-ETA`).
2. `logistics_budget_agent` אישר את התחבורה, המלונות והתקציב (כולל `local_transport` ו-`documents`, ובתוך תקציב הקבוצה + תקרות אישיות).
3. `itinerary_agent` החזיר לו"ז יומי מלא ו-`tradeoffs`.
4. שער האימות הסופי **`validate_plan`** מחזיר `valid: true` (0 שגיאות ב-Grounding, באפרים 180/30 דק' + `transfer_min`, שעות/`hours_override`, `duration_min`, חפיפות, מדרגות, צמחונות, מיטות וכרטיסים).

## מתי עוצרים ופונים לנועה (`infeasible`)
עוצרים ומסלימים (`action: "escalate"`, `status: "infeasible"`) כאשר מתקיים אחד משני התנאים:
1. **אי-היתכנות מוכחת מוקדמת (Fail-Fast):** כל היעדים ב-`destinations_allowed` נפסלו — חלקם ב-`compliance_agent` (למשל `abroad_only` או דרכון) והיתר ב-`logistics_budget_agent` (גם האופציה הזולה ביותר חורגת מהתקציב).
2. **מיצוי 3 סבבים:** מוצו 3 סבבים ועדיין `validate_plan` מחזיר שגיאות קשיחות.

במצב `infeasible`, חובה להחזיר:
* `violated_constraints`: רשימה ברורה בעברית של האילוצים המתנגשים (מבוססת ישירות על פלטי הכלים).
* `question_for_human`: שאלה אחת חדה וממוקדת לנועה (מה תבחר לשחרר).
* `alternatives`: **לפחות 2 חלופות מלאות** (כולל `transport`, `lodging`, `days`, `documents`, `budget`, `tradeoffs`), שכל אחת מציינת בשדה `relaxes` איזה אילוץ שוחרר (`budget`, `passport`, `abroad_only`, או `everyone_travels`) **ועוברת את `validate_plan` עם 0 שגיאות**.

## מה הוא לא עושה
* **לא מתפשר בשקט:** לעולם לא משמיט מטייל, לא חורג מתקציב, לא מדלג על `abroad_only` ולא מתעלם מתוקף דרכון בתוך תוכנית `feasible`.
* **לא ממציא פתרון או `id`:** לא יוצר טיסות, מלונות, פעילויות או מחירים שלא קיימים ב-`instructions_and_data/data/`.
* **לא עוקף וטו ולא מדלג על `validate_plan`:** אף תוכנית לא נכתבת ל-`outputs/` בלי שעברה אימות דטרמיניסטי.
