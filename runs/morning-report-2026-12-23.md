# Night Crew morning report

Window: 2026-12-23 00:00:00 UTC (05:30 IST) to 2026-12-24 00:00:00 UTC (05:30 IST)

Generated from the execution history only. Issue identifiers and
local paths are omitted.

## Headline

1 fix accepted, but 3 attempt(s) failed and 0 were rejected. Read the sections below.

## At a glance

| Item | Count |
|---|---|
| Runs | 62 |
| Autonomous sessions | 2 |
| Polling cycles completed | 59 |
| Cycles with nothing to do | 56 |
| Issues accepted | 1 |
| Issues rejected | 0 |
| Issues failed | 3 |
| Issues skipped | 26 |
| Issues dry run | 0 |

## What got fixed

### Fix 1

- Finished: 2026-12-23 10:35:39 UTC (16:05 IST) (took 0h 01m 20s)
- Omega: Remove the five deliberate TODO comment markers from the top of nightcrew_test_debt.py while keeping the calculate_total function intact.
- Risk: low, confidence: 0.94
- Files changed: nightcrew_test_debt.py (6 diff lines)
- Change control passed: True
- Validation commands passed: True
- SonarQube: issue CLOSED, quality gate ERROR -> OK
- Rolled back: False

## What went wrong

- 3 x failed: FIREWORKS_API_KEY environment variable is missing.

Attempts where files were restored from backup: 0.

## Autonomous sessions

- Session 1: 2026-12-23 06:45:28 UTC (12:15 IST), ran 2h 34m 49s of a configured 21600 s; status `interrupted`, stop reason `shutdown_requested`, 30 cycles.
- Session 2: 2026-12-23 09:45:43 UTC (15:15 IST), ran 0h 31m 52s of a configured 1800 s; status `completed`, stop reason `duration_expired`, 29 cycles.

## Needs your attention

- Session 1 stopped early (`shutdown_requested`, status `interrupted`).
- 3 attempt(s) failed. Fix the cause shown above before the next run.
- 26 skipped attempt(s) hit the per-issue attempt limit. Raise `NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE` or clear the cause, then use a new history file to retry.
- Runs not ending as `completed`: 3 completed_with_failures, 1 interrupted.

