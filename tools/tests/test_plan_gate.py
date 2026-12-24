import json
import tempfile
import unittest
from pathlib import Path

from tools import plan_gate

REPO = "123456789012.dkr.ecr.sa-east-1.amazonaws.com/pulso-da-capa-reader"
OLD, NEW = f"{REPO}@sha256:{'a' * 64}", f"{REPO}@sha256:{'b' * 64}"


def change(kind="aws_lambda_function", actions=("update",), before=None, after=None, unknown=None):
    base = {"image_uri": OLD, "memory_size": 512, "environment": [{"variables": {"A": "1"}}]}
    return {"address": f"{kind}.x", "type": kind, "change": {
        "actions": list(actions),
        "before": {**base, **(before or {})},
        "after": {**base, "image_uri": NEW, **(after or {})},
        "after_unknown": unknown or {},
    }}


def blocked(*changes):
    return plan_gate.blocked({"resource_changes": list(changes)})


class PlanGate(unittest.TestCase):
    def test_new_image_passes(self):
        computed = {"last_modified": True, "environment": [{"variables": {}}]}
        self.assertEqual(blocked(change(unknown=computed), change(actions=("no-op",))), [])

    def test_delete_replace_and_create_are_blocked(self):
        for actions in (("delete",), ("delete", "create"), ("create", "delete"), ("create",), ("forget",)):
            with self.subTest(actions=actions):
                self.assertTrue(blocked(change(actions=actions)))

    def test_other_resources_are_blocked(self):
        for kind in ("aws_scheduler_schedule", "aws_s3_bucket_lifecycle_configuration", "aws_iam_role_policy"):
            with self.subTest(kind=kind):
                self.assertTrue(blocked(change(kind=kind)))

    def test_other_lambda_settings_are_blocked(self):
        self.assertIn("memory_size", blocked(change(after={"memory_size": 128}))[0])
        self.assertIn("environment", blocked(change(unknown={"environment": [{"variables": True}]}))[0])

    def test_image_from_elsewhere_is_blocked(self):
        for uri in (f"{REPO}:latest", NEW.replace("pulso-da-capa-reader", "other"), None):
            with self.subTest(uri=uri):
                self.assertTrue(blocked(change(after={"image_uri": uri})))

    def test_a_file_that_is_not_a_plan_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            path.write_text(json.dumps({}))
            self.assertEqual(plan_gate.main([str(path)]), 1)


if __name__ == "__main__":
    unittest.main()
