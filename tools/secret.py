"""Read one of the project's keys on AWS.

Since 18 Nov the keys live in SSM Parameter Store as `SecureString` parameters
(`/pulso-da-capa/deepseek`, `cloudflare`, `leitura`, `typesafe`), encrypted with
the AWS-managed `aws/ssm` key. Standard parameters cost nothing; the four
Secrets Manager secrets they replace cost US$ 0.40 a month each, and no
rotation was in use. The values are created by hand, never in Terraform.
"""

from __future__ import annotations

import os


def read(name: str) -> str:
    """The decrypted value of parameter `name` (e.g. `/pulso-da-capa/deepseek`)."""
    import boto3

    client = boto3.client("ssm", region_name=os.environ.get("AWS_REGION", "sa-east-1"))
    return client.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
