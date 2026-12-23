# Execution workflow

This document describes what `RemediationPipeline.run_once()` and
`AutonomousRunner.run()` actually do, in order, and what happens when a step
fails.

## One remediation cycle

1. **Start a run.** A `runs` row is created. Interrupted runs from earlier
   sessions are marked `interrupted` first.
2. **Retrieve issues.** Unresolved SonarQube issues are fetched with bounded
   pagination (page size 100, at most 50 pages) and retried on transient
   failure.
3. **Prioritize.** Resolved issues are dropped. The rest are scored:
   severity weight (`BLOCKER` 100, `CRITICAL` 80, `MAJOR` 60, `MINOR` 30,
   `INFO` 10) minus a complexity penalty derived from the issue's effort, capped
   at 40. `--issue-key` restricts the selection to one issue and fails the run
   if it is not among the unresolved issues.
4. **Baseline.** The project's quality gate status is recorded. If it cannot
   be read after retries, the run continues without a baseline.
5. **Duplicate and attempt check.** Each issue gets a stable fingerprint
   (project, issue key, rule, file). Dry runs do not count. Issues that were already accepted, or that reached
   `NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE`, are recorded as `skipped`.
6. **Retrieve context.** A bounded window around the issue line is read from
   the target repository. Absolute paths, `..`, symlink escapes and sensitive
   files are refused.
7. **Analyze with Omega.** Omega receives the issue and context and may read
   more files with `terminal_list` and `terminal_read` only. It must return a
   JSON recommendation, which is validated. Invalid or missing JSON fails the
   issue.
8. **Dry-run stop.** With `--dry-run` the record is stored as `dry_run` and
   nothing is modified.
9. **Snapshot and backup.** A SHA-256 snapshot of the target repository is
   taken and the repository is copied to a new directory under the backup root.
10. **Remediate with Tirion.** Tirion is prompted with the issue, the
    recommendation and the allowed file list, and told to make the smallest safe
    change. It runs with workspace access, a required shell sandbox and
    `fail-on-ask`, so anything needing approval is refused.
11. **Change control.** A second snapshot is compared with the first. The
    attempt is rejected and files restored if: no file changed, more than
    `NIGHTCREW_MAX_FILES_CHANGED` files changed, a file outside the allowed set
    changed, a sensitive file changed, or the diff exceeds
    `NIGHTCREW_MAX_DIFF_LINES`.
12. **Validate.** `NIGHTCREW_TEST_COMMAND` (and any extra validation commands)
    run in the target repository. Failure rejects the attempt.
13. **Verify with SonarQube.** The scanner runs, the Compute Engine task must
    end in `SUCCESS`, and then:
    - the original issue must still be returned by SonarQube with status
      `RESOLVED` or `CLOSED`. An issue SonarQube no longer returns is treated
      as **unverified**, not resolved, because an incomplete or misconfigured
      scan produces the same result;
    - if the baseline quality gate was `OK`, it must still be `OK`.
14. **Decide.** Everything passed: `accepted`. Anything failed: the changed
    files are rolled back and the record is `rejected`.
15. **Persist.** The execution record, attempt row, checkpoints and audit events
    are written to SQLite. Secrets are redacted from every recorded string.

## Failure behavior

| Situation | Result |
|---|---|
| SonarQube API error | Retried with exponential backoff and jitter; the run fails if retries are exhausted. |
| Omega error or invalid recommendation | Issue recorded `failed`; nothing was modified. |
| Tirion fails or times out | Changes (if any) are restored from backup; `rejected`. |
| Change policy violated | Files restored from backup; `rejected`. |
| Tests fail | Rolled back; `rejected`; SonarQube is not queried. |
| Scan or Compute Engine task fails or times out | Rolled back; `rejected`. |
| Issue not returned after rescan | Rolled back; `rejected` as unverified. |
| Quality gate regresses from `OK` | Rolled back; `rejected`. |
| Unexpected exception | Rollback attempted; `failed`. |
| Repository changed after the attempt | Rollback is skipped to avoid overwriting concurrent edits; the record carries a warning. |
| Run exceeds `NIGHTCREW_EXECUTION_TIME_LIMIT` | Run marked `timed_out`. |
| SIGINT or SIGTERM | The run stops before starting the next issue and is marked `interrupted`. An attempt already in progress is not aborted midway by the pipeline. |

Rollback restores only the files the attempt added, modified or deleted, from
the backup taken before the attempt.

## Autonomous mode

`python nightcrew.py --autonomous` (or `--short-mode`) wraps the cycle above in
a bounded loop:

1. Create a `monitoring` run and recover stale ones.
2. Stop if shutdown was requested, the duration is over, or `--max-cycles` was
   reached.
3. Run one pipeline cycle.
4. No issues, or all skipped: record a no-op cycle and keep polling.
5. Cycle raised an error: record it, back off exponentially (clamped to the
   remaining duration) and continue.
6. Emit a progress report every `--progress-seconds` to stderr.
7. Sleep for the poll interval (or the remaining time), then repeat.

The loop never starts by itself. The default duration is six hours, but a full
six-hour run has not been executed; the loop is covered by mocked tests.

## Execution history

SQLite (default `data/nightcrew.db`, git-ignored) holds:

| Table | Contents |
|---|---|
| `runs` | One row per run: status, timestamps, project, target, settings. |
| `execution_records` | Per-issue record: outcome, recommendation, change summary, test results, SonarQube verification, rollback flag. |
| `issue_attempts` | Fingerprint, attempt number, outcome. Drives duplicate prevention. |
| `checkpoints` | Run state for recovery and progress. |
| `events` | Audit events. |

Backups are written to `NIGHTCREW_BACKUP_ROOT/backup-<UTC timestamp>-<id>/repo`.
They are retained, not pruned, so remove old ones yourself.
