# CI/CD and the test pyramid (Lesson 12.3)

## Branches
Trunk-based: `main` is always deployable and protected (CI green + 1 review; no direct pushes).
Short-lived branches `feat/...`, `fix/...`, `exp/...` (an experiment branch may never merge: its result goes
into the decision log). A release is a tag `vMAJOR.MINOR.PATCH` on main -> cd-prod.yml.
Code and models release separately: code by tag, models through the registry (Module 10). A new model needs
no deploy; a code change never silently changes a model.

## Pipelines
| Workflow | Trigger | What it proves | Time |
| --- | --- | --- | --- |
| ci.yml | every PR / push to main | code compiles, contracts unchanged, unit tests, Terraform valid, image builds | < 5 min |
| ml-quality-gate.yml | PR touching ml/, schemas/, labels, simulator | training/serving parity; pump models still pass the gates | ~ 1 h, self-hosted |
| cd-prod.yml | tag v* | image built once, scanned, deployed to dev, smoke-tested, approved, deployed to prod, smoke-tested | ~ 30 min + approval |

## Test pyramid (what exists in this repo)
| Level | Tests | Runs in |
| --- | --- | --- |
| Unit (many, fast, no data) | tests/mlops (drift maths, registry rules), tests/serving (rule engine, API with fake models) | CI |
| Contract | scripts/check_contract_hash (feature order), rules.yaml checked at load | CI, API start |
| Data | Great Expectations suites (Module 4), label gate (Module 5) | daily DAG |
| Parity / integration | tests/parity (offline features == online features), serving_demo replay | ml-quality-gate |
| Model | release gates, champion/challenger, shadow, canary (Modules 9-10) | training pipeline |
| Smoke (few, end to end) | scripts/smoke_test.py against the deployed API | cd-prod, after each deploy |

## Rollback paths
- Code: re-run cd-prod with the previous tag (images are immutable, tagged by git sha); ECS's circuit
  breaker already rolls back a deployment whose tasks never become healthy.
- Model: `ml.registry.registry rollback` + `/admin/reload` (seconds).
- Infrastructure: `terraform apply` of the previous commit; state is versioned in S3.
