"""Anti-duplicate content rule checker across queue/, queue/done/, and published_history.json."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT
from drift_beyond.domain.content import STOPWORDS, _keywords, _jaccard, _sentences
from drift_beyond.infrastructure.content_history import check_episode_uniqueness

import json
import re
from pathlib import Path











def main() -> None:
    queue_dir = PROJECT_ROOT / "queue"
    files = [p for p in sorted(queue_dir.glob("*.json")) if p.name != "published_history.json"]
    total_issues = 0
    for f in files:
        issues = check_episode_uniqueness(f, queue_dir)
        if issues:
            total_issues += len(issues)
            print(f"[WARN] {f.name}:")
            for iss in issues:
                print(f"   - {iss}")
    if total_issues == 0:
        print(f"OK: Checked {len(files)} queued episodes — 0 duplicate topics or repeated narrations.")


if __name__ == "__main__":
    main()
