"""Lesson 8.1: write every decision made so far into the decision log (docs/decisions/).
The numbers are the ones measured by the experiment scripts named in each entry; re-run a script, then
update its entry here (or call log_decision from the script itself).   Run:  python -m scripts.log_decisions"""
from ml.experiments.decision_log import log_decision as d

DATA = "simulated fleet, 36 machines; history 60 days (Modules 5+)"
d("X25", "Edge outage handling", {"none lost": 21600, "memory lost": "10800 + 10800 seq clashes", "disk lost": 0},
  "durable disk buffer", "only option that survives an outage AND a reboot", "outage_experiment.py")
d("X26", "Kafka key", {"random": "19,128 out of order", "plant_id": "2/48 partitions", "equipment_id": "0 out of order"},
  "equipment_id", "order per machine is what features need", "kafka_key_experiment.py")
d("X3", "Silver dedup watermark", {"1 min lost": 1836, "10 min lost": 864, "2 h lost": 0, "none": "unbounded state"},
  "2 hours", "must exceed the longest outage we stream", "watermark_experiment.py")
d("X1", "Gold window", {"30 s noise": 0.074, "1 min noise": 0.052, "5 min noise": 0.024},
  "1 minute", "30 s noisier and 2x rows; 5 min adds 4 min alert delay", "gold_experiments.py")
d("X2", "Min readings per minute", {"1": "30 bad minutes", "30": "0 bad, 96.7% kept", "50": "0 bad, 95.0% kept"},
  ">= 30 of 60", "removes all bad minutes, keeps more than 50", "gold_experiments.py")
d("X4", "Dedup key", {"event_id": "100 dups left", "(eq, seq)": "5,000 genuine removed", "(eq, ts, seq)": "0 / 0"},
  "(equipment_id, ts_device, seq)", "only key with no dups and no false removals", "dq_experiments.py")
d("X5", "Missing values", {"ffill": "445 fake alarm minutes", "drop": "0/30 degrading alarmed", "neutral+flag": "16/30, visible"},
  "neutral default + imputed flag", "no fake alarms and the dead sensor is visible", "dq_experiments.py")
d("X6", "Outliers in AE training", {"keep": "threshold x4.32, 3/30", "clip": "17/30, 1.81% healthy alarms", "remove": "12/30, 0.74%"},
  "remove robust z > 3.5 per machine, healthy training only", "fewer false alarms; never on live data", "dq_experiments.py")
d("X7", "Impossible values", {"keep": "246 fake alarms", "NULL": "4", "drop reading": "4 + 420 good values lost"},
  "NULL + reason, that channel only", "no fake alarms, no lost channels", "dq_experiments.py")
d("X31", "Failure merge window", {"none": 235, "12/24/48 h": 220}, "24 h", "dups ~2 h apart, refailures >= 102 h", "label_experiments.py")
d("X30", "Censored episodes", {"drop": "0 invented", "PM02 as failure": "364,632 invented", "ignore PM02": "348,045 invented"},
  "drop unless observed >= 168 h", "the alternatives invent answers", "label_experiments.py")
d("X14", "Split", {"random (with age)": "12.2 h (leak)", "chronological + purge": "18.1 h"}, "chronological + 168 h purge",
  "random split looks up neighbouring minutes", "split_experiments.py")
d("X32", "Split unit", {"new time": "18.1 h", "new machines": "26.9 h"}, "report both", "unseen machines ~50% harder", "split_experiments.py")
d("X8", "Feature set", {"means only": 19.7, "all 39": 18.6, "selected 14": 18.3}, "selected contract", "fewer and better", "feature_experiments.py")
d("X9", "Machine offsets", {"raw": 44.4, "global z": 45.7, "per-machine z": 22.1}, "per-machine 30-day baseline z",
  "halves error on unseen machines", "feature_experiments.py")
d("X10", "Idle periods", {"no filter": "1,230 false alarms", "running only": 0}, "running-only", "idle is not an anomaly", "feature_experiments.py")
d("X11", "Vibration bands", {"1 Hz FFT": "0.00 always", "vib_rms AUC": 0.82, "band_2x_1x AUC": 0.97}, "edge-computed 1x/2x",
  "Nyquist; bands identify looseness", "nyquist_demo.py, feature_experiments.py")
d("X12", "Trend window", {"5": 18.3, "10": 18.3, "30": 17.9}, "10 min", "within noise; faster reaction", "feature_experiments.py")
d("X13", "Scaler fit", {"all data": "0.837 (leak)", "train only": 0.737}, "train only", "no leakage", "feature_experiments.py")
d("X27", "Lag features", {"none": 18.3, "lags": 18.3, "rolling": 18.2}, "no lags", "no gain", "feature_experiments.py")
d("X29", "Selection", {"pump": "39 -> 14", "AE proxy": "0.743 -> 0.754"}, "6-step funnel", "stable, smaller, better", "selection.py")
d("X18", "Anomaly model", {"robust z": 0.989, "IsoForest": 0.276, "OC-SVM": 0.350, "PCA": 0.986, "AE (minmax)": "0.978 +/- 0.011"},
  "AE n-32-8-32-n, with robust z as baseline + fallback", "AE generalises to multivariate patterns; on simulated data the simple rule ties, so the gate requires the AE to beat it", "anomaly_experiments.py")
d("X36", "AE architecture", {"n-8-n": "0.905 +/- 0.039", "n-32-8-32-n relu": "0.890 +/- 0.079", "deeper": "0.961 +/- 0.040", "tanh": "0.944 +/- 0.001"},
  "n-32-8-32-n + minmax scaler, best of 3 seeds", "with minmax it's stable (0.978 +/- 0.011); seeds matter", "anomaly_experiments.py")
d("X28", "Scaler kind (real AE)", {"standard": "0.890 +/- 0.079", "robust": "0.903 +/- 0.035", "minmax": "0.978 +/- 0.011"},
  "minmax for the AE, standard for the LSTM", "best and most stable for the AE", "anomaly_experiments.py")
d("X35", "LSTM-AE", {"LSTM-AE": 0.955, "dense AE": 0.978}, "dense AE", "10x the parameters, no gain; harder on the edge", "anomaly_experiments.py")
d("X20", "RUL model", {"mean": "48.0", "XGBoost": "15.6 / 9.5", "ARIMA": "87.0", "LSTM": "14.2 / 4.5", "GRU": "15.2 / 5.6", "CNN": "16.9 / 9.1"},
  "LSTM 32", "best MAE and half the XGBoost error in the last 48 h", "rul_experiments.py (MAE / MAE<=48h)")
d("X21", "Loss and window", {"mse": 14.4, "mae": 14.2, "huber": 14.1, "30 min window": 14.5}, "MAE, 60 min",
  "all within 0.3 h; MAE is the simplest to explain", "rul_experiments.py")
d("X38", "LSTM size", {"16": 14.9, "32": 14.2, "64": 14.6, "2 layers": 14.8, "dropout 0": 15.4, "dropout 0.5": 14.2},
  "1 x 32, dropout 0.2", "bigger isn't better here", "rul_experiments.py")
d("X39", "Asymmetric loss", {"MAE": "14.2 h, late 19.6%, NASA 15.0", "late x2": "16.3 h, late 15.5%, NASA 11.2"},
  "MAE + late-rate gate; 2x loss kept as the lever", "trade 2 h of MAE for 4 points of late rate only if the gate fails", "rul_experiments.py")
d("X37", "Survival models", {"Cox PH": "C 0.873, MAE 17.8", "Weibull AFT": "C 0.870, MAE 18.6"}, "baseline only",
  "uses censored data properly, but LSTM is better", "rul_experiments.py")
d("X15", "Problem framing", {"classifier <48h": "PR-AUC 0.977", "AE <24h": 0.978, "LSTM": "hours, 4.5 h MAE near failure"},
  "AE + RUL", "AE needs no labels and finds new faults; RUL gives a schedule; 'within 48 h' = RUL < 48", "imbalance_experiments.py")
d("X16", "Imbalance (classifier)", {"none": 0.977, "class weights": 0.976, "undersample": 0.976, "SMOTE": 0.973, "focal": 0.985, "SMOTE before split": "0.998 (leak)"},
  "not needed (22% positives); never SMOTE before splitting", "techniques move the threshold, not the ranking", "imbalance_experiments.py")
d("X22/X40", "Tuning", {"defaults": "25.7 / 16.3", "grid 27": "25.8 / 15.5", "random 30": "25.0 / 15.1", "Optuna 30": "24.9 / 15.2"},
  "Optuna TPE with walk-forward", "best walk-forward score in the least time; gain is small (~1 h)", "tuning_experiments.py (walk-forward / test MAE)")
d("X43", "Drift detection", {"1-day PSI>0.25": "100% false alarms", "7-day PSI>0.25": "48%", "KS p<0.05": "100%",
  "7-day calibrated limits": "17%, all 5 injected drifts caught in 4-6 days", "one-pump sensor swap": "fleet watch, per-machine act"},
  "7-day windows, PSI with limits backtested on the training period, fleet + per-machine checks",
  "p-values and daily windows cry wolf; calibrated limits are quiet and still catch every drift", "drift_experiments.py")
d("X44", "Retraining policy (sensor change day 38)", {"no change": 18.6, "never": 21.4, "weekly": 23.1, "drift": 22.5,
  "performance": 21.9, "fix data": 19.8}, "drift act -> investigation; data cause -> fix data; real change -> retrain; monthly retrain",
  "label delay: retraining learns a mix of old and new sensor data and made it worse", "retrain_experiments.py (MAE h, days 30-59)")
d("X45", "Release path", {"pump AE challenger": "gates ok, +0.1% PR-AUC", "shadow": "agreement 0.76, rank corr 0.98",
  "canary 3 pumps": "same detections, no extra false alarms", "rollback": "seconds, no retraining"},
  "gates -> shadow -> canary -> human approval -> champion; never auto-promote", "offline wins must survive live data",
  "release_demo.py")
d("X41", "Serving mode", {"streaming": "3/3, 87.5 h lead, 10,368 runs/day", "batch 1 h": "3/3, 87.3 h, 864", "batch 24 h": "3/3, 70.2 h, 36",
  "on request": "no proactive alerts"}, "streaming anomaly + RUL every 15 min; batch for backfills; on-request for dashboards",
  "fast failures need minutes; each run costs ~0.5 ms", "serving_experiments.py (pump)")
d("X42", "Model hosting", {"in-process": "0.4 ms", "FastAPI HTTP": "3.1 ms", "RUL HTTP": "8.1 ms", "TFLite edge": "0.01 ms"},
  "one FastAPI container on ECS Fargate (all families + rules) + TFLite AE at the edge",
  "KB-sized models: HTTP costs more than the model; 12 SageMaker endpoints would idle", "serving_experiments.py")
d("X46", "Alert noise (13.4)", {"6 h dedup only": "16-37 alerts per failure", "hold 7 days after confirmed": "1.8-4.5, but hid the next degradation",
  "hold until repaired": "2-4.75 per failure, 26/26 detected, same lead times"}, "hold same-or-lower severity while the work order is open; release on repair",
  "the planner already knows; only an escalation adds information", "serving_demo.py + bi_extract.py (fleet replay)")
print("decision log written: docs/decisions/decision_log.md")
