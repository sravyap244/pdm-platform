# AWS build, Phase 8: GitHub Actions may deploy to AWS WITHOUT any stored key (OIDC).
#   GitHub proves "I am a workflow of sravyap244/pdm-platform on branch main" with a short-lived token;
#   AWS checks it against this identity provider and hands out the role pdm-github-deploy for one hour.
#   The role can do ONE job: upload the Glue job scripts to s3://pdm-artifacts-<acct>/code/ (least privilege).
# Cost: free. Can stay up.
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
  default_tags { tags = { project = "pdm", layer = "cicd", managed_by = "terraform" } }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "aws_profile" {
  type    = string
  default = "pdm"
}
variable "github_repo" {
  type    = string
  default = "sravyap244/pdm-platform"
}

data "aws_caller_identity" "me" {}
data "aws_kms_alias" "data" { name = "alias/pdm-data" }

locals {
  acct      = data.aws_caller_identity.me.account_id
  artifacts = "pdm-artifacts-${local.acct}"
}

# 1. Trust GitHub's token issuer (one per AWS account)
resource "aws_iam_openid_connect_provider" "github" {
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"]
}

# 2. The role: only workflows of YOUR repository, on the main branch, may take it
resource "aws_iam_role" "deploy" {
  name                 = "pdm-github-deploy"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = { "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com" }
        StringLike   = { "token.actions.githubusercontent.com:sub" = "repo:${var.github_repo}:ref:refs/heads/main" }
      }
    }]
  })
}

# 3. What the role may do: upload the two Glue scripts and look at the two jobs. Nothing else.
resource "aws_iam_role_policy" "deploy" {
  name = "deploy-glue-scripts"
  role = aws_iam_role.deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:PutObject", "s3:GetObject"],
      Resource = ["arn:aws:s3:::${local.artifacts}/code/glue_labels.py", "arn:aws:s3:::${local.artifacts}/code/glue_drift.py"] },
      { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Encrypt", "kms:Decrypt"], Resource = data.aws_kms_alias.data.target_key_arn },
      { Effect = "Allow", Action = ["glue:GetJob"],
      Resource = ["arn:aws:glue:${var.region}:${local.acct}:job/pdm-labels", "arn:aws:glue:${var.region}:${local.acct}:job/pdm-drift"] }
    ]
  })
}

output "role_arn" { value = aws_iam_role.deploy.arn }
output "artifacts_bucket" { value = local.artifacts }