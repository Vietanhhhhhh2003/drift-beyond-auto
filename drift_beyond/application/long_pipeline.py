"""Automated 1-3h Long Documentary + 2 Funnel Shorts pipeline for Drift Beyond."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from drift_beyond.infrastructure.queue import cleanup_uploaded_files, load_published_titles, save_published_titles
from drift_beyond.application.content_generation import collect_existing_titles, generate_long_episode, is_duplicate_title
from drift_beyond.rendering.shorts import build_short
from drift_beyond.rendering.sleep import build_long_from_episode
from drift_beyond.infrastructure.content_history import check_episode_uniqueness


def main() -> None:
    base_dir = PROJECT_ROOT
    parser = argparse.ArgumentParser(description="Build & upload 1-3h documentary + 2 funnel Shorts.")
    parser.add_argument("--out", type=Path, default=base_dir / "output")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="public")
    parser.add_argument("--parts", type=int, default=6, help="Chapters if generating via Gemini (6 ~= 1.5-2h).")
    parser.add_argument("--keep-files", action="store_true")
    args = parser.parse_args()

    long_dir = base_dir / "queue" / "long"
    long_done = long_dir / "done"
    long_dir.mkdir(parents=True, exist_ok=True)
    long_done.mkdir(parents=True, exist_ok=True)

    history_path = base_dir / "queue" / "published_history.json"
    published_titles = load_published_titles(history_path)
    existing_titles = collect_existing_titles(base_dir)

    pending = sorted(p for p in long_dir.iterdir() if p.is_file() and p.suffix.lower() == ".json")
    ep_path: Path | None = None
    for cand in pending:
        try:
            t = str(json.loads(cand.read_text(encoding="utf-8-sig")).get("title", "")).strip()
        except Exception:
            t = ""
        if t and (t.lower() in published_titles or is_duplicate_title(t, [x for x in existing_titles if x.lower() != t.lower()])):
            print(f"Skipping duplicate queued long episode '{t}' ({cand.name})")
            shutil.move(str(cand), str(long_done / f"dup_{cand.name}"))
            continue
        ep_path = cand
        break

    if ep_path is None:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            print("No new documentary in queue/long. Skipping today's video upload.")
            return
        ep_path = generate_long_episode(api_key, base_dir, long_dir, parts_count=args.parts)

    ep_data = json.loads(ep_path.read_text(encoding="utf-8-sig"))
    ep_title = str(ep_data.get("title", ep_path.stem)).strip()
    issues = check_episode_uniqueness(ep_path, base_dir / "queue")
    if issues:
        raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))

    args.out.mkdir(parents=True, exist_ok=True)
    long_mp4 = args.out / f"{ep_path.stem}.mp4"
    build_long_from_episode(ep_path, long_mp4)
    short_mp4s = [build_short(ep_path, args.out, part=part) for part in (1, 2)]

    py = sys.executable
    uploader = base_dir / "upload_youtube.py"
    long_cmd = [
        py, "-u", str(uploader),
        "--video", str(long_mp4),
        "--privacy", args.privacy,
        "--localize",
        "--auto-comment",
        "💤 Welcome to Drift Beyond! How long did you stay awake before drifting off? "
        "Tell us which space or ocean mystery you want next! 👇\n\n"
        "☕ Support Drift Beyond: https://ko-fi.com/driftbeyond",
    ]
    long_proc = subprocess.run(long_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    print(long_proc.stdout, end="")
    if long_proc.returncode != 0:
        raise SystemExit(f"Upload failed for {long_mp4}")

    m = re.search(r"Uploaded!\s+Video ID:\s*([A-Za-z0-9_-]+)", long_proc.stdout)
    long_url = f"https://youtu.be/{m.group(1)}" if m else None

    for short_mp4 in short_mp4s:
        cmd = [py, "-u", str(uploader), "--video", str(short_mp4), "--privacy", args.privacy]
        if long_url:
            cmd.extend([
                "--related-url", long_url,
                "--auto-comment",
                f'🌌 Find "{ep_title}" on Drift Beyond. Which mystery should we explore next?',
            ])
        short_proc = subprocess.run(cmd)
        if short_proc.returncode != 0:
            raise SystemExit(f"Upload failed for {short_mp4}")

    if ep_title:
        published_titles.add(ep_title.lower())
        save_published_titles(history_path, published_titles)
    shutil.move(str(ep_path), str(long_done / ep_path.name))
    print(f"Moved completed long episode -> {long_done / ep_path.name}")

    if not args.keep_files:
        cleanup_uploaded_files(ep_path.stem, args.out, base_dir / "work")
        shutil.rmtree(base_dir / "work" / f"long_{ep_path.stem}", ignore_errors=True)


if __name__ == "__main__":
    main()
