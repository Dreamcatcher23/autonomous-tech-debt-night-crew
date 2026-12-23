"""Keep the published demonstration fixtures consistent with each other."""

import ast
import importlib.util
import unittest
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
BEFORE = EXAMPLES / "sample-target" / "nightcrew_test_debt.py"
AFTER = EXAMPLES / "remediated" / "nightcrew_test_debt.py"


def load_scan_module():
    spec = importlib.util.spec_from_file_location(
        "sample_target_scan",
        EXAMPLES / "sample-target" / "scan.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def function_source(path: Path, name: str) -> str:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node) or ""

    raise AssertionError(f"{name} not found in {path}")


class TestDemoFixtures(unittest.TestCase):

    def test_sample_target_contains_five_todo_comments(self):
        todos = [
            line
            for line in BEFORE.read_text(encoding="utf-8").splitlines()
            if line.lstrip().startswith("# TODO")
        ]

        self.assertEqual(len(todos), 5)

    def test_remediated_example_has_no_todo_comments(self):
        self.assertNotIn("TODO", AFTER.read_text(encoding="utf-8"))

    def test_function_is_unchanged_by_remediation(self):
        before = function_source(BEFORE, "calculate_total")
        after = function_source(AFTER, "calculate_total")

        self.assertEqual(before, after)
        self.assertEqual(
            after,
            "def calculate_total(items):\n    return sum(items)",
        )

    def test_remediated_function_still_works(self):
        namespace: dict = {}
        exec(AFTER.read_text(encoding="utf-8"), namespace)

        self.assertEqual(namespace["calculate_total"]([1, 2, 3]), 6)
        self.assertEqual(namespace["calculate_total"]([]), 0)

    def test_generated_report_is_empty_after_remediation(self):
        scan = load_scan_module()
        report = scan.build_report(AFTER)

        self.assertEqual(report["issues"], [])
        self.assertEqual(len(report["rules"]), 1)

    def test_scan_wrapper_fails_closed_when_source_is_missing(self):
        scan = load_scan_module()

        with self.assertRaises(OSError):
            scan.build_report(BEFORE.with_name("does_not_exist.py"))

    def test_generated_report_describes_the_planted_issue(self):
        scan = load_scan_module()
        report = scan.build_report(BEFORE)
        issue = report["issues"][0]

        self.assertEqual(len(report["issues"]), 1)
        self.assertEqual(
            issue["primaryLocation"]["filePath"],
            "nightcrew_test_debt.py",
        )
        self.assertEqual(
            issue["primaryLocation"]["textRange"]["startLine"],
            1,
        )
        rule_ids = {rule["id"] for rule in report["rules"]}
        self.assertIn(issue["ruleId"], rule_ids)

if __name__ == "__main__":
    unittest.main()
