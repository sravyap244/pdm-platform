# Lesson 12.1: the dev environment. Its own AWS account (Organizations: management, security/log-archive,
# shared-services, dev, prod), its own state file, locked during apply (DynamoDB), so two people can never
# apply at once and dev can never touch prod.
#   terraform init && terraform plan -var-file=dev.tfvars        (CI runs plan on every PR, cd-prod applies)
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
  backend "s3" {
    bucket         = "pdm-terraform-state-dev"
    key            = "platform/terraform.tfstate"
    region         = "ap-south-1"
    dynamodb_table = "pdm-terraform-locks"
    encrypt        = true
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { managed_by = "terraform", env = "dev" } }
}

variable "region" { type = string }
variable "api_image" { type = string }
variable "certificate_arn" { type = string }
variable "allowed_cidrs" { type = list(string) }
variable "alarm_emails" { type = list(string) }
variable "pagerduty_routing_key" {
  type      = string
  sensitive = true
}
variable "api_key" {
  type      = string
  sensitive = true
}

module "platform" {
  source                = "../../modules/platform"
  env                   = "dev"
  region                = var.region
  cidr                  = "10.20.0.0/16"
  azs                   = ["ap-south-1a", "ap-south-1b", "ap-south-1c"]
  nat_per_az            = false
  msk_instance_type     = "kafka.t3.small"
  api_image             = var.api_image
  api_min_tasks         = 2
  api_max_tasks         = 2
  certificate_arn       = var.certificate_arn
  allowed_cidrs         = var.allowed_cidrs
  alarm_emails          = var.alarm_emails
  pagerduty_routing_key = var.pagerduty_routing_key
  api_key               = var.api_key
}

output "api_url" { value = module.platform.api_url }
output "buckets" { value = module.platform.buckets }
