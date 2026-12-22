# Autonomous Tech Debt Night Crew

An autonomous AI engineering system that identifies, prioritizes, and safely remediates software technical debt using SonarQube, Omega, Tirion, Fireworks AI, Docker, Git, and SQLite.

Built for the WeMakeDevs Night Shift Hackathon 2026.

## Project Status

The project implements the full workflow from issue detection through verified remediation and persistent audit history:

- [x] Environment preparation and repository setup
- [x] Tirion integration
- [x] Omega read-only analysis runtime
- [x] SonarQube issue, quality gate, and metrics integration
- [x] Phase 6 — autonomous technical debt remediation pipeline
- [x] Phase 7 — reliability engineering
- [x] Phase 8 — controlled autonomous execution mode and short test mode
- [x] Phase 9 — documentation and submission materials

Live end-to-end verification against Docker, SonarQube, Omega, and Tirion was **not** possible in the current workspace environment because `FIREWORKS_API_KEY` and `SONAR_TOKEN` were not set and Docker Desktop pipe access was denied. The pipeline and autonomous runner were verified with mocks and real internal components. See [Known Limitations](#known-limitations).

## What the System Does

1. Retrieves unresolved issues from SonarQube.
2. Filters and prioritizes issues by severity and remediation effort.
3. Reads bounded source context from the approved target repository.
4. Sends issue details and context to the read-only Omega runtime for structured analysis.
5. Delegates the proposed code change to Tirion inside the approved target repository.
6. Creates a pre-attempt backup and inspects the resulting file changes and diff.
7. Runs configured tests and validation commands.
8. Triggers a SonarQube scan, waits for the Compute Engine task, and verifies the original issue was resolved.
9. Accepts the fix only when tests and SonarQube verification pass; otherwise rejects and rolls back.
10. Persists runs, execution records, attempts, checkpoints, and audit events in SQLite.
11. Optionally runs a bounded autonomous monitoring loop with polling, progress reporting, retries, duplicate prevention, and graceful shutdown.

## Architecture

```text
project/
├── nightcrew.py                    # CLI entry point
├── src/
│   ├── integrations/               # Tirion, Omega, SonarQube, scanner adapters
│   ├── orchestrator/               # Config, models, Phase 6 pipeline, CLI
│   ├── remediation/                # Prioritizer, context, Omega analysis, Tirion execution, change control, validation
│   ├── quality/                    # SonarQube rescan and issue-resolution verifier
│   ├── reliability/                # Logging, retry, deadlines, shutdown, process monitor, deduplication, health, errors
│   ├── monitoring/                 # Phase 8 autonomous runner and progress reporting
│   ├── storage/                    # SQLite persistence
│   └── utils/                      # Path safety and secret redaction
├── omega/                          # Omega TypeScript runtime and read-only tools
├── sonarqube/                      # SonarQube Docker Compose
└── tests/                          # Unit and integration tests
```

Detailed documentation:

- [System architecture](documentation/architecture/README.md)
- [Installation, configuration, and operation](documentation/setup/README.md)
- [Demonstration, test results, limitations, and summary](documentation/demo/README.md)

## Requirements

- Windows 11 with WSL2 Ubuntu for the original development environment
- Python 3.12 (the existing WSL virtual environment is at `project/.venv`)
- Docker Desktop with SonarQube Community
- Node.js and npm for the Omega TypeScript runtime
- Git
- Tirion CLI / desktop installation
- Omega runtime dependencies in `project/omega/node_modules`
- Fireworks AI credentials and SonarQube token supplied through environment variables

## Quick Start

From the project directory:

```powershell
cd D:\NightShiftHackathon\project
python nightcrew.py --help
python nightcrew.py --health-check
```

Set credentials in your local shell only. Do not commit them and do not put them in source files:

```powershell
$env:FIREWORKS_API_KEY = "<your-fireworks-key>"
$env:SONAR_TOKEN = "<your-sonar-token>"
$env:SONAR_HOST_URL = "http://localhost:9000"
```

## Running Modes

### One-shot remediation

```powershell
cd D:\NightShiftHackathon\project
python nightcrew.py --max-issues 1
```

Process one issue. Use `--issue-key` to target a specific unresolved SonarQube issue.

### Dry run

```powershell
python nightcrew.py --dry-run --max-issues 1
```

Analyzes the issue and produces a recommendation without invoking Tirion.

### Short autonomous test mode

```powershell
python nightcrew.py --short-mode
```

Runs one autonomous verification cycle with safe defaults:

- duration: 60 seconds
- poll interval: 5 seconds
- progress interval: 10 seconds
- maximum cycles: 1

### Autonomous six-hour mode

```powershell
python nightcrew.py --autonomous
```

Runs continuous monitoring with the default duration of 21,600 seconds (six hours) and a 300-second poll interval. The system does not start a six-hour run automatically.

Custom overrides:

```powershell
python nightcrew.py --autonomous --duration-seconds 3600 --poll-seconds 60 --progress-seconds 120
```

### Health checks

```powershell
python nightcrew.py --health-check
```

Checks Tirion, Omega, SonarQube, and Docker. It reports healthy/unhealthy status without printing secrets.

## Environment Variables

| Variable | Purpose | Default |
|---|---|---|
| `FIREWORKS_API_KEY` | Fireworks AI credential for Omega | Required for live Omega |
| `SONAR_TOKEN` | SonarQube API and scanner token | Required for live SonarQube |
| `SONAR_HOST_URL` | SonarQube host URL | `http://localhost:9000` |
| `NIGHTCREW_TARGET_REPO` | Approved target repository path | `repositories/autonomous-tech-debt-night-crew` |
| `NIGHTCREW_SONAR_PROJECT_KEY` or `SONAR_PROJECT_KEY` | Target SonarQube project key | `Night-Crew-Remediation-Sandbox` |
| `NIGHTCREW_TEST_COMMAND` | Test command run in the target repository | `pytest -q` |
| `NIGHTCREW_SCANNER_COMMAND` | SonarQube scanner command | `pysonar` |
| `NIGHTCREW_DB_PATH` | SQLite history path | `data/nightcrew.db` |
| `NIGHTCREW_BACKUP_ROOT` | Backup directory | `backups/` |
| `NIGHTCREW_MAX_FILES_CHANGED` | Maximum files per remediation attempt | `3` |
| `NIGHTCREW_MAX_DIFF_LINES` | Maximum changed lines per attempt | `200` |
| `NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE` | Maximum attempts per issue | `2` |
| `NIGHTCREW_RETRY_MAX_ATTEMPTS` | Retry attempts for transient API failures | `3` |
| `NIGHTCREW_RETRY_BASE_DELAY` | Initial retry delay in seconds | `1.0` |
| `NIGHTCREW_RETRY_MAX_DELAY` | Maximum retry delay in seconds | `30.0` |
| `NIGHTCREW_RETRY_JITTER` | Retry jitter fraction | `0.2` |
| `NIGHTCREW_EXECUTION_TIME_LIMIT` | Per-run execution time limit in seconds | `1800` |
| `NIGHTCREW_AUTONOMOUS_DURATION_SECONDS` | Default autonomous duration | `21600` |
| `NIGHTCREW_POLL_INTERVAL_SECONDS` | Default autonomous poll interval | `300` |
| `NIGHTCREW_PROGRESS_INTERVAL_SECONDS` | Default progress report interval | `60` |
| `NIGHTCREW_AUTONOMOUS_MAX_CYCLES` | Optional maximum autonomous cycles | unset |
| `NIGHTCREW_OMEGA_TIMEOUT` | Omega timeout in seconds | `240` |
| `NIGHTCREW_TIRION_TIMEOUT` | Tirion timeout in seconds | `300` |
| `NIGHTCREW_SONAR_TIMEOUT` | SonarQube API timeout in seconds | `30` |
| `NIGHTCREW_SONAR_SCAN_TIMEOUT` | SonarQube scanner timeout in seconds | `600` |
| `NIGHTCREW_CE_WAIT_TIMEOUT` | Compute Engine task wait timeout in seconds | `120` |
| `NIGHTCREW_CE_POLL_INTERVAL` | Compute Engine poll interval in seconds | `2.0` |
| `NIGHTCREW_TEST_TIMEOUT` | Test command timeout in seconds | `300` |
| `NIGHTCREW_LOG_LEVEL` | Structured log level | `INFO` |
| `NIGHTCREW_DRY_RUN` | Enable dry-run mode | `false` |

The code does not read `.env` files or credential files directly; credentials are read from environment variables and redacted from logs and error reports.

## Security

- Secrets are never hardcoded and are redacted from structured logs, test output, scanner output, and error reports.
- `.env`, credential, key, `.git`, and `.omega` paths are blocked from context retrieval and Omega read tools.
- Omega remains read-only with `terminal_list` and `terminal_read` only.
- Tirion runs only against the approved target repository and uses its existing sandbox/access flags.
- Pre-attempt backups are created before remediation; rollback restores only files changed by the attempt.
- Change control rejects unrelated files, sensitive files, excessive file counts, and excessive diffs.
- A remediation is accepted only after tests and SonarQube verification pass.
- No Git history deletion, destructive Git commands, automatic merge, or push to GitHub is implemented.
- SonarQube credentials and project configuration are never modified by the application.

## Verification Results

Verified in the current workspace:

```text
pytest -q
337 passed, 0 failed, 3 skipped
```

The 3 skipped tests are the live Tirion test gated by `RUN_TIRION_LIVE_TEST=1` and two symlink tests skipped on this host.

Other checks:

- `python -m compileall -q src nightcrew.py` — passed
- `python nightcrew.py --help` — passed
- `node node_modules/typescript/bin/tsc --noEmit` (from `project/omega`) — passed
- `git diff --check` — no whitespace errors (only CRLF/LF line-ending warnings)

Live health check observed in this environment:

| Check | Result | Details |
|---|---|---|
| Tirion | Healthy | Tirion executable found |
| Omega | Unhealthy | `FIREWORKS_API_KEY` environment variable is missing |
| SonarQube | Unhealthy | `SONAR_TOKEN` environment variable is missing |
| Docker | Unhealthy | Permission denied connecting to Docker Desktop pipe |

## Known Limitations

- No live end-to-end run against Docker/SonarQube, live Omega, or live Tirion was performed in this environment; credentials and Docker access were unavailable. Mocked tests cover the workflow and failure paths.
- No real six-hour run was executed.
- `project/omega/tests/` is empty and there is no TypeScript test suite. On this Windows shell, `npm run typecheck` and `npm test` fail because `project/omega/node_modules/.bin` contains WSL-style shims without Windows `.cmd` wrappers. The TypeScript typecheck passes through the direct Node entry point.
- The target repository still has the pre-existing untracked `.scannerwork/` and `project/tech_debt_demo.py`; no target files were modified during implementation.
- No screenshots were captured. Evidence consists of source code, tests, CLI output, health-check output, and SQLite history written at runtime.
- No commits or pushes were made.

## Testing

```powershell
cd D:\NightShiftHackathon\project
python -m compileall -q src nightcrew.py
pytest -q
python nightcrew.py --help
python nightcrew.py --health-check

cd D:\NightShiftHackathon\project\omega
node node_modules/typescript/bin/tsc --noEmit
```

## License

MIT License. See `LICENSE`.
