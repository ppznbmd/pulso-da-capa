"""Let an unattended `terraform apply` through only if it just swaps the Lambda image.

    terraform show -json tfplan > plan.json
    python3 tools/plan_gate.py plan.json

Exit 0: every change is a new image on an existing Lambda. Exit 1: something
else would change, and a person has to apply it by hand. It is an allowlist, so
anything it does not know is blocked.

The pipeline carries its own copy, fixed when `infra/pipeline/` is applied: a
push cannot relax it.
"""

import json
import re
import sys

# Set by AWS on every code update, so unknown until the apply.
COMPUTED = {
    "code_sha256", "last_modified", "qualified_arn", "qualified_invoke_arn",
    "source_code_hash", "source_code_size", "version",
}
IMAGE = re.compile(r"\d{12}\.dkr\.ecr\.sa-east-1\.amazonaws\.com/pulso-da-capa-reader@sha256:[0-9a-f]{64}")


def problem(change: dict) -> str | None:
    """Why this resource change is not allowed, or None."""
    detail = change["change"]
    actions = detail["actions"]
    if actions in (["no-op"], ["read"]):
        return None
    if change["type"] != "aws_lambda_function" or actions != ["update"]:
        return "/".join(actions)
    before, after = detail["before"], detail["after"]
    unknown = {k for k, v in detail.get("after_unknown", {}).items() if v is True or _holds_true(v)}
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)} | unknown
    other = sorted(changed - COMPUTED - {"image_uri"})
    if other:
        return "changes " + ", ".join(other)
    if "image_uri" in changed and not IMAGE.fullmatch(after.get("image_uri") or ""):
        return "image_uri is not a digest of the project's repository"
    return None


def _holds_true(value) -> bool:
    """`after_unknown` nests: a block with one unknown field is a list or dict holding True."""
    if isinstance(value, dict):
        return any(_holds_true(v) for v in value.values())
    if isinstance(value, list):
        return any(_holds_true(v) for v in value)
    return value is True


def blocked(plan: dict) -> list[str]:
    found = []
    for change in plan.get("resource_changes", []):
        why = problem(change)
        if why:
            found.append(f"{change['address']}: {why}")
    return found


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    with open(argv[0]) as handle:
        plan = json.load(handle)
    # An empty or unrelated file must not read as a plan with nothing to block.
    if "format_version" not in plan or "planned_values" not in plan:
        print("plan gate: not a terraform plan")
        return 1
    found = blocked(plan)
    if found:
        print("plan gate: blocked, apply by hand after reading the plan:")
        print("\n".join(f"  {line}" for line in found))
        return 1
    print("plan gate: only Lambda images change")
    return 0


if __name__ == "__main__":
    sys.exit(main())
