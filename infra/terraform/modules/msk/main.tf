# Lesson 12.1: Kafka on AWS = Amazon MSK. Same design as local (Module 2): topic raw.v1 with 48 partitions,
# key = equipment_id, 7 days retention. Topics are created by the platform team's script (create_topic.py),
# NOT by auto-create (Module 2 pitfall: an auto-created topic gets 1 partition).
#   - 3 brokers, one per AZ, private subnets only; TLS in transit, KMS at rest
#   - IAM authentication for our services (Spark, API): kafka-cluster:* on their topics only, no passwords;
#     SASL/SCRAM (user + password in Secrets Manager) only for IoT Core's Kafka action, which has no IAM mode
#   - dev: kafka.t3.small; prod: kafka.m7g.large + broker storage autoscaling
variable "name" { type = string }
variable "subnet_ids" { type = list(string) }
variable "vpc_id" { type = string }
variable "vpc_cidr" { type = string }
variable "kms_key_arn" { type = string }
variable "instance_type" {
  type    = string
  default = "kafka.t3.small"
}
variable "volume_gb" {
  type    = number
  default = 100
}
variable "tags" {
  type    = map(string)
  default = {}
}

resource "aws_security_group" "msk" {
  name   = "${var.name}-msk"
  vpc_id = var.vpc_id
  ingress {
    description = "SCRAM clients (IoT Core rule) inside the VPC only"
    from_port   = 9096
    to_port     = 9096
    protocol    = "tcp"
    cidr_blocks = [var.vpc_cidr]
  }
  ingress {
    description = "IAM-authenticated clients inside the VPC only"
    from_port   = 9098
    to_port     = 9098
    protocol    = "tcp"
    cidr_blocks = [var.vpc_cidr]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = [var.vpc_cidr]
  }
  tags = var.tags
}

resource "aws_msk_configuration" "this" {
  name              = "${var.name}-config"
  kafka_versions    = ["3.6.0"]
  server_properties = <<-PROPS
    auto.create.topics.enable=false
    default.replication.factor=3
    min.insync.replicas=2
    num.partitions=48
    log.retention.hours=168
  PROPS
}

resource "aws_msk_cluster" "this" {
  cluster_name           = var.name
  kafka_version          = "3.6.0"
  number_of_broker_nodes = 3
  broker_node_group_info {
    instance_type   = var.instance_type
    client_subnets  = var.subnet_ids
    security_groups = [aws_security_group.msk.id]
    storage_info {
      ebs_storage_info { volume_size = var.volume_gb }
    }
  }
  configuration_info {
    arn      = aws_msk_configuration.this.arn
    revision = aws_msk_configuration.this.latest_revision
  }
  encryption_info {
    encryption_at_rest_kms_key_arn = var.kms_key_arn
    encryption_in_transit {
      client_broker = "TLS"
      in_cluster    = true
    }
  }
  client_authentication {
    sasl {
      iam   = true
      scram = true
    }
  }
  tags = var.tags
}

output "bootstrap_brokers_iam" { value = aws_msk_cluster.this.bootstrap_brokers_sasl_iam }
output "bootstrap_brokers_scram" { value = aws_msk_cluster.this.bootstrap_brokers_sasl_scram }
output "security_group_id" { value = aws_security_group.msk.id }
output "cluster_arn" { value = aws_msk_cluster.this.arn }
