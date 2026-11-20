# Predictive Maintenance Platform (end to end)

Built step by step: data engineering, data science and MLOps on a realistic simulated factory.

- 6 machine families, 1 reading per second, 1 feature row per machine per minute
- Streaming: MQTT -> Kafka -> Spark (Bronze / Silver / Gold) -> Redis
- Models: AutoEncoder (abnormal now?) + LSTM (hours to failure) per family
- MLOps: MLflow, quality gates, shadow -> canary rollout, drift monitoring

Status: Lesson 0.3 (setup) done. Next: the machine simulator.
