# Security and safety controls

Night Crew lets an AI agent change code, so every stage is constrained
independently. No single control is trusted to be the only barrier.

## Threat model in short

| Risk | Control |
|---|---|
| Model reads files it should not (secrets, other projects) | Omega gets two read-only tools, a workspace boundary and a sensitive-path deny list. |
| Model escapes the workspace by `..`, absolute paths or symlinks | Lexical check plus `realpath` check in TypeScript; resolve-and-compare in Python (`src/utils/path_guard.py`). |
| Model or agent modifies unrelated files | Prompt names allowed files; change control rejects anything else and restores from backup. |
| Oversized or runaway change | Limits on files changed (default 3) and diff lines (default 200). |
| Broken change reaches the repository | Tests must pass and SonarQube must confirm the issue is resolved; otherwise changes are rolled back. |
| False "fixed" verdict from an incomplete scan | An issue SonarQube no longer returns is treated as unverified, not resolved. |
| Secrets leak through logs, test output or history | Redaction of secret-like env values and patterns in logs, error messages, and scanner and test output before they are logged or stored. |
| Credentials committed to the repository | Credentials only come from environment variables. `.env`, local Omega config and databases are git-ignored. |
| Agent runs arbitrary commands | Omega has no shell tool. Tirion runs with a required OS shell sandbox and `fail-on-ask`. |

## Omega (read-only analysis)

Implemented in `omega/src/server.ts`:

- Only `terminal_list` and `terminal_read` are registered. There is no write,
  delete or shell tool.
- Every path is resolved against the active workspace. Paths outside it are
  rejected (`Access denied: path is outside the workspace`).
- The real path (`realpath`) is checked again, so a symlink that points outside
  the workspace is rejected (`symlink escapes the workspace`).
- Sensitive locations are denied: `.git`, `.omega`, `.omega-state`, `secrets`,
  `credentials`, `.env` and `.env.*`, `id_rsa`, `id_ed25519`, and the
  extensions `.pem`, `.key`, `.p12`, `.pfx`.
- Files larger than `maxFileReadBytes` (64 KiB in the example config) are not read.
- The approved root comes from `NIGHTCREW_WORKSPACE_ROOT`, which the Python
  orchestrator sets for the Node process. A filesystem root or the home
  directory is refused.
- A request may narrow the workspace to one repository inside the root, never
  widen it.

Python side (`src/integrations/omega.py`): the runner refuses a workspace that
differs from the approved root and a request workspace outside it.

## Tirion (controlled modification)

- Launched in `build` mode with `--access workspace` for the target repository
  only, `--shell-sandbox required`, `--prompt-permission-mode fail-on-ask` and
  `--no-subagents`.
- The prompt lists the only files that may change and forbids touching
  secrets, committing, pushing, merging or disabling tests.
- Night Crew does not trust the prompt. After the run, snapshots are compared
  and `ChangePolicy` enforces the rules in code.

## Change control, backup and rollback

- Before each attempt the whole target repository is copied to a backup
  directory that must lie outside it.
- A SHA-256 snapshot of every file (excluding `.git`, `.scannerwork`,
  `.pytest_cache`, `.venv`, `__pycache__`, `node_modules`, `.omega`,
  `.omega-state`) is taken before and after.
- Rejected when: nothing changed, too many files changed, a file outside the
  allowed set changed, a sensitive file changed, or the diff is too large.
- Rollback restores only the added, modified or deleted files from the backup.
  If the repository changed after the attempt, rollback is skipped and
  reported rather than overwriting someone else's edits.
- Night Crew never commits, pushes, merges or rewrites history.

## Verification integrity

`SonarQubeVerifier` accepts a fix only when all of these hold:

1. The scanner exited successfully and produced a Compute Engine task id.
2. The task status is `SUCCESS`.
3. SonarQube still returns the issue and its status is `RESOLVED` or `CLOSED`.
4. The quality gate did not regress from `OK`.

Point 3 matters for externally reported issues. SonarQube closes an imported
issue when it is missing from the latest report, so a scan that silently drops
the report would look like a fix. The sample target avoids this by generating
its report from the current source on each scan and refusing to scan when it
cannot read the file (`examples/sample-target/scan.py`). If you import your own
external reports, generate them from current code in the same way.

## Secrets

- Read from environment variables only: `FIREWORKS_API_KEY`, `SONAR_TOKEN`.
- `src/utils/redaction.py` replaces values of environment variables whose
  names contain `TOKEN`, `API_KEY`, `SECRET` or `PASSWORD`, plus common
  `Bearer`/`token=`/`password=` style patterns. It is applied to structured
  logs, error reports, scanner output, test output and error text before they
  are stored. The SQLite store writes whatever it is given, so it relies on
  that upstream redaction.
- `.env.example` and `omega/config/omega.example.json` contain placeholders only.

## Reporting a vulnerability

Open a private security advisory on the GitHub repository or contact the
maintainer through GitHub. Do not include live credentials in reports.

## Known gaps

- Redaction is pattern and value based. It cannot recognise a secret it has
  never seen, such as one embedded in source code that the model reads.
- The SQLite history and backups can contain repository content. Treat
  `data/` and `backups/` as sensitive and keep them out of version control
  (they are git-ignored).
- Tirion's sandbox and permission model are provided by Tirion and the host
  operating system. Night Crew relies on them and verifies results afterwards,
  but does not re-implement them.
- `src/reliability/process_monitor.py` exists as a utility but is not wired into
  the pipeline, so child-process monitoring is limited to the timeouts passed to
  each subprocess call.
