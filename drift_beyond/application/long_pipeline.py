"""Automated 1-3h Long Documentary + 2 Funnel Shorts pipeline for Drift Beyond."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT

import argparse
import json
import os
import re
import shutil
from pathlib import Path

from drift_beyond.infrastructure.queue import cleanup_uploaded_files, load_published_titles, save_published_titles
from drift_beyond.application.content_generation import collect_existing_titles, generate_long_episode, is_duplicate_title
from drift_beyond.rendering.shorts import build_short
from drift_beyond.rendering.sleep import build_long_from_episode
from drift_beyond.infrastructure.content_history import check_episode_uniqueness
from drift_beyond.infrastructure.publishing import PublishJournal, file_hash, unfinished_episodes, publisher_lock
from drift_beyond.infrastructure.youtube import UploadOptions, upload_video, get_youtube_service, find_uploaded_video


def render_version(root: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    paths = sorted((root / "drift_beyond" / "rendering").glob("*.py"))
    paths += sorted((root / "drift_beyond" / "domain").glob("*.py"))
    paths += [root / "drift_beyond" / "infrastructure" / name for name in
              ("ffmpeg.py", "media.py", "speech.py", "content_history.py", "queue.py")]
    for path in paths + [root / "requirements.txt", root / "requirements.lock"]:
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def publish_slot(journal: PublishJournal, slot: str, options: UploadOptions, render, youtube) -> str:
    known = journal.video_id(slot)
    if known:
        print(f"Keeping uploaded {slot}: https://youtu.be/{known}")
        return known
    marker = journal.marker(slot)
    found = find_uploaded_video(youtube, marker)
    if found:
        journal.uploaded(slot, found)
        print(f"Recovered uploaded {slot}: https://youtu.be/{found}")
        return found
    entry = journal.data["slots"][slot]
    if entry.get("phase") == "uploading":
        raise RuntimeError(f"Upload outcome is uncertain for {slot} ({marker}). "
                           "No matching video is visible yet. Check YouTube and reconcile the journal before retrying; "
                           "automatic re-upload is blocked.")
    version = render_version(journal.root)
    files = entry.get("rendered_files", {})
    reusable = (entry.get("render_version") == version and options.video.name in files
                and all(Path(name).name == name and (options.video.parent / name).is_file()
                        and file_hash(options.video.parent / name) == digest for name, digest in files.items()))
    if not reusable:
        result = render()
        if result != options.video or not result.is_file() or result.stat().st_size == 0:
            raise RuntimeError(f"Render did not produce the expected video: {options.video}")
        companions = [options.video, options.video.with_suffix(".srt"),
                      options.video.with_name(options.video.stem + "_youtube_meta.txt"),
                      options.video.with_name(options.video.stem + "_thumbnail.jpg")]
        entry["rendered_files"] = {path.name: file_hash(path) for path in companions if path.is_file()}
        entry["render_version"] = version
        entry["phase"] = "rendered"
        journal.save()
    else:
        print(f"Reusing hash-verified render for {slot}: {options.video.name}")
    # An intent is durably pushed BEFORE starting the external side effect.
    entry["phase"] = "uploading"
    journal.save()
    options.marker = marker
    video_id = upload_video(options, on_uploaded=lambda value: journal.uploaded(slot, value))
    if journal.video_id(slot) != video_id:
        raise RuntimeError("Uploader did not persist its returned video ID")
    return video_id


def publish_episode(ep_path: Path, out: Path, *, privacy: str, root: Path, keep_files: bool = False) -> None:
    data = json.loads(ep_path.read_text(encoding="utf-8-sig"))
    journal = PublishJournal(ep_path, root)
    journal.save()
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
            lambda part=part: build_short(ep_path, out, part=part), youtube)
    history = root / "queue" / "published_history.json"
    titles = load_published_titles(history)
    titles.add(data["title"].strip().lower())
    save_published_titles(history, titles)
    done = root / "queue" / "long" / "done" / ep_path.name
    done.parent.mkdir(parents=True, exist_ok=True)
    if ep_path.resolve() != done.resolve():
        if done.exists():
            raise RuntimeError(f"Archive already exists: {done}")
        shutil.move(str(ep_path), str(done))
    journal.data["completed"] = True
    journal.save()
    if not keep_files:
        cleanup_uploaded_files(ep_path.stem, out, root / "work")
        shutil.rmtree(root / "work" / f"long_{ep_path.stem}", ignore_errors=True)


def main() -> None:
    with publisher_lock(PROJECT_ROOT):
        run_cli()


def run_cli() -> None:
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
    unfinished = unfinished_episodes(base_dir)
    if len(unfinished) > 1:
        raise RuntimeError("Multiple unfinished episodes require reconciliation before publishing")
    ep_path: Path | None = unfinished[0] if unfinished else None
    for cand in ([] if ep_path else pending):
        t = str(json.loads(cand.read_text(encoding="utf-8-sig")).get("title", "")).strip()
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

    issues = check_episode_uniqueness(ep_path, base_dir / "queue")
    if issues:
        raise RuntimeError("Content uniqueness check failed: " + "; ".join(issues))
    publish_episode(ep_path, args.out, privacy=args.privacy, root=base_dir, keep_files=args.keep_files)


if __name__ == "__main__":
    main()
