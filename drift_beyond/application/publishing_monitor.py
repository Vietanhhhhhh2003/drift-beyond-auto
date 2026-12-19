"""Alert on failed workflows, stalled jobs and aging publishing checkpoints."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from drift_beyond.infrastructure.publishing import validate_journal
from drift_beyond.infrastructure.runtime_state import RuntimeState
from drift_beyond.paths import PROJECT_ROOT

WORKFLOWS = {"daily_youtube.yml": timedelta(minutes=350), "weekly_sleep_3h.yml": timedelta(minutes=90)}
FAILURES = {"failure", "timed_out", "cancelled", "startup_failure", "action_required", "stale"}


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp")
    return parsed


def workflow_alerts(workflow: str, runs: list[dict[str, Any]], now: datetime) -> list[str]:
    alerts = []
    completed = [run for run in runs if run["status"] == "completed"]
    if completed:
        latest = max(completed, key=lambda run: timestamp(run["updated_at"]))
        if latest["conclusion"] in FAILURES:
            alerts.append(f"{workflow} last completed run {latest['conclusion']} ({latest['html_url']})")
    for run in runs:
        status = run["status"]
        if status == "in_progress":
            start = timestamp(run["run_started_at"])
            limit = WORKFLOWS[workflow] + timedelta(minutes=15)
        elif status in {"queued", "pending", "waiting", "requested"}:
            start = timestamp(run["created_at"])
            limit = timedelta(hours=4)
        else:
            continue
        if now - start >= limit:
            alerts.append(f"{workflow} has been {status} for {now - start} ({run['html_url']})")

    if workflow == "daily_youtube.yml":
        scheduled = [timestamp(run["created_at"]) for run in runs if run.get("event") == "schedule"]
        if not scheduled or now - max(scheduled) >= timedelta(hours=36):
            alerts.append("No daily scheduled workflow run in the last 36 hours")
    return alerts


def last_checkpoint_change(root: Path, path: Path) -> datetime:
    relative = path.relative_to(root)
    commit_time = subprocess.run(["git", "log", "-1", "--format=%cI", "--", str(relative)], cwd=root,
                                 capture_output=True, text=True, check=True).stdout.strip()
    return timestamp(commit_time) if commit_time else datetime.fromtimestamp(path.stat().st_mtime, UTC)


def checkpoint_alerts(root: Path, now: datetime, stale_after: timedelta = timedelta(hours=24)) -> list[str]:
    state = RuntimeState(root)
    base = root / "queue" / "publishing"
    folders = {base, *(path for path in base.glob("*") if path.is_dir())}
    alerts = []
    for folder in sorted(folders):
        for path in state.paths(folder):
            data = state.read(path)
            validate_journal(data, path)
            if data["completed"]:
                continue
            relative = path.relative_to(root).as_posix()
            uploading = [(slot, entry) for slot, entry in data["slots"].items() if entry.get("phase") == "uploading"]
            if uploading:
                for slot, entry in uploading:
                    start = timestamp(entry["started_at"]) if entry.get("started_at") else last_checkpoint_change(root, path)
                    if now - start >= stale_after:
                        alerts.append(f"Uncertain upload older than {stale_after}: {relative} ({slot})")
            elif path.is_file() and now - last_checkpoint_change(root, path) >= stale_after:
                alerts.append(f"Unfinished publishing checkpoint older than {stale_after}: {relative}")
    return alerts


def monitored_alerts(root: Path, repository: str, now: datetime, event_path: Path | None) -> list[str]:
    alerts = checkpoint_alerts(root, now)
    current = json.loads(event_path.read_text(encoding="utf-8")).get("workflow_run") if event_path else None
    if current and current["conclusion"] in FAILURES:
        alerts.append(f"The triggering publishing run {current['conclusion']} ({current['html_url']})")
    for workflow in WORKFLOWS:
        result = subprocess.run(
            ["gh", "api", "--method", "GET", f"repos/{repository}/actions/workflows/{workflow}/runs",
             "-f", "branch=main", "-F", "per_page=30"],
            cwd=root, capture_output=True, text=True, check=True,
        )
        alerts.extend(workflow_alerts(workflow, json.loads(result.stdout)["workflow_runs"], now))
    return list(dict.fromkeys(alerts))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY"))
    args = parser.parse_args()
    if not args.repository:
        parser.error("Pass --repository owner/name or set GITHUB_REPOSITORY")
    event = os.getenv("GITHUB_EVENT_PATH")
    alerts = monitored_alerts(PROJECT_ROOT, args.repository, datetime.now(UTC), Path(event) if event else None)
    if alerts:
        summary = os.getenv("GITHUB_STEP_SUMMARY")
        if summary:
            with Path(summary).open("a", encoding="utf-8") as stream:
                stream.write("## Publishing alerts\n\n" + "\n".join(f"- {alert}" for alert in alerts) + "\n")
        for alert in alerts:
            escaped = alert.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error::{escaped}")
        raise SystemExit(1)
    print("No publishing alerts.")


if __name__ == "__main__":
    main()
