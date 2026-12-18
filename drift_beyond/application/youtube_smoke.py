"""Exercise the resumable uploader against an explicitly private test video."""

import argparse
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import imageio_ffmpeg

from drift_beyond.infrastructure.publishing import PublishJournal, publisher_lock
from drift_beyond.infrastructure.resumable_upload import publish_slot
from drift_beyond.infrastructure.youtube import (
    UploadInventoryIncomplete,
    UploadOptions,
    UploadPending,
    find_uploaded_video,
    get_youtube_service,
    upload_video,
)
from drift_beyond.paths import PROJECT_ROOT


class SimulatedReceiptLoss(Exception):
    """The smoke test returned from YouTube without recording the receipt."""


def poll_marker(youtube: Any, marker: str, timeout: int) -> str:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if video_id := find_uploaded_video(youtube, marker):
                return video_id
        except (UploadPending, UploadInventoryIncomplete):
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out waiting for a processed private video ({marker})")
        time.sleep(min(10, remaining))


def verify_private(youtube: Any, video_id: str) -> None:
    videos = youtube.videos().list(part="status", id=video_id).execute()["items"]
    if len(videos) != 1:
        raise RuntimeError("Could not verify the smoke video on the authenticated channel")
    status = videos[0]["status"]
    if status["privacyStatus"] != "private" or status.get("publishAt") or status["uploadStatus"] != "processed":
        raise RuntimeError("Smoke video must be processed, private and unscheduled")


def smoke_test(root: Path, case: str, *, create: bool, timeout: int, expected_id: str | None = None) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", case):
        raise ValueError("The case must contain 1–64 lowercase ASCII letters, digits or hyphens")
    if create and os.getenv("PUBLISH_CHECKPOINT_GIT") == "true":
        raise ValueError("Smoke tests use a private local checkpoint")
    scratch = root / ".runtime" / "youtube-smoke" / case
    identity = scratch / "case.json"
    scratch.mkdir(parents=True, exist_ok=True)
    identity.write_bytes(b'{"suite":"youtube-private-smoke","version":1}\n')
    secrets, token = root / "client_secrets.json", root / "youtube_token.json"
    youtube = get_youtube_service(secrets, token)

    def open_journal() -> PublishJournal:
        return PublishJournal(identity, scratch, kind="smoke", key=case, slots=("long",))

    with publisher_lock(root):
        journal = open_journal()
        marker = journal.marker("long")
        if not create:
            video_id = poll_marker(youtube, marker, timeout)
        else:
            video = scratch / f"automation-smoke-{case}.mp4"

            def render() -> Path:
                subprocess.run(
                    [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y",
                     "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=15",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=15",
                     "-af", "volume=0.04", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-movflags", "+faststart", str(video)],
                    check=True,
                )
                return video

            def lose_receipt(options: UploadOptions, **_: Any) -> str:
                upload_video(options)
                raise SimulatedReceiptLoss

            options = UploadOptions(video=video, privacy="private", secrets=secrets, token=token)
            try:
                video_id = publish_slot(journal, "long", options, render, youtube,
                                        lookup=lambda service, tag: poll_marker(service, tag, timeout)
                                        if journal.data["slots"]["long"].get("phase") == "uploading"
                                        else find_uploaded_video(service, tag),
                                        uploader=lose_receipt)
            except SimulatedReceiptLoss:
                journal = open_journal()
                if journal.data["slots"]["long"].get("phase") != "uploading":
                    raise RuntimeError("The upload intent was not durable after losing the receipt")
                video_id = publish_slot(journal, "long", options, render, youtube,
                                        lookup=lambda service, tag: poll_marker(service, tag, timeout),
                                        uploader=lose_receipt)
            journal.data["completed"] = True
            journal.save()
        if expected_id and video_id != expected_id:
            raise RuntimeError("The smoke marker resolved to a different video ID")
        verify_private(youtube, video_id)
        print(f"Verified private smoke video {video_id} ({marker})")
        return video_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--create-private", action="store_true", help="Allow inserting one private test video.")
    parser.add_argument("--expect-id", help="Require the marker to resolve to this existing video ID.")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if args.timeout < 0 or (args.create_private and args.expect_id):
        parser.error("Use a nonnegative timeout and choose either creation or verification against an ID.")
    smoke_test(PROJECT_ROOT, args.case, create=args.create_private, timeout=args.timeout, expected_id=args.expect_id)


if __name__ == "__main__":
    main()
