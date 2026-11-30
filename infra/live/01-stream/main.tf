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
  default_tags { tags = { project = "pdm", layer = "stream", managed_by = "terraform" } }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "aws_profile" {
  type    = string
  default = "pdm"
}
variable "partitions" {
  type    = number
  default = 12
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
data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.pdm.id]
  }
  tags = { tier = "public" }
}
data "aws_route_table" "private" {
  vpc_id = data.aws_vpc.pdm.id
  tags   = { Name = "pdm-private" }
}
data "aws_security_group" "internal" {
  name   = "pdm-internal"
  vpc_id = data.aws_vpc.pdm.id
}
data "aws_kms_alias" "data" { name = "alias/pdm-data" }
data "aws_iot_endpoint" "ats" { endpoint_type = "iot:Data-ATS" }

locals {
  acct      = data.aws_caller_identity.me.account_id
  artifacts = "pdm-artifacts-${local.acct}"
  kms_arn   = data.aws_kms_alias.data.target_key_arn
  iot_arn   = "arn:aws:iot:${var.region}:${local.acct}"
}

resource "aws_eip" "nat" { domain = "vpc" }

resource "aws_nat_gateway" "this" {
  allocation_id = aws_eip.nat.id
  subnet_id     = sort(data.aws_subnets.public.ids)[0]
  tags          = { Name = "pdm-nat" }
}

resource "aws_route" "private_default" {
  route_table_id         = data.aws_route_table.private.id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this.id
}

resource "aws_msk_serverless_cluster" "kafka" {
  cluster_name = "pdm-kafka"
  vpc_config {
    subnet_ids         = data.aws_subnets.private.ids
    security_group_ids = [data.aws_security_group.internal.id]
  }
  client_authentication {
    sasl {
      iam { enabled = true }
    }
  }
}

resource "aws_iot_thing" "gateway" { name = "pdm-gateway-laptop" }

resource "aws_iot_certificate" "gateway" { active = true }
resource "aws_iot_certificate" "bridge" { active = true }

resource "aws_iot_policy" "gateway" {
  name = "pdm-gateway"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "iot:Connect", Resource = "${local.iot_arn}:client/pdm-gateway-*" },
      { Effect = "Allow", Action = "iot:Publish", Resource = "${local.iot_arn}:topic/pdm/*" }
    ]
  })
}

resource "aws_iot_policy" "bridge" {
  name = "pdm-bridge"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "iot:Connect", Resource = "${local.iot_arn}:client/pdm-bridge-*" },
      { Effect = "Allow", Action = "iot:Subscribe", Resource = "${local.iot_arn}:topicfilter/pdm/*" },
      { Effect = "Allow", Action = "iot:Receive", Resource = "${local.iot_arn}:topic/pdm/*" }
    ]
  })
}

resource "aws_iot_policy_attachment" "gateway" {
  policy = aws_iot_policy.gateway.name
  target = aws_iot_certificate.gateway.arn
}

resource "aws_iot_policy_attachment" "bridge" {
  policy = aws_iot_policy.bridge.name
  target = aws_iot_certificate.bridge.arn
}

resource "aws_iot_thing_principal_attachment" "gateway" {
  thing     = aws_iot_thing.gateway.name
  principal = aws_iot_certificate.gateway.arn
}

resource "aws_secretsmanager_secret" "iot" {
  for_each                = { gateway = aws_iot_certificate.gateway, bridge = aws_iot_certificate.bridge }
  name                    = "pdm/iot/${each.key}"
  kms_key_id              = local.kms_arn
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "iot" {
  for_each  = { gateway = aws_iot_certificate.gateway, bridge = aws_iot_certificate.bridge }
  secret_id = aws_secretsmanager_secret.iot[each.key].id
  secret_string = jsonencode({
    certificate_pem = each.value.certificate_pem
    private_key     = each.value.private_key
    endpoint        = data.aws_iot_endpoint.ats.endpoint_address
  })
}

data "archive_file" "code" {
  type        = "zip"
  output_path = "${path.module}/.build/pdm_code.zip"
  source_dir  = "${path.module}/../../.."
  excludes = [".venv", ".venv-win", ".git", "data", "models", "mlruns", "infra", ".terraform",
  "__pycache__", "docs", "tests", "notebooks", ".pytest_cache", ".github", "sql"]
}

resource "aws_s3_object" "code" {
  bucket      = local.artifacts
  key         = "code/pdm_code.zip"
  source      = data.archive_file.code.output_path
  source_hash = data.archive_file.code.output_base64sha256
}

resource "aws_cloudwatch_log_group" "bridge" {
  name              = "/pdm/bridge"
  retention_in_days = 7
  kms_key_id        = local.kms_arn
}

resource "aws_ecs_cluster" "pdm" { name = "pdm" }

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "exec" {
  name               = "pdm-ecs-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "exec" {
  role       = aws_iam_role.exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "exec_kms" {
  role = aws_iam_role.exec.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
  { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"], Resource = local.kms_arn }] })
}

resource "aws_iam_role" "bridge" {
  name               = "pdm-bridge-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "bridge" {
  role = aws_iam_role.bridge.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["kafka-cluster:Connect", "kafka-cluster:DescribeCluster"], Resource = aws_msk_serverless_cluster.kafka.arn },
      { Effect = "Allow", Action = ["kafka-cluster:CreateTopic", "kafka-cluster:DescribeTopic", "kafka-cluster:WriteData"],
      Resource = "arn:aws:kafka:${var.region}:${local.acct}:topic/pdm-kafka/*" },
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = aws_secretsmanager_secret.iot["bridge"].arn },
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = "arn:aws:s3:::${local.artifacts}/code/*" },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = local.kms_arn }
    ]
  })
}

resource "aws_ecs_task_definition" "bridge" {
  family                   = "pdm-bridge"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.exec.arn
  task_role_arn            = aws_iam_role.bridge.arn
  container_definitions = jsonencode([{
    name      = "bridge"
    image     = "public.ecr.aws/docker/library/python:3.11-slim"
    essential = true
    command = ["sh", "-c", join(" && ", [
      "pip install --quiet --no-cache-dir boto3 paho-mqtt==2.1.0 kafka-python==2.2.15 aws-msk-iam-sasl-signer-python certifi",
      "python -c \"import boto3,io,os,zipfile; zipfile.ZipFile(io.BytesIO(boto3.client('s3').get_object(Bucket=os.environ['CODE_BUCKET'],Key=os.environ['CODE_KEY'])['Body'].read())).extractall('/app')\"",
      "cd /app && python -m aws_live.bridge"
    ])]
    environment = [
      { name = "AWS_REGION", value = var.region },
      { name = "CODE_BUCKET", value = local.artifacts },
      { name = "CODE_KEY", value = aws_s3_object.code.key },
      { name = "CODE_VERSION", value = data.archive_file.code.output_base64sha256 },
      { name = "MSK_BOOTSTRAP", value = aws_msk_serverless_cluster.kafka.bootstrap_brokers_sasl_iam },
      { name = "IOT_CERT_SECRET", value = aws_secretsmanager_secret.iot["bridge"].name },
      { name = "TOPIC", value = "raw.v1" },
      { name = "PARTITIONS", value = tostring(var.partitions) }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = { "awslogs-group" = aws_cloudwatch_log_group.bridge.name, "awslogs-region" = var.region,
      "awslogs-stream-prefix" = "bridge" }
    }
  }])
}

resource "aws_ecs_service" "bridge" {
  name            = "pdm-bridge"
  cluster         = aws_ecs_cluster.pdm.id
  task_definition = aws_ecs_task_definition.bridge.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets         = data.aws_subnets.private.ids
    security_groups = [data.aws_security_group.internal.id]
  }
  depends_on = [aws_route.private_default, aws_secretsmanager_secret_version.iot]
}

output "iot_endpoint" { value = data.aws_iot_endpoint.ats.endpoint_address }
output "kafka_bootstrap" { value = aws_msk_serverless_cluster.kafka.bootstrap_brokers_sasl_iam }
