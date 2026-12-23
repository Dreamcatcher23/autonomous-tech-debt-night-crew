# Demonstrated results

This page records what Night Crew actually did in its end-to-end remediation
demonstration on 23 December 2026. The figures come from the execution record
that Night Crew stored in its own SQLite history. The database, backups and
logs are private and are not published. This page contains no identifiers or
machine-specific details from them.

## Summary

| Item | Result |
|---|---|
| Planted problem | Five `TODO` comment markers in `nightcrew_test_debt.py`, reported to SonarQube as rule `NIGHTCREW-TODO-001`, a `MINOR` maintainability code smell. |
| Detection | SonarQube returned the issue as unresolved. Night Crew selected it. |
| Analysis | Omega, read-only: confidence **0.94**, risk **low**. |
| Remediation | Tirion removed the five `TODO` lines and the blank line that followed them. |
| Files changed | **1** (`nightcrew_test_debt.py`). Policy limit was 3. |
| Lines changed | 6 removed, 0 added. Policy limit was 200. |
| Change control | Passed. |
| Validation | Passed. |
| SonarQube verification | Compute Engine task `SUCCESS`. Original issue status **`CLOSED`**. Quality gate **`OK`**. |
| Quality gate before | `ERROR` (baseline recorded before remediation). |
| Rollback needed | No. |
| Final outcome | `accepted`. |
| Duration | About 80 seconds from start of the issue to the stored decision. |

## 1. The technical debt

```python
# TODO: Replace this placeholder with a proper implementation.
# TODO: Remove this temporary compatibility workaround.
# TODO: Document the expected input format.
# TODO: Add validation for empty input.
# TODO: Remove this temporary debugging marker.

def calculate_total(items):
    return sum(items)
```

The file is reproduced in
[`examples/sample-target/`](../examples/sample-target/nightcrew_test_debt.py).
The issue was deliberately planted so that a correct fix is easy to recognize:
remove the markers and leave the behavior alone.

## 2. Detection

The orchestrator asked SonarQube for unresolved issues in the sandbox project,
filtered out resolved ones, scored the rest by severity and effort, and
recorded the project's quality gate before touching anything. The baseline
gate was `ERROR`.

## 3. Analysis by Omega

Omega received the issue and a bounded window of the file, and could read
further only through its two read-only tools. It returned a structured
recommendation. In summary:

- **Root cause:** lines 1 to 5 hold five placeholder comments flagged by
  `NIGHTCREW-TODO-001`; the two-line `calculate_total` helper does not depend on
  them.
- **Proposed change:** delete the five `TODO` lines, keep `calculate_total`
  exactly as it is, and make sure the file still parses and contains no
  `TODO` afterwards. It also suggested, as optional, a short docstring.
- **Risk:** low. **Confidence:** 0.94.

Tirion did not add the optional docstring. The accepted change is deletion only.

## 4. Remediation by Tirion

Before Tirion ran, Night Crew took a snapshot of the target repository and a
full backup. Tirion was told that `nightcrew_test_debt.py` was the only file it
could change. The resulting diff:

```diff
--- a/nightcrew_test_debt.py
+++ b/nightcrew_test_debt.py
@@ -1,8 +1,2 @@
-# TODO: Replace this placeholder with a proper implementation.
-# TODO: Remove this temporary compatibility workaround.
-# TODO: Document the expected input format.
-# TODO: Add validation for empty input.
-# TODO: Remove this temporary debugging marker.
-
 def calculate_total(items):
     return sum(items)
```

The result is preserved in
[`examples/remediated/`](../examples/remediated/nightcrew_test_debt.py).

## 5. Change control

Night Crew compared the before and after snapshots. Exactly one file differed
and it was the allowed one. No sensitive file was touched, the file count and
diff size were inside the limits, and the policy check passed. The backup was
not needed.

## 6. Validation

A validation command ran in the target repository and exited with code 0. It
checked three things: the file parses, the string `TODO:` is gone, and
`calculate_total([1, 2, 3])` still returns `6`. This was a targeted check
written for this scenario. It was not the full test suite of a larger project.

## 7. SonarQube verification

After validation passed, Night Crew re-ran the scanner and waited for the
Compute Engine task:

| Check | Result |
|---|---|
| Scan | Succeeded |
| Compute Engine task | `SUCCESS` |
| Original issue returned by SonarQube | Yes |
| Original issue status | `CLOSED` |
| Quality gate | `OK` (baseline was `ERROR`) |

The issue was found *and* closed. The current verifier requires exactly that.
It does not treat an issue that has disappeared from SonarQube as resolved,
because an incomplete scan would look the same. See
[security.md](security.md#verification-integrity).

## 8. What changed and what did not

| Changed | Unchanged |
|---|---|
| Five `TODO` comment lines removed. | `calculate_total()` is byte-for-byte the same: `return sum(items)`. |
| One separating blank line removed. | No other file in the repository was modified. |
| SonarQube issue closed, quality gate `OK`. | No tests were disabled or edited. |

## 9. A failure path that also worked

Earlier in development, an attempt on a different single-`TODO` file was
**rejected**: the validation command exited with code 2, so Night Crew rolled
the file back from the backup and recorded the attempt as `rejected` with the
restore flag set. This is the same control path that protects a repository when
a fix does not hold up.

The execution history for the whole development period also contains `failed`
attempts. They were caused by environment problems (the Fireworks API key not
set in the shell on three occasions, and one failed outbound request,
`fetch failed`, from the Omega runtime), not by bad edits, and no file was
changed in those cases. They are included here
because the history is not curated.

## 10. What this does and does not show

It shows a complete, controlled loop on a real SonarQube server with real Omega
and Tirion runs: detection, read-only analysis, constrained modification,
change control, validation, and SonarQube confirmation, with every decision
stored.

It does not show:

- remediation of complex issues such as bugs, vulnerabilities or multi-file
  refactors;
- operation on an arbitrary repository without setup;
- a six-hour unattended run;
- results from a native Linux or macOS host.

The issue was synthetic and was imported through SonarQube's generic external
issue format, so this is a demonstration of the workflow's control and
verification logic, not a benchmark of fix quality.

## Reproducing it

[demo-guide.md](demo-guide.md) walks through the same scenario against the
bundled sample target.
