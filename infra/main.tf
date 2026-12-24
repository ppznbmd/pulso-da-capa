# M0: homepage readers. One Lambda per portal, every hour, writing to the data bucket.
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # The state bucket's name comes from infra/backend.hcl (git-ignored):
  #   terraform init -backend-config=backend.hcl   (see backend.hcl.example)
  backend "s3" {
    key          = "main/terraform.tfstate"
    region       = "sa-east-1"
    use_lockfile = true
  }
}

provider "aws" {
  region = "sa-east-1"
  default_tags { tags = { Project = "pulso-da-capa" } }
}

variable "image_digest" {
  description = "Digest of the image to deploy. Empty keeps the image already running."
  type        = string
  default     = ""
}

variable "collect" {
  description = "Turns the hourly schedules on."
  type        = bool
  default     = false
}

variable "alert_email" {
  type = string
}

data "aws_caller_identity" "me" {}

locals {
  portals_config = jsondecode(file("${path.module}/../config/portals.json"))
  # collect_only portals get a reader like the others; the batch jobs do not read that list.
  portals = { for p in concat(local.portals_config.portals, local.portals_config.collect_only) : p.id => p.name }
}

# ---------- image ----------

resource "aws_ecr_repository" "readers" {
  name                 = "pulso-da-capa-reader"
  image_tag_mutability = "MUTABLE"

  # The agent hooks only stop commands typed in a shell; this stops an apply that
  # would remove the repository (review, 22 Oct).
  lifecycle { prevent_destroy = true }
}

resource "aws_ecr_lifecycle_policy" "readers" {
  repository = aws_ecr_repository.readers.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 10 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 10 }
      action       = { type = "expire" }
    }]
  })
}

# The pipeline passes a digest. An apply by hand passes none and must leave the
# code as it is, so the digest is read from a running function, not from a file
# that goes stale. The very first apply of an account needs the variable.
data "aws_lambda_function" "running" {
  count         = var.image_digest == "" ? 1 : 0
  function_name = "pulso-da-capa-daily"
}

locals {
  image_digest = var.image_digest != "" ? var.image_digest : split("@", data.aws_lambda_function.running[0].image_uri)[1]
  image_uri    = "${aws_ecr_repository.readers.repository_url}@${local.image_digest}"
}

# ---------- data ----------

resource "aws_s3_bucket" "data" {
  bucket = "pulso-da-capa-data-${data.aws_caller_identity.me.account_id}"

  lifecycle { prevent_destroy = true }
}

# Raw pages cannot be collected again: versioning keeps them if anything overwrites or deletes.
resource "aws_s3_bucket_versioning" "data" {
  bucket = aws_s3_bucket.data.id
  versioning_configuration { status = "Enabled" }
}

# S3 Lifecycle (27 Oct):
# - Noncurrent versions under silver/ and gold/ (mostly daily open.json rewrites) expire after 3 days.
# - raw/ and rendered/ transition to Glacier Instant Retrieval after 30 days:
#   keeps all history forever, allows instant reading/reconstruction, cuts storage cost by 83%.
# - shots/ written prior to direct GLACIER_IR transition to Glacier IR after 1 day.
resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload { days_after_initiation = 7 }
  }

  # Only what can be rebuilt: an overwritten page under raw/, rendered/, shots/ or
  # runs/ keeps its earlier version for good.
  dynamic "rule" {
    for_each = toset(["silver", "gold"])
    content {
      id     = "expire-noncurrent-${rule.value}"
      status = "Enabled"
      filter {
        prefix = "${rule.value}/"
      }
      noncurrent_version_expiration {
        noncurrent_days = 3
      }
    }
  }

  rule {
    id     = "transition-raw-to-glacier-ir"
    status = "Enabled"
    filter {
      prefix = "raw/"
    }
    transition {
      days          = 30
      storage_class = "GLACIER_IR"
    }
  }

  rule {
    id     = "transition-rendered-to-glacier-ir"
    status = "Enabled"
    filter {
      prefix = "rendered/"
    }
    transition {
      days          = 30
      storage_class = "GLACIER_IR"
    }
  }

  rule {
    id     = "transition-shots-to-glacier-ir"
    status = "Enabled"
    filter {
      prefix = "shots/"
    }
    transition {
      days          = 1
      storage_class = "GLACIER_IR"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ---------- readers ----------

resource "aws_iam_role" "reader" {
  name = "pulso-da-capa-reader"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "reader_logs" {
  role       = aws_iam_role.reader.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "reader_write" {
  name = "write-data"
  role = aws_iam_role.reader.id
  policy = jsonencode({
    Version = "2012-10-17"
    # Only the four prefixes a reader writes: a bug in the shared image cannot
    # overwrite silver/ or gold/ from a reader (review, 22 Oct).
    Statement = [{ Effect = "Allow", Action = "s3:PutObject", Resource = [
      "${aws_s3_bucket.data.arn}/raw/*",
      "${aws_s3_bucket.data.arn}/rendered/*",
      "${aws_s3_bucket.data.arn}/shots/*",
      "${aws_s3_bucket.data.arn}/runs/*",
    ] }]
  })
}

resource "aws_cloudwatch_log_group" "reader" {
  for_each          = local.portals
  name              = "/aws/lambda/pulso-da-capa-reader-${each.key}"
  retention_in_days = 30
}

resource "aws_lambda_function" "reader" {
  for_each      = local.portals
  function_name = "pulso-da-capa-reader-${each.key}"
  role          = aws_iam_role.reader.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  architectures = ["x86_64"]
  memory_size   = 3008
  timeout       = 300
  ephemeral_storage { size = 1024 }

  environment {
    variables = { PORTAL = each.key, BUCKET = aws_s3_bucket.data.bucket }
  }

  depends_on = [aws_cloudwatch_log_group.reader, aws_iam_role_policy_attachment.reader_logs]
}

# A failed run is not retried: the next copy comes an hour later, and a retry would read a later homepage.
resource "aws_lambda_function_event_invoke_config" "reader" {
  for_each                     = local.portals
  function_name                = aws_lambda_function.reader[each.key].function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 600
}

# ---------- schedule ----------

resource "aws_iam_role" "scheduler" {
  name = "pulso-da-capa-scheduler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "scheduler_invoke" {
  name = "invoke-readers"
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = concat([for f in aws_lambda_function.reader : f.arn], [aws_lambda_function.builder.arn, aws_lambda_function.labeler.arn, aws_lambda_function.daily.arn, aws_lambda_function.reader_check.arn])
    }]
  })
}

resource "aws_scheduler_schedule" "reader" {
  for_each                     = local.portals
  name                         = "pulso-da-capa-reader-${each.key}"
  schedule_expression          = "cron(0 * * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.collect ? "ENABLED" : "DISABLED"

  flexible_time_window { mode = "OFF" }

  target {
    arn      = aws_lambda_function.reader[each.key].arn
    role_arn = aws_iam_role.scheduler.arn
    # Literal JSON: jsonencode escapes < and >, and the scheduler then passes the placeholder unfilled.
    input = "{\"scheduled_time\": \"<aws.scheduler.scheduled-time>\"}"
    retry_policy { maximum_retry_attempts = 0 }
  }
}

# ---------- slot builder ----------

# Reads the stored copies and writes silver/. Kept out of the readers so a parser
# bug can never cost a raw page, and a rule change never touches collection.
resource "aws_iam_role" "builder" {
  name = "pulso-da-capa-builder"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "builder_logs" {
  role       = aws_iam_role.builder.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "builder_s3" {
  name = "read-raw-write-silver"
  role = aws_iam_role.builder.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.data.arn}/raw/*",
          "${aws_s3_bucket.data.arn}/rendered/*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${aws_s3_bucket.data.arn}/silver/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.data.arn]
        # silver/coverage/: a scheduled run lists it to find the portal-days of the
        # last week it missed and rebuilds them (22 Oct).
        Condition = { StringLike = { "s3:prefix" = ["raw/*", "rendered/*", "silver/coverage/*"] } }
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "builder" {
  name              = "/aws/lambda/pulso-da-capa-builder"
  retention_in_days = 30
}

resource "aws_lambda_function" "builder" {
  function_name = "pulso-da-capa-builder"
  role          = aws_iam_role.builder.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  architectures = ["x86_64"]
  memory_size   = 3008
  timeout       = 900
  ephemeral_storage { size = 2048 }

  # Same image as the readers, different entry point: no browser is needed here.
  image_config { command = ["slots.lambda_run.handler"] }

  environment {
    variables = { BUCKET = aws_s3_bucket.data.bucket, OUT_DIR = "/tmp/slots" }
  }

  depends_on = [aws_cloudwatch_log_group.builder, aws_iam_role_policy_attachment.builder_logs]
}

# Lambda's default is two async retries over six hours, on top of the scheduler's
# own two: one bad day could run nine times (review, 22 Oct). One retry within an
# hour covers a transient S3 error; a missed day is caught up by the next run.
resource "aws_lambda_function_event_invoke_config" "builder" {
  function_name                = aws_lambda_function.builder.function_name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 3600
}

# 00:30 in Brasília: the Brasília day it rebuilds is over (it ends at 03:00 UTC),
# so every copy of the day is in the bucket.
resource "aws_scheduler_schedule" "builder" {
  name                         = "pulso-da-capa-builder"
  schedule_expression          = "cron(30 3 * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.collect ? "ENABLED" : "DISABLED"

  flexible_time_window { mode = "OFF" }

  target {
    arn      = aws_lambda_function.builder.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = "{}"
    retry_policy { maximum_retry_attempts = 2 }
  }
}

# ---------- classifier ----------

# Builds the day's headline table and then labels it. Same image as the readers, a
# different entry point: no browser is involved, and keeping it out of the slot
# builder means a labeling bug can never cost the slot tables.
resource "aws_iam_role" "labeler" {
  name = "pulso-da-capa-labeler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "labeler_logs" {
  role       = aws_iam_role.labeler.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

# Reads the slot tables, writes only the two prefixes it owns. Not the whole of
# silver/: a labeling bug must not be able to overwrite a slot table.
resource "aws_iam_role_policy" "labeler_s3" {
  name = "read-slots-write-headlines-and-labels"
  role = aws_iam_role.labeler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${aws_s3_bucket.data.arn}/silver/*"]
      },
      {
        Effect = "Allow"
        Action = ["s3:PutObject"]
        Resource = [
          "${aws_s3_bucket.data.arn}/silver/headlines/*",
          "${aws_s3_bucket.data.arn}/silver/labels/*",
        ]
      },
      {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.data.arn]
        Condition = { StringLike = { "s3:prefix" = ["silver/*"] } }
      },
    ]
  })
}

# The keys live in SSM Parameter Store since 18 Nov (`/pulso-da-capa/<name>`, SecureString,
# AWS-managed `aws/ssm` key, free; four Secrets Manager secrets cost US$ 1.60 a month). They
# are created by hand so no value sits in Terraform state:
#   aws ssm put-parameter --type SecureString --name /pulso-da-capa/deepseek --value file://key.txt
# cloudflare: {"api_token", "account_id"}; leitura: {"admin_token", "url"}; typesafe: {"api_key"}.
# The aws/ssm key policy lets any principal of the account decrypt through SSM, so the
# roles need only ssm:GetParameter.
locals {
  param_arn = "arn:aws:ssm:sa-east-1:${data.aws_caller_identity.me.account_id}:parameter/pulso-da-capa"
}
resource "aws_iam_role_policy" "labeler_secret" {
  name = "read-deepseek-key"
  role = aws_iam_role.labeler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["ssm:GetParameter"]
      Resource = ["${local.param_arn}/deepseek"]
    }]
  })
}

resource "aws_cloudwatch_log_group" "labeler" {
  name              = "/aws/lambda/pulso-da-capa-labeler"
  retention_in_days = 30
}

resource "aws_lambda_function" "labeler" {
  function_name = "pulso-da-capa-labeler"
  role          = aws_iam_role.labeler.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  architectures = ["x86_64"]
  memory_size   = 1024
  timeout       = 900
  ephemeral_storage { size = 512 }

  image_config { command = ["articles.lambda_run.handler"] }

  environment {
    variables = {
      BUCKET             = aws_s3_bucket.data.bucket
      PULSO_OUT          = "/tmp/labels"
      DEEPSEEK_SECRET_ID = "/pulso-da-capa/deepseek"
    }
  }

  depends_on = [aws_cloudwatch_log_group.labeler, aws_iam_role_policy_attachment.labeler_logs]
}

# A retry is cheap and safe: the job resumes from the day's file, so a run that died
# after pass 1 sends only pass 2.
resource "aws_lambda_function_event_invoke_config" "labeler" {
  function_name                = aws_lambda_function.labeler.function_name
  maximum_retry_attempts       = 2
  maximum_event_age_in_seconds = 3600
}

# 01:10 in Brasília, forty minutes after the slot builder: the day it labels ended at
# 03:00 UTC and its slot tables are already written.
resource "aws_scheduler_schedule" "labeler" {
  name                         = "pulso-da-capa-labeler"
  schedule_expression          = "cron(10 4 * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.collect ? "ENABLED" : "DISABLED"

  flexible_time_window { mode = "OFF" }

  target {
    arn      = aws_lambda_function.labeler.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = "{}"
    retry_policy { maximum_retry_attempts = 2 }
  }
}

# ---------- daily refresh ----------

# Rebuilds the week that contains today, publishes it as the provisional JSON and
# deploys the page through the Cloudflare Pages API. It reads the raw layer to
# derive coverage and the whole of silver/ and gold/, and writes gold/ only. Since
# 23 Oct it also merges the newest labels into the calibration panel's pool
# (calib/build_pool.py), which needs to list silver/labels/ and the panel's admin token.
resource "aws_iam_role" "daily" {
  name = "pulso-da-capa-daily"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "daily_logs" {
  role       = aws_iam_role.daily.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "daily_s3" {
  name = "read-raw-silver-gold-write-gold"
  role = aws_iam_role.daily.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.data.arn}/raw/*",
          "${aws_s3_bucket.data.arn}/rendered/*",
          "${aws_s3_bucket.data.arn}/silver/*",
          "${aws_s3_bucket.data.arn}/gold/*",
          "${aws_s3_bucket.data.arn}/runs/*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${aws_s3_bucket.data.arn}/gold/*"]
      },
      {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.data.arn]
        Condition = { StringLike = { "s3:prefix" = ["raw/*", "rendered/*", "runs/*", "silver/slots/*", "silver/labels/*", "gold/*"] } }
      },
    ]
  })
}

# Parameters created by hand, like the DeepSeek key (see `local.param_arn`).
resource "aws_iam_role_policy" "daily_secret" {
  name = "read-cloudflare-token"
  role = aws_iam_role.daily.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["ssm:GetParameter"]
      Resource = [
        "${local.param_arn}/cloudflare",
        "${local.param_arn}/leitura",
        # The fact of the day: the daily job groups the closed days' headlines (weekly/story_match.py).
        "${local.param_arn}/deepseek",
      ]
    }]
  })
}

resource "aws_cloudwatch_log_group" "daily" {
  name              = "/aws/lambda/pulso-da-capa-daily"
  retention_in_days = 30
}

resource "aws_lambda_function" "daily" {
  function_name = "pulso-da-capa-daily"
  role          = aws_iam_role.daily.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  architectures = ["x86_64"]
  memory_size   = 3008
  timeout       = 900
  ephemeral_storage { size = 2048 }

  image_config { command = ["tools.lambda_run.handler"] }

  environment {
    variables = {
      BUCKET               = aws_s3_bucket.data.bucket
      PULSO_OUT            = "/tmp/pulso"
      SITE_DIR             = "/tmp/site"
      SITE_SOURCE          = "/app/site"
      CLOUDFLARE_SECRET_ID = "/pulso-da-capa/cloudflare"
      CALIB_SECRET_ID      = "/pulso-da-capa/leitura"
      DEEPSEEK_SECRET_ID   = "/pulso-da-capa/deepseek"
      EVENTS_FUNCTION      = "pulso-da-capa-events"
      CHECK_READERS        = var.collect ? "1" : "0"
    }
  }

  depends_on = [aws_cloudwatch_log_group.daily, aws_iam_role_policy_attachment.daily_logs]
}

# One retry for a transient S3 or API error. The job is idempotent: a second run
# writes a new gold version and the same JSON, it does not duplicate anything.
resource "aws_lambda_function_event_invoke_config" "daily" {
  function_name                = aws_lambda_function.daily.function_name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 3600
}

# 02:10 in Brasília, an hour after the labeler: the day that just ended is built
# and labeled, and on a Monday the week before is ready to be frozen.
resource "aws_scheduler_schedule" "daily" {
  name                         = "pulso-da-capa-daily"
  schedule_expression          = "cron(10 5 * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.collect ? "ENABLED" : "DISABLED"

  flexible_time_window { mode = "OFF" }

  target {
    arn      = aws_lambda_function.daily.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = "{}"
    retry_policy { maximum_retry_attempts = 0 }
  }
}

# ---------- event judge ----------
# Joins each closed day's facts that are angles of one event (weekly/event_match.py):
# one Jev request per pair of the day's 20 top facts, one DeepSeek call to name each
# joined event. The daily job invokes it between matching and publishing and waits;
# it has no schedule of its own (decided 28 Oct).

resource "aws_iam_role" "events" {
  name = "pulso-da-capa-events"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "events_logs" {
  role       = aws_iam_role.events.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "events_s3" {
  name = "read-story-groups-write-story-events"
  role = aws_iam_role.events.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "${aws_s3_bucket.data.arn}/gold/story_groups/*",
          "${aws_s3_bucket.data.arn}/gold/story_events/*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${aws_s3_bucket.data.arn}/gold/story_events/*"]
      },
      {
        # A missing day must read as NoSuchKey, not AccessDenied (weekly/publish.py, Gold.read_json).
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.data.arn]
        Condition = { StringLike = { "s3:prefix" = ["gold/story_groups/*", "gold/story_events/*"] } }
      },
    ]
  })
}

# Parameters created by hand, like the DeepSeek key (see `local.param_arn`).
resource "aws_iam_role_policy" "events_secret" {
  name = "read-typesafe-and-deepseek-keys"
  role = aws_iam_role.events.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["ssm:GetParameter"]
      Resource = [
        "${local.param_arn}/typesafe",
        "${local.param_arn}/deepseek",
      ]
    }]
  })
}

resource "aws_cloudwatch_log_group" "events" {
  name              = "/aws/lambda/pulso-da-capa-events"
  retention_in_days = 30
}

resource "aws_lambda_function" "events" {
  function_name = "pulso-da-capa-events"
  role          = aws_iam_role.events.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  architectures = ["x86_64"]
  memory_size   = 512
  timeout       = 600
  ephemeral_storage { size = 512 }

  image_config { command = ["weekly.event_match.handler"] }

  environment {
    variables = {
      BUCKET             = aws_s3_bucket.data.bucket
      PULSO_OUT          = "/tmp/pulso"
      TYPESAFE_SECRET_ID = "/pulso-da-capa/typesafe"
      DEEPSEEK_SECRET_ID = "/pulso-da-capa/deepseek"
    }
  }

  depends_on = [aws_cloudwatch_log_group.events, aws_iam_role_policy_attachment.events_logs]
}

resource "aws_iam_role_policy" "daily_invoke_events" {
  name = "invoke-event-judge"
  role = aws_iam_role.daily.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["lambda:InvokeFunction"]
      Resource = [aws_lambda_function.events.arn]
    }]
  })
}

# ---------- alerts ----------

resource "aws_sns_topic" "alerts" {
  name = "pulso-da-capa-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# The hourly readers have no alarm of their own since 18 Nov. Each portal had one on the
# reader's Errors (two bad hours in three), and the nine took the account past the ten
# free alarms. The daily run now reads the run records in runs/ for the last day with
# the same rule and fails, raising `daily_errors` (`tools/reader_check.py`). A broken
# portal is reported the next morning instead of within two hours.

# The classifier runs once a day, so its alarms use a day as the period: one evaluation
# per completed UTC day. A labeler that stops running is caught by `labeler_thin`, which
# treats a day with no count as breaching (28 Oct: replaced the `-silent` alarm, for cost).
resource "aws_cloudwatch_metric_alarm" "labeler_errors" {
  alarm_name          = "pulso-da-capa-labeler-errors"
  alarm_description   = "The daily classifier (headline table + labels) raised an error. Logs: /aws/lambda/pulso-da-capa-labeler."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.labeler.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "labeler_thin" {
  alarm_name          = "pulso-da-capa-labeler-thin"
  alarm_description   = "Fewer than 50 government stories were labeled in the day. Either the slot builder wrote nothing for the day or the labeler lost units."
  namespace           = "PulsoDaCapa/Labels"
  metric_name         = "UnitsLabeled"
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 50
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
}

# One run a day, so the period is a day: one error anywhere in the run alarms. A
# schedule that stops firing does not raise this (there is no run to fail);
# `daily_silent` does. Since 22 Oct the run also fails when the live site does not
# serve the index it deployed, or a week it lists (`tools/lambda_run.verify_live`).
resource "aws_cloudwatch_metric_alarm" "daily_errors" {
  alarm_name          = "pulso-da-capa-daily-errors"
  alarm_description   = "The daily refresh (week calculation, JSON or Cloudflare deploy) failed, or a portal's hourly reader failed or did not run in two of three hours of the last day. The cause is in the run's error and in the 'reader check' line of /aws/lambda/pulso-da-capa-daily."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.daily.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "events_errors" {
  alarm_name          = "pulso-da-capa-events-errors"
  alarm_description   = "The event judge failed on a day; the page went out with that day's facts unjoined. Logs: /aws/lambda/pulso-da-capa-events."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.events.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

# Units still short of two passes after the retries. A run where the API failed
# part of the calls succeeds and labels enough to clear `labeler_thin`; this
# catches it (review, 22 Oct). On 19–21 Oct the count was 0.
resource "aws_cloudwatch_metric_alarm" "labeler_missing_passes" {
  alarm_name          = "pulso-da-capa-labeler-missing-passes"
  alarm_description   = "At least 10 headlines were left without two answers from the model. Look for 'call failed' and 'answer outside the codebook' in /aws/lambda/pulso-da-capa-labeler."
  namespace           = "PulsoDaCapa/Labels"
  metric_name         = "UnitsMissingPass"
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 10
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

# ---------- batch chain: errors and silence (review, 22 Oct) ----------

# The slot builder had no alarm at all. It raises when a portal fails to parse,
# or parses copies into almost nothing (`slots/lambda_run.thin_parse`).
resource "aws_cloudwatch_metric_alarm" "builder_errors" {
  alarm_name          = "pulso-da-capa-builder-errors"
  alarm_description   = "The slot builder failed for at least one portal-day, or a portal's copies parsed into almost nothing (a layout change). The failed portal-days are in the run summary in /aws/lambda/pulso-da-capa-builder."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.builder.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

# A schedule that stops firing raises no error: this alarms when the daily refresh has
# not run for 26 hours in a row. Hourly periods, all 26 empty: a one-day period is
# evaluated over the last 24 hours, not the UTC day, so it would breach every morning in
# the minutes between the hour of yesterday's run leaving the window and today's run
# reporting (the reader flap of 20 Oct, seen again on 22 Oct before this went live).
# The builder and the labeler had the same alarm until 28 Oct; a builder that stops
# leaves the labeler nothing to label and a labeler that stops writes no count, and
# both raise `labeler_thin`.
resource "aws_cloudwatch_metric_alarm" "daily_silent" {
  count               = var.collect ? 1 : 0
  alarm_name          = "pulso-da-capa-daily-silent"
  alarm_description   = "No run of ${aws_lambda_function.daily.function_name} for 26 hours in a row: its schedule stopped or cannot invoke it."
  namespace           = "AWS/Lambda"
  metric_name         = "Invocations"
  dimensions          = { FunctionName = aws_lambda_function.daily.function_name }
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 26
  datapoints_to_alarm = 26
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
}

# One email for the whole project (28 Oct, for cost: it replaced three composites). The
# metric alarms decide, this one speaks, so a bug that hits all nine portals sends one
# email and one on recovery. While it is in ALARM a second, unrelated failure sends no
# new email: after a recovery email, list the alarms in ALARM again.
# The rule is a plain string of alarm names and CloudWatch caps it at 1024 characters.
locals {
  alarm_names = concat(
    ["pulso-da-capa-builder-errors", "pulso-da-capa-labeler-errors", "pulso-da-capa-labeler-thin",
    "pulso-da-capa-labeler-missing-passes", "pulso-da-capa-daily-errors", "pulso-da-capa-events-errors"],
    var.collect ? ["pulso-da-capa-daily-silent"] : [],
  )
}

resource "aws_cloudwatch_composite_alarm" "pulso" {
  alarm_name        = "pulso-da-capa-failing"
  alarm_description = "Something in Pulso da Capa failed or stopped. List the alarms named pulso-da-capa-* in ALARM state to see which; each one's description says where to look. Reader run records are in s3://${aws_s3_bucket.data.bucket}/runs/."
  alarm_rule        = join(" OR ", [for n in local.alarm_names : "ALARM(\"${n}\")"])
  alarm_actions     = [aws_sns_topic.alerts.arn]
  ok_actions        = [aws_sns_topic.alerts.arn]

  depends_on = [
    aws_cloudwatch_metric_alarm.builder_errors,
    aws_cloudwatch_metric_alarm.labeler_errors,
    aws_cloudwatch_metric_alarm.labeler_thin,
    aws_cloudwatch_metric_alarm.labeler_missing_passes,
    aws_cloudwatch_metric_alarm.daily_errors,
    aws_cloudwatch_metric_alarm.events_errors,
    aws_cloudwatch_metric_alarm.daily_silent,
  ]
}

# ---------- reader check every three hours (18 Nov) ----------

# The daily run reports a broken portal the next morning; this small function applies
# the same rule every three hours and publishes to the alert topic itself, so a portal
# that breaks is known within three to five hours without paying for an alarm. It mails
# when a portal starts failing and when it recovers (`tools/reader_check.py`). Nothing
# alarms on this function: if it stops, the daily check still fails the next morning.
resource "aws_iam_role" "reader_check" {
  name = "pulso-da-capa-reader-check"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "reader_check_logs" {
  role       = aws_iam_role.reader_check.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "reader_check" {
  name = "read-runs-publish-alert"
  role = aws_iam_role.reader_check.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = ["${aws_s3_bucket.data.arn}/runs/*"] },
      {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = [aws_s3_bucket.data.arn]
        Condition = { StringLike = { "s3:prefix" = ["runs/*"] } }
      },
      { Effect = "Allow", Action = ["sns:Publish"], Resource = [aws_sns_topic.alerts.arn] },
    ]
  })
}

resource "aws_cloudwatch_log_group" "reader_check" {
  name              = "/aws/lambda/pulso-da-capa-reader-check"
  retention_in_days = 30
}

resource "aws_lambda_function" "reader_check" {
  function_name = "pulso-da-capa-reader-check"
  role          = aws_iam_role.reader_check.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  architectures = ["x86_64"]
  memory_size   = 256
  timeout       = 120

  image_config { command = ["tools.reader_check.handler"] }

  environment {
    variables = {
      BUCKET          = aws_s3_bucket.data.bucket
      ALERT_TOPIC_ARN = aws_sns_topic.alerts.arn
    }
  }

  depends_on = [aws_cloudwatch_log_group.reader_check, aws_iam_role_policy_attachment.reader_check_logs]
}

# Every three hours at :20, after the readers of the hour have written. The step must
# match `STEP_HOURS` in tools/reader_check.py: each run compares with the one before.
resource "aws_scheduler_schedule" "reader_check" {
  name                         = "pulso-da-capa-reader-check"
  schedule_expression          = "cron(20 */3 * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.collect ? "ENABLED" : "DISABLED"

  flexible_time_window { mode = "OFF" }

  target {
    arn      = aws_lambda_function.reader_check.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = "{}"
    retry_policy { maximum_retry_attempts = 0 }
  }
}

output "data_bucket" { value = aws_s3_bucket.data.bucket }
output "ecr_repository" { value = aws_ecr_repository.readers.repository_url }
output "labeler_function" { value = aws_lambda_function.labeler.function_name }
output "daily_function" { value = aws_lambda_function.daily.function_name }
