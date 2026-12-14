"""One-command pipeline: build 16:9 video + 9:16 Short + upload both to YouTube."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT

import argparse
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from drift_beyond.rendering.documentary import build_episode
from drift_beyond.rendering.shorts import build_short
from drift_beyond.rendering.thumbnail import generate_thumbnail
from drift_beyond.infrastructure.content_history import check_episode_uniqueness


def main() -> None:
    base_dir = PROJECT_ROOT
    parser = argparse.ArgumentParser(description="Build & upload long video + YouTube Short from an episode JSON.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode JSON script.")
    parser.add_argument("--out", default=base_dir / "output", type=Path, help="Output folder.")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="public")
    parser.add_argument("--publish-at", default="", help="Optional UTC ISO-8601 schedule time (e.g. 2026-12-08T02:30:00Z).")
    parser.add_argument("--shorts-count", type=int, default=2, help="Number of Shorts to cut per episode (0, 1, or 2).")
    parser.add_argument("--playlist", default="Calm Space & Deep Sea Documentaries (Sleep & Study)")
    parser.add_argument("--skip-upload", action="store_true", help="Only render videos without uploading.")
    parser.add_argument("--skip-short", action="store_true", help="Skip generating 9:16 Shorts.")
    args = parser.parse_args()
    issues = check_episode_uniqueness(args.episode, base_dir / "queue")
    if issues:
        raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))

    long_mp4 = build_episode(args.episode, args.out, resume=True)
    generate_thumbnail(args.episode, args.out)
    short_mp4s: list[Path] = []
    if not args.skip_short and args.shorts_count > 0:
        for part_idx in range(1, args.shorts_count + 1):
            short_mp4s.append(build_short(args.episode, args.out, part=part_idx))

    if args.skip_upload:
        return

    py = sys.executable
    uploader = PROJECT_ROOT / "upload_youtube.py"

    # Upload long-form video first and capture its YouTube Video ID
    long_cmd = [
        py, "-u", str(uploader),
        "--video", str(long_mp4),
        "--privacy", args.privacy,
        "--localize",
        "--auto-comment",
        "📊 Poll: Where should Drift Beyond take you next?\nA) Deep Space & Black Holes 🌌\nB) The Midnight Ocean & Sea Monsters 🌊\nC) 3-Hour Black Screen Sleep 😴\nReply A, B, or C below!\n\n☕ Support Drift Beyond: https://ko-fi.com/driftbeyond",
    ]
    if args.publish_at:
        long_cmd.extend(["--publish-at", args.publish_at])
    if args.playlist:
        long_cmd.extend(["--add-to-playlist", args.playlist])
    long_proc = subprocess.run(
        long_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    print(long_proc.stdout, end="")
    if long_proc.returncode != 0:
        raise SystemExit(f"Upload failed for {long_mp4}")

    m = re.search(r"Uploaded!\s+Video ID:\s*([A-Za-z0-9_-]+)", long_proc.stdout)
    long_url = f"https://youtu.be/{m.group(1)}" if m else None

    for idx, short_mp4 in enumerate(short_mp4s):
        cmd = [py, "-u", str(uploader), "--video", str(short_mp4), "--privacy", args.privacy]
        if args.publish_at:
            base_dt = datetime.fromisoformat(args.publish_at.replace("Z", "+00:00"))
            stagger_hours = 3 + idx * 4  # +3h for Short 1, +7h for Short 2
            short_pub = (base_dt + timedelta(hours=stagger_hours)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cmd.extend(["--publish-at", short_pub])
        if long_url:
            cmd.extend([
                "--related-url", long_url,
                "--auto-comment", "🌌 Welcome to Drift Beyond! What cosmic or deep-sea mystery would you love to explore next? 👇",
            ])
        short_proc = subprocess.run(cmd)
        if short_proc.returncode != 0:
            raise SystemExit(f"Upload failed for {short_mp4}")


if __name__ == "__main__":
    main()
