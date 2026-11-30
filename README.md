![ci](https://github.com/sravyap244/pdm-platform/actions/workflows/ci.yml/badge.svg)

# Predictive Maintenance Platform

Hi, I'm Sravya. This is the project I built to learn how machine learning works in a real company, not
just in a notebook.

The idea is simple: **machines in a factory usually show small signs before they break.** A pump runs a
little hotter, a motor vibrates a little more. If we can spot those signs early, the maintenance team can
plan a repair days in advance instead of rushing to fix a breakdown at 3 a.m.

So I built the whole journey, from a sensor reading on a machine to a work order on a technician's list,
first on my laptop and then on real AWS.

![architecture](docs/img/architecture.png)

## What it does, in plain words

1. **The factory.** 36 machines in 6 families (pumps, motors, conveyors, CNC machines, presses and welding
   robots) across two plants. They're simulated, but they behave like real ones: they wear out, fail in
   different ways, get repaired, and the maintenance team writes messy SAP work orders about them.
2. **Getting the data out.** Each machine sends a reading every second. If the Wi-Fi drops, the gateway
   saves the readings to disk and sends them later, so nothing is lost.
3. **Cleaning it up.** A streaming pipeline removes duplicates, sets aside broken readings, and turns
   everything into one clean row per machine per minute.
4. **Learning what "about to fail" looks like.** The SAP work orders tell us when machines really broke.
   From that, every minute gets a label: how many hours were left until the next failure.
5. **Two models per machine family.** An autoencoder learns what *healthy* looks like and raises a flag
   when something looks strange. An LSTM estimates how many hours are left.
6. **Only good models go live.** Every model has to beat a simple rule and pass a set of checks. If it
   doesn't, the system quietly falls back to the simple rule. A person approves every release.
7. **From a number to an action.** A live API scores the machines. A serious warning automatically opens a
   maintenance order and sends an e-mail. Repeated warnings for the same problem are held back, so
   technicians don't get flooded.
8. **Keeping an eye on itself.** Every night it checks whether the incoming data still looks like the
   data the models learned from, and alerts me if it doesn't.
9. **Showing the value.** Managers get a Power BI dashboard: how many failures we caught, how early, and
   how often the alerts were right.

## Did it work?

On the test period, replayed through the live system:

- **Every one of the 26 failures was flagged before it happened.**
- The warning came **about 80 hours early** on average, so roughly three days to plan the repair.
- **96% of the serious alerts were right** (73 of 76).
- About **3 alerts per failure**, which keeps the noise low.

I'll be honest: the machines are simulated, so these numbers are better than a real plant would give on
day one. What I'm proud of is that everything after the simulator is real engineering, running on real
cloud services.

## How I built it

I did it in two halves.

**On my laptop (Modules 0-13).** I built every piece with local stand-ins: Mosquitto for the IoT broker,
Kafka in Docker, Spark for streaming, Delta tables for the lake, and Redis for fast lookups. For each big
choice I ran a small experiment and kept the numbers. That gave 46 experiments in total.

**On AWS (Phases 0-8).** Then I moved it to the cloud one piece at a time. Each phase is one Terraform
folder, so I could create it, test it, and destroy it again to keep costs down.

| Phase | What I added | Main AWS services |
|---|---|---|
| 0 | A safe account, a budget alarm, remote Terraform state | IAM, Budgets, S3 |
| 1 | Machine readings flowing into the cloud | IoT Core, ECS, MSK (Kafka) |
| 2 | The streaming lake: Bronze, Silver, Gold | EMR Serverless, S3, ElastiCache |
| 3 | SAP work orders turned into labels every night | Lambda, EventBridge, Glue, Athena |
| 4 | A training pipeline with a quality gate and human approval | SageMaker Pipelines, Model Registry |
| 5 | The live API, automatic work orders and e-mails | ECS, ALB, EventBridge, Lambda, SNS |
| 6 | Drift alarms, plus Airflow running the whole night | Glue, CloudWatch, Airflow, OpenLineage |
| 7 | The manager dashboard | Athena, Power BI |
| 8 | Automatic tests on every push, deploys without stored keys | GitHub Actions, OIDC |

The whole cloud build stayed within a student budget (₹2,000-5,000), because anything that charges by the
hour only ran while I was working.

## A few decisions I'm glad I tested

- **What happens when the internet drops?** In a 10-minute outage, sending without a buffer lost 21,600
  readings and an in-memory buffer lost 10,800. A disk buffer lost **none**.
- **How should Kafka split the data?** Without a key, readings for the same machine arrived out of order.
  Keying by plant overloaded 2 of 48 partitions. Keying by machine kept every machine in order.
- **How do you test a model fairly?** By splitting by time, with a one-week gap. A random split lets the
  model peek at the future and makes it look far better than it is.
- **What should happen when the data drifts?** First find out why. A broken sensor should be fixed, not
  learned, so drift opens an investigation instead of retraining automatically.
- **Why so many alerts for one problem?** One slow degradation produced 16-37 alerts. Holding repeat alerts
  while a work order is already open fixed it.

All 46 experiments are written up in [`docs/decisions/decision_log.md`](docs/decisions/decision_log.md).

## Finding your way around

| Folder | What's inside |
|---|---|
| `edge/` | The simulated factory, the gateway, and a tiny model that runs on the gateway |
| `ingestion/`, `streaming/` | MQTT to Kafka, then Spark into Bronze, Silver and Gold |
| `schemas/` | The rules data must follow, and frozen feature lists |
| `batch/` | Data-quality checks and SAP orders turned into labels |
| `ml/` | Features, models, training, evaluation, the model registry and drift checks |
| `serving/`, `alerts/` | The API and the alert rules |
| `sql/athena/`, `docs/powerbi/` | The KPI views and the dashboard |
| `infra/live/`, `aws_live/` | The real AWS build, one folder per phase |
| `airflow_local/` | Airflow in Docker, running the nightly jobs |
| `scripts/`, `tests/` | The experiments, quick checks, and automatic tests |

## Try it yourself

You'll need Python 3.11, Java 17 and Docker.

```bash
pip install -r requirements.txt
docker compose -f infra/docker/docker-compose.yml up -d   # local Kafka, MQTT and Redis

python -m edge.simulator.history --days 60   # create 60 days of machine history
python -m scripts.run_daily_labels           # turn SAP orders into labels
python -m ml.training.train_all              # train the 12 models
python -m ml.evaluation.gates                # see which models passed, and why
python -m scripts.serving_demo               # replay the test period through the API
uvicorn serving.app:app --port 8000          # open http://localhost:8000/docs
```

To deploy a phase on AWS: `.\aws_live\session.ps1 up 3`. To remove it again: `.\aws_live\session.ps1 down 3`.

## What I'd do next

With more time I'd connect real sensors and the real SAP system, run it alongside technicians for a few
weeks before letting it create work orders on its own, and split it into separate test and production
accounts.

## What I learned

Building this taught me far more than any course. The model is the small part. The hard parts are getting
honest labels, making sure nothing is lost or counted twice, deciding when a model is good enough, and
making alerts that people actually trust.

If you'd like to talk about any part of it, I'd be happy to walk you through it.

**Sravya** · [github.com/sravyap244](https://github.com/sravyap244)