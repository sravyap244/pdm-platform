# AWS build, Phase 3: mock SAP (Lambda) + nightly SAP export (EventBridge) + label job (Glue) -> Athena.
# Cheap to keep: Lambda, Glue and EventBridge cost nothing while idle (a Glue run is ~1 minute of 1 DPU).
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.80" }
    archive = { source = "hashicorp/archive", version = "~> 2.6" }
  }
  backend "s3" {}
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile
  default_tags { tags = { project = "pdm", layer = "sap", managed_by = "terraform" } }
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
}

# ---------- mock SAP: Lambda ----------
resource "aws_iam_role" "sap" {
  name = "pdm-sap-mock"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy_attachment" "sap_logs" {
  role       = aws_iam_role.sap.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "sap" {
  role = aws_iam_role.sap.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"],
      Resource = ["arn:aws:s3:::${local.lake}", "arn:aws:s3:::${local.lake}/sap/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey", "kms:Encrypt"], Resource = local.kms_arn }
    ]
  })
}

data "archive_file" "sap" {
  type        = "zip"
  source_file = "${local.src}/sap_mock.py"
  output_path = "${path.module}/.build/sap_mock.zip"
}

resource "aws_cloudwatch_log_group" "sap" {
  name              = "/aws/lambda/pdm-sap-mock"
  retention_in_days = 7
}

resource "aws_lambda_function" "sap" {
  function_name    = "pdm-sap-mock"
  role             = aws_iam_role.sap.arn
  runtime          = "python3.12"
  handler          = "sap_mock.handler"
  filename         = data.archive_file.sap.output_path
  source_code_hash = data.archive_file.sap.output_base64sha256
  timeout          = 60
  memory_size      = 256
  environment { variables = { LAKE_BUCKET = local.lake } }
  depends_on = [aws_cloudwatch_log_group.sap]
}

# ---------- nightly SAP export: EventBridge schedule -> Lambda ----------
resource "aws_cloudwatch_event_rule" "export" {
  name                = "pdm-sap-nightly-export"
  schedule_expression = "cron(30 22 * * ? *)" # 22:30 UTC = 04:00 IST
}

resource "aws_cloudwatch_event_target" "export" {
  rule  = aws_cloudwatch_event_rule.export.name
  arn   = aws_lambda_function.sap.arn
  input = jsonencode({ action = "export" })
}

resource "aws_lambda_permission" "events" {
  statement_id  = "AllowEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.sap.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.export.arn
}

# ---------- label job: Glue Python shell ----------
resource "aws_iam_role" "glue" {
  name = "pdm-glue-labels"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "glue.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy_attachment" "glue_service" {
  role       = aws_iam_role.glue.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSGlueServiceRole"
}

resource "aws_iam_role_policy" "glue" {
  role = aws_iam_role.glue.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
      Resource = ["arn:aws:s3:::${local.lake}", "arn:aws:s3:::${local.lake}/*", "arn:aws:s3:::${local.artifacts}", "arn:aws:s3:::${local.artifacts}/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey", "kms:Encrypt"], Resource = local.kms_arn },
      { Effect = "Allow", Action = ["glue:*Table*", "glue:*Partition*", "glue:GetDatabase*"], Resource = "*" }
    ]
  })
}

resource "aws_s3_object" "glue_script" {
  bucket      = local.artifacts
  key         = "code/glue_labels.py"
  source      = "${local.src}/glue_labels.py"
  source_hash = filemd5("${local.src}/glue_labels.py")
}

resource "aws_glue_job" "labels" {
  name         = "pdm-labels"
  role_arn     = aws_iam_role.glue.arn
  glue_version = "3.0"
  max_capacity = 1 # 1 DPU = 16 GB RAM, enough for ~2.3 M label rows in pandas
  timeout      = 20
  command {
    name            = "pythonshell"
    python_version  = "3.9"
    script_location = "s3://${local.artifacts}/${aws_s3_object.glue_script.key}"
  }
  default_arguments = {
    "library-set"   = "analytics" # pandas, numpy, pyarrow, awswrangler preinstalled
    "--lake_bucket" = local.lake
  }
}

resource "aws_glue_trigger" "nightly" {
  name     = "pdm-labels-nightly"
  type     = "SCHEDULED"
  schedule = "cron(0 23 * * ? *)" # 23:00 UTC, 30 min after the SAP export
  actions { job_name = aws_glue_job.labels.name }
}

output "sap_lambda" { value = aws_lambda_function.sap.function_name }
output "glue_job" { value = aws_glue_job.labels.name }