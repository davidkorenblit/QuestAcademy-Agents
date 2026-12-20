# דיאגרמת הצוות

> ארכיטקטורת **Hub-and-Spoke** ב-LangGraph: הסוכנים המומחים לא מדברים זה עם זה ישירות — כל התקשורת, הווטו ולולאת התיקון (עד 3 סבבים) עוברים דרך **`travel_agent`**. לכל סוכן גישה מבודדת רק ל-Tools שלו (**Tool Isolation**).

```mermaid
flowchart TD
    USER["קלט: תרחיש (s1–s4)"] --> TA["travel_agent (Orchestrator)<br/>Tool: validate_plan<br/>לולאת תיקון: round <= 3"]

    TA <-->|"1. בדיקת יעדים וחוקים (Fail-Fast)<br/>propose / veto / approve"| COMP["compliance_agent<br/>Tools: get_destination_rules,<br/>check_traveler_eligibility"]
    TA <-->|"2. תחבורה, מלונות ותקציב<br/>propose / veto / revise"| LOG["logistics_budget_agent<br/>Tools: search_transport,<br/>search_hotels, calculate_budget"]
    TA <-->|"3. לו&quot;ז יומי ו-tradeoffs<br/>propose / veto / revise"| ITIN["itinerary_agent<br/>Tool: search_activities"]

    TA --> GATE{"שער סופי:<br/>validate_plan עבר?"}
    GATE -->|"כן (approve)"| OK["פלט: status = feasible<br/>trip_plan + trace"]
    GATE -->|"לא, ו-round < 3 (revise)"| TA
    GATE -->|"לא, ומוצו 3 סבבים / אין יעד (escalate)"| INF["פלט: status = infeasible<br/>violated_constraints + question_for_human<br/>+ >=2 חלופות מאומתות"]
```
