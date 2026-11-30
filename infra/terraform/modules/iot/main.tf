# Lesson 12.1: AWS IoT Core. Each edge gateway is an IoT "thing" with its own X.509 certificate (no shared
# passwords); a policy lets it publish ONLY to its own topic pdm/<plant>/<thing>/raw and receive Greengrass
# deployments. A topic rule forwards every message to MSK (the managed "bridge" of Module 2, key = equipment_id).
# The IoT Kafka action authenticates with SASL/SCRAM; the user and password live in Secrets Manager and are
# read by the rule at run time (get_secret), never written in code or in Terraform state.
variable "name" { type = string }
variable "msk_bootstrap" { type = string }
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "role_arn" { type = string }
variable "vpc_id" { type = string }
variable "scram_secret_name" {
  type    = string
  default = "AmazonMSK_pdm_iot"
}
variable "tags" {
  type    = map(string)
  default = {}
}

resource "aws_iot_thing_group" "plants" {
  name = "${var.name}-gateways"
  tags = var.tags
}

data "aws_region" "current" {}
data "aws_caller_identity" "me" {}

resource "aws_iot_policy" "gateway" {
  name = "${var.name}-gateway"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "iot:Connect",
      Resource = "arn:aws:iot:${data.aws_region.current.name}:${data.aws_caller_identity.me.account_id}:client/$${iot:Connection.Thing.ThingName}" },
      { Effect = "Allow", Action = "iot:Publish",
      Resource = "arn:aws:iot:${data.aws_region.current.name}:${data.aws_caller_identity.me.account_id}:topic/pdm/*/$${iot:Connection.Thing.ThingName}/raw" }
    ]
  })
}

resource "aws_iot_topic_rule_destination" "vpc" {
  vpc_configuration {
    role_arn        = var.role_arn
    subnet_ids      = var.subnet_ids
    security_groups = var.security_group_ids
    vpc_id          = var.vpc_id
  }
}

resource "aws_iot_topic_rule" "to_kafka" {
  name        = replace("${var.name}_raw_to_kafka", "-", "_")
  enabled     = true
  sql         = "SELECT * FROM 'pdm/+/+/raw'"
  sql_version = "2016-03-23"
  kafka {
    destination_arn = aws_iot_topic_rule_destination.vpc.arn
    topic           = "raw.v1"
    key             = "$${equipment_id}"
    client_properties = {
      "bootstrap.servers" = var.msk_bootstrap
      "security.protocol"   = "SASL_SSL"
      "sasl.mechanism"      = "SCRAM-SHA-512"
      "sasl.scram.username" = "$${get_secret('${var.scram_secret_name}', 'SecretString', 'username', '${var.role_arn}')}"
      "sasl.scram.password" = "$${get_secret('${var.scram_secret_name}', 'SecretString', 'password', '${var.role_arn}')}"
      "acks"                = "all"
    }
  }
  tags = var.tags
}
