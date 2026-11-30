# Lesson 12.5: SLO ALARMS (docs/slos.md). Each alarm is an SLO about to be broken, sent to the on-call topic.
#   availability  ALB 5xx share > 0.1% over 5 min (SLO 99.9% of requests succeed)
#   latency       p95 target response time > 200 ms over 3 x 5 min (SLO p95 < 200 ms)
#   capacity      healthy tasks < 2 (one AZ down = still serving, but no spare)
#   freshness     custom metric pdm/gold_lag_seconds > 300 (SLO: Gold at most 5 min behind)
#   alert storm   custom metric pdm/alerts_new > 50 per 15 min (runbook R1)
variable "name" { type = string }
variable "alb_arn_suffix" { type = string }
variable "target_group_arn_suffix" { type = string }
variable "alarm_emails" { type = list(string) }
variable "tags" {
  type    = map(string)
  default = {}
}

resource "aws_sns_topic" "oncall" {
  name = "${var.name}-oncall"
  tags = var.tags
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(var.alarm_emails)
  topic_arn = aws_sns_topic.oncall.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  alarm_name          = "${var.name}-5xx-share"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  threshold           = 0.1
  alarm_actions       = [aws_sns_topic.oncall.arn]
  metric_query {
    id          = "share"
    expression  = "100 * errors / MAX([requests, 1])"
    label       = "5xx %"
    return_data = true
  }
  metric_query {
    id = "errors"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_Target_5XX_Count"
      period      = 300
      stat        = "Sum"
      dimensions  = { LoadBalancer = var.alb_arn_suffix }
    }
  }
  metric_query {
    id = "requests"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "RequestCount"
      period      = 300
      stat        = "Sum"
      dimensions  = { LoadBalancer = var.alb_arn_suffix }
    }
  }
  tags = var.tags
}

resource "aws_cloudwatch_metric_alarm" "latency_p95" {
  alarm_name          = "${var.name}-p95-latency"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "TargetResponseTime"
  extended_statistic  = "p95"
  period              = 300
  evaluation_periods  = 3
  threshold           = 0.2
  comparison_operator = "GreaterThanThreshold"
  dimensions          = { LoadBalancer = var.alb_arn_suffix }
  alarm_actions       = [aws_sns_topic.oncall.arn]
  tags                = var.tags
}

resource "aws_cloudwatch_metric_alarm" "healthy_tasks" {
  alarm_name          = "${var.name}-healthy-tasks"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 2
  comparison_operator = "LessThanThreshold"
  dimensions          = { LoadBalancer = var.alb_arn_suffix, TargetGroup = var.target_group_arn_suffix }
  alarm_actions       = [aws_sns_topic.oncall.arn]
  tags                = var.tags
}

resource "aws_cloudwatch_metric_alarm" "gold_freshness" {
  alarm_name          = "${var.name}-gold-freshness"
  namespace           = "pdm"
  metric_name         = "gold_lag_seconds"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 300
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.oncall.arn]
  tags                = var.tags
}

resource "aws_cloudwatch_metric_alarm" "alert_storm" {
  alarm_name          = "${var.name}-alert-storm"
  namespace           = "pdm"
  metric_name         = "alerts_new"
  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 1
  threshold           = 50
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.oncall.arn]
  tags                = var.tags
}

output "oncall_topic_arn" { value = aws_sns_topic.oncall.arn }
