# Installation, Configuration, and Operation

## Prerequisites

The original project environment uses:

- Windows 11 with WSL2 Ubuntu
- Python 3.12 virtual environment at `project/.venv` (WSL-based in this workspace)
- Docker Desktop with SonarQube Community
- Node.js and npm for `project/omega`
- Git and GitHub CLI
- Tirion CLI/desktop installation
- Fireworks AI credentials
- SonarQube token

## Project Locations

- Workspace root: `D:\NightShiftHackathon`
- Main project: `D:\NightShiftHackathon\project`
- Target repository: `D:\NightShiftHackathon\repositories\autonomous-tech-debt-night-crew`

## Installation Notes

This repository already contains the project structure and existing integrations. Do not recreate the project from scratch.

1. Confirm Python can import the project from `project/`:
   ```powershell
   cd D:\NightShiftHackathon\project
   python -m compileall -q src nightcrew.py
   ```
2. Confirm Omega dependencies are present in `project/omega/node_modules`.
3. Confirm SonarQube is running on `http://localhost:9000` and the sandbox project exists.
4. Configure environment variables in the shell where you run the application.

## Environment Variables

Set credentials locally only. Never commit them and never paste them into documentation or logs.

```powershell
$env:FIREWORKS_API_KEY = "<your-fireworks-key>"
$env:SONAR_TOKEN = "<your-sonar-token>"
$env:SONAR_HOST_URL = "http://localhost:9000"
```

Optional settings:

| Variable | Purpose | Default |
|---|---|---|
| `NIGHTCREW_TARGET_REPO` | Approved target repository | `repositories/autonomous-tech-debt-night-crew` |
| `NIGHTCREW_SONAR_PROJECT_KEY` / `SONAR_PROJECT_KEY` | Target SonarQube project key | `Night-Crew-Remediation-Sandbox` |
| `NIGHTCREW_TEST_COMMAND` | Test command in target repo | `pytest -q` |
| `NIGHTCREW_SCANNER_COMMAND` | SonarQube scanner command | `pysonar` |
| `NIGHTCREW_DB_PATH` | SQLite database path | `data/nightcrew.db` |
| `NIGHTCREW_BACKUP_ROOT` | Backup directory | `backups/` |
| `NIGHTCREW_MAX_FILES_CHANGED` | Max files per attempt | `3` |
| `NIGHTCREW_MAX_DIFF_LINES` | Max changed lines per attempt | `200` |
| `NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE` | Max attempts per issue | `2` |
| `NIGHTCREW_RETRY_MAX_ATTEMPTS` | Retry attempts | `3` |
| `NIGHTCREW_RETRY_BASE_DELAY` | Initial retry delay | `1.0` |
| `NIGHTCREW_RETRY_MAX_DELAY` | Maximum retry delay | `30.0` |
| `NIGHTCREW_RETRY_JITTER` | Retry jitter fraction | `0.2` |
| `NIGHTCREW_EXECUTION_TIME_LIMIT` | Per-run execution limit | `1800` |
| `NIGHTCREW_AUTONOMOUS_DURATION_SECONDS` | Autonomous duration | `21600` |
| `NIGHTCREW_POLL_INTERVAL_SECONDS` | Autonomous poll interval | `300` |
| `NIGHTCREW_PROGRESS_INTERVAL_SECONDS` | Progress report interval | `60` |
| `NIGHTCREW_AUTONOMOUS_MAX_CYCLES` | Optional cycle limit | unset |
| `NIGHTCREW_OMEGA_TIMEOUT` | Omega timeout | `240` |
| `NIGHTCREW_TIRION_TIMEOUT` | Tirion timeout | `300` |
| `NIGHTCREW_SONAR_TIMEOUT` | SonarQube API timeout | `30` |
| `NIGHTCREW_SONAR_SCAN_TIMEOUT` | Scanner timeout | `600` |
| `NIGHTCREW_CE_WAIT_TIMEOUT` | Compute Engine wait timeout | `120` |
| `NIGHTCREW_CE_POLL_INTERVAL` | Compute Engine poll interval | `2.0` |
| `NIGHTCREW_TEST_TIMEOUT` | Test command timeout | `300` |
| `NIGHTCREW_LOG_LEVEL` | Structured log level | `INFO` |
| `NIGHTCREW_DRY_RUN` | Enable dry-run mode | `false` |

The application does not read `.env` or credential files directly.

## Health Checks

Run:

```powershell
cd D:\NightShiftHackathon\project
python nightcrew.py --health-check
```

Checks:

- **Tirion**: executable exists; optional probe mode runs `--version`.
- **Omega**: runtime directory, `src/server.ts`, `node_modules`, `npx`, and `FIREWORKS_API_KEY`.
- **SonarQube**: `SONAR_TOKEN` availability and `/api/system/status` status `UP`.
- **Docker**: `docker info` daemon reachability.

In this workspace, the live health check reported:

- Tirion: healthy
- Omega: unhealthy (`FIREWORKS_API_KEY` missing)
- SonarQube: unhealthy (`SONAR_TOKEN` missing)
- Docker: unhealthy (Docker Desktop pipe permission denied)

## Running Modes

### One-shot remediation

```powershell
cd D:\NightShiftHackathon\project
python nightcrew.py --max-issues 1
```

Target a specific issue:

```powershell
python nightcrew.py --issue-key <sonar-issue-key> --max-issues 1
```

### Dry run

```powershell
python nightcrew.py --dry-run --max-issues 1
```

### Short autonomous test mode

```powershell
python nightcrew.py --short-mode
```

Defaults: 60-second duration, 5-second poll, 10-second progress interval, one cycle.

### Six-hour autonomous mode

```powershell
python nightcrew.py --autonomous
```

Defaults: 21,600-second duration, 300-second poll, 60-second progress interval, no cycle limit. The run is never started automatically.

Custom overrides:

```powershell
python nightcrew.py --autonomous --duration-seconds 3600 --poll-seconds 60 --progress-seconds 120 --max-cycles 10
```

## Test and Verification Commands

```powershell
cd D:\NightShiftHackathon\project
python -m compileall -q src nightcrew.py
pytest -q
python nightcrew.py --help
python nightcrew.py --health-check

cd D:\NightShiftHackathon\project\omega
node node_modules/typescript/bin/tsc --noEmit
```

## Troubleshooting

### `FIREWORKS_API_KEY` or `SONAR_TOKEN` missing

Set the environment variables in the same PowerShell/cmd session used to run `nightcrew.py`.

### Docker permission denied

Start Docker Desktop and confirm `docker info` works in the same shell. The health check will remain unhealthy until the Docker pipe is accessible.

### `pysonar` not found

`pysonar` may exist only in the WSL virtual environment. Set `NIGHTCREW_SCANNER_COMMAND` to the scanner command available in your environment, or run from the environment where it is installed.

### Windows npm scripts cannot find `tsc` or `tsx`

If `project/omega/node_modules` was installed under WSL, `node_modules/.bin` may contain Unix-style shims without Windows `.cmd` wrappers. Run `npm install` from `project/omega` in Windows PowerShell with registry access, or run the npm scripts inside WSL. The direct Node typecheck command works without the shims:

```powershell
cd D:\NightShiftHackathon\project\omega
node node_modules/typescript/bin/tsc --noEmit
```
