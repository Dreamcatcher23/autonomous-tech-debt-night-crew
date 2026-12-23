# Configuration

Night Crew is configured through environment variables, command-line options
and one local Omega file. Nothing machine-specific is stored in the repository.
Relative paths in environment variables resolve against the directory you run
`nightcrew.py` from, so run it from the project root or use absolute paths.

## Approved workspace

`NIGHTCREW_WORKSPACE_ROOT` is the security boundary for repository access.

| Aspect | Behavior |
|---|---|
| Default | `workspace/` inside the project root. |
| Resolution | `src/utils/workspace.py` resolves it for Python. The orchestrator passes the resolved value to the Omega process as `NIGHTCREW_WORKSPACE_ROOT`, so Python and TypeScript always enforce the same root. |
| Fallback in TypeScript | If the variable is absent (running `omega/src/server.ts` on its own), `workspaceRoot` from `omega/config/omega.json` is used, relative to the `omega/` directory. The example value is `../workspace`. |
| Rejected values | A filesystem root and the user's home directory, in both runtimes. |
| Default target repository | `<workspace>/sample-target` |

Omega can read only inside the active workspace. A request may narrow Omega to
one repository inside the root (the pipeline does this for the target
repository). A request that points outside the root, directly or through a
symlink, is rejected.

Keep the workspace dedicated to repositories you are willing to let Omega read.
Do not point it at a directory that holds unrelated projects or secrets.

## Required for live runs

| Variable | Purpose |
|---|---|
| `FIREWORKS_API_KEY` | Fireworks AI credential used by Omega. Omega returns a clear error if it is missing. |
| `SONAR_TOKEN` | SonarQube token for API calls and the scanner. |

Tirion uses its own provider configuration. See [installation.md](installation.md).

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `NIGHTCREW_WORKSPACE_ROOT` | `./workspace` in the project | Approved workspace root. |
| `NIGHTCREW_TARGET_REPO` | `<workspace>/sample-target` | Repository to remediate. |
| `SONAR_HOST_URL` | `http://localhost:9000` | SonarQube server URL. |
| `NIGHTCREW_SONAR_PROJECT_KEY` or `SONAR_PROJECT_KEY` | `Night-Crew-Remediation-Sandbox` | SonarQube project key. |
| `NIGHTCREW_TEST_COMMAND` | `pytest -q` | Validation command run in the target repository. |
| `NIGHTCREW_SCANNER_COMMAND` | `pysonar` | Scanner command. Night Crew appends the `-Dsonar.*` properties. |
| `NIGHTCREW_DB_PATH` | `./data/nightcrew.db` (project) | SQLite history file. |
| `NIGHTCREW_BACKUP_ROOT` | `./backups` (project) | Backup directory. Must be outside the target repository. |
| `NIGHTCREW_MAX_FILES_CHANGED` | `3` | Maximum files changed per attempt. |
| `NIGHTCREW_MAX_DIFF_LINES` | `200` | Maximum changed lines per attempt. |
| `NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE` | `2` | Attempts before an issue is skipped. |
| `NIGHTCREW_RETRY_MAX_ATTEMPTS` | `3` | Retries for transient SonarQube failures. |
| `NIGHTCREW_RETRY_BASE_DELAY` | `1.0` | Initial retry delay, seconds. |
| `NIGHTCREW_RETRY_MAX_DELAY` | `30.0` | Maximum retry delay, seconds. |
| `NIGHTCREW_RETRY_JITTER` | `0.2` | Retry jitter fraction, 0 to 1. |
| `NIGHTCREW_EXECUTION_TIME_LIMIT` | `1800` | Time limit for one run, seconds. |
| `NIGHTCREW_AUTONOMOUS_DURATION_SECONDS` | `21600` | Autonomous mode duration (six hours). |
| `NIGHTCREW_POLL_INTERVAL_SECONDS` | `300` | Autonomous poll interval. |
| `NIGHTCREW_PROGRESS_INTERVAL_SECONDS` | `60` | Progress report interval. |
| `NIGHTCREW_AUTONOMOUS_MAX_CYCLES` | unset | Optional cycle limit. |
| `NIGHTCREW_OMEGA_TIMEOUT` | `240` | Omega process timeout, seconds. |
| `NIGHTCREW_TIRION_TIMEOUT` | `300` | Tirion timeout, seconds. |
| `NIGHTCREW_SONAR_TIMEOUT` | `30` | SonarQube API timeout, seconds. |
| `NIGHTCREW_SONAR_SCAN_TIMEOUT` | `600` | Scanner timeout, seconds. |
| `NIGHTCREW_CE_WAIT_TIMEOUT` | `120` | Wait for the Compute Engine task, seconds. |
| `NIGHTCREW_CE_POLL_INTERVAL` | `2.0` | Compute Engine poll interval, seconds. |
| `NIGHTCREW_TEST_TIMEOUT` | `300` | Validation command timeout, seconds. |
| `NIGHTCREW_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |
| `NIGHTCREW_DRY_RUN` | `false` | Analyze only; do not invoke Tirion. |

Invalid values (non-numeric, non-positive timeouts, jitter outside 0 to 1, a
backup root inside the target repository) are rejected at start-up.

## Command-line options

```text
python nightcrew.py [--issue-key KEY] [--target-repo PATH] [--project-key KEY]
                    [--sonar-host URL] [--db-path PATH] [--dry-run]
                    [--max-issues N] [--health-check]
                    [--autonomous | --short-mode]
                    [--duration-seconds S] [--poll-seconds S]
                    [--progress-seconds S] [--max-cycles N]
```

| Mode | Command | Behavior |
|---|---|---|
| One-shot | `python nightcrew.py --max-issues 1` | Processes the top-priority unresolved issue. `--issue-key` targets a specific one. |
| Dry run | `python nightcrew.py --dry-run --max-issues 1` | Retrieves, prioritizes and analyzes with Omega. Does not run Tirion, tests or a rescan. |
| Short mode | `python nightcrew.py --short-mode` | One autonomous cycle with a 60 second duration, 5 second poll and 10 second progress interval. |
| Autonomous | `python nightcrew.py --autonomous` | Bounded monitoring loop; six hours unless overridden. Never starts on its own. |
| Health check | `python nightcrew.py --health-check` | Checks Tirion, Omega, SonarQube and Docker, then exits. |

## Omega local configuration

Create `omega/config/omega.json` from `omega/config/omega.example.json`
(git-ignored):

| Key | Meaning |
|---|---|
| `provider`, `model` | Model provider and model id used for read-only analysis. |
| `workspaceRoot` | Fallback workspace, relative to `omega/`. Overridden by `NIGHTCREW_WORKSPACE_ROOT`. |
| `timeoutMs`, `totalTimeoutMs` | Per-request and total model timeouts. |
| `maxFileReadBytes` | Largest file Omega will read (65536 bytes in the example). |
| `permissions` | Documents the intended read-only posture. The enforced restrictions are the two read-only tools registered in `server.ts`; this block is not what enforces them. |

Never put API keys in this file. The key comes from `FIREWORKS_API_KEY`.

## SonarQube project

The scanner passes `sonar.projectKey`, `sonar.host.url`, `sonar.sources=.` and
`sonar.projectBaseDir` on the command line, and the token through the
`SONAR_TOKEN` environment variable. Project-specific settings (exclusions,
external issue reports) belong in the target repository's
`sonar-project.properties`. The sample target shows one way to do this.

## Changing the validation command

`NIGHTCREW_TEST_COMMAND` runs in the target repository. A change is accepted
only if it exits with code 0 (an empty test suite exits non-zero under pytest).
Quote arguments that contain spaces:

```bash
export NIGHTCREW_TEST_COMMAND="python -m pytest -q"
```
