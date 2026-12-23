# Autonomous run logs

These are the real autonomous-mode sessions recorded by Night Crew on
23 December 2026, during the hackathon. They are sanitized exports of the
application's own SQLite event history. Run and issue identifiers, fingerprints
and local paths were removed. Nothing else was edited. Timestamps are UTC
(IST is UTC+05:30).

## Honest summary

**These logs do not show 6 continuous hours of unattended work.** The longest
session was 2 hours 34 minutes 49 seconds, and the two sessions together total
3 hours 6 minutes 41 seconds.

| Log | Start (UTC) | End (UTC) | Start (IST) | Elapsed | Cycles | How it ended |
|---|---|---|---|---|---|---|
| [session 1](autonomous-2026-12-23-session-1.log) | 06:45:28 | 09:20:17 | 12:15:28 | 2:34:49 | 30 | `interrupted`: a shutdown was requested before the configured 6 hours elapsed |
| [session 2](autonomous-2026-12-23-session-2.log) | 09:45:43 | 10:17:35 | 15:15:43 | 0:31:52 | 29 | `completed`: the configured 30 minute duration expired |

## What each session shows

**Session 1** was started with the default six-hour duration (21,600 s) and a
300 second poll interval. It polled SonarQube about every 5 minutes. SonarQube
had no unresolved issues at that time, so all 30 cycles were recorded as
no-op (`no_remediation_required`). It shows the monitoring loop, interval
polling and graceful handling of a shutdown request. It does not show a
remediation.

**Session 2** was a 30 minute session with a 60 second poll interval, started
while one unresolved `MINOR` issue existed. The first three cycles selected the
issue and failed because `FIREWORKS_API_KEY` was not set in that shell. Nothing
was modified. After three failed attempts, the duplicate and attempt-limit
safeguard skipped the issue for the remaining 26 cycles (`Maximum remediation
attempts reached (3)`), which is the behavior it is designed to have. It shows
failure recording and the attempt limit working. It does not show a successful
remediation.

## Where the successful remediation is

The successful end-to-end fix was a separate one-shot run later the same day,
not part of these sessions. See [docs/demo-results.md](../docs/demo-results.md).

## What this does not show

- A 6 hour unattended run.
- A mid-job crash followed by an automatic resume. Night Crew marks an
  interrupted run as `interrupted` and skips issues that were already accepted.
  It does not resume a half-finished job from its last step.

## Morning report

[morning-report-2026-12-23.md](morning-report-2026-12-23.md) is the handover
Night Crew writes for a human after a night's work. It was generated from the
same execution history, covering 23 December 2026 (UTC), with:

```bash
python -m src.reporting --db data/nightcrew.db \
  --since 2026-12-23T00:00:00+00:00 --until 2026-12-24T00:00:00+00:00 \
  --output runs/morning-report-2026-12-23.md
```

Without `--since` and `--until` it reports the last 24 hours. It reads the
history database read-only, leaves out issue identifiers and local paths, and
lists failures and items that need a human next to the successes.
