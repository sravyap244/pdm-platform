# Interview cheat sheet (generated from docs/decisions/decisions.jsonl)

Every line: what I tested -> what I chose -> why. Numbers are from the scripts named, on the simulated
fleet (36 machines, 60 days). Say "in my simulation" when you quote them.

## Edge and ingestion

**X25 Edge outage handling** -> durable disk buffer
- tried: none lost: 21600; memory lost: 10800 + 10800 seq clashes; disk lost: 0
- why: only option that survives an outage AND a reboot (outage_experiment.py)

**X26 Kafka key** -> equipment_id
- tried: random: 19,128 out of order; plant_id: 2/48 partitions; equipment_id: 0 out of order
- why: order per machine is what features need (kafka_key_experiment.py)

**X3 Silver dedup watermark** -> 2 hours
- tried: 1 min lost: 1836; 10 min lost: 864; 2 h lost: 0; none: unbounded state
- why: must exceed the longest outage we stream (watermark_experiment.py)

## Gold, data quality

**X1 Gold window** -> 1 minute
- tried: 30 s noise: 0.074; 1 min noise: 0.052; 5 min noise: 0.024
- why: 30 s noisier and 2x rows; 5 min adds 4 min alert delay (gold_experiments.py)

**X2 Min readings per minute** -> >= 30 of 60
- tried: 1: 30 bad minutes; 30: 0 bad, 96.7% kept; 50: 0 bad, 95.0% kept
- why: removes all bad minutes, keeps more than 50 (gold_experiments.py)

**X4 Dedup key** -> (equipment_id, ts_device, seq)
- tried: event_id: 100 dups left; (eq, seq): 5,000 genuine removed; (eq, ts, seq): 0 / 0
- why: only key with no dups and no false removals (dq_experiments.py)

**X5 Missing values** -> neutral default + imputed flag
- tried: ffill: 445 fake alarm minutes; drop: 0/30 degrading alarmed; neutral+flag: 16/30, visible
- why: no fake alarms and the dead sensor is visible (dq_experiments.py)

**X6 Outliers in AE training** -> remove robust z > 3.5 per machine, healthy training only
- tried: keep: threshold x4.32, 3/30; clip: 17/30, 1.81% healthy alarms; remove: 12/30, 0.74%
- why: fewer false alarms; never on live data (dq_experiments.py)

**X7 Impossible values** -> NULL + reason, that channel only
- tried: keep: 246 fake alarms; NULL: 4; drop reading: 4 + 420 good values lost
- why: no fake alarms, no lost channels (dq_experiments.py)

## Labels and splits

**X31 Failure merge window** -> 24 h
- tried: none: 235; 12/24/48 h: 220
- why: dups ~2 h apart, refailures >= 102 h (label_experiments.py)

**X30 Censored episodes** -> drop unless observed >= 168 h
- tried: drop: 0 invented; PM02 as failure: 364,632 invented; ignore PM02: 348,045 invented
- why: the alternatives invent answers (label_experiments.py)

**X14 Split** -> chronological + 168 h purge
- tried: random (with age): 12.2 h (leak); chronological + purge: 18.1 h
- why: random split looks up neighbouring minutes (split_experiments.py)

**X32 Split unit** -> report both
- tried: new time: 18.1 h; new machines: 26.9 h
- why: unseen machines ~50% harder (split_experiments.py)

## Features

**X8 Feature set** -> selected contract
- tried: means only: 19.7; all 39: 18.6; selected 14: 18.3
- why: fewer and better (feature_experiments.py)

**X9 Machine offsets** -> per-machine 30-day baseline z
- tried: raw: 44.4; global z: 45.7; per-machine z: 22.1
- why: halves error on unseen machines (feature_experiments.py)

**X10 Idle periods** -> running-only
- tried: no filter: 1,230 false alarms; running only: 0
- why: idle is not an anomaly (feature_experiments.py)

**X11 Vibration bands** -> edge-computed 1x/2x
- tried: 1 Hz FFT: 0.00 always; vib_rms AUC: 0.82; band_2x_1x AUC: 0.97
- why: Nyquist; bands identify looseness (nyquist_demo.py, feature_experiments.py)

**X12 Trend window** -> 10 min
- tried: 5: 18.3; 10: 18.3; 30: 17.9
- why: within noise; faster reaction (feature_experiments.py)

**X13 Scaler fit** -> train only
- tried: all data: 0.837 (leak); train only: 0.737
- why: no leakage (feature_experiments.py)

**X27 Lag features** -> no lags
- tried: none: 18.3; lags: 18.3; rolling: 18.2
- why: no gain (feature_experiments.py)

**X28 Scaler kind (real AE)** -> minmax for the AE, standard for the LSTM
- tried: standard: 0.890 +/- 0.079; robust: 0.903 +/- 0.035; minmax: 0.978 +/- 0.011
- why: best and most stable for the AE (anomaly_experiments.py)

**X29 Selection** -> 6-step funnel
- tried: pump: 39 -> 14; AE proxy: 0.743 -> 0.754
- why: stable, smaller, better (selection.py)

## Models and evaluation

**X15 Problem framing** -> AE + RUL
- tried: classifier <48h: PR-AUC 0.977; AE <24h: 0.978; LSTM: hours, 4.5 h MAE near failure
- why: AE needs no labels and finds new faults; RUL gives a schedule; 'within 48 h' = RUL < 48 (imbalance_experiments.py)

**X16 Imbalance (classifier)** -> not needed (22% positives); never SMOTE before splitting
- tried: none: 0.977; class weights: 0.976; undersample: 0.976; SMOTE: 0.973; focal: 0.985; SMOTE before split: 0.998 (leak)
- why: techniques move the threshold, not the ranking (imbalance_experiments.py)

**X18 Anomaly model** -> AE n-32-8-32-n, with robust z as baseline + fallback
- tried: robust z: 0.989; IsoForest: 0.276; OC-SVM: 0.35; PCA: 0.986; AE (minmax): 0.978 +/- 0.011
- why: AE generalises to multivariate patterns; on simulated data the simple rule ties, so the gate requires the AE to beat it (anomaly_experiments.py)

**X20 RUL model** -> LSTM 32
- tried: mean: 48.0; XGBoost: 15.6 / 9.5; ARIMA: 87.0; LSTM: 14.2 / 4.5; GRU: 15.2 / 5.6; CNN: 16.9 / 9.1
- why: best MAE and half the XGBoost error in the last 48 h (rul_experiments.py (MAE / MAE<=48h))

**X21 Loss and window** -> MAE, 60 min
- tried: mse: 14.4; mae: 14.2; huber: 14.1; 30 min window: 14.5
- why: all within 0.3 h; MAE is the simplest to explain (rul_experiments.py)

**X22/X40 Tuning** -> Optuna TPE with walk-forward
- tried: defaults: 25.7 / 16.3; grid 27: 25.8 / 15.5; random 30: 25.0 / 15.1; Optuna 30: 24.9 / 15.2
- why: best walk-forward score in the least time; gain is small (~1 h) (tuning_experiments.py (walk-forward / test MAE))

**X35 LSTM-AE** -> dense AE
- tried: LSTM-AE: 0.955; dense AE: 0.978
- why: 10x the parameters, no gain; harder on the edge (anomaly_experiments.py)

**X36 AE architecture** -> n-32-8-32-n + minmax scaler, best of 3 seeds
- tried: n-8-n: 0.905 +/- 0.039; n-32-8-32-n relu: 0.890 +/- 0.079; deeper: 0.961 +/- 0.040; tanh: 0.944 +/- 0.001
- why: with minmax it's stable (0.978 +/- 0.011); seeds matter (anomaly_experiments.py)

**X37 Survival models** -> baseline only
- tried: Cox PH: C 0.873, MAE 17.8; Weibull AFT: C 0.870, MAE 18.6
- why: uses censored data properly, but LSTM is better (rul_experiments.py)

**X38 LSTM size** -> 1 x 32, dropout 0.2
- tried: 16: 14.9; 32: 14.2; 64: 14.6; 2 layers: 14.8; dropout 0: 15.4; dropout 0.5: 14.2
- why: bigger isn't better here (rul_experiments.py)

**X39 Asymmetric loss** -> MAE + late-rate gate; 2x loss kept as the lever
- tried: MAE: 14.2 h, late 19.6%, NASA 15.0; late x2: 16.3 h, late 15.5%, NASA 11.2
- why: trade 2 h of MAE for 4 points of late rate only if the gate fails (rul_experiments.py)

## MLOps

**X43 Drift detection** -> 7-day windows, PSI with limits backtested on the training period, fleet + per-machine checks
- tried: 1-day PSI>0.25: 100% false alarms; 7-day PSI>0.25: 48%; KS p<0.05: 100%; 7-day calibrated limits: 17%, all 5 injected drifts caught in 4-6 days; one-pump sensor swap: fleet watch, per-machine act
- why: p-values and daily windows cry wolf; calibrated limits are quiet and still catch every drift (drift_experiments.py)

**X44 Retraining policy (sensor change day 38)** -> drift act -> investigation; data cause -> fix data; real change -> retrain; monthly retrain
- tried: no change: 18.6; never: 21.4; weekly: 23.1; drift: 22.5; performance: 21.9; fix data: 19.8
- why: label delay: retraining learns a mix of old and new sensor data and made it worse (retrain_experiments.py (MAE h, days 30-59))

**X45 Release path** -> gates -> shadow -> canary -> human approval -> champion; never auto-promote
- tried: pump AE challenger: gates ok, +0.1% PR-AUC; shadow: agreement 0.76, rank corr 0.98; canary 3 pumps: same detections, no extra false alarms; rollback: seconds, no retraining
- why: offline wins must survive live data (release_demo.py)

## Serving

**X41 Serving mode** -> streaming anomaly + RUL every 15 min; batch for backfills; on-request for dashboards
- tried: streaming: 3/3, 87.5 h lead, 10,368 runs/day; batch 1 h: 3/3, 87.3 h, 864; batch 24 h: 3/3, 70.2 h, 36; on request: no proactive alerts
- why: fast failures need minutes; each run costs ~0.5 ms (serving_experiments.py (pump))

**X42 Model hosting** -> one FastAPI container on ECS Fargate (all families + rules) + TFLite AE at the edge
- tried: in-process: 0.4 ms; FastAPI HTTP: 3.1 ms; RUL HTTP: 8.1 ms; TFLite edge: 0.01 ms
- why: KB-sized models: HTTP costs more than the model; 12 SageMaker endpoints would idle (serving_experiments.py)

## Other

**X46 Alert noise (13.4)** -> hold same-or-lower severity while the work order is open; release on repair (the planner already knows; only an escalation adds information)
