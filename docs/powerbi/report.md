# Power BI report: PdM fleet health (Lesson 12.4)

**Connection.** Power BI Service -> Amazon Athena connector (ODBC, IAM role `pdm-bi-reader`: read-only on the
gold views and the Athena results bucket). **Import mode**, refreshed every 3 hours (a Pro licence allows 8 scheduled refreshes a
day; hourly needs Premium / Premium Per User, which allows 48). Why not DirectQuery: every visual would run an Athena query (paid per TB
scanned, seconds of latency); the views are small, so importing them is cheaper and faster. Live machine
status is NOT in Power BI: it is the API's dashboard tile (GET /v1/machines/{id}/status), seconds fresh.

**Local test.** `python -m scripts.bi_extract` -> `data/bi/*.csv` -> Power BI Desktop: Get data -> Text/CSV,
load the five files, create the Calendar table (`Calendar = CALENDARAUTO()`), the relationships and the
measures in measures.dax.

## Pages

| Page | Audience | Visuals |
| --- | --- | --- |
| 1. Fleet overview | Plant manager | KPI cards: Detection Rate, Median Lead Time, Precision (coloured by Precision Status), Alerts per Failure; table v_fleet_kpi by family; slicers plant, family, month |
| 2. Alerts | Maintenance planner | Column chart alerts per week by severity; matrix family x rule_id with Precision; table of open alerts (alert_id, machine, action, age) |
| 3. Failures and lead time | Reliability engineer | Scatter: lead_time_h per failure by family; list of MISSED failures (detected = 0) with root cause |
| 4. Maintenance mix | Plant manager, finance | Stacked columns per month: breakdowns / preventive / predictive; line: Breakdown Repair Hours |
| 5. Model health | ML team | Precision per week by model_versions; Inconclusive Share (close-code quality); rules_version changes |

## Row-level security
Role `Plant` with the DAX filter `[plant_id] = USERPRINCIPALNAME()`-mapped through a small `UserPlant` table:
a Chennai planner sees only Chennai machines. Managers are in no role (see everything).

## What the numbers say on our replay
Detection 100% (26/26 failures), median lead 78-161 h, precision ~99%, but **16-37 HIGH+ alerts per failure**.
The 6-hour dedup re-opens an alert every 6 h during a multi-day degradation. That is alert fatigue waiting
to happen: next change = dedup per *episode* (open until a technician closes it), reviewed with maintenance.
