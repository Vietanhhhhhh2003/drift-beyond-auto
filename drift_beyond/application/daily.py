"""Process the short-documentary queue with recoverable publishing."""

from __future__ import annotations

import argparse
import hashlib
import re
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

from drift_beyond.domain.schemas import load_episode
from drift_beyond.application.episode_pipeline import parse_schedule, publish_episode
from drift_beyond.infrastructure.content_history import check_episode_uniqueness
from drift_beyond.infrastructure.publishing import PublishJournal, archive_episode, publisher_lock, unfinished_episodes
from drift_beyond.infrastructure.queue import cleanup_uploaded_files, load_published_titles, save_published_titles
from drift_beyond.paths import PROJECT_ROOT


def run_queue(root: Path, args: argparse.Namespace) -> None:
    queue = args.queue.resolve()
    done = queue / "done"
    history = queue / "published_history.json"
    published = load_published_titles(history)
    kind = "episode" if queue == root / "queue" else "daily-" + hashlib.sha256(str(queue).encode()).hexdigest()[:16]
    ongoing = unfinished_episodes(root, kind=kind, queue=queue, allow_missing=True)
    pending = sorted(p for p in queue.glob("*.json") if p != history and p not in ongoing)
    done_names = {path.name for path in done.glob("*.json")}
    selected = 0
    for path in ongoing + pending:
        title = load_episode(path)["title"].strip().lower()
        journal = PublishJournal(path, root, kind=kind)
        if not journal.exists:
            issues = check_episode_uniqueness(path, queue)
            duplicates = [issue for issue in issues if issue.split(" vs ", 1)[-1].split(": ", 1)[0] in done_names]
            if title in published or duplicates:
                print(f"Skipping duplicate episode: {path.name}")
                if not args.dry_run:
                    archive_episode(path, done / f"dup_{path.name}")
                continue
            if issues:
                raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))
        schedule = args.publish_at + timedelta(days=selected) if args.publish_at else None
        selected += 1
        if args.dry_run:
            action = "archive" if journal.data["completed"] else "resume" if journal.exists else "publish"
            print(f"Dry run: would {action} {path.name}")
        else:
            publish_episode(path, args.out, root=root, privacy=args.privacy, scheduled=schedule, journal=journal)
            published.add(title)
            save_published_titles(history, published)
            archived = done / path.name
            archive_episode(path, archived)
            journal.save(extra_paths=(path, archived, history))
            if not args.keep_files:
                slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", path.stem).strip("_")
                cleanup_uploaded_files(slug, args.out, args.out.parent / "work")
        if selected == args.count:
            break
    if not selected:
        print(f"No non-duplicate episodes in {queue}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, default=PROJECT_ROOT / "queue")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "output")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    parser.add_argument("--publish-at", type=parse_schedule, help="Timestamp with timezone; add one day per episode.")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--keep-files", dest="keep_files", action="store_true", default=True)
    files.add_argument("--cleanup", dest="keep_files", action="store_false")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    with (nullcontext() if args.dry_run else publisher_lock(PROJECT_ROOT)):
        run_queue(PROJECT_ROOT, args)


if __name__ == "__main__":
    main()
