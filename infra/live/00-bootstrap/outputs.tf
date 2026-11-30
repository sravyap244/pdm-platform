output "account_id" { value = data.aws_caller_identity.me.account_id }
output "who_am_i" { value = data.aws_caller_identity.me.arn }
output "state_bucket" { value = aws_s3_bucket.tfstate.bucket }
output "budget" { value = "${aws_budgets_budget.monthly.name}: ${aws_budgets_budget.monthly.limit_amount} USD / month" }
