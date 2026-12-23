# Sample target repository

A deliberately small repository for reproducing the Night Crew demonstration
without touching any real code.

| File | Purpose |
|---|---|
| `nightcrew_test_debt.py` | Contains `calculate_total()` and five `TODO` comments (the planted technical debt). |
| `test_nightcrew_test_debt.py` | Tests that must keep passing after remediation. |
| `scan.py` | Scanner wrapper. Before each scan it generates a SonarQube [generic external issues](https://docs.sonarsource.com/sonarqube-server/analyzing-source-code/importing-external-issues/generic-issue-import-format) report from the *current* source, in a temporary directory outside the repository, and passes it to the scanner. While `TODO` comments exist the report contains one `MINOR` maintainability code smell. Once they are gone the report contains no issue. |
| `sonar-project.properties` | Scanner source and exclusion settings. |

Why a wrapper: a static report would keep reporting the issue after a correct
fix, and a missing report would make the issue look fixed. Generating the
report from the real source on every scan keeps SonarQube's verdict tied to the
code, and `scan.py` exits with an error instead of scanning if it cannot read
the file.

The expected result of a successful remediation is in
[`../remediated/nightcrew_test_debt.py`](../remediated/nightcrew_test_debt.py):
the five `TODO` comments are removed and `calculate_total()` is unchanged.

Do not run Night Crew against this directory in place. Copy it into your
approved workspace first. See [docs/demo-guide.md](../../docs/demo-guide.md).
