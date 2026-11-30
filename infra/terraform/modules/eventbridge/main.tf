# Lesson 12.2: the EVENT BUS. The API puts every alert on it once (Module 11); rules fan it out, so adding a
# new consumer (a Teams channel, a new plant's dashboard) never touches the API.
#   alerts -> Firehose -> S3 gold/prediction_events      (the lake copy, for outcomes and Power BI)
#   CRITICAL alerts -> API destination PagerDuty           (Events v2)
#   SageMaker model package Approved -> the API reloads    (POST /admin/reload through an API destination)
variable "name" { type = string }
variable "firehose_arn" { type = string }
variable "pagerduty_connection_arn" { type = string }
variable "api_reload_connection_arn" { type = string }
variable "api_reload_url" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}

resource "aws_cloudwatch_event_bus" "this" {
  name = var.name
  tags = var.tags
}

resource "aws_iam_role" "events" {
  name = "${var.name}-targets"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "events.amazonaws.com" } }]
  })
  tags = var.tags
}

resource "aws_iam_role_policy" "events" {
  role = aws_iam_role.events.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["firehose:PutRecord", "firehose:PutRecordBatch"], Resource = var.firehose_arn },
      { Effect = "Allow", Action = ["events:InvokeApiDestination"], Resource = "*" }
    ]
  })
}

resource "aws_cloudwatch_event_rule" "all_alerts" {
  name           = "${var.name}-all-alerts"
  event_bus_name = aws_cloudwatch_event_bus.this.name
  event_pattern  = jsonencode({ source = ["pdm.alerts"], "detail-type" = ["MachineAlert"] })
}

resource "aws_cloudwatch_event_target" "lake" {
  rule           = aws_cloudwatch_event_rule.all_alerts.name
  event_bus_name = aws_cloudwatch_event_bus.this.name
  arn            = var.firehose_arn
  role_arn       = aws_iam_role.events.arn
}

resource "aws_cloudwatch_event_rule" "critical" {
  name           = "${var.name}-critical"
  event_bus_name = aws_cloudwatch_event_bus.this.name
  event_pattern  = jsonencode({ source = ["pdm.alerts"], detail = { severity = ["CRITICAL"] } })
}

resource "aws_cloudwatch_event_api_destination" "pagerduty" {
  name                = "${var.name}-pagerduty"
  invocation_endpoint = "https://events.pagerduty.com/v2/enqueue"
  http_method         = "POST"
  connection_arn      = var.pagerduty_connection_arn
}

resource "aws_cloudwatch_event_target" "pagerduty" {
  rule           = aws_cloudwatch_event_rule.critical.name
  event_bus_name = aws_cloudwatch_event_bus.this.name
  arn            = aws_cloudwatch_event_api_destination.pagerduty.arn
  role_arn       = aws_iam_role.events.arn
}

resource "aws_cloudwatch_event_rule" "model_approved" {
  name = "${var.name}-model-approved"        # SageMaker events arrive on the DEFAULT bus
  event_pattern = jsonencode({
    source        = ["aws.sagemaker"],
    "detail-type" = ["SageMaker Model Package State Change"],
    detail        = { ModelApprovalStatus = ["Approved"] }
  })
}

resource "aws_cloudwatch_event_api_destination" "reload" {
  name                = "${var.name}-api-reload"
  invocation_endpoint = var.api_reload_url
  http_method         = "POST"
  connection_arn      = var.api_reload_connection_arn
}

resource "aws_cloudwatch_event_target" "reload" {
  rule     = aws_cloudwatch_event_rule.model_approved.name
  arn      = aws_cloudwatch_event_api_destination.reload.arn
  role_arn = aws_iam_role.events.arn
}

output "bus_arn" { value = aws_cloudwatch_event_bus.this.arn }
output "bus_name" { value = aws_cloudwatch_event_bus.this.name }
