# Lesson 12.2: SageMaker for TRAINING and the MODEL REGISTRY (serving stays on ECS, X42).
#   - one model package group per family + kind (12 groups) = the registry of Module 10 on AWS:
#     versions with status PendingManualApproval -> Approved (= champion after canary) -> Rejected
#   - the pipeline role may read gold + write artifacts, run training/processing jobs, register models;
#     it may NOT approve: approval is a separate, human role (planner / ML lead), as in Module 10
#   - an EventBridge rule on "model package state change -> Approved" tells the API to reload (/admin/reload)
variable "name" { type = string }
variable "families" { type = list(string) }
variable "gold_bucket_arn" { type = string }
variable "artifacts_bucket_arn" { type = string }
variable "kms_key_arn" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  groups = flatten([for f in var.families : [for k in ["autoencoder", "lstm-rul"] : "${f}-${k}"]])
}

resource "aws_sagemaker_model_package_group" "this" {
  for_each                        = toset(local.groups)
  model_package_group_name        = replace("${var.name}-${each.key}", "_", "-")
  model_package_group_description = "PdM ${each.key}: champion = latest Approved version"
  tags                            = var.tags
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["sagemaker.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "pipeline" {
  name               = "${var.name}-pipeline"
  assume_role_policy = data.aws_iam_policy_document.assume.json
  tags               = var.tags
}

resource "aws_iam_role_policy" "pipeline" {
  role = aws_iam_role.pipeline.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:ListBucket"], Resource = [var.gold_bucket_arn, "${var.gold_bucket_arn}/*"] },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"], Resource = [var.artifacts_bucket_arn, "${var.artifacts_bucket_arn}/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"], Resource = var.kms_key_arn },
      { Effect = "Allow", Action = ["sagemaker:CreateTrainingJob", "sagemaker:CreateProcessingJob", "sagemaker:Describe*",
      "sagemaker:CreateModelPackage", "sagemaker:AddTags"], Resource = "*" },
      { Effect = "Deny", Action = ["sagemaker:UpdateModelPackage"], Resource = "*" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:CreateLogGroup"], Resource = "*" }
    ]
  })
}

output "pipeline_role_arn" { value = aws_iam_role.pipeline.arn }
output "model_package_groups" { value = [for g in aws_sagemaker_model_package_group.this : g.model_package_group_name] }
