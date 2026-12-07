"""Daily automated queue runner: picks the next episode JSON from queue/, renders, uploads, and cleans up."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from check_queue_duplicates import check_episode_uniqueness


def load_published_titles(history_path: Path) -> set[str]:
    if not history_path.is_file():
        return set()
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        return {str(t).strip().lower() for t in data} if isinstance(data, list) else set()
    except Exception:
        return set()


def save_published_titles(history_path: Path, titles: set[str]) -> None:
    history_path.write_text(json.dumps(sorted(titles), indent=2, ensure_ascii=False), encoding="utf-8")


def cleanup_uploaded_files(slug: str, out_dir: Path, work_root: Path) -> None:
    """Remove rendered output and temporary work files after successful YouTube upload."""
    for target in out_dir.glob(f"{slug}*"):
        if target.is_file():
            target.unlink()
            print(f"Deleted uploaded artifact: {target.name}")

    for work_sub in work_root.glob(f"{slug}*"):
        if work_sub.is_dir():
            shutil.rmtree(work_sub, ignore_errors=True)


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Process next queued episode(s) automatically.")
    parser.add_argument("--queue", type=Path, default=base_dir / "queue", help="Queue folder containing .json episodes.")
    parser.add_argument("--out", type=Path, default=base_dir / "output", help="Output folder.")
    parser.add_argument("--count", type=int, default=1, help="Number of queued episodes to process per run.")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="public")
    parser.add_argument("--publish-at", default="", help="Optional UTC ISO-8601 schedule time for first episode (e.g. 2026-12-08T02:30:00Z); increments +1 day per episode when --count > 1.")
    parser.add_argument("--keep-files", action="store_true", help="Do not delete rendered files after upload.")
    parser.add_argument("--dry-run", action="store_true", help="Show which episode would run without rendering/uploading.")
    args = parser.parse_args()

    args.queue.mkdir(parents=True, exist_ok=True)
    done_dir = args.queue / "done"
    done_dir.mkdir(parents=True, exist_ok=True)
    history_path = args.queue / "published_history.json"
    published_titles = load_published_titles(history_path)

    pending = sorted(
        p for p in args.queue.iterdir()
        if p.is_file() and p.suffix.lower() == ".json" and p.name != "published_history.json"
    )
    if not pending:
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] No pending .json episodes in {args.queue}")
        return

    filtered: list[Path] = []
    for p in pending:
        try:
            ep_title = str(json.loads(p.read_text(encoding="utf-8-sig")).get("title", "")).strip().lower()
        except Exception:
            ep_title = ""
        if ep_title and ep_title in published_titles:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Skipping duplicate episode '{ep_title}' ({p.name})")
            shutil.move(str(p), str(done_dir / f"dup_{p.name}"))
            continue
        dup_issues = [
            iss for iss in check_episode_uniqueness(p, args.queue)
            if "queue\\done\\" in iss or "done/" in iss or "SIMILAR_TOPIC" in iss or "REPEATED_NARRATION" in iss
        ]
        # Skip if it duplicates an already-done episode in queue/done/
        done_dups = [iss for iss in dup_issues if any(d.name in iss for d in done_dir.glob("*.json"))]
        if done_dups:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Skipping similar/repeated content ({p.name}): {done_dups[0]}")
            shutil.move(str(p), str(done_dir / f"dup_{p.name}"))
            continue
        filtered.append(p)

    batch = filtered[: args.count]
    if not batch:
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] No non-duplicate episodes left in {args.queue}")
        return
    if args.dry_run:
        print("Dry run — next queued episode(s):", [p.name for p in batch])
        return

    py = sys.executable
    pipeline = Path(__file__).parent / "run_pipeline.py"
    work_root = args.out.parent / "work"

    base_pub_dt = (
        datetime.fromisoformat(args.publish_at.replace("Z", "+00:00"))
        if args.publish_at
        else None
    )

    for idx, ep_path in enumerate(batch):
        ep_title = str(json.loads(ep_path.read_text(encoding="utf-8-sig")).get("title", "")).strip().lower()
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Running pipeline for {ep_path.name}...")
        cmd = [
            py, "-u", str(pipeline),
            "--episode", str(ep_path),
            "--out", str(args.out),
            "--privacy", args.privacy,
        ]
        if base_pub_dt is not None:
            ep_pub = (base_pub_dt + timedelta(days=idx)).strftime("%Y-%m-%dT%H:%M:%SZ")
            cmd.extend(["--publish-at", ep_pub])
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Scheduled publishAt: {ep_pub}")
        proc = subprocess.run(cmd)
        if proc.returncode != 0:
            raise SystemExit(f"Pipeline failed for {ep_path.name} (exit code {proc.returncode})")

        if ep_title:
            published_titles.add(ep_title)
            save_published_titles(history_path, published_titles)

        if not args.keep_files:
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", ep_path.stem).strip("_")
            cleanup_uploaded_files(slug, args.out, work_root)

        shutil.move(str(ep_path), str(done_dir / ep_path.name))
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Completed and moved {ep_path.name} -> {done_dir}")


if __name__ == "__main__":
    main()
