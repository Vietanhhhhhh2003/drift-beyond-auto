"""Publish the weekly sleep documentary and archive its source."""

import argparse
from pathlib import Path

from drift_beyond.domain.schemas import load_episode
from drift_beyond.infrastructure.publishing import PublishJournal, archive_episode, publisher_lock
from drift_beyond.infrastructure.resumable_upload import publish_slot
from drift_beyond.infrastructure.youtube import UploadOptions, get_youtube_service
from drift_beyond.paths import PROJECT_ROOT
from drift_beyond.rendering.sleep import build_sleep_3h


def publish_sleep(source: Path, out: Path, privacy: str, root: Path) -> None:
    archived = root / "queue" / "sleep" / "done" / source.name
    episode = source if source.is_file() else archived
    load_episode(episode)
    journal = PublishJournal(episode, root, kind="sleep", slots=("long",))
    if episode == archived and not journal.exists:
        raise FileNotFoundError(source)
    if journal.data["completed"]:
        return
    config = journal.data.setdefault("config", {"privacy": privacy})
    journal.save(extra_paths=(episode,))
    secrets, token = root / "client_secrets.json", root / "youtube_token.json"
    if journal.video_id("long") is None:
        youtube = get_youtube_service(secrets, token)
        publish_slot(journal, "long", UploadOptions(
            video=out, privacy=config["privacy"], secrets=secrets, token=token,
            add_to_playlist="3+ Hour Black Screen Sleep Documentaries",
            auto_comment="Did this 3-hour Black Screen video help you sleep? Reply A (Fell asleep fast), "
                         "B (Still drifting), or C (More ocean sleep next week).",
        ), lambda: build_sleep_3h(out, sources=[episode], resume=True), youtube)
    archive_episode(episode, archived)
    journal.data["completed"] = True
    journal.save(extra_paths=(source, archived))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    source = args.source.resolve()
    if not source.is_relative_to(PROJECT_ROOT) or source.suffix.lower() != ".json":
        parser.error("--source must point to an episode JSON inside the repository")
    out = args.out or PROJECT_ROOT / "output" / f"sleep_{source.stem}.mp4"
    if args.dry_run:
        archive = PROJECT_ROOT / "queue" / "sleep" / "done" / source.name
        episode = source if source.exists() else archive
        load_episode(episode)
        PublishJournal(episode, PROJECT_ROOT, kind="sleep", slots=("long",))
        print(f"Dry run: weekly sleep from {source.name} to {out} ({args.privacy})")
        return
    with publisher_lock(PROJECT_ROOT):
        publish_sleep(source, out, args.privacy, PROJECT_ROOT)


if __name__ == "__main__":
    main()
