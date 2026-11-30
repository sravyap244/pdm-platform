# Evaluation checklist (Lesson 9.4)

Before a model can even be considered for promotion, the person who trained it ticks every line.
The automated part is `python -m ml.evaluation.evaluate` + `python -m ml.evaluation.gates`.

## Data
- [ ] Split is chronological with a purge equal to the label horizon (24 h anomaly / 168 h RUL)
- [ ] Test period was never used for any choice (features, hyperparameters, threshold)
- [ ] Scaler fitted on training data only; scaler.json saved with the model
- [ ] Feature contract version + order_hash in meta.json match `schemas/features/contracts.lock.json`
- [ ] Label quality gate passed for the training data (`batch/quality/label_checks.py`)

## Metrics (evaluation.json)
- [ ] Row metrics: PR-AUC (anomaly) / MAE, MAE<=48h, late rate (RUL)
- [ ] Event metrics: failures detected within 7 days, median lead time, false alarms per machine-week
- [ ] Compared with the baseline stored by the training job (robust z / XGBoost)
- [ ] Errors broken down: by true-RUL bucket (bias: early or late?) and by machine (one bad machine?)
- [ ] Threshold chosen by cost (sweep p95-p99.5 x the plant's false-alarm cost), not by habit
- [ ] Uncertainty: for RUL, interval coverage if the model gives quantiles

## Gates (ml/evaluation/gates.py)
- [ ] All automated gates PASS
- [ ] Gates were NOT changed after seeing this model's results (moving the goalposts)

## Before production (Module 10-11)
- [ ] Not worse than the current champion by more than 5% on the same test period
- [ ] Shadow run: scored live traffic next to the champion for at least 7 days, no alerts sent
- [ ] Canary: 10% of machines, alert rate and precision within agreed limits
- [ ] Model card filled (purpose, data, metrics, limits, owner, rollback version)
