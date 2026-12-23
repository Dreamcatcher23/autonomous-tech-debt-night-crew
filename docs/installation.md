# Installation

This guide sets up Night Crew on a fresh machine. Commands are shown for
bash (Linux, macOS, WSL) and PowerShell (Windows).

## Prerequisites

| Requirement | Version | Used for |
|---|---|---|
| Python | 3.12 or later (tested on 3.12 and 3.14) | Orchestrator and tests |
| Node.js and npm | Node.js 22.18 or later | Omega runtime (`@future-agi/omega-core` requires it) |
| Git | any recent version | Target repositories |
| Docker with Compose | any recent version | Running SonarQube locally |
| SonarQube Community Build | `sonarqube:community` image | Issue detection and verification |
| Tirion | latest | Controlled code modification |
| SonarScanner for Python (`pysonar`) | latest | Re-scanning after remediation |
| Fireworks AI account and API key | n/a | Model provider for Omega and Tirion |

Night Crew's Python code uses only the standard library. `pytest` is needed to
run the tests and `pysonar` is the default scanner.

The project was developed on Windows 11 with the Python orchestrator running
in WSL2 (Ubuntu). The Tirion integration detects WSL and calls the
Windows Tirion executable. The test suite passes on native Windows and on
Linux, but live end-to-end runs on a native Linux or macOS host have not been
performed.

## 1. Clone and create a Python environment

```bash
git clone https://github.com/Dreamcatcher23/autonomous-tech-debt-night-crew.git
cd autonomous-tech-debt-night-crew
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

```powershell
git clone https://github.com/Dreamcatcher23/autonomous-tech-debt-night-crew.git
cd autonomous-tech-debt-night-crew
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 2. Install the Omega runtime

```bash
cd omega
npm ci
cd ..
```

Create the local Omega configuration from the example. The local file is
git-ignored, so each machine keeps its own copy:

```bash
cp omega/config/omega.example.json omega/config/omega.json
```

```powershell
Copy-Item omega\config\omega.example.json omega\config\omega.json
```

`omega.json` selects the model, timeouts and the maximum file size Omega may
read. It does not contain secrets. The approved workspace is **not** taken from
this file when Night Crew starts Omega: the Python orchestrator passes its own
`NIGHTCREW_WORKSPACE_ROOT` to the Node process so both sides always enforce the
same boundary. See [configuration.md](configuration.md).

Optionally verify TypeScript compiles:

```bash
cd omega && npm run typecheck && cd ..
```

## 3. Create the approved workspace

Omega can only read repositories inside this directory. The default is
`./workspace` in the project root.

```bash
mkdir workspace
```

To use another location, set `NIGHTCREW_WORKSPACE_ROOT` to a dedicated
directory. It must not be a filesystem root or your home directory.

## 4. Install Tirion

Install Tirion (Sonar's coding agent) from <https://www.tirioncode.com/>, which
provides installer commands for macOS, Linux and Windows. Night Crew finds the
executable in this order:

1. `tirion` on `PATH`.
2. Under WSL: `%LOCALAPPDATA%\Programs\tirion\tirion.exe` on the Windows side.
3. On Windows: `%LOCALAPPDATA%\Programs\tirion\tirion.exe`.

Configure Tirion with your Fireworks provider so the `fireworks` build profile
that Night Crew selects can authenticate. Follow Tirion's own documentation for
provider setup. Confirm it runs:

```bash
tirion --version
```

Tirion is required even for `--dry-run`, because the pipeline constructs the
Tirion runner at start-up.

## 5. Start SonarQube

```bash
docker compose -f sonarqube/docker-compose.yml up -d
```

Wait for the container health check (roughly two minutes on first start), then
open <http://localhost:9000>. On the very first start, SonarQube's default
administrator credentials are `admin` / `admin` and you are asked to change
them. Change them to a password of your own.

On Linux hosts SonarQube requires raised kernel limits such as
`vm.max_map_count`. See SonarQube's host requirements for the current values.

Create a token: **My Account > Security > Generate Tokens**. Use a user token
with permission to analyse projects. Keep it out of files and chat logs.

## 6. Provide credentials

Night Crew reads credentials from environment variables only. It never opens
`.env` files itself. Copy the template, fill in your values, and load it in your
shell:

```bash
cp .env.example .env
# edit .env, then:
set -a; source .env; set +a
```

```powershell
Copy-Item .env.example .env
# edit .env, then:
Get-Content .env | Where-Object { $_ -match '^\s*[^#\s]' } |
  ForEach-Object { $n,$v = $_ -split '=',2; Set-Item "Env:$n" $v }
```

`.env` is git-ignored. At minimum set `FIREWORKS_API_KEY` and `SONAR_TOKEN`.

## 7. Health check

Run from the project root:

```bash
python nightcrew.py --health-check
```

It prints JSON and exits non-zero if anything is unhealthy. It checks:

| Check | Healthy when |
|---|---|
| `tirion` | The executable is found (it is not launched). |
| `omega` | `omega/src/server.ts`, `omega/node_modules`, `omega/config/omega.json`, `npx`, the workspace directory and `FIREWORKS_API_KEY` are present. |
| `sonarqube` | `SONAR_TOKEN` is set and `/api/system/status` reports `UP`. |
| `docker` | `docker info` succeeds. |

Docker is only needed to run SonarQube locally. If you use an existing
SonarQube server, a `docker` failure can be ignored.

## 8. Run the tests

```bash
python -m pytest -q
```

No credentials or services are needed for the default suite. See the
[README](../README.md#running-tests) for what is covered and what is opt-in.

## 9. Try it on the sample repository

Follow [demo-guide.md](demo-guide.md) to reproduce the demonstrated
remediation against the bundled sample target.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Workspace does not exist` | Create the workspace directory or set `NIGHTCREW_WORKSPACE_ROOT`. |
| `Omega configuration is missing or invalid` | Create `omega/config/omega.json` from the example (step 2). |
| `Omega dependencies are missing. Run npm install.` | Run `npm ci` in `omega/`. |
| `Workspace must match the approved workspace root` | The path passed to `OmegaRunner` differs from `NIGHTCREW_WORKSPACE_ROOT`. Leave it unset in code and configure the variable. |
| `Tirion executable not found` | Install Tirion and make sure `tirion` is on `PATH`. |
| `SONAR_TOKEN environment variable is missing` | Export the token in the same shell that runs `nightcrew.py`. |
| `SonarQube scanner executable was not found` | Install `pysonar` (`pip install pysonar`) or set `NIGHTCREW_SCANNER_COMMAND`. |
| `npm run typecheck` cannot find `tsc` on Windows | `node_modules` was installed under WSL. Re-run `npm ci` in the environment where you run the scripts. |
