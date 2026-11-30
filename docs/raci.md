# Roles, RACI and the feedback loop (Lesson 11.5)

R = does the work, A = owns the outcome (one per row), C = consulted, I = informed.

| Activity | Data eng | Data science | ML platform (MLOps) | Maintenance planner | Technician | Plant / IT ops |
| --- | --- | --- | --- | --- | --- | --- |
| Sensors, edge gateway, ingestion running | R | I | C | I | C | A |
| Data quality checks, Gold tables, labels | A/R | C | C | I | I | I |
| Features, models, experiments, decision log | C | A/R | C | C | I | I |
| Training pipeline, registry, CI/CD, drift | C | C | A/R | I | I | C |
| Promote a model to champion | I | R | R | A (approves) | I | I |
| Alert rules (rules.yaml) | I | C | R | A | C | I |
| Respond to an alert, close the work order | I | I | I | A | R | I |
| Feedback on alerts (confirmed / NFF) | I | C | I | A | R | I |
| API / edge availability, on-call | C | I | A/R | I | I | C |
| Rollback after an incident | I | C | R | A | I | C |

## The feedback loop (how the system learns from the floor)

1. The API raises an alert, sends it to SAP (notification M2), EventBridge, PagerDuty if critical.
2. The technician inspects and answers in the app: `confirmed`, `no_fault_found` or `inconclusive`
   (`POST /v1/alerts/{id}/feedback`), and closes the SAP work order with a damage / cause code.
3. `no_fault_found` silences that rule on that machine for 24 h (no alert storm on a known-good machine).
4. Every night `batch.labels.build_prediction_outcomes` joins prediction events to work orders and failures:
   TRUE / FALSE / INCONCLUSIVE / PENDING per alert (Module 5) -> precision per family, rule, model version.
5. Weekly review (planner + data science): precision, missed failures, noisiest machines, NFF reasons.
   Results feed: the alert threshold / cost sweep (9.2), rules.yaml changes, and the next training set
   (confirmed faults become labelled examples; repeated NFF on one machine -> check its sensors).
6. Close codes must be filled: "ADJ / CLN" (adjusted, cleaned) are inconclusive and weaken every metric.
   Making the right close code the easy choice in the app is part of the ML system.
