# Security and governance (Lesson 12.5)

| Layer | Control | Where |
| --- | --- | --- |
| Accounts | AWS Organizations: management, security / log-archive, shared-services (ECR, CI roles), dev, prod. SCPs deny leaving the region and disabling CloudTrail | org setup |
| Identity | No IAM users for people (SSO); CI uses GitHub OIDC roles; every service has its own least-privilege role (API: read artifacts + put events; pipeline: read gold, write artifacts, CANNOT approve models) | infra/terraform/modules/* |
| Devices | One X.509 certificate per gateway; IoT policy allows publishing only to its own topic; certificates revoked per device | modules/iot |
| Network | Everything in private subnets; only the ALB is public (HTTPS, TLS 1.3 policy, allowed CIDRs = plant/office over VPN); VPC endpoints for AWS services | modules/network, ecs_api |
| Data at rest | KMS customer key (rotation on) for S3, MSK, Secrets Manager; bucket public access blocked; versioning on | modules/s3_lake, platform |
| Data in transit | TLS: device -> IoT Core, clients -> MSK, users -> ALB | modules/msk, ecs_api |
| Secrets | Secrets Manager only (API key, PagerDuty key, MSK SCRAM user); injected at runtime; never in code, images or tfvars | platform, cd-prod |
| Audit | CloudTrail (org-wide, to log-archive), S3 access logs, the model registry's event trail (who promoted what, why), every alert names its model versions | Modules 10-11 |
| Supply chain | Pinned dependencies, ECR image scan (fail on CRITICAL), immutable image tags | cd-prod.yml |
| App | API key on /v1 and /admin (behind the ALB; SSO via the ALB's OIDC integration for people), input validation (pydantic), rules.yaml expressions sandboxed | serving, alerts |

## Data governance
- Classification: sensor data = internal-operational (no personal data). Technician names in feedback = personal
  data: kept in the operational store, pseudonymised in the lake, 2 years retention.
- Ownership: Gold tables have a named owner (data engineering), models an owner (data science), rules.yaml the
  maintenance lead (docs/raci.md). Glue catalog tags record owner, classification, retention per table.
- Lineage: every model folder records data range, contract version + hash, git commit (meta.json); every
  alert records model versions and rules version; outcomes link alerts to work orders.
- Model governance: release gates written as code, human approval for champions, model cards, decision log,
  rollback in seconds.
