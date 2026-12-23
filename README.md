# Autonomous Tech Debt Night Crew

An autonomous maintenance workflow that finds technical debt in SonarQube,
analyzes it with a read-only AI agent, fixes it with a constrained coding agent,
and only keeps the change if tests pass and SonarQube confirms the issue is
gone.

Built for the WeMakeDevs Night Shift Hackathon 2026.

| Role | Tool |
|---|---|
| Detection and verification | [SonarQube](https://www.sonarsource.com/products/sonarqube/) Community Build |
| Read-only analysis | [Omega](https://docs.futureagi.com/docs/omega/get-started/start) agent runtime (Future AGI), models via Fireworks AI |
| Controlled code modification | [Tirion](https://www.tirioncode.com/) coding agent (Sonar) |
| Orchestration, change control, history | Python 3.12+, SQLite |

## Problem

Technical debt accumulates because it is never urgent. Teams know about the
backlog, but nobody has time to work through hundreds of small, low-risk issues.
Handing that backlog to a general code assistant is risky: it can touch
unrelated files, skip validation, and report success without proof.

## Solution

Night Crew treats remediation as a controlled pipeline, not a chat session.
Each AI tool has one narrow job, and every change must pass independent checks
before it is accepted. A failed check restores the original files and records
why.

How this differs from a normal code assistant:

| Normal assistant | Night Crew |
|---|---|
| You choose the task and the files. | The task comes from SonarQube, ranked by severity and effort. |
| One model reads and writes. | Analysis (Omega, read-only) and modification (Tirion) are separate agents. |
| You review the diff. | Code enforces a diff policy: allowed files, file count, line count, no sensitive files. |
| "It should work." | Tests must pass and SonarQube must confirm the original issue is resolved. |
| Undo is manual. | A backup is taken first and failed attempts are rolled back automatically. |
| Chat history. | Runs, attempts, checkpoints and events are stored in SQLite. |

## Key features

- **Issue retrieval and prioritization** from SonarQube (severity weight minus an effort penalty).
- **Bounded context retrieval** with path, symlink and sensitive-file checks.
- **Read-only AI analysis**: Omega exposes only `terminal_list` and `terminal_read`, confined to an approved workspace.
- **Constrained remediation**: Tirion runs workspace-scoped with a required shell sandbox and `fail-on-ask`.
- **Change control**: SHA-256 snapshots, full backups, diff policy, automatic rollback.
- **Quality-gate verification**: rescan, Compute Engine task, issue status and quality-gate regression check. An issue that vanishes from SonarQube is *not* treated as fixed.
- **Reliability safeguards**: retries with backoff, execution deadlines, graceful shutdown, duplicate and max-attempt prevention, health checks, structured redacted logging.
- **Bounded autonomous mode** that polls on an interval, with progress reports and no-op cycle recording.
- **Persistent history** of every run in SQLite.

## Architecture

```mermaid
flowchart LR
    SQ[(SonarQube)] -->|unresolved issues| ORCH
    subgraph ORCH["Night Crew orchestrator (Python)"]
        direction TB
        P[Prioritize] --> C[Retrieve context]
        C --> A[Request analysis]
        A --> R[Remediate]
        R --> CC[Change control<br/>backup, diff policy]
        CC --> V[Validate<br/>tests]
        V --> VF[Verify<br/>rescan + gate]
        VF --> D{Pass?}
        D -->|yes| ACC[Accept]
        D -->|no| RB[Roll back]
    end
    A <-->|JSON recommendation| OM[Omega<br/>read-only tools]
    R <--> TI[Tirion<br/>workspace-scoped]
    VF <--> SQ
    ORCH --> DB[(SQLite history)]
    OM -.reads.-> REPO[(Target repo<br/>in approved workspace)]
    TI -.edits.-> REPO
```

Component details, sequence diagram and module map: [docs/architecture.md](docs/architecture.md).

## How the autonomous workflow works

1. Fetch unresolved issues from SonarQube, record the baseline quality gate.
2. Rank issues, skip ones already accepted or out of attempts.
3. Read a bounded, path-checked window of the affected file.
4. Omega analyzes it and returns a structured recommendation (cause, proposed change, risk, confidence).
5. Snapshot and back up the target repository.
6. Tirion applies the change, told it may edit only the named files.
7. Change control compares snapshots. Any violation restores the backup.
8. Run the validation command. Failure rolls back.
9. Rescan with SonarQube and require the issue to be returned as `RESOLVED` or `CLOSED`, the task to succeed and the quality gate not to regress.
10. Accept or roll back, then store the full record.

Step-by-step behavior and failure handling: [docs/execution-workflow.md](docs/execution-workflow.md).

## Repository structure

```text
.
├── nightcrew.py              CLI entry point
├── src/
│   ├── orchestrator/         config, models, remediation pipeline, CLI
│   ├── integrations/         Omega, SonarQube client, scanner, Tirion adapters
│   ├── remediation/          prioritizer, context, Omega analysis, Tirion execution,
│   │                         change control, validation
│   ├── quality/              SonarQube rescan and issue verification
│   ├── monitoring/           autonomous runner, progress reports
│   ├── reliability/          retry, limits, shutdown, dedup, health, logging, errors
│   ├── storage/              SQLite execution history
│   └── utils/                path guard, secret redaction, workspace root
├── omega/                    TypeScript read-only inspection runtime
│   └── config/omega.example.json
├── sonarqube/                docker-compose.yml for SonarQube Community
├── examples/
│   ├── sample-target/        safe repository with the planted technical debt
│   └── remediated/           the accepted result of the demonstration
├── tests/{unit,integration}/
├── docs/                     architecture, installation, configuration, workflow,
│                             security, demo results and guide
└── .github/workflows/tests.yml
```

## Prerequisites

Python 3.12+, Node.js 22.18+, Git, Docker (for local SonarQube), Tirion, a
Fireworks AI API key and a SonarQube token. Night Crew does not work out of the
box on an arbitrary repository. It needs these services configured and a target
repository inside the approved workspace. See [docs/installation.md](docs/installation.md).

## Installation

```bash
git clone https://github.com/Dreamcatcher23/autonomous-tech-debt-night-crew.git
cd autonomous-tech-debt-night-crew
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
(cd omega && npm ci)
cp omega/config/omega.example.json omega/config/omega.json
mkdir workspace
docker compose -f sonarqube/docker-compose.yml up -d
```

Then install Tirion, create a SonarQube token, and export your credentials. Full
steps, including Windows PowerShell commands: [docs/installation.md](docs/installation.md).

## Configuration

Everything is configured through environment variables. Start from
[`.env.example`](.env.example) (placeholders only; Night Crew never reads `.env`
itself, you load it into your shell).

| Variable | Purpose |
|---|---|
| `FIREWORKS_API_KEY` | Model access for Omega. |
| `SONAR_TOKEN` | SonarQube API and scanner access. |
| `NIGHTCREW_WORKSPACE_ROOT` | Approved workspace. Omega can read only here. Default `./workspace`. |
| `NIGHTCREW_TARGET_REPO` | Repository to remediate. Default `<workspace>/sample-target`. |
| `NIGHTCREW_SONAR_PROJECT_KEY` | SonarQube project key. |
| `NIGHTCREW_TEST_COMMAND` | Validation command. Default `pytest -q`. |

All options: [docs/configuration.md](docs/configuration.md).

## Running the application

```bash
python nightcrew.py --health-check               # Tirion, Omega, SonarQube, Docker
python nightcrew.py --dry-run --max-issues 1     # analyze only
python nightcrew.py --max-issues 1               # one remediation cycle
python nightcrew.py --issue-key <KEY>            # a specific SonarQube issue
python nightcrew.py --short-mode                 # one 60 s autonomous cycle
python nightcrew.py --autonomous                 # bounded loop, 6 h by default
python -m src.reporting --db data/nightcrew.db   # morning report (last 24 h)
```

## Running tests

```bash
python -m pytest -q
```

The default suite needs no credentials, network, SonarQube or Tirion. It covers
configuration validation, path and workspace guards, symlink escape, secret
redaction, SonarQube client and verifier, scanner adapter, change control,
backup and rollback, Tirion and Omega adapters (with mocks), the full pipeline
with mocked services, SQLite persistence, retries, deadlines, shutdown,
health checks and the autonomous runner.

Results when this repository was prepared:

| Environment | Result |
|---|---|
| Windows, Python 3.14 | 355 passed, 3 skipped |
| Ubuntu (WSL), Python 3.12 | 357 passed, 1 skipped |

The 3 skips on Windows are two symlink-escape tests (the host lacked symlink
privilege; they run and pass on Linux) and the opt-in live Tirion test
(`RUN_TIRION_LIVE_TEST=1`, which launches the real Tirion and calls the model
provider). The TypeScript runtime passes `npm run typecheck`. There is no
TypeScript unit-test suite. The Omega workspace restrictions were exercised by
running the server against bad roots and escaping requests (see
[docs/security.md](docs/security.md)) but are not part of the automated suite.

## Successful remediation demonstration

On 23 December 2026 Night Crew completed a live end-to-end remediation:

- SonarQube reported five `TODO` comments in `nightcrew_test_debt.py`.
- Omega recommended removing them without touching code (confidence 0.94, risk low).
- Tirion removed the five lines. `calculate_total()` was not modified.
- Change control passed: one file, six removed lines.
- Validation passed.
- SonarQube confirmed the issue `CLOSED` and the quality gate `OK` (it was `ERROR` before).

```diff
-# TODO: Replace this placeholder with a proper implementation.
-# TODO: Remove this temporary compatibility workaround.
-# TODO: Document the expected input format.
-# TODO: Add validation for empty input.
-# TODO: Remove this temporary debugging marker.
-
 def calculate_total(items):
     return sum(items)
```

Details and honest scope: [docs/demo-results.md](docs/demo-results.md).
Reproduce it on the bundled sample: [docs/demo-guide.md](docs/demo-guide.md).

## Security and safety controls

- Omega has only two read-only tools, confined to the approved workspace, with path-traversal, symlink-escape, sensitive-file and file-size protections.
- Tirion is scoped to the target repository with a required shell sandbox. Anything that needs approval is refused.
- A code-enforced diff policy and automatic backup and rollback surround every change.
- Credentials come from environment variables only and are redacted from logs, errors and outputs.
- Night Crew never commits, pushes, merges or rewrites Git history.

Full model and known gaps: [docs/security.md](docs/security.md).

## Current limitations

- Demonstrated live on one synthetic, comment-level issue. Other issue types (bugs, vulnerabilities, multi-file refactors) are not validated.
- Requires configured SonarQube, Omega (Node.js), Tirion and a Fireworks key. It is not a drop-in tool for any repository.
- The project was developed on Windows 11 with the orchestrator in WSL2. Live end-to-end runs on native Linux and macOS have not been performed.
- Tirion is required even for `--dry-run`.
- The six-hour autonomous mode is implemented and tested with mocks, but a full six-hour run has not been executed.
- For externally imported SonarQube issues, a closed status means the issue is absent from the latest import. The sample target generates its report from current code to keep that honest; your own reports need the same care.
- `src/reliability/process_monitor.py` is not wired into the pipeline.
- LLM output is not deterministic, so the exact edit can differ between runs. The controls (diff policy, tests, SonarQube) are what make the result trustworthy.
- Backups and SQLite history are not pruned automatically.

## Future improvements

- A TypeScript test suite for the Omega workspace guards.
- Support for more issue categories with rule-specific validation commands.
- Opening a pull request for review instead of leaving changes in the working tree.
- Pruning and size limits for backups.
- A native Linux and macOS live verification pass.
- Wiring the process monitor into subprocess execution.

## Hackathon attribution

Created by [Dreamcatcher23](https://github.com/Dreamcatcher23) for the
WeMakeDevs Night Shift Hackathon 2026. It integrates SonarQube, Omega (Future
AGI) and Tirion (Sonar). Those products and their names belong to their owners.

## License

MIT. See [LICENSE](LICENSE).
