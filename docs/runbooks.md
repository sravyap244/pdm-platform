# Runbooks (Lesson 11.5)

Short, tested steps for the on-call engineer. Each starts with how you notice, ends with how you know it is fixed.

## R1. Alert storm (many alerts in minutes)
- Notice: `pdm_alerts_total{stat="new"}` jumps; PagerDuty pages repeatedly; planners call.
- Check: `GET /v1/alerts?status=OPEN` grouped by family and rule. One family, all machines -> a data or model
  problem, not 30 simultaneous failures. One machine -> probably real, leave it.
- Check drift: `python -m ml.monitoring.drift <family>`; check data quality (imputed share in the alerts).
- Act: if data: fix ingestion; if a new model: roll back (R2). Temporarily raise the rule's threshold in
  rules.yaml only with the maintenance lead's OK (it is their trade-off).
- Fixed when: new alerts per hour back to the usual level, and the storm's alerts are closed as NFF.

## R2. Roll back a model
- `python -m ml.registry.registry rollback <family> <kind> "<reason>"`, then `POST /admin/reload`.
- Edge: deploy the previous Greengrass component version to the plant's thing group.
- Fixed when: `GET /models` shows the previous version; alerts per hour normal; incident noted in the registry.

## R3. API down or slow
- Notice: `/health` or `/ready` fails on the load balancer; p95 latency alarm.
- `/ready` 503 lists the families without a model and the errors: usually a model folder or the registry
  file missing after a deploy. Fix the artifact, `POST /admin/reload`.
- Meanwhile the edge scorers still alert locally, and the edge buffer keeps all data (Module 2): no data lost.

## R4. A sensor is dead (data_quality alerts)
- The `data_quality` rule fires when > 50% of a machine's features are defaults. Model alerts for that
  machine are suppressed meanwhile (a model reading defaults is guessing).
- Create a work order for the sensor; check the edge gateway logs; nothing to change in the models.

## R5. Drift check says "act"
- It opens an investigation, not a retrain (X44). Fleet-wide: new product mix, pipeline change, unit change?
  One machine: sensor swapped or recalibrated? If data: fix the data / reset the machine's baseline.
  If the process really changed: `python -m ml.pipelines.train_pipeline ...`, then shadow -> canary -> approval.
