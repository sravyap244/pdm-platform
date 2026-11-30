# AWS build, Phase 6a: nightly drift check -> CloudWatch metrics + dashboard -> alarm -> e-mail.
#   Glue job pdm-drift (23:30 UTC, after the labels) -> PdM/Drift MaxPSI + FeaturesOverLimit per family
#   6 alarms "pdm-drift-<family>" (FeaturesOverLimit >= 1) -> SNS pdm-ops -> your e-mail (ALARM and back to OK)
# Cost: no hourly charges. Alarms ~USD 0.10 each per month, a Glue run ~Rs 0.6. Can stay up.
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.80" }
  }
  backend "s3" {}
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile
  default_tags { tags = { project = "pdm", layer = "ops", managed_by = "terraform" } }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "aws_profile" {
  type    = string
  default = "pdm"
}

data "aws_caller_identity" "me" {}
data "aws_kms_alias" "data" { name = "alias/pdm-data" }

locals {
  acct      = data.aws_caller_identity.me.account_id
  lake      = "pdm-lake-${local.acct}"
  artifacts = "pdm-artifacts-${local.acct}"
  kms_arn   = data.aws_kms_alias.data.target_key_arn
  src       = "${path.module}/../../../aws_live"
  email     = regex("alert_email\\s*=\\s*\"([^\"]+)\"", file("${path.module}/../00-bootstrap/terraform.tfvars"))[0]
  families  = ["pump", "conveyor", "motor", "cnc_machine", "press_machine", "robotic_welding_arm"]
}

# ---------------- the drift job ----------------
resource "aws_iam_role" "drift" {
  name = "pdm-glue-drift"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "glue.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy_attachment" "drift_service" {
  role       = aws_iam_role.drift.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSGlueServiceRole"
}

resource "aws_iam_role_policy" "drift" {
  role = aws_iam_role.drift.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject"],
      Resource = ["arn:aws:s3:::${local.artifacts}/drift/*", "arn:aws:s3:::${local.artifacts}/code/*", "arn:aws:s3:::${local.lake}/gold/drift_current/*"] },
      { Effect = "Allow", Action = ["s3:PutObject"], Resource = "arn:aws:s3:::${local.lake}/gold/drift_reports/*" },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey", "kms:Encrypt"], Resource = local.kms_arn },
      { Effect = "Allow", Action = ["cloudwatch:PutMetricData"], Resource = "*" }
    ]
  })
}

resource "aws_s3_object" "drift_script" {
  bucket      = local.artifacts
  key         = "code/glue_drift.py"
  source      = "${local.src}/glue_drift.py"
  source_hash = filemd5("${local.src}/glue_drift.py")
}

resource "aws_glue_job" "drift" {
  name         = "pdm-drift"
  role_arn     = aws_iam_role.drift.arn
  glue_version = "3.0"
  max_capacity = 0.0625 # 1/16 DPU: a few MB of data
  timeout      = 15
  command {
    name            = "pythonshell"
    python_version  = "3.9"
    script_location = "s3://${local.artifacts}/${aws_s3_object.drift_script.key}"
  }
  default_arguments = {
    "library-set"        = "analytics"
    "--lake_bucket"      = local.lake
    "--artifacts_bucket" = local.artifacts
  }
}

resource "aws_glue_trigger" "drift_nightly" {
  name     = "pdm-drift-nightly"
  type     = "SCHEDULED"
  schedule = "cron(30 23 * * ? *)" # 23:30 UTC, after the label job (23:00)
  actions { job_name = aws_glue_job.drift.name }
}

# ---------------- alarm -> e-mail ----------------
resource "aws_sns_topic" "ops" { name = "pdm-ops" }

resource "aws_sns_topic_subscription" "ops_email" {
  topic_arn = aws_sns_topic.ops.arn
  protocol  = "email"
  endpoint  = local.email
}

resource "aws_cloudwatch_metric_alarm" "drift" {
  for_each            = toset(local.families)
  alarm_name          = "pdm-drift-${each.key}"
  alarm_description   = "Data drift on ${each.key}: at least one feature is above its calibrated PSI limit. Investigate before retraining (Lesson 10.6)."
  namespace           = "PdM/Drift"
  metric_name         = "FeaturesOverLimit"
  dimensions          = { Family = each.key }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  treat_missing_data  = "ignore" # no new run = keep the last state
  alarm_actions       = [aws_sns_topic.ops.arn]
  ok_actions          = [aws_sns_topic.ops.arn]
}

resource "aws_cloudwatch_dashboard" "ops" {
  dashboard_name = "pdm-ops"
  dashboard_body = jsonencode({
    widgets = [
      { type = "metric", x = 0, y = 0, width = 12, height = 7, properties = {
        title = "Drift: worst feature PSI per family (textbook watch line 0.15)", region = var.region, stat = "Maximum", period = 300,
        metrics = [for f in local.families : ["PdM/Drift", "MaxPSI", "Family", f]]
        annotations = { horizontal = [{ label = "PSI 0.15", value = 0.15 }] }
      } },
      { type = "metric", x = 12, y = 0, width = 12, height = 7, properties = {
        title = "Drift: features above their calibrated limit (alarm at 1)", region = var.region, stat = "Maximum", period = 300,
        metrics = [for f in local.families : ["PdM/Drift", "FeaturesOverLimit", "Family", f]]
        annotations = { horizontal = [{ label = "alarm", value = 1 }] }
      } },
      { type = "alarm", x = 0, y = 7, width = 24, height = 3, properties = {
        title = "Drift alarms", alarms = [for a in aws_cloudwatch_metric_alarm.drift : a.arn]
      } }
    ]
  })
}

output "dashboard" { value = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/pdm-ops" }
output "alert_email" { value = local.email }