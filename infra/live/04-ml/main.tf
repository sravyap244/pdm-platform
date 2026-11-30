# AWS build, Phase 4: what SageMaker needs. Nothing here costs money by the hour:
# training jobs are billed per second and stop by themselves; the endpoint is created and deleted by phase4.py.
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
  default_tags { tags = { project = "pdm", layer = "ml", managed_by = "terraform" } }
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
  artifacts = "pdm-artifacts-${local.acct}"
  families  = ["pump", "conveyor", "motor", "cnc_machine", "press_machine", "robotic_welding_arm"]
  groups    = flatten([for f in local.families : [for k in ["ae", "lstm"] : "${f}-${k}"]])
}

# The identity SageMaker uses for pipelines, training jobs and endpoints
resource "aws_iam_role" "sagemaker" {
  name = "pdm-sagemaker-exec"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "sagemaker.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy_attachment" "sagemaker_full" {
  role       = aws_iam_role.sagemaker.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSageMakerFullAccess"
}

resource "aws_iam_role_policy" "sagemaker_data" {
  role = aws_iam_role.sagemaker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
      Resource = ["arn:aws:s3:::${local.artifacts}", "arn:aws:s3:::${local.artifacts}/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey", "kms:Encrypt", "kms:DescribeKey"],
      Resource = data.aws_kms_alias.data.target_key_arn },
      { Effect = "Allow", Action = "iam:PassRole", Resource = aws_iam_role.sagemaker.arn }
    ]
  })
}

# The Model Registry: one group per family and model kind = the 12 models
resource "aws_sagemaker_model_package_group" "models" {
  for_each                        = toset(local.groups)
  model_package_group_name        = "pdm-${replace(each.key, "_", "-")}"
  model_package_group_description = "PdM ${each.key} models (registered only after passing the gates)"
}

output "sagemaker_role" { value = aws_iam_role.sagemaker.arn }
output "model_groups" { value = sort([for g in aws_sagemaker_model_package_group.models : g.model_package_group_name]) }