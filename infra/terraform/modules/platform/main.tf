# Lesson 12.1: the whole platform for ONE environment (dev or prod). envs/<env>/main.tf calls this with
# that environment's sizes. Same code in both = what was tested in dev is what runs in prod.
variable "env" { type = string }
variable "region" { type = string }
variable "cidr" { type = string }
variable "azs" { type = list(string) }
variable "nat_per_az" { type = bool }
variable "msk_instance_type" { type = string }
variable "api_image" { type = string }
variable "api_min_tasks" { type = number }
variable "api_max_tasks" { type = number }
variable "certificate_arn" { type = string }
variable "allowed_cidrs" { type = list(string) }
variable "alarm_emails" { type = list(string) }
variable "families" {
  type    = list(string)
  default = ["pump", "conveyor", "robotic_welding_arm", "cnc_machine", "press_machine", "motor"]
}
variable "pagerduty_routing_key" {
  type      = string
  sensitive = true
}
variable "api_key" {
  type      = string
  sensitive = true
}

locals {
  name = "pdm-${var.env}"
  tags = { project = "pdm", env = var.env, owner = "ml-platform", data_class = "internal-operational" }
}

resource "aws_kms_key" "data" {
  description             = "${local.name} data at rest (lake, MSK, secrets)"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  tags                    = local.tags
}

module "network" {
  source     = "../network"
  name       = local.name
  cidr       = var.cidr
  azs        = var.azs
  nat_per_az = var.nat_per_az
  tags       = local.tags
}

module "lake" {
  source      = "../s3_lake"
  prefix      = local.name
  kms_key_arn = aws_kms_key.data.arn
  tags        = local.tags
}

module "msk" {
  source        = "../msk"
  name          = local.name
  vpc_id        = module.network.vpc_id
  vpc_cidr      = module.network.cidr
  subnet_ids    = module.network.private_subnet_ids
  kms_key_arn   = aws_kms_key.data.arn
  instance_type = var.msk_instance_type
  tags          = local.tags
}

resource "aws_secretsmanager_secret" "api" {
  for_each   = toset(["PDM_API_KEY", "PAGERDUTY_ROUTING_KEY"])
  name       = "${local.name}/${each.key}"
  kms_key_id = aws_kms_key.data.arn
  tags       = local.tags
}

resource "aws_secretsmanager_secret_version" "api" {
  for_each      = aws_secretsmanager_secret.api
  secret_id     = each.value.id
  secret_string = each.key == "PDM_API_KEY" ? var.api_key : var.pagerduty_routing_key
}

resource "aws_iam_role" "firehose" {
  name = "${local.name}-firehose"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "firehose.amazonaws.com" } }]
  })
  tags = local.tags
}

resource "aws_iam_role_policy" "firehose" {
  role = aws_iam_role.firehose.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:PutObject", "s3:GetBucketLocation", "s3:ListBucket"],
      Resource = [module.lake.bucket_arns["gold"], "${module.lake.bucket_arns["gold"]}/*"] },
      { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = aws_kms_key.data.arn }
    ]
  })
}

resource "aws_kinesis_firehose_delivery_stream" "alerts" {
  name        = "${local.name}-alerts"
  destination = "extended_s3"
  extended_s3_configuration {
    role_arn            = aws_iam_role.firehose.arn
    bucket_arn          = module.lake.bucket_arns["gold"]
    prefix              = "prediction_events_raw/dt=!{timestamp:yyyy-MM-dd}/"
    error_output_prefix = "errors/!{firehose:error-output-type}/"
    buffering_interval  = 60
    kms_key_arn         = aws_kms_key.data.arn
  }
  tags = local.tags
}

resource "aws_cloudwatch_event_connection" "pagerduty" {
  name               = "${local.name}-pagerduty"
  authorization_type = "API_KEY"
  auth_parameters {
    api_key {
      key   = "X-Routing-Key"
      value = var.pagerduty_routing_key
    }
  }
}

resource "aws_cloudwatch_event_connection" "api" {
  name               = "${local.name}-api"
  authorization_type = "API_KEY"
  auth_parameters {
    api_key {
      key   = "X-API-Key"
      value = var.api_key
    }
  }
}

module "events" {
  source                    = "../eventbridge"
  name                      = local.name
  firehose_arn              = aws_kinesis_firehose_delivery_stream.alerts.arn
  pagerduty_connection_arn  = aws_cloudwatch_event_connection.pagerduty.arn
  api_reload_connection_arn = aws_cloudwatch_event_connection.api.arn
  api_reload_url            = "https://${module.api.alb_dns}/admin/reload"
  tags                      = local.tags
}

module "api" {
  source               = "../ecs_api"
  name                 = "${local.name}-api"
  vpc_id               = module.network.vpc_id
  private_subnet_ids   = module.network.private_subnet_ids
  public_subnet_ids    = module.network.public_subnet_ids
  image                = var.api_image
  certificate_arn      = var.certificate_arn
  artifacts_bucket_arn = module.lake.bucket_arns["artifacts"]
  event_bus_arn        = "arn:aws:events:${var.region}:${data.aws_caller_identity.me.account_id}:event-bus/${local.name}"
  secrets_arns         = { for k, s in aws_secretsmanager_secret.api : k => s.arn }
  allowed_cidrs        = var.allowed_cidrs
  min_tasks            = var.api_min_tasks
  max_tasks            = var.api_max_tasks
  tags                 = local.tags
}

data "aws_caller_identity" "me" {}

module "sagemaker" {
  source               = "../sagemaker"
  name                 = local.name
  families             = var.families
  gold_bucket_arn      = module.lake.bucket_arns["gold"]
  artifacts_bucket_arn = module.lake.bucket_arns["artifacts"]
  kms_key_arn          = aws_kms_key.data.arn
  tags                 = local.tags
}

resource "aws_iam_role" "iot_rule" {
  name = "${local.name}-iot-rule"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "iot.amazonaws.com" } }]
  })
  tags = local.tags
}

resource "aws_iam_role_policy" "iot_rule" {
  role = aws_iam_role.iot_rule.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ec2:CreateNetworkInterface", "ec2:DescribeNetworkInterfaces", "ec2:DeleteNetworkInterface",
      "ec2:DescribeSubnets", "ec2:DescribeVpcs", "ec2:DescribeVpcAttribute", "ec2:DescribeSecurityGroups"], Resource = "*" },
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = "arn:aws:secretsmanager:${var.region}:${data.aws_caller_identity.me.account_id}:secret:AmazonMSK_*" },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = aws_kms_key.data.arn }
    ]
  })
}

module "iot" {
  source             = "../iot"
  name               = local.name
  msk_bootstrap      = module.msk.bootstrap_brokers_scram
  vpc_id             = module.network.vpc_id
  subnet_ids         = module.network.private_subnet_ids
  security_group_ids = [module.msk.security_group_id]
  role_arn           = aws_iam_role.iot_rule.arn
  tags               = local.tags
}

module "monitoring" {
  source                  = "../monitoring"
  name                    = local.name
  alb_arn_suffix          = module.api.alb_arn_suffix
  target_group_arn_suffix = module.api.target_group_arn_suffix
  alarm_emails            = var.alarm_emails
  tags                    = local.tags
}

output "api_url" { value = "https://${module.api.alb_dns}" }
output "buckets" { value = module.lake.bucket_names }
output "msk_bootstrap_iam" { value = module.msk.bootstrap_brokers_iam }
output "model_package_groups" { value = module.sagemaker.model_package_groups }
