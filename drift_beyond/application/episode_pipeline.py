"""Render and publish one documentary and up to two Shorts."""

from __future__ import annotations

import argparse
from functools import partial
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from drift_beyond.domain.schemas import load_episode
from drift_beyond.infrastructure.content_history import check_episode_uniqueness
from drift_beyond.infrastructure.publishing import PublishJournal, publisher_lock
from drift_beyond.infrastructure.resumable_upload import publish_slot
from drift_beyond.infrastructure.telemetry import observe
from drift_beyond.infrastructure.youtube import UploadOptions, get_youtube_service
from drift_beyond.paths import PROJECT_ROOT
from drift_beyond.rendering.documentary import build_episode
from drift_beyond.rendering.shorts import build_short
from drift_beyond.rendering.thumbnail import generate_thumbnail

PLAYLIST = "Calm Space & Deep Sea Documentaries (Sleep & Study)"


def parse_schedule(value: str) -> datetime:
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.utcoffset() is None:
            raise ValueError
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use an ISO-8601 timestamp with a timezone") from exc
    return date.astimezone(timezone.utc)


def publish_episode(
    episode: Path,
    out: Path,
    *,
    root: Path,
    privacy: str,
    scheduled: datetime | None = None,
    shorts: int = 2,
    playlist: str = PLAYLIST,
    journal: PublishJournal | None = None,
    render_only: bool = False,
) -> None:
    load_episode(episode)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", episode.stem).strip("_")
    if not slug:
        raise ValueError(f"Episode filename needs a usable slug: {episode}")
    long_video = out / f"{slug}.mp4"

    def render_long() -> Path:
        video = build_episode(episode, out, resume=True)
        generate_thumbnail(episode, out)
        return video

    if render_only:
        with observe(root, "episode", "render", slot="long"):
            render_long()
        for part in range(1, shorts + 1):
            with observe(root, "episode", "render", slot=f"short_{part}"):
                build_short(episode, out, part=part)
        return

    slots = ("long", *(f"short_{idx}" for idx in range(1, shorts + 1)))
    journal = journal or PublishJournal(episode, root, kind="episode", slots=slots)
    if journal.data["completed"]:
        return
    config = journal.data.setdefault("config", {
        "privacy": privacy, "scheduled": scheduled.isoformat() if scheduled else None,
        "playlist": playlist,
    })
    scheduled = parse_schedule(config["scheduled"]) if config["scheduled"] else None
    journal.save()
    secrets, token = root / "client_secrets.json", root / "youtube_token.json"
    youtube = get_youtube_service(secrets, token)

    def upload_options(video: Path, offset: int = 0) -> UploadOptions:
        return UploadOptions(
            video=video, privacy=config["privacy"], secrets=secrets, token=token,
            publish_at=(scheduled + timedelta(hours=offset)).isoformat() if scheduled else None,
        )

    options = upload_options(long_video)
    options.localize = True
    options.add_to_playlist = config["playlist"] or None
    options.auto_comment = (
        "Where should Drift Beyond take you next? A) Deep Space & Black Holes\n"
        "B) The Midnight Ocean & Sea Monsters\nC) 3-Hour Black Screen Sleep\n"
        "Reply A, B, or C below!\n\nSupport Drift Beyond: https://ko-fi.com/driftbeyond"
    )
    long_id = publish_slot(journal, "long", options, render_long, youtube)
    for part in range(1, shorts + 1):
        options = upload_options(out / f"{slug}_short_{part:02d}.mp4", 3 + (part - 1) * 4)
        options.related_url = f"https://youtu.be/{long_id}"
        options.auto_comment = "Welcome to Drift Beyond! What cosmic or deep-sea mystery would you love to explore next?"
        publish_slot(journal, f"short_{part}", options, partial(build_short, episode, out, part=part), youtube)
    journal.data["completed"] = True
    journal.save()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", required=True, type=Path)
    parser.add_argument("--out", default=PROJECT_ROOT / "output", type=Path)
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    parser.add_argument("--publish-at", type=parse_schedule)
    parser.add_argument("--shorts-count", type=int, choices=range(3), default=2)
    parser.add_argument("--playlist", default=PLAYLIST)
    parser.add_argument("--skip-upload", action="store_true", help="Render without uploading.")
    parser.add_argument("--skip-short", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print the plan without writes or network calls.")
    args = parser.parse_args()
    shorts = 0 if args.skip_short else args.shorts_count
    if args.dry_run or args.skip_upload:
        load_episode(args.episode)
        issues = check_episode_uniqueness(args.episode, PROJECT_ROOT / "queue")
        if issues:
            raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))
        if args.dry_run:
            print(f"Dry run: {args.episode.name}, {shorts} Shorts, {'render only' if args.skip_upload else args.privacy}")
            return
    with publisher_lock(PROJECT_ROOT):
        journal = None
        if not args.skip_upload:
            slots = ("long", *(f"short_{idx}" for idx in range(1, shorts + 1)))
            journal = PublishJournal(args.episode, PROJECT_ROOT, kind="episode", slots=slots)
            if not journal.exists:
                issues = check_episode_uniqueness(args.episode, PROJECT_ROOT / "queue")
                if issues:
                    raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))
        publish_episode(args.episode, args.out, root=PROJECT_ROOT, privacy=args.privacy,
                        scheduled=args.publish_at, shorts=shorts, playlist=args.playlist,
                        render_only=args.skip_upload, journal=journal)


if __name__ == "__main__":
    main()
