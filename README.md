# Autonomous Tech Debt Night Crew

An autonomous AI engineering team designed to identify, prioritize, and remediate software quality issues with minimal human intervention.

## Project Overview

This project aims to automate software quality improvement through AI agents, code analysis, and reliable workflow execution.

## Technology Stack

- Python 3.12
- Tirion – AI coding task execution
- Omega – Agent orchestration
- SonarQube – Static code analysis
- Docker – Containerized infrastructure
- Git and GitHub – Version control

## Planned Capabilities

1. Scan repositories for technical debt.
2. Identify and prioritize software quality issues.
3. Assign remediation tasks to AI agents.
4. Generate and test code fixes.
5. Validate changes using SonarQube quality gates.
6. Maintain execution logs and persistent checkpoints.
7. Recover interrupted workflows.
8. Support unattended execution for up to six hours.

## Project Structure

- `project/src/agents/` – AI agents
- `project/src/integrations/` – External integrations
- `project/src/orchestrator/` – Workflow orchestration
- `project/src/reliability/` – Recovery and checkpoint logic
- `project/src/quality/` – Quality analysis
- `project/tests/` – Automated tests
- `documentation/` – Project documentation
- `data/` – Runtime data

## Development Status

- [x] Environment preparation
- [x] GitHub repository creation
- [x] Python environment setup
- [x] Project structure creation
- [ ] Tirion integration
- [ ] Omega workflow implementation
- [ ] SonarQube integration
- [ ] Automated remediation
- [ ] Reliability engineering
- [ ] Six-hour autonomous execution
- [ ] Final submission

## Getting Started

Activate the Python environment:

```bash
cd project
source .venv/bin/activate
```



Run the initial checks from the workspace root:

```bash
python project/hello.py
python project/fireworks_test.py
```

## Security

Never commit API keys, credentials, or local environment files.

## License

MIT License. See `LICENSE`.

## Hackathon

Built for WeMakeDevs Night Shift Hackathon 2026.
