"""Enforce branch coverage for the queue, upload checkpoint and alert logic."""

import json
import sys
from pathlib import Path, PurePosixPath

PUBLISHING_CORE = {
    "application/daily.py",
    "application/episode_pipeline.py",
    "application/long_pipeline.py",
    "application/publishing_monitor.py",
    "application/publishing_policy.py",
    "application/publishing_report.py",
    "application/reconcile_upload.py",
    "application/sleep_pipeline.py",
    "domain/schemas.py",
    "infrastructure/publishing.py",
    "infrastructure/queue.py",
    "infrastructure/resumable_upload.py",
    "infrastructure/runtime_state.py",
    "infrastructure/telemetry.py",
}


def main() -> None:
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    stats = {}
    for name, data in report["files"].items():
        key = str(PurePosixPath(name.replace("\\", "/")).relative_to("drift_beyond"))
        if key in PUBLISHING_CORE:
            stats[key] = data["summary"]
    missing = PUBLISHING_CORE - stats.keys()
    if missing:
        raise SystemExit(f"Publishing coverage is missing {', '.join(sorted(missing))}")
    covered = sum(item["covered_branches"] for item in stats.values())
    branches = sum(item["num_branches"] for item in stats.values())
    if not branches:
        raise SystemExit("Branch coverage was not collected")
    totals = report["totals"]
    print(f"All code: {totals['covered_branches']}/{totals['num_branches']} branches "
          f"({totals['percent_branches_covered']:.1f}%).")
    rate = covered / branches
    print(f"Publishing core: {covered}/{branches} branches ({rate:.1%}). Required: 65%.")
    if rate < 0.65:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
