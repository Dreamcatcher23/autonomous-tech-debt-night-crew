"""Scan wrapper for the sample target.

SonarQube imports the planted TODO issue through a generic external-issues
report. That report must describe the code as it is *now*. A static report
would keep reporting the issue after a correct fix, and a missing report would
make the issue look fixed. So every scan first generates the report from the
current source and then runs the scanner with that report.

The report is written to a temporary directory outside the repository, so a
scan never changes the files that Night Crew's change control and rollback
compare.

Usage (Night Crew appends the -D scanner properties itself):

    NIGHTCREW_SCANNER_COMMAND="python scan.py"

The wrapper fails closed: if the target file cannot be read, it exits with an
error and no scan is run, so the issue can never be reported as resolved by
accident.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TARGET_FILE = "nightcrew_test_debt.py"
RULE_ID = "NIGHTCREW-TODO-001"
ISSUE_MESSAGE = "Remove the deliberate TODO markers from this test file."


def todo_lines(source: Path) -> list[int]:
    """Return the 1-based line numbers of ``# TODO`` comments."""

    lines = source.read_text(encoding="utf-8").splitlines()

    return [
        number
        for number, line in enumerate(lines, start=1)
        if line.lstrip().startswith("# TODO")
    ]


def build_report(source: Path) -> dict:
    """Build a generic external-issues report for the current source."""

    found = todo_lines(source)
    issues = []

    if found:
        issues.append(
            {
                "ruleId": RULE_ID,
                "effortMinutes": 2,
                "primaryLocation": {
                    "message": ISSUE_MESSAGE,
                    "filePath": TARGET_FILE,
                    "textRange": {
                        "startLine": found[0],
                        "endLine": found[0],
                    },
                },
            }
        )

    return {
        "rules": [
            {
                "id": RULE_ID,
                "name": "Unresolved TODO marker",
                "description": (
                    "Detects a deliberately retained TODO marker for "
                    "Night Crew remediation testing."
                ),
                "engineId": "nightcrew-test",
                "cleanCodeAttribute": "COMPLETE",
                "type": "CODE_SMELL",
                "severity": "MINOR",
                "impacts": [
                    {
                        "softwareQuality": "MAINTAINABILITY",
                        "severity": "LOW",
                    }
                ],
            }
        ],
        "issues": issues,
    }


def main(argv: list[str]) -> int:
    try:
        report = build_report(ROOT / TARGET_FILE)
    except (OSError, UnicodeDecodeError) as exc:
        print(
            f"Cannot build issue report from {TARGET_FILE}: {exc}",
            file=sys.stderr,
        )
        return 2

    scanner = shutil.which("pysonar") or shutil.which("sonar-scanner")

    if scanner is None:
        print(
            "Neither pysonar nor sonar-scanner was found in PATH.",
            file=sys.stderr,
        )
        return 2

    with tempfile.TemporaryDirectory(prefix="nightcrew-report-") as folder:
        report_path = Path(folder) / "external-issues.json"
        report_path.write_text(
            json.dumps(report, indent=2) + "\n",
            encoding="utf-8",
        )

        return subprocess.call(
            [
                scanner,
                *argv,
                f"-Dsonar.externalIssuesReportPaths={report_path}",
            ],
            cwd=ROOT,
        )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
