# AWS build, Phase 5: the prediction API (Module 11) on ECS Fargate behind a load balancer, and the action layer.
#   ALB (public)  ->  ECS task "pdm-api" (FastAPI + the approved models + rules.yaml)
#   alert  ->  EventBridge bus pdm-bus  ->  HIGH/CRITICAL: Lambda pdm-sap-mock (PM03 work order) + SNS e-mail
#                                       ->  every alert:   CloudWatch Logs /aws/events/pdm-alerts
# Costs per hour while up (~Rs 8/h: load balancer + 1 vCPU / 4 GB task): ALWAYS 'down 5' at the end of a session.
# No NAT needed: the task runs in a public subnet with a public IP, and only the load balancer may reach it.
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
  default_tags { tags = { project = "pdm", layer = "serve", managed_by = "terraform" } }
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
data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.pdm.id]
  }
  tags = { tier = "public" }
}
data "aws_kms_alias" "data" { name = "alias/pdm-data" }
data "aws_secretsmanager_secret" "api_key" { name = "pdm/api-key" }
data "aws_lambda_function" "sap" { function_name = "pdm-sap-mock" }

locals {
  acct      = data.aws_caller_identity.me.account_id
  artifacts = "pdm-artifacts-${local.acct}"
  kms_arn   = data.aws_kms_alias.data.target_key_arn
  # the alert e-mail address = the one you gave the budget in Phase 0 (no need to type it again)
  email = regex("alert_email\\s*=\\s*\"([^\"]+)\"", file("${path.module}/../00-bootstrap/terraform.tfvars"))[0]
}

# ---------------- the code + the approved models, zipped and uploaded ----------------
data "archive_file" "code" {
  type        = "zip"
  output_path = "${path.module}/.build/pdm_serve.zip"
  source_dir  = "${path.module}/../../.."
  excludes = [".venv", ".venv-win", ".git", "data", "mlruns", "infra", ".terraform", "__pycache__", "docs", "tests",
  "notebooks", ".pytest_cache", ".github", "sql", "models/_rejected", "*.zip"]
}

resource "aws_s3_object" "code" {
  bucket      = local.artifacts
  key         = "code/pdm_serve.zip"
  source      = data.archive_file.code.output_path
  source_hash = data.archive_file.code.output_base64sha256
}

# ---------------- network: who may talk to whom ----------------
resource "aws_security_group" "alb" {
  name   = "pdm-api-alb"
  vpc_id = data.aws_vpc.pdm.id
  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "task" {
  name   = "pdm-api-task"
  vpc_id = data.aws_vpc.pdm.id
  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id] # only the load balancer reaches the API
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------------- load balancer ----------------
resource "aws_lb" "api" {
  name               = "pdm-api"
  load_balancer_type = "application"
  subnets            = data.aws_subnets.public.ids
  security_groups    = [aws_security_group.alb.id]
}

resource "aws_lb_target_group" "api" {
  name                 = "pdm-api"
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = data.aws_vpc.pdm.id
  deregistration_delay = 10
  health_check {
    path                = "/health"
    interval            = 30
    timeout             = 10
    healthy_threshold   = 2
    unhealthy_threshold = 5
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.api.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

# ---------------- ECS: the API ----------------
resource "aws_cloudwatch_log_group" "api" {
  name              = "/pdm/api"
  retention_in_days = 7
}

resource "aws_ecs_cluster" "serve" { name = "pdm-serve" }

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
  name               = "pdm-api-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "exec" {
  role       = aws_iam_role.exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "exec_secret" {
  role = aws_iam_role.exec.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = data.aws_secretsmanager_secret.api_key.arn },
  { Effect = "Allow", Action = ["kms:Decrypt"], Resource = local.kms_arn }] })
}

resource "aws_iam_role" "task" {
  name               = "pdm-api-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["events:PutEvents"], Resource = aws_cloudwatch_event_bus.alerts.arn },
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = "arn:aws:s3:::${local.artifacts}/code/*" },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = local.kms_arn }
    ]
  })
}

resource "aws_ecs_task_definition" "api" {
  family                   = "pdm-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 4096
  execution_role_arn       = aws_iam_role.exec.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name         = "api"
    image        = "public.ecr.aws/docker/library/python:3.11-slim"
    essential    = true
    portMappings = [{ containerPort = 8000, protocol = "tcp" }]
    command = ["sh", "-c", join(" && ", [
      "pip install --quiet --no-cache-dir boto3",
      "python -c \"import boto3,io,os,zipfile; zipfile.ZipFile(io.BytesIO(boto3.client('s3').get_object(Bucket=os.environ['CODE_BUCKET'],Key=os.environ['CODE_KEY'])['Body'].read())).extractall('/app')\"",
      "cd /app && pip install --quiet --no-cache-dir -r requirements-serving.txt",
      "python -m aws_live.serve"
    ])]
    environment = [
      { name = "AWS_REGION", value = var.region },
      { name = "CODE_BUCKET", value = local.artifacts },
      { name = "CODE_KEY", value = aws_s3_object.code.key },
      { name = "CODE_VERSION", value = data.archive_file.code.output_base64sha256 }, # new code -> new task
      { name = "PDM_DISPATCH", value = "live" },
      { name = "PDM_EVENT_BUS", value = aws_cloudwatch_event_bus.alerts.name },
      { name = "PDM_OUTBOX", value = "/tmp/outbox" },
      { name = "TF_CPP_MIN_LOG_LEVEL", value = "2" }
    ]
    secrets = [{ name = "PDM_API_KEY", valueFrom = data.aws_secretsmanager_secret.api_key.arn }]
    logConfiguration = {
      logDriver = "awslogs"
      options = { "awslogs-group" = aws_cloudwatch_log_group.api.name, "awslogs-region" = var.region,
      "awslogs-stream-prefix" = "api" }
    }
  }])
}

resource "aws_ecs_service" "api" {
  name                              = "pdm-api"
  cluster                           = aws_ecs_cluster.serve.id
  task_definition                   = aws_ecs_task_definition.api.arn
  desired_count                     = 1
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 900 # pip installs TensorFlow at start: give it time
  network_configuration {
    subnets          = data.aws_subnets.public.ids
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  depends_on = [aws_lb_listener.http]
}

# ---------------- the action layer: EventBridge -> SAP, e-mail, log ----------------
resource "aws_cloudwatch_event_bus" "alerts" { name = "pdm-bus" }

resource "aws_sns_topic" "alerts" { name = "pdm-alerts" }

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = local.email
}

resource "aws_sns_topic_policy" "alerts" {
  arn = aws_sns_topic.alerts.arn
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = "events.amazonaws.com" }, Action = "sns:Publish",
  Resource = aws_sns_topic.alerts.arn }] })
}

resource "aws_cloudwatch_event_rule" "urgent" {
  name           = "pdm-alerts-high-critical"
  event_bus_name = aws_cloudwatch_event_bus.alerts.name
  event_pattern = jsonencode({ source = ["pdm.alerts"], "detail-type" = ["MachineAlert"],
  detail = { severity = ["HIGH", "CRITICAL"] } })
}

resource "aws_cloudwatch_event_target" "sap" {
  rule           = aws_cloudwatch_event_rule.urgent.name
  event_bus_name = aws_cloudwatch_event_bus.alerts.name
  arn            = data.aws_lambda_function.sap.arn
  input_transformer {
    input_paths    = { eq = "$.detail.equipment_id", act = "$.detail.action", ts = "$.detail.prediction_time" }
    input_template = <<EOT
{"action": "create", "equipment_id": <eq>, "order_type": "PM03", "description": <act>, "malfunction_start": <ts>}
EOT
  }
}

resource "aws_lambda_permission" "sap_from_bus" {
  statement_id  = "AllowPdmAlertBus"
  action        = "lambda:InvokeFunction"
  function_name = data.aws_lambda_function.sap.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.urgent.arn
}

resource "aws_cloudwatch_event_target" "email" {
  rule           = aws_cloudwatch_event_rule.urgent.name
  event_bus_name = aws_cloudwatch_event_bus.alerts.name
  arn            = aws_sns_topic.alerts.arn
  input_transformer {
    input_paths = { sev = "$.detail.severity", eq = "$.detail.equipment_id", rule = "$.detail.rule_id",
    act = "$.detail.action", ts = "$.detail.prediction_time", score = "$.detail.anomaly_score", rul = "$.detail.rul_p10" }
    input_template = "\"PdM <sev> alert on <eq> at <ts> (rule <rule>): <act> Anomaly score <score>, RUL p10 <rul> hours.\""
  }
}

resource "aws_cloudwatch_log_group" "events" {
  name              = "/aws/events/pdm-alerts"
  retention_in_days = 7
}

resource "aws_cloudwatch_log_resource_policy" "events" {
  policy_name = "pdm-eventbridge-to-logs"
  policy_document = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = ["events.amazonaws.com", "delivery.logs.amazonaws.com"] },
  Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.events.arn}:*" }] })
}

resource "aws_cloudwatch_event_rule" "all" {
  name           = "pdm-alerts-all"
  event_bus_name = aws_cloudwatch_event_bus.alerts.name
  event_pattern  = jsonencode({ source = ["pdm.alerts"] })
}

resource "aws_cloudwatch_event_target" "log" {
  rule           = aws_cloudwatch_event_rule.all.name
  event_bus_name = aws_cloudwatch_event_bus.alerts.name
  arn            = aws_cloudwatch_log_group.events.arn
  depends_on     = [aws_cloudwatch_log_resource_policy.events]
}

output "api_url" { value = "http://${aws_lb.api.dns_name}" }
output "api_docs" { value = "http://${aws_lb.api.dns_name}/docs" }
output "alert_email" { value = local.email }