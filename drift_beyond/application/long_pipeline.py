"""Automated long documentaries and two companion Shorts for Drift Beyond."""

from __future__ import annotations

from drift_beyond.domain.schemas import load_episode
from drift_beyond.paths import PROJECT_ROOT

import argparse
from functools import partial
from collections.abc import Callable
from contextlib import nullcontext
from typing import Any
import os
import re
import shutil
from pathlib import Path

from drift_beyond.infrastructure.queue import cleanup_uploaded_files, load_published_titles, save_published_titles
from drift_beyond.application.content_generation import collect_existing_titles, generate_long_episode, is_duplicate_title
from drift_beyond.rendering.shorts import build_short
from drift_beyond.rendering.sleep import build_long_from_episode
from drift_beyond.infrastructure.content_history import check_episode_uniqueness
from drift_beyond.infrastructure.publishing import PublishJournal, archive_episode, unfinished_episodes, publisher_lock
from drift_beyond.infrastructure.resumable_upload import publish_slot as publish_with_recovery, render_version as render_version
from drift_beyond.infrastructure.youtube import UploadOptions, upload_video, get_youtube_service, find_uploaded_video


def publish_slot(journal: PublishJournal, slot: str, options: UploadOptions, render: Callable[[], Path], youtube: Any) -> str:
    return publish_with_recovery(journal, slot, options, render, youtube, lookup=find_uploaded_video, uploader=upload_video)


def publish_episode(ep_path: Path, out: Path, *, privacy: str, root: Path, keep_files: bool = False) -> None:
    data = load_episode(ep_path)
    journal = PublishJournal(ep_path, root)
    if journal.data["completed"]:
        print(f"Already completed: {ep_path.name}")
        return
    config = journal.data.setdefault("config", {"privacy": privacy})
    privacy = config["privacy"]
    journal.save(extra_paths=(ep_path,))
    out.mkdir(parents=True, exist_ok=True)
    youtube = get_youtube_service(root / "client_secrets.json", root / "youtube_token.json")
    long_mp4 = out / f"{ep_path.stem}.mp4"
    long_id = publish_slot(journal, "long", UploadOptions(
        video=long_mp4, privacy=privacy, localize=True,
        secrets=root / "client_secrets.json", token=root / "youtube_token.json",
        auto_comment="Welcome to Drift Beyond! Which space or ocean mystery should we explore next?\n\n"
                     "Support Drift Beyond: https://ko-fi.com/driftbeyond"),
        lambda: build_long_from_episode(ep_path, long_mp4, resume=True), youtube)
    for part in (1, 2):
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", ep_path.stem).strip("_")
        short_mp4 = out / f"{slug}_short_{part:02d}.mp4"
        publish_slot(journal, f"short_{part}", UploadOptions(
            video=short_mp4, privacy=privacy, related_url=f"https://youtu.be/{long_id}",
            secrets=root / "client_secrets.json", token=root / "youtube_token.json",
            auto_comment=f'Find "{data["title"]}" on Drift Beyond. Which mystery should we explore next?'),
            partial(build_short, ep_path, out, part=part), youtube)
    history = root / "queue" / "published_history.json"
    titles = load_published_titles(history)
    titles.add(data["title"].strip().lower())
    save_published_titles(history, titles)
    done = root / "queue" / "long" / "done" / ep_path.name
    archive_episode(ep_path, done)
    journal.data["completed"] = True
    journal.save(extra_paths=(ep_path, done, history))
    if not keep_files:
        cleanup_uploaded_files(ep_path.stem, out, root / "work")
        shutil.rmtree(root / "work" / f"long_{ep_path.stem}", ignore_errors=True)


def main() -> None:
    run_cli()


def run_cli() -> None:
    base_dir = PROJECT_ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=base_dir / "output")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    parser.add_argument("--parts", type=int, help="Chapters if generating via Gemini.")
    parser.add_argument("--extended", action="store_true", help="Generate a 3-5 hour script when the queue is empty.")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--keep-files", dest="keep_files", action="store_true", default=True)
    files.add_argument("--cleanup", dest="keep_files", action="store_false")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.parts is not None and args.parts < 1:
        parser.error("--parts must be positive")
    with (nullcontext() if args.dry_run else publisher_lock(base_dir)):
        run_queue(base_dir, args)


def run_queue(base_dir: Path, args: argparse.Namespace) -> None:
    long_dir = base_dir / "queue" / "long"
    long_done = long_dir / "done"

    history_path = base_dir / "queue" / "published_history.json"
    published_titles = load_published_titles(history_path)
    existing_titles = collect_existing_titles(base_dir)

    pending = sorted(p for p in long_dir.glob("*.json") if p.is_file())
    unfinished = unfinished_episodes(base_dir)
    if len(unfinished) > 1:
        raise RuntimeError("Multiple unfinished episodes require reconciliation before publishing")
    ep_path: Path | None = unfinished[0] if unfinished else None
    for cand in ([] if ep_path else pending):
        t = str(load_episode(cand).get("title", "")).strip()
        if t and (t.lower() in published_titles or is_duplicate_title(t, [x for x in existing_titles if x.lower() != t.lower()])):
            print(f"Skipping duplicate queued long episode '{t}' ({cand.name})")
            if not args.dry_run:
                long_done.mkdir(parents=True, exist_ok=True)
                target = long_done / f"dup_{cand.name}"
                if target.exists():
                    raise FileExistsError(target)
                shutil.move(str(cand), str(target))
            continue
        ep_path = cand
        break

    if ep_path is None:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            print("No new documentary in queue/long. Skipping today's video upload.")
            return
        if args.dry_run:
            duration = "3-5 hour " if getattr(args, "extended", False) else ""
            print(f"Dry run: would generate a {duration}documentary with Gemini")
            return
        ep_path = generate_long_episode(api_key, base_dir, long_dir, parts_count=args.parts,
                                        extended=getattr(args, "extended", False))

    issues = [] if unfinished else check_episode_uniqueness(ep_path, base_dir / "queue")
    if issues:
        raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))
    if args.dry_run:
        label = "3-5 hour documentary, " if load_episode(ep_path).get("extended_runtime") else ""
        print(f"Dry run: would {'resume' if unfinished else 'publish'} {ep_path.name} ({label}{args.privacy})")
        return
    publish_episode(ep_path, args.out, privacy=args.privacy, root=base_dir, keep_files=args.keep_files)


if __name__ == "__main__":
    main()
