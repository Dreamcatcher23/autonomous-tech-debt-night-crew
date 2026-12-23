# Architecture

Autonomous Tech Debt Night Crew is a Python orchestrator that coordinates four
external systems. Each has one narrow job.

| System | Role in Night Crew | Can it modify code? |
|---|---|---|
| **SonarQube** | Detects issues, then re-scans and confirms whether the original issue is resolved. | No |
| **Omega** (Future AGI agent runtime, via Fireworks AI) | Reads the repository through two read-only tools and returns a structured remediation recommendation. | No |
| **Tirion** (Sonar's coding agent) | Applies the change inside the approved target repository. | Yes, within limits enforced around it |
| **Night Crew (Python)** | Prioritizes, builds context, applies change control, backs up, validates, verifies, records history. | Orchestrates only |

## System overview

```mermaid
flowchart TD
    subgraph Detect["Detection"]
        SQ[(SonarQube)]
    end

    subgraph Orchestrator["Night Crew orchestrator (Python)"]
        CLI["CLI<br/>orchestrator/cli.py"]
        AR["Autonomous runner<br/>monitoring/autonomous_runner.py"]
        PIPE["Remediation pipeline<br/>orchestrator/pipeline.py"]
        PRIO["Prioritizer<br/>remediation/prioritizer.py"]
        CTX["Context retriever<br/>remediation/context.py"]
        OA["Omega analyzer<br/>remediation/omega_analysis.py"]
        TR["Tirion remediator<br/>remediation/tirion_execution.py"]
        CC["Change control + backups<br/>remediation/change_control.py"]
        VAL["Validation<br/>remediation/validation.py"]
        VER["SonarQube verifier<br/>quality/sonar_verifier.py"]
        REL["Reliability safeguards<br/>retry, limits, shutdown, dedup, health"]
        DB[("SQLite history<br/>storage/sqlite_store.py")]
    end

    subgraph AI["AI runtimes"]
        OM["Omega runtime (Node.js)<br/>read-only tools"]
        TI["Tirion CLI<br/>workspace-scoped, sandboxed"]
    end

    REPO[("Target repository<br/>inside approved workspace")]

    CLI --> PIPE
    CLI --> AR --> PIPE
    PIPE -->|"1. unresolved issues"| SQ
    PIPE --> PRIO --> CTX
    CTX -->|"bounded, path-checked read"| REPO
    CTX --> OA --> OM
    OM -->|"terminal_list / terminal_read"| REPO
    OA -->|"2. recommendation (JSON)"| TR
    TR --> CC
    CC -->|"3. backup + snapshot"| REPO
    TR --> TI
    TI -->|"4. edit allowed files"| REPO
    CC -->|"5. diff policy check"| PIPE
    PIPE --> VAL -->|"6. run tests"| REPO
    VAL --> VER -->|"7. rescan + CE task + issue status + quality gate"| SQ
    VER -->|"pass: accept / fail: roll back"| PIPE
    PIPE --> DB
    REL -.-> PIPE
    REL -.-> AR
```

## Component responsibilities

### Entry points
- `nightcrew.py` calls `src/orchestrator/cli.py`. Modes: one-shot remediation,
  `--dry-run`, `--health-check`, `--short-mode`, `--autonomous`.
- `src/orchestrator/config.py` (`PipelineConfig`) reads environment variables,
  applies defaults and validates them. `src/utils/workspace.py` resolves the
  approved workspace root (`NIGHTCREW_WORKSPACE_ROOT`).

### Orchestration
- `src/orchestrator/pipeline.py` (`RemediationPipeline`) runs one cycle for the
  highest-priority issues and owns accept, reject and rollback decisions.
- `src/monitoring/autonomous_runner.py` (`AutonomousRunner`) repeats cycles
  within a duration, poll interval and optional cycle limit. It records no-op
  cycles, backs off after failed cycles and honors graceful shutdown.
- `src/orchestrator/models.py` holds the data classes (issues, recommendations,
  execution records, outcomes).

### Detection and prioritization
- `src/integrations/sonarqube.py` is a small read-only SonarQube Web API client
  (issues, quality gate, metrics, Compute Engine tasks, system status).
- `src/remediation/prioritizer.py` scores issues by severity weight minus an
  effort-based complexity penalty, and filters out already resolved issues.

### Context and analysis
- `src/remediation/context.py` reads a bounded window of the affected file
  after path, symlink and sensitive-file checks.
- `src/remediation/omega_analysis.py` builds the analysis prompt and validates
  the JSON recommendation (`summary`, `root_cause`, `proposed_changes`,
  `affected_files`, `risk_level`, `tests_to_run`, `rationale`, optional
  `confidence`).
- `src/integrations/omega.py` starts `omega/src/server.ts` through `npx tsx`,
  after confirming the workspace matches the approved root.
- `omega/src/server.ts` exposes only `terminal_list` and `terminal_read` to the
  model, with path, symlink, sensitive-file and size restrictions.

### Controlled modification
- `src/integrations/tirion.py` launches the Tirion CLI in `build` mode with
  `--access workspace`, `--shell-sandbox required` and
  `--prompt-permission-mode fail-on-ask`, scoped to the target repository.
- `src/remediation/tirion_execution.py` (`TirionRemediator`) takes a snapshot
  and a backup, builds a prompt that names the only allowed files, runs Tirion,
  then compares snapshots.
- `src/remediation/change_control.py` provides snapshots (SHA-256 per file),
  `BackupManager`, diff generation and `ChangePolicy`, which rejects an attempt
  when nothing changed, too many files changed, files outside the allowed set
  changed, sensitive files changed, or the diff is too large.

### Validation and verification
- `src/remediation/validation.py` runs the configured test commands in the
  target repository. SonarQube verification only runs if they pass.
- `src/quality/sonar_verifier.py` runs the scanner, waits for the Compute
  Engine task to reach `SUCCESS`, then requires the original issue to be
  returned by SonarQube with status `RESOLVED` or `CLOSED` and the quality gate
  not to regress from `OK`. An issue that SonarQube no longer returns at all is
  **not** accepted as resolved, because an incomplete scan looks identical.
- `src/integrations/sonar_scanner.py` runs the configured scanner command in
  the target repository and reads `.scannerwork/report-task.txt`.

### Persistence and reliability
- `src/storage/sqlite_store.py` stores `runs`, `execution_records`,
  `issue_attempts`, `checkpoints` and `events`. Interrupted runs are recovered
  at start-up.
- `src/reliability/` contains structured redacted logging, retry with
  exponential backoff and jitter, execution deadlines, shutdown handling,
  duplicate and maximum-attempt prevention (`deduplication.py`), error
  classification and health checks for Tirion, Omega, SonarQube and Docker.
- `src/utils/path_guard.py` and `src/utils/redaction.py` provide path-safety
  and secret-redaction helpers used across the code base.

## Information flow for one issue

```mermaid
sequenceDiagram
    autonumber
    participant P as Pipeline
    participant S as SonarQube
    participant O as Omega
    participant C as Change control
    participant T as Tirion
    participant R as Target repo
    participant D as SQLite

    P->>S: get unresolved issues, baseline quality gate
    P->>P: prioritize, check attempt limit and duplicates
    P->>R: read bounded context (path-guarded)
    P->>O: analysis prompt + context
    O->>R: terminal_list / terminal_read (read-only)
    O-->>P: JSON recommendation
    P->>C: snapshot + backup
    C->>R: copy repository to backup root
    P->>T: remediation prompt (allowed files only)
    T->>R: edit
    P->>C: compare snapshots, build diff, apply policy
    alt policy violated
        C->>R: restore from backup
        P->>D: record rejected
    else policy satisfied
        P->>R: run tests
        P->>S: rescan, wait for CE task, read issue status and quality gate
        alt tests pass and issue resolved and gate not regressed
            P->>D: record accepted
        else any check fails
            P->>R: roll back changed files
            P->>D: record rejected
        end
    end
```

## Outcomes

Each processed issue ends in exactly one outcome stored in `execution_records`:
`accepted`, `rejected` (change control, tests or SonarQube verification failed;
changes rolled back), `failed` (unexpected error; rollback attempted),
`dry_run` (analysis only), or `skipped` (already accepted or attempt limit
reached).

## What is implemented and what is verified

| Area | State |
|---|---|
| All components above | Implemented. |
| Unit and mocked integration tests | 358 collected. All run tests pass on Windows and Linux; the opt-in live Tirion test is skipped by default. See [README](../README.md#running-tests). |
| End-to-end remediation against live SonarQube, Omega and Tirion | Demonstrated once for the planted `TODO` scenario. See [demo-results.md](demo-results.md). |
| Autonomous monitoring loop | Implemented and covered by mocked tests. A full six-hour run has not been executed. |
| Remediation scope | Validated for comment-level technical debt in a single file. Other issue types are not claimed. |
