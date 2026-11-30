# Lesson 12.1: the LAKE buckets. One bucket per layer, so access can differ per layer (the BI role reads
# gold only; nobody but the ingestion role writes bronze) and lifecycle rules can differ (raw data is kept
# cheaply for years, for re-processing; gold is small and hot).
#   - SSE-KMS with a customer key (who may decrypt = who may read, logged in CloudTrail)
#   - versioning (an overwritten Delta log can be recovered), public access blocked on every bucket
#   - bronze -> Glacier Instant Retrieval after 90 days; artifacts (models, edge bundles) versioned forever
variable "prefix" { type = string }
variable "kms_key_arn" { type = string }
variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  buckets = {
    bronze    = { archive_after_days = 90 }
    silver    = { archive_after_days = 365 }
    gold      = { archive_after_days = 0 }
    artifacts = { archive_after_days = 0 }
    athena    = { archive_after_days = 0 }
  }
}

resource "aws_s3_bucket" "this" {
  for_each = local.buckets
  bucket   = "${var.prefix}-${each.key}"
  tags     = merge(var.tags, { layer = each.key })
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each                = aws_s3_bucket.this
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.kms_key_arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "archive" {
  for_each = { for k, v in local.buckets : k => v if v.archive_after_days > 0 }
  bucket   = aws_s3_bucket.this[each.key].id
  rule {
    id     = "archive"
    status = "Enabled"
    filter {}
    transition {
      days          = each.value.archive_after_days
      storage_class = "GLACIER_IR"
    }
    noncurrent_version_expiration { noncurrent_days = 30 }
  }
}

output "bucket_names" { value = { for k, b in aws_s3_bucket.this : k => b.bucket } }
output "bucket_arns" { value = { for k, b in aws_s3_bucket.this : k => b.arn } }
