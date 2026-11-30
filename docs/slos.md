# SLOs and cost (Lesson 12.5)

An SLO is a promise with a number; the error budget is how much of it we may break per month. When a budget
is spent, reliability work comes before new features. Alarms: infra/terraform/modules/monitoring.

| SLI (what we measure) | SLO (the promise) | Monthly error budget | Measured by |
| --- | --- | --- | --- |
| API availability: share of requests without 5xx | 99.9% | ~43 min of full outage | ALB metrics |
| API latency: p95 of /v1 requests | < 200 ms | 5% of 5-min windows above | ALB TargetResponseTime p95 |
| Data freshness: Gold behind real time | < 5 min, 99% of the time | ~7 h a month | pdm/gold_lag_seconds |
| Alert delivery: alert created -> SAP / PagerDuty | < 2 min, 99% | 1% of alerts late | outbox / EventBridge metrics |
| Edge coverage: gateways reporting in the last 10 min | 99.5% | ~3.6 h per gateway | IoT Core connectivity events |
| Model quality: precision of HIGH+ alerts (4-week rolling) | >= 80% | (a quality SLO: breach = review, not paging) | v_alert_precision_weekly |
| Detection: failures with an alert >= 24 h before | >= 70% | (quality SLO) | v_failure_detection |

## Cost drivers and levers (sizes per environment in infra/terraform/envs)
| Driver | Why it costs | Lever |
| --- | --- | --- |
| MSK brokers (3, always on) | largest fixed cost | t3.small in dev; right-size prod by partitions x throughput; MSK Serverless for spiky plants |
| NAT gateways (per AZ in prod) | hourly + per GB | VPC endpoints keep S3 / ECR / logs traffic off the NAT |
| ECS Fargate API (2-6 tasks) | vCPU-hours | autoscaling on CPU; models are KBs, 1 vCPU per task is enough (X42) |
| Spark streaming (EMR / Glue) | always-on cluster | one stateful operator per query, right-sized micro-batches; Graviton instances |
| S3 + Athena | storage, TB scanned | bronze to Glacier IR after 90 days; partitioned Delta tables; Power BI in Import mode (not DirectQuery) |
| SageMaker training | per training hour | spot training jobs, monthly cadence (X44), small models |
| CloudWatch logs | GB ingested | 30-day retention, no per-request debug logs in prod |
Prices change by region and over time: estimate with the AWS Pricing Calculator from these drivers, and tag
everything (`project`, `env`, `owner`) so Cost Explorer can split the bill per environment and component.
