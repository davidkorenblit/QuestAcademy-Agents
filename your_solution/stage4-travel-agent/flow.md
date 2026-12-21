# תרשים זרימה — LangGraph StateGraph (`travel_agent`)

> כל ההודעות עוברות אך ורק דרך ה-State של **`travel_agent`** (Hub-and-Spoke). כל צומת מוסיף אוטומטית אירוע ל-`trace` (`step`, `agent`, `action`, `summary`, `round`).

```mermaid
flowchart TD
    S["קלט: תרחיש (s1–s4)"] --> COMP["1. compliance_node (Fail-Fast)<br/>Tools: get_destination_rules,<br/>check_traveler_eligibility"]
    COMP -->|"רשימת יעדים מאושרים + veto על פסולים"| SELECT["2. travel_agent: בחירת יעד מועמד"]

    SELECT -->|"אין יעד מאושר"| ESC["escalate_infeasible<br/>בניית >=2 חלופות מאומתות<br/>+ violated_constraints + question_for_human"]
    SELECT -->|"יש יעד מועמד"| LOG["3. logistics_budget_node<br/>Tools: search_transport, search_hotels,<br/>calculate_budget"]

    LOG -->|"veto תקציבי/לוגיסטי"| NEXT_DEST{"יש יעד מאושר נוסף<br/>ו-round < 3?"}
    NEXT_DEST -->|"כן (revise, round+1)"| SELECT
    NEXT_DEST -->|"לא (escalate)"| ESC

    LOG -->|"propose (בתקציב)"| ITIN["4. itinerary_node<br/>Tool: search_activities"]
    ITIN -->|"propose / veto"| GATE["5. travel_agent: איחוד + validate_plan"]

    GATE -->|"valid = true (approve)"| OK["פלט: status = feasible<br/>trip_plan + trace"]
    GATE -->|"valid = false ו-round < 3 (revise)"| ROUTE{"מקור הכשל?"}
    ROUTE -->|"תקציב / לינה / תחבורה"| LOG
    ROUTE -->|"שעות / משך / חפיפות / מדרגות / תזונה"| ITIN
    GATE -->|"valid = false ו-round == 3 (escalate)"| ESC

    ESC --> INF["פלט: status = infeasible<br/>trip_plan + trace"]
```
