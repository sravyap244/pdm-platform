![ci](https://github.com/sravyap244/pdm-platform/actions/workflows/ci.yml/badge.svg)

# pdm-platform

Enterprise Predictive Maintenance platform, built step by step: simulated factory machines ->
edge gateway (disk buffer + seq) -> MQTT -> Kafka -> Spark streams -> Delta Lake (Bronze / Silver / Gold)
-> AutoEncoder (anomaly) + LSTM (remaining useful life) -> FastAPI -> alerts.

Local first (WSL2 + Docker), AWS later. Setup: Python 3.11 venv (`uv pip install -r requirements.txt`),
Java 17, Docker. Start the services with `docker compose -f infra/docker/docker-compose.yml up -d`.

## Module 10: MLOps (registry, release, drift, retraining)
```
python -m scripts.drift_experiments              # X43: drift tests, windows, calibrated limits (~2-4 min)
python -m scripts.retrain_experiments            # X44: when to retrain (~2-4 min)
python -m scripts.release_demo                   # registry: champion -> challenger -> shadow -> canary -> promote -> rollback
python -m ml.pipelines.train_pipeline --family pump --kind ae     # train -> evaluate -> gates -> model card -> register
python -m ml.registry.registry list              # what is live, and the audit trail
python -m ml.monitoring.drift all                # weekly drift check (exit 1 = investigate)
python -m pytest tests/mlops -q                  # unit tests (also run by CI: .github/workflows/ci.yml)
```

## Module 11: serving, alerts, edge
```
python -m pytest tests/serving -q                # rule engine + API contract tests
python -m scripts.serving_experiments            # X41 serving mode, X42 hosting (latency per layer)
python -m scripts.serving_demo pump              # replay the test period through the API -> alerts, outbox, feedback
python -m batch.labels.build_prediction_outcomes # was each alert right? (Module 5 job, now with real events)
python -m edge.tflite.build_tflite pump          # TFLite bundle + Greengrass recipe
python -m edge.tflite.edge_scorer data/edge_bundle/pump
uvicorn serving.app:app --port 8000              # then http://localhost:8000/docs
```

## Module 12: cloud, CI/CD, BI, security
```
python -m scripts.bi_extract                     # test the Athena views in DuckDB -> data/bi/*.csv for Power BI Desktop
uvicorn serving.app:app --port 8000              # in one terminal, then in another:
python -m scripts.smoke_test http://localhost:8000
pip install python-hcl2==5.1.1 && python -m pytest tests/infra -q   # static Terraform checks
```
Terraform: infra/terraform/envs/{dev,prod} -> modules/platform -> network, s3_lake, msk, iot, ecs_api,
sagemaker, eventbridge, monitoring. Workflows: .github/workflows/{ci,ml-quality-gate,cd-prod}.yml.
Docs: docs/cicd.md, docs/security.md, docs/slos.md, docs/powerbi/.

## Module 13: interview defence
```
python -m scripts.serving_demo && python -m batch.labels.build_prediction_outcomes && python -m scripts.bi_extract
python -m scripts.log_decisions && python -m scripts.interview_cheatsheet     # -> docs/interview_cheatsheet.md
```
Alert-noise fix: alerts/rules.yaml `confirmed_hold_hours` + feedback verdict "repaired" (13.4).
