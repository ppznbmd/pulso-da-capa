# Deploy pipeline: push to main -> tests -> image and plan -> plan gate -> apply.
# Only a new Lambda image goes through on its own (tools/plan_gate.py); any other
# change stops the pipeline and is applied by hand.
#
# A root of its own, applied by hand, so the pipeline never changes itself: the
# buildspecs and the gate are copied in here, and a push does not replace them.
#   terraform init -backend-config=../backend.hcl && terraform apply
# See ARCHITECTURE.md#deploying for the two parameters to create first and the
# GitHub connection to authorize once.
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  backend "s3" {
    key          = "pipeline/terraform.tfstate"
    region       = "sa-east-1"
    use_lockfile = true
  }
}

provider "aws" {
  region = "sa-east-1"
  default_tags { tags = { Project = "pulso-da-capa" } }
}

variable "repository" {
  type    = string
  default = "ppznbmd/pulso-da-capa"
}

data "aws_caller_identity" "me" {}

locals {
  account      = data.aws_caller_identity.me.account_id
  region       = "sa-east-1"
  name         = "pulso-da-capa-deploy"
  state_bucket = "pulso-da-capa-tfstate-${local.account}"
  data_arn     = "arn:aws:s3:::pulso-da-capa-data-${local.account}"
  arn          = "${local.region}:${local.account}"
  # Created by hand: the values are private and the repository is public.
  parameters = "/pulso-da-capa/deploy"

  projects = {
    test  = { role = "test", privileged = false }
    plan  = { role = "apply", privileged = true } # privileged: docker build
    apply = { role = "apply", privileged = false }
  }
}

# ---------- source and artifacts ----------

# Created as PENDING: authorize it once in the console (Developer Tools > Connections).
resource "aws_codeconnections_connection" "github" {
  name          = "pulso-da-capa"
  provider_type = "GitHub"
}

resource "aws_s3_bucket" "artifacts" {
  bucket = "pulso-da-capa-pipeline-${local.account}"
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# A saved plan can hold values from the state.
resource "aws_s3_bucket_lifecycle_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    id     = "expire"
    status = "Enabled"
    filter {}
    expiration { days = 14 }
  }
}

# ---------- roles ----------

resource "aws_iam_role" "build" {
  for_each = toset(["test", "apply"])
  name     = "${local.name}-${each.key}"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "codebuild.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

# What every build needs: its logs and the pipeline's artifacts. The test build has nothing else.
resource "aws_iam_role_policy" "build_base" {
  for_each = aws_iam_role.build
  name     = "logs-and-artifacts"
  role     = each.value.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = ["arn:aws:logs:${local.arn}:log-group:/aws/codebuild/${local.name}-*"]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
        Resource = ["${aws_s3_bucket.artifacts.arn}/*"]
      },
      { Effect = "Allow", Action = "sns:Publish", Resource = [data.aws_sns_topic.alerts.arn] },
    ]
  })
}

# Terraform must read everything in infra/main.tf to plan, and may change one thing:
# the code of the project's Lambdas. This holds even if the gate were wrong.
resource "aws_iam_role_policy" "apply" {
  name = "plan-and-update-lambda-code"
  role = aws_iam_role.build["apply"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Bucket settings only: no object of the data bucket can be read or written.
        Effect   = "Allow"
        Action   = ["s3:Get*", "s3:ListBucket"]
        Resource = [local.data_arn]
      },
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = ["arn:aws:s3:::${local.state_bucket}"]
      },
      {
        # The state and its lock file.
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = ["arn:aws:s3:::${local.state_bucket}/main/*"]
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
          "ecr:Describe*", "ecr:Get*", "ecr:InitiateLayerUpload", "ecr:List*",
          "ecr:PutImage", "ecr:UploadLayerPart",
        ]
        Resource = ["arn:aws:ecr:${local.arn}:repository/pulso-da-capa-reader"]
      },
      {
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken", "logs:DescribeLogGroups", "cloudwatch:DescribeAlarms"]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "lambda:Get*", "lambda:List*", "lambda:UpdateFunctionCode",
          "logs:ListTagsForResource",
          "scheduler:Get*", "scheduler:List*",
          "sns:Get*", "sns:List*",
          "cloudwatch:Describe*", "cloudwatch:List*",
        ]
        Resource = [
          "arn:aws:lambda:${local.arn}:function:pulso-da-capa-*",
          "arn:aws:logs:${local.arn}:log-group:/aws/lambda/pulso-da-capa-*",
          "arn:aws:scheduler:${local.arn}:schedule/default/pulso-da-capa-*",
          "arn:aws:sns:${local.arn}:pulso-da-capa-alerts*",
          "arn:aws:cloudwatch:${local.arn}:alarm:pulso-da-capa-*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["iam:Get*", "iam:List*"]
        Resource = ["arn:aws:iam::${local.account}:role/pulso-da-capa-*"]
      },
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParameters"]
        Resource = ["arn:aws:ssm:${local.arn}:parameter${local.parameters}/*"]
      },
    ]
  })
}

# ---------- builds ----------

resource "aws_cloudwatch_log_group" "build" {
  for_each          = local.projects
  name              = "/aws/codebuild/${local.name}-${each.key}"
  retention_in_days = 30
}

resource "aws_codebuild_project" "build" {
  for_each      = local.projects
  name          = "${local.name}-${each.key}"
  service_role  = aws_iam_role.build[each.value.role].arn
  build_timeout = 30

  artifacts { type = "CODEPIPELINE" }

  source {
    type      = "CODEPIPELINE"
    buildspec = file("${path.module}/buildspec-${each.key}.yml")
  }

  environment {
    type            = "LINUX_CONTAINER"
    compute_type    = "BUILD_GENERAL1_SMALL"
    image           = "aws/codebuild/standard:7.0"
    privileged_mode = each.value.privileged

    environment_variable {
      name  = "STATE_BUCKET"
      value = local.state_bucket
    }
    environment_variable {
      name  = "ALERT_TOPIC_ARN"
      value = data.aws_sns_topic.alerts.arn
    }
    environment_variable {
      name  = "PLAN_GATE"
      value = base64encode(file("${path.module}/../../tools/plan_gate.py"))
    }
  }

  logs_config {
    cloudwatch_logs { group_name = aws_cloudwatch_log_group.build[each.key].name }
  }

  depends_on = [aws_iam_role_policy.build_base, aws_iam_role_policy.apply]
}

# ---------- pipeline ----------

resource "aws_iam_role" "pipeline" {
  name = "${local.name}-pipeline"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "codepipeline.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

data "aws_sns_topic" "alerts" {
  name = "pulso-da-capa-alerts"
}

resource "aws_iam_role_policy" "pipeline" {
  name = "run-pipeline"
  role = aws_iam_role.pipeline.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject", "s3:GetBucketVersioning"]
        Resource = [aws_s3_bucket.artifacts.arn, "${aws_s3_bucket.artifacts.arn}/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["codeconnections:UseConnection", "codestar-connections:UseConnection"]
        Resource = [aws_codeconnections_connection.github.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["codebuild:StartBuild", "codebuild:BatchGetBuilds"]
        Resource = [for p in aws_codebuild_project.build : p.arn]
      },
    ]
  })
}

resource "aws_codepipeline" "deploy" {
  name           = local.name
  role_arn       = aws_iam_role.pipeline.arn
  pipeline_type  = "V2"
  execution_mode = "SUPERSEDED" # a newer push replaces one still waiting

  artifact_store {
    type     = "S3"
    location = aws_s3_bucket.artifacts.bucket
  }

  # A push that only touches documents builds nothing.
  trigger {
    provider_type = "CodeStarSourceConnection"
    git_configuration {
      source_action_name = "github"
      push {
        branches { includes = ["main"] }
        file_paths { excludes = ["docs/**", "mock/**", "*.md", "**/*.md", ".claude/**", ".pi/**"] }
      }
    }
  }

  stage {
    name = "Source"
    action {
      name             = "github"
      category         = "Source"
      owner            = "AWS"
      provider         = "CodeStarSourceConnection"
      version          = "1"
      output_artifacts = ["source"]
      configuration = {
        ConnectionArn    = aws_codeconnections_connection.github.arn
        FullRepositoryId = var.repository
        BranchName       = "main"
      }
    }
  }

  stage {
    name = "Test"
    action {
      name            = "test"
      category        = "Test"
      owner           = "AWS"
      provider        = "CodeBuild"
      version         = "1"
      input_artifacts = ["source"]
      configuration   = { ProjectName = aws_codebuild_project.build["test"].name }
    }
  }

  stage {
    name = "Plan"
    action {
      name             = "image-and-plan"
      category         = "Build"
      owner            = "AWS"
      provider         = "CodeBuild"
      version          = "1"
      input_artifacts  = ["source"]
      output_artifacts = ["plan"]
      configuration    = { ProjectName = aws_codebuild_project.build["plan"].name }
    }
  }

  stage {
    name = "Apply"
    action {
      name            = "apply"
      category        = "Build"
      owner           = "AWS"
      provider        = "CodeBuild"
      version         = "1"
      input_artifacts = ["plan"]
      configuration   = { ProjectName = aws_codebuild_project.build["apply"].name }
    }
  }
}
