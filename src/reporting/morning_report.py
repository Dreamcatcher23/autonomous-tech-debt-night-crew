"""Morning report: what Night Crew did, what went wrong, what needs a human.

The report is generated only from the SQLite execution history, opened
read-only. It never contacts SonarQube, Omega or Tirion and it never edits the
repository. Issue identifiers and local paths are not included.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.utils.redaction import env_secret_values, redact_secrets

IST = timezone(timedelta(hours=5, minutes=30))


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def _stamp(value: str) -> str:
    moment = _parse(value)
    return (
        f"{moment:%Y-%m-%d %H:%M:%S} UTC "
        f"({moment.astimezone(IST):%H:%M} IST)"
    )


def _duration(start: str, end: str) -> str:
    seconds = int((_parse(end) - _parse(start)).total_seconds())
    hours, rest = divmod(max(seconds, 0), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s"


def _clean(text: Any) -> str:
    return redact_secrets(str(text or ""), env_secret_values()).strip()


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    path = Path(db_path).resolve()

    if not path.is_file():
        raise FileNotFoundError(f"History database not found: {path}")

    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def build_morning_report(
    db_path: str | Path,
    *,
    since: str,
    until: str,
) -> str:
    """Return a Markdown report for activity between ``since`` and ``until``."""

    lo, hi = _parse(since), _parse(until)

    if hi <= lo:
        raise ValueError("'until' must be later than 'since'.")

    def in_window(value: str) -> bool:
        return lo <= _parse(value) < hi

    with closing(_open_readonly(Path(db_path))) as db:
        runs = [
            dict(r)
            for r in db.execute("select * from runs order by started_at")
            if in_window(r["started_at"])
        ]
        records = []
        for r in db.execute(
            "select outcome, started_at, finished_at, error, record_json "
            "from execution_records order by started_at"
        ):
            if in_window(r["started_at"]):
                item = dict(r)
                item["record"] = json.loads(item.pop("record_json") or "{}")
                records.append(item)
        events = [
            dict(r)
            for r in db.execute(
                "select event_type, created_at, data_json from events "
                "order by id"
            )
            if in_window(r["created_at"])
        ]

    outcomes = Counter(r["outcome"] for r in records)
    run_status = Counter(r["status"] for r in runs)
    cycles = sum(1 for e in events if e["event_type"] == "cycle_completed")
    quiet = sum(
        1 for e in events if e["event_type"] == "no_remediation_required"
    )

    sessions = []
    for event in events:
        data = json.loads(event["data_json"] or "{}")
        if event["event_type"] == "autonomous_started":
            sessions.append({"start": event["created_at"], "config": data})
        elif event["event_type"] == "autonomous_finished" and sessions:
            sessions[-1].update(end=event["created_at"], result=data)

    accepted = [r for r in records if r["outcome"] == "accepted"]
    failed = [r for r in records if r["outcome"] == "failed"]
    rejected = [r for r in records if r["outcome"] == "rejected"]
    skipped = [r for r in records if r["outcome"] == "skipped"]

    out: list[str] = []
    add = out.append

    add("# Night Crew morning report")
    add("")
    add(f"Window: {_stamp(since)} to {_stamp(until)}")
    add("")
    add("Generated from the execution history only. Issue identifiers and")
    add("local paths are omitted.")
    add("")

    add("## Headline")
    add("")
    if accepted and not (failed or rejected):
        add(
            f"{len(accepted)} fix accepted, nothing failed. "
            "Details below."
        )
    elif accepted:
        add(
            f"{len(accepted)} fix accepted, but {len(failed)} attempt(s) "
            f"failed and {len(rejected)} were rejected. Read the "
            "sections below."
        )
    elif failed or rejected:
        add(
            f"No fix was accepted. {len(failed)} attempt(s) failed and "
            f"{len(rejected)} were rejected."
        )
    else:
        add("No remediation was attempted in this window.")
    add("")

    add("## At a glance")
    add("")
    add("| Item | Count |")
    add("|---|---|")
    add(f"| Runs | {len(runs)} |")
    add(f"| Autonomous sessions | {len(sessions)} |")
    add(f"| Polling cycles completed | {cycles} |")
    add(f"| Cycles with nothing to do | {quiet} |")
    for name in ("accepted", "rejected", "failed", "skipped", "dry_run"):
        add(f"| Issues {name.replace('_', ' ')} | {outcomes.get(name, 0)} |")
    add("")

    add("## What got fixed")
    add("")
    if not accepted:
        add("Nothing was accepted in this window.")
    for index, item in enumerate(accepted, start=1):
        rec = item["record"]
        advice = rec.get("recommendation") or {}
        change = rec.get("change_summary") or {}
        sonar = rec.get("sonar_verification") or {}
        tests = rec.get("test_results") or []
        add(f"### Fix {index}")
        add("")
        add(f"- Finished: {_stamp(item['finished_at'])} "
            f"(took {_duration(item['started_at'], item['finished_at'])})")
        add(f"- Omega: {_clean(advice.get('summary'))}")
        add(f"- Risk: {advice.get('risk_level')}, "
            f"confidence: {advice.get('confidence')}")
        add(f"- Files changed: {', '.join(change.get('changed_files', []))}"
            f" ({change.get('diff_line_count')} diff lines)")
        add(f"- Change control passed: {change.get('change_control_ok')}")
        add(f"- Validation commands passed: "
            f"{all(t.get('passed') for t in tests) if tests else 'n/a'}")
        add(f"- SonarQube: issue {sonar.get('issue_status')}, "
            f"quality gate {sonar.get('baseline_quality_gate')} -> "
            f"{sonar.get('quality_gate_status')}")
        add(f"- Rolled back: {rec.get('restored')}")
        add("")

    add("## What went wrong")
    add("")
    problems = [
        ("failed", r) for r in failed
    ] + [("rejected", r) for r in rejected]
    if not problems:
        add("No failed or rejected attempts in this window.")
    else:
        reasons = Counter(
            (kind, _clean(r["error"])[:200]) for kind, r in problems
        )
        for (kind, reason), count in reasons.most_common():
            add(f"- {count} x {kind}: {reason or 'no error text recorded'}")
        restored = sum(1 for _, r in problems if r["record"].get("restored"))
        add("")
        add(f"Attempts where files were restored from backup: {restored}.")
    add("")

    add("## Autonomous sessions")
    add("")
    if not sessions:
        add("No autonomous session ran in this window.")
    for index, s in enumerate(sessions, start=1):
        result = s.get("result", {})
        cfg = s["config"]
        end = s.get("end", s["start"])
        add(f"- Session {index}: {_stamp(s['start'])}, "
            f"ran {_duration(s['start'], end)} of a configured "
            f"{int(cfg.get('duration_seconds', 0))} s; "
            f"status `{result.get('status', 'unknown')}`, "
            f"stop reason `{result.get('stop_reason', 'unknown')}`, "
            f"{result.get('cycles', '?')} cycles.")
    add("")

    add("## Needs your attention")
    add("")
    attention: list[str] = []
    for index, s in enumerate(sessions, start=1):
        result = s.get("result", {})
        if result.get("stop_reason") not in (None, "duration_expired",
                                             "max_cycles_reached"):
            attention.append(
                f"Session {index} stopped early (`{result.get('stop_reason')}`"
                f", status `{result.get('status')}`)."
            )
    if failed:
        attention.append(
            f"{len(failed)} attempt(s) failed. Fix the cause shown above "
            "before the next run."
        )
    limit = [
        r for r in skipped
        if "Maximum remediation attempts" in str(
            (r["record"].get("metadata") or {}).get("skip_reason", "")
        )
    ]
    if limit:
        attention.append(
            f"{len(limit)} skipped attempt(s) hit the per-issue attempt "
            "limit. Raise `NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE` or clear the "
            "cause, then use a new history file to retry."
        )
    bad_runs = {k: v for k, v in run_status.items()
                if k not in ("completed",)}
    if bad_runs:
        attention.append(
            "Runs not ending as `completed`: "
            + ", ".join(f"{v} {k}" for k, v in sorted(bad_runs.items()))
            + "."
        )
    if attention:
        for line in attention:
            add(f"- {line}")
    else:
        add("Nothing flagged.")
    add("")
    return "\n".join(out) + "\n"
