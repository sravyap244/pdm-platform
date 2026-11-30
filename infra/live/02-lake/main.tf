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
  default_tags { tags = { project = "pdm", layer = "lake", managed_by = "terraform" } }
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
data "aws_vpc" "pdm" {
  tags = { Name = "pdm-vpc" }
}
data "aws_subnets" "private" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.pdm.id]
  }
  tags = { tier = "private" }
}
data "aws_security_group" "internal" {
  name   = "pdm-internal"
  vpc_id = data.aws_vpc.pdm.id
}
data "aws_kms_alias" "data" { name = "alias/pdm-data" }

locals {
  acct      = data.aws_caller_identity.me.account_id
  lake      = "pdm-lake-${local.acct}"
  artifacts = "pdm-artifacts-${local.acct}"
  kms_arn   = data.aws_kms_alias.data.target_key_arn
  kafka     = "arn:aws:kafka:${var.region}:${local.acct}"
}

resource "aws_emrserverless_application" "lake" {
  name          = "pdm-lake"
  release_label = "emr-7.5.0"
  type          = "spark"
  maximum_capacity {
    cpu    = "8 vCPU"
    memory = "40 GB"
  }
  auto_start_configuration { enabled = true }
  auto_stop_configuration {
    enabled              = true
    idle_timeout_minutes = 15
  }
  network_configuration {
    subnet_ids         = data.aws_subnets.private.ids
    security_group_ids = [data.aws_security_group.internal.id]
  }
}

resource "aws_iam_role" "emr_job" {
  name = "pdm-emr-job"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "emr-serverless.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "emr_job" {
  role = aws_iam_role.emr_job.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
      Resource = ["arn:aws:s3:::${local.lake}", "arn:aws:s3:::${local.lake}/*", "arn:aws:s3:::${local.artifacts}", "arn:aws:s3:::${local.artifacts}/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey", "kms:Encrypt"], Resource = local.kms_arn },
      { Effect = "Allow", Action = ["glue:Get*", "glue:CreateTable", "glue:UpdateTable"], Resource = "*" },
      { Effect = "Allow", Action = ["kafka-cluster:Connect", "kafka-cluster:DescribeCluster"], Resource = "${local.kafka}:cluster/pdm-kafka/*" },
      { Effect = "Allow", Action = ["kafka-cluster:DescribeTopic", "kafka-cluster:ReadData"], Resource = "${local.kafka}:topic/pdm-kafka/*" },
      { Effect = "Allow", Action = ["kafka-cluster:DescribeGroup", "kafka-cluster:AlterGroup"], Resource = "${local.kafka}:group/pdm-kafka/*" }
    ]
  })
}

resource "aws_elasticache_subnet_group" "redis" {
  name       = "pdm-redis"
  subnet_ids = data.aws_subnets.private.ids
}

resource "aws_elasticache_cluster" "redis" {
  cluster_id         = "pdm-redis"
  engine             = "redis"
  engine_version     = "7.1"
  node_type          = "cache.t4g.micro"
  num_cache_nodes    = 1
  port               = 6379
  subnet_group_name  = aws_elasticache_subnet_group.redis.name
  security_group_ids = [data.aws_security_group.internal.id]
}

data "archive_file" "code" {
  type        = "zip"
  output_path = "${path.module}/.build/pdm_code_lake.zip"
  source_dir  = "${path.module}/../../.."
  excludes = [".venv", ".venv-win", ".git", "data", "models", "mlruns", "infra", ".terraform",
  "__pycache__", "docs", "tests", "notebooks", ".pytest_cache", ".github", "sql"]
}

resource "aws_s3_object" "code" {
  bucket      = local.artifacts
  key         = "code/pdm_code_lake.zip"
  source      = data.archive_file.code.output_path
  source_hash = data.archive_file.code.output_base64sha256
}

resource "aws_s3_object" "entry" {
  bucket      = local.artifacts
  key         = "code/emr_stream.py"
  source      = "${path.module}/../../../aws_live/emr_stream.py"
  source_hash = filemd5("${path.module}/../../../aws_live/emr_stream.py")
}

output "emr_application_id" { value = aws_emrserverless_application.lake.id }
output "emr_job_role_arn" { value = aws_iam_role.emr_job.arn }
output "redis_host" { value = aws_elasticache_cluster.redis.cache_nodes[0].address }
