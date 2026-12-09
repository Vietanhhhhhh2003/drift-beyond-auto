"""Automated 1-3h Long Documentary + 2 Funnel Shorts pipeline for Drift Beyond."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from auto_daily import cleanup_uploaded_files, load_published_titles, save_published_titles
from generate_long_episode import collect_existing_titles, generate_long_episode, is_duplicate_title
from make_shorts import build_short
from make_sleep_3h import build_long_from_episode


def _bundle_unused_queue_episodes(base_dir: Path, long_dir: Path, count: int = 3) -> Path | None:
    """Fallback when GEMINI_API_KEY is unset: bundle 3 unused queue/*.json episodes into one ~1h documentary."""
    queue_dir = base_dir / "queue"
    done_dir = queue_dir / "done"
    done_dir.mkdir(parents=True, exist_ok=True)
    candidates = sorted(
        p for p in queue_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".json" and p.name != "published_history.json"
    )[:count]
    if not candidates:
        return None

    scenes: list[dict] = []
    short_clips: list[dict] = []
    titles: list[str] = []
    tags: list[str] = []
    first_data: dict = {}

    for idx, p in enumerate(candidates):
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if idx == 0:
            first_data = data
        clean_t = re.sub(r"\s*\([^)]*documentary[^)]*\)\s*$", "", str(data.get("title", p.stem)), flags=re.IGNORECASE).strip()
        titles.append(clean_t)
        for t in data.get("tags", []):
            if t not in tags:
                tags.append(t)
        combined_narration = " ".join(
            sc["narration"].strip() for sc in data.get("scenes", []) if sc.get("narration")
        )
        lead_query = next(
            (sc.get("visual_query") or sc.get("query") for sc in data.get("scenes", []) if sc.get("visual_query") or sc.get("query")),
            "deep space nebula",
        )
        if combined_narration:
            scenes.append({
                "chapter_title": clean_t,
                "query": lead_query,
                "visual_query": lead_query,
                "narration": combined_narration,
                "subtitle_text": clean_t,
            })
        for sc in data.get("short_clips", []):
            if len(short_clips) < 2:
                short_clips.append(sc)
        shutil.move(str(p), str(done_dir / p.name))

    if not scenes:
        return None

    long_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    lead = titles[0] if titles else "Cosmic Mysteries"
    bundled = {
        "title": f"{lead} & Deep Space Mysteries (1-Hour Sleep Documentary)",
        "thumbnail_text": first_data.get("thumbnail_text", lead.upper()[:24]),
        "short_hook": first_data.get("short_hook", lead),
        "description": first_data.get("description", f"Drift into deep sleep with {lead}."),
        "tags": tags[:12] or ["space documentary", "sleep documentary", "drift beyond"],
        "voice": first_data.get("voice", "en-US-AndrewNeural"),
        "scenes": scenes,
        "short_clips": short_clips,
    }
    out_path = long_dir / f"bundle_{stamp}.json"
    out_path.write_text(json.dumps(bundled, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Bundled {len(candidates)} unused queue episodes -> {out_path.name}")
    return out_path


def main() -> None:
    base_dir = Path(__file__).resolve().parent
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
        if api_key:
            ep_path = generate_long_episode(api_key, base_dir, long_dir, parts_count=args.parts)
        else:
            print("GEMINI_API_KEY not set; falling back to bundling unused queue/*.json episodes.")
            ep_path = _bundle_unused_queue_episodes(base_dir, long_dir, count=3)

    if ep_path is None:
        raise SystemExit("No long episode available and neither GEMINI_API_KEY nor unused queue/*.json episodes found.")

    ep_data = json.loads(ep_path.read_text(encoding="utf-8-sig"))
    ep_title = str(ep_data.get("title", ep_path.stem)).strip()

    args.out.mkdir(parents=True, exist_ok=True)
    long_mp4 = args.out / f"{ep_path.stem}.mp4"
    build_long_from_episode(ep_path, long_mp4)
    short_mp4s = build_short(ep_path, args.out)

    py = sys.executable
    uploader = base_dir / "upload_youtube.py"
    long_cmd = [
        py, "-u", str(uploader),
        "--video", str(long_mp4),
        "--privacy", args.privacy,
        "--localize",
        "--auto-comment",
        "💤 Welcome to Drift Beyond! How long did you stay awake before drifting off? Tell us which space or ocean mystery you want next! 👇",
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
                f"🌌 Want the full 2-hour sleep documentary? Watch it here: {long_url} — which mystery should we explore next? 👇",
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
