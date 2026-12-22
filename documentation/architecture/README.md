# System Architecture

## Overview

Autonomous Tech Debt Night Crew is a Python-orchestrated system that connects:

- **SonarQube** for static analysis, quality gates, and issue retrieval.
- **Omega** as a read-only TypeScript agent runtime for issue analysis.
- **Tirion** as the code-modification agent, restricted to the approved target repository.
- **Fireworks AI** as the configured model provider.
- **SQLite** for persistent execution history, attempts, checkpoints, and audit events.
- **Git** for read-only status and diff inspection.

## Component Map

```text
project/
├── nightcrew.py
└── src/
    ├── integrations/
    │   ├── tirion.py             # Tirion subprocess + WSL/Windows path handling
    │   ├── omega.py              # Omega runner + optional workspace scoping
    │   ├── sonarqube.py          # SonarQube REST client
    │   └── sonar_scanner.py      # Scanner adapter + report-task metadata
    ├── orchestrator/
    │   ├── config.py             # Phase 6/7/8 configuration and validation
    │   ├── models.py             # Issues, recommendations, outcomes, records
    │   ├── pipeline.py           # Phase 6 remediation pipeline
    │   └── cli.py                # One-shot, health-check, autonomous CLI
    ├── remediation/
    │   ├── prioritizer.py        # Severity + effort prioritization
    │   ├── context.py            # Bounded safe source context
    │   ├── omega_analysis.py     # Structured Omega prompt + parser
    │   ├── change_control.py     # Snapshots, backups, diffs, policy, rollback
    │   ├── tirion_execution.py   # Approved-repo Tirion execution
    │   └── validation.py         # Test/validation command runner
    ├── quality/
    │   └── sonar_verifier.py     # Scan trigger, CE wait, issue/gate verification
    ├── reliability/
    │   ├── logging.py            # Redacted JSON structured logging
    │   ├── retry.py              # Exponential backoff retries
    │   ├── limits.py             # Execution deadlines
    │   ├── shutdown.py           # Graceful shutdown controller
    │   ├── process_monitor.py    # Child-process tracking/termination
    │   ├── deduplication.py      # Issue fingerprints + attempt guard
    │   ├── health.py             # Tirion/Omega/SonarQube/Docker health checks
    │   └── errors.py             # Error classification and redacted reports
    ├── monitoring/
    │   ├── autonomous_runner.py  # Phase 8 bounded monitoring loop
    │   └── progress.py           # Periodic progress reporting
    ├── storage/
    │   └── sqlite_store.py       # Runs, records, attempts, checkpoints, events
    └── utils/
        ├── path_guard.py         # Traversal, symlink, sensitive-path guards
        └── redaction.py          # Secret redaction helpers
```

## Agent Workflow

```text
SonarQube unresolved issues
          │
          ▼
  Filter unresolved + prioritize
  (severity + remediation effort)
          │
          ▼
  Retrieve bounded source context
  (path/symlink/sensitive-file checks)
          │
          ▼
  Omega read-only analysis
  (structured JSON recommendation)
          │
          ▼
  Tirion remediation
  (approved target repository only)
          │
          ▼
  Backup + snapshot + diff policy
  (allowed files, max files, max lines, sensitive paths)
          │
          ▼
  Run tests and validation commands
          │
          ▼
  SonarQube rescan + CE task wait
  (issue resolution + quality-gate regression check)
          │
          ├── Pass ──► Accept + persist record
          └── Fail ──► Roll back changed files + reject
```

## Phase 6: Remediation Pipeline

`Phase6Pipeline.run_once()` coordinates one remediation cycle:

1. Recovers stale `running` pipeline runs.
2. Retrieves unresolved SonarQube issues with bounded pagination and retries.
3. Filters resolved issues and prioritizes remaining issues.
4. Records the baseline quality-gate status.
5. Uses `RemediationGuard` to skip already-accepted issues or issues at the attempt limit.
6. Retrieves bounded source context from the approved target repository.
7. Calls Omega with a structured prompt and validates the JSON recommendation.
8. Runs Tirion inside the approved target repository after creating a backup and snapshot.
9. Inspects changed files and diffs; rejects unrelated, sensitive, oversized, or excessive changes.
10. Runs configured tests and validation commands.
11. Triggers a SonarQube scan, waits for the Compute Engine task, checks issue status, and checks quality-gate regression.
12. Accepts only when tests and SonarQube verification pass; otherwise rolls back changed files and rejects.
13. Persists a complete execution record, attempt row, checkpoints, and events.

## Phase 8: Autonomous Monitoring Loop

`AutonomousRunner.run()` wraps `Phase6Pipeline.run_once()` in a bounded loop:

```text
Create monitoring run (status = monitoring)
          │
          ▼
  Check shutdown / duration / max cycles
          │
          ▼
  Run one Phase6Pipeline cycle
          │
          ├── No issues or all skipped
          │       └── Record no-op cycle + event, continue polling
          │
          ├── Cycle error
          │       └── Record failure, exponential backoff, continue until bound
          │
          └── Cycle records
                  └── Update metrics + progress report
          │
          ▼
  Sleep min(poll interval, remaining duration)
          │
          ▼
  Repeat until duration expires, max cycles reached, or shutdown
          │
          ▼
  Persist final checkpoint + finish monitoring run
```

Key properties:

- Default duration is 21,600 seconds (six hours); the run is never started automatically.
- Short mode defaults to one cycle, 60-second duration, 5-second poll, and 10-second progress interval.
- No-op cycles are recorded as `no_remediation_required` events.
- Duplicate prevention and maximum attempts are enforced by `RemediationGuard` and SQLite attempt rows.
- Cycle failures use exponential backoff from `RetryPolicy`, clamped to remaining duration.
- Shutdown is checked before cycles and after sleep; the CLI installs signal handlers through `ShutdownController`.
- Progress reports are emitted periodically and at start/finish through callback and structured logs.

## Persistence Model

SQLite path defaults to `data/nightcrew.db`.

| Table | Purpose |
|---|---|
| `runs` | One row per pipeline or autonomous run, with status, timestamps, project, target repo, metadata |
| `execution_records` | Complete per-issue execution record JSON and summary columns |
| `issue_attempts` | Issue fingerprint, attempt number, outcome, timestamps, error |
| `checkpoints` | Run state snapshots for recovery and progress |
| `events` | Persistent audit events for runs and issues |

`recover_interrupted_runs()` marks stale `running` runs as `interrupted`; the autonomous runner also recovers stale `monitoring` runs at startup.

## Reliability and Error Handling

- **Structured logging**: JSON records with sensitive keys and values redacted.
- **Retries**: bounded exponential backoff with jitter for transient SonarQube API failures and autonomous cycle failures.
- **Timeouts**: integration timeouts, test timeouts, scanner timeout, Compute Engine wait timeout, and `ExecutionDeadline` execution budgets.
- **Failure recovery**: pre-attempt backups, rollback on rejection, stale-run recovery, persistent history.
- **Duplicate prevention**: stable issue fingerprint plus accepted-attempt and max-attempt checks.
- **Health checks**: Tirion executable, Omega runtime files/prerequisites, SonarQube system status, Docker daemon.
- **Graceful shutdown**: signal handler sets a shutdown event; loops stop between cycles and interruptible waits.

## Security Boundaries

- Omega exposes only `terminal_list` and `terminal_read`; no write, delete, or shell tools.
- Omega blocks sensitive paths such as `.env`, key files, `.git`, and `.omega`.
- Path guards reject absolute paths, traversal, and symlink escapes.
- Tirion runner workspace must match the approved target repository.
- Backups are created before modifications; rollback restores only files changed by the attempt and refuses to overwrite concurrent edits.
- No destructive Git commands, no history deletion, no automatic merge, and no push to GitHub.
- Credentials come from environment variables and are redacted from logs, errors, scanner output, and test output.
