# Demonstration guide

This guide reproduces the demonstrated remediation against the bundled sample
target in `examples/sample-target/`. It never touches your real repositories.

Reference outcome: [demo-results.md](demo-results.md).

## What you can check without credentials

These need only Python and `pytest`:

```bash
pip install -r requirements.txt
python -m pytest -q                 # unit + mocked integration tests
python nightcrew.py --help
python nightcrew.py --health-check  # reports what is missing, exits non-zero
```

The full live demonstration needs SonarQube, Tirion, Node.js and a Fireworks
API key. Complete [installation.md](installation.md) first and confirm
`python nightcrew.py --health-check` reports `tirion`, `omega` and
`sonarqube` as healthy.

## 1. Place the sample in the approved workspace

Omega can only read inside the workspace (`./workspace` by default).

```bash
cp -r examples/sample-target workspace/sample-target
git -C workspace/sample-target init -q
git -C workspace/sample-target add -A
git -C workspace/sample-target -c user.name=demo -c user.email=demo@example.invalid commit -q -m "Sample target"
```

```powershell
Copy-Item -Recurse examples\sample-target workspace\sample-target
git -C workspace\sample-target init -q
git -C workspace\sample-target add -A
git -C workspace\sample-target -c user.name=demo -c user.email=demo@example.invalid commit -q -m "Sample target"
```

A Git repository is optional for Night Crew, but it lets you see the change
with `git diff` afterwards.

Check the sample's own tests pass before remediation:

```bash
(cd workspace/sample-target && python -m pytest -q)
```

## 2. Configure the run

```bash
export SONAR_TOKEN=...            # your SonarQube token
export FIREWORKS_API_KEY=...      # your Fireworks key
export NIGHTCREW_TARGET_REPO=./workspace/sample-target
export NIGHTCREW_SONAR_PROJECT_KEY=Night-Crew-Remediation-Sandbox
export NIGHTCREW_SCANNER_COMMAND="python scan.py"
export NIGHTCREW_DB_PATH=./data/demo.db
```

```powershell
$env:SONAR_TOKEN = "..."
$env:FIREWORKS_API_KEY = "..."
$env:NIGHTCREW_TARGET_REPO = ".\workspace\sample-target"
$env:NIGHTCREW_SONAR_PROJECT_KEY = "Night-Crew-Remediation-Sandbox"
$env:NIGHTCREW_SCANNER_COMMAND = "python scan.py"
$env:NIGHTCREW_DB_PATH = ".\data\demo.db"
```

`scan.py` is the sample's scanner wrapper. It generates the SonarQube
external-issue report from the current source before each scan. Use a new
`NIGHTCREW_DB_PATH` (or delete the file) for every repeat, because Night Crew
remembers accepted issues and attempt counts.

## 3. Register the issue in SonarQube

Run the first scan yourself so the project and the planted issue exist:

```bash
cd workspace/sample-target
python scan.py \
  -Dsonar.projectKey=Night-Crew-Remediation-Sandbox \
  -Dsonar.host.url=http://localhost:9000 \
  -Dsonar.sources=. \
  -Dsonar.projectBaseDir="$PWD"
cd ../..
```

Open <http://localhost:9000>, find the project, and confirm an open issue
"Remove the deliberate TODO markers from this test file." on
`nightcrew_test_debt.py`. Copy its key. You can also list it from the API:

```bash
curl -s -H "Authorization: Bearer $SONAR_TOKEN" \
  "http://localhost:9000/api/issues/search?componentKeys=Night-Crew-Remediation-Sandbox&resolved=false" \
  | python -m json.tool
```

SonarQube's own Python rules may report additional issues. Pass
`--issue-key` so Night Crew works on the planted one.

## 4. Dry run (analysis only)

```bash
python nightcrew.py --dry-run --issue-key <ISSUE_KEY>
```

Omega reads the file and returns a recommendation (summary, root cause,
proposed changes, risk, confidence). Nothing is modified. The record is stored
with outcome `dry_run`.

## 5. Real remediation

```bash
python nightcrew.py --issue-key <ISSUE_KEY>
```

The command prints one JSON record per processed issue. Look for:

| Field | Expected |
|---|---|
| `outcome` | `accepted` |
| `change_summary.changed_files` | `["nightcrew_test_debt.py"]` |
| `change_summary.change_control_ok` | `true` |
| `test_results[].passed` | `true` |
| `sonar_verification.ce_task_status` | `SUCCESS` |
| `sonar_verification.issue_status` | `CLOSED` or `RESOLVED` |
| `sonar_verification.quality_gate_status` | `OK` |
| `restored` | `false` |

The default validation command is `pytest -q` in the target repository, which
runs the sample's two tests.

## 6. Inspect the result

```bash
git -C workspace/sample-target diff
diff workspace/sample-target/nightcrew_test_debt.py examples/remediated/nightcrew_test_debt.py
```

The five `TODO` lines are gone and `calculate_total()` is unchanged. A language
model is not deterministic, so whitespace or an added docstring may differ from
`examples/remediated/`. The checks that matter are that the `TODO` lines are
removed, the function behaves the same, and only the one file changed.

Read the stored history:

```bash
python - <<'EOF'
import sqlite3
db = sqlite3.connect("data/demo.db")
for row in db.execute("select issue_key, outcome, started_at, finished_at from execution_records"):
    print(row)
for row in db.execute("select event_type, created_at from events order by id"):
    print(row)
EOF
```

A backup of the pre-attempt repository is under `backups/`.

## 7. Watch a failed remediation roll back

Reset the sample (re-copy it to `workspace/sample-target`, re-run the scan from
step 3 against a new project key such as `Night-Crew-Rollback-Demo`, and use a
new database), then force the validation step to fail:

```bash
export NIGHTCREW_SONAR_PROJECT_KEY=Night-Crew-Rollback-Demo
export NIGHTCREW_DB_PATH=./data/rollback-demo.db
export NIGHTCREW_TEST_COMMAND='python -c "raise SystemExit(1)"'
python nightcrew.py --issue-key <NEW_ISSUE_KEY>
```

Expected: Tirion still edits the file, validation fails, SonarQube is not
queried, and the record shows `outcome: rejected` and `restored: true`.
`git -C workspace/sample-target status` shows a clean tree, with the `TODO`
lines back in place.

## 8. Optional: bounded autonomous mode

```bash
python nightcrew.py --short-mode
```

Runs one autonomous cycle (60 second limit) and prints a progress report. When
no unresolved issue remains it records a no-op cycle and exits. The full
six-hour mode is `--autonomous` and is not part of this demonstration.

## Reset

```bash
rm -rf workspace/sample-target data/demo.db data/rollback-demo.db
```

Remove old directories under `backups/` yourself. They are never pruned
automatically.

## Honest expectations

- Live steps need your own SonarQube token, Fireworks key and a working Tirion
  install. Their availability and behavior are outside this repository.
- The sample scan flow (`scan.py` plus `pysonar`) was written after the original
  demonstration and has unit tests for its report generation, but its live scan
  against SonarQube was not re-run when this repository was prepared, because
  the preparation environment had no SonarQube token or Fireworks key.
  The recorded outcome in [demo-results.md](demo-results.md) comes from the
  original live run.
