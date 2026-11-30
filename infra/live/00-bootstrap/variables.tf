variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "aws_profile" {
  type    = string
  default = "pdm"
}
variable "alert_email" {
  type = string
}
variable "monthly_budget_usd" {
  type    = string
  default = "50"
}
