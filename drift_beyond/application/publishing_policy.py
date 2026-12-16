"""Daily production decisions shared by Actions and local runs."""
from __future__ import annotations

import argparse
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from drift_beyond.paths import PROJECT_ROOT
from drift_beyond.infrastructure.publishing import unfinished_episodes
from drift_beyond.infrastructure.youtube import get_youtube_service

VIETNAM = timezone(timedelta(hours=7))


def published_today(youtube, now: datetime) -> bool:
    today = now.astimezone(VIETNAM).date()
    playlist = youtube.channels().list(part="contentDetails", mine=True).execute()["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    page = None
    while True:
        result = youtube.playlistItems().list(part="contentDetails", playlistId=playlist,
                                             maxResults=50, pageToken=page).execute()
        ids = [item["contentDetails"]["videoId"] for item in result.get("items", [])]
        if ids:
            videos = youtube.videos().list(part="snippet,contentDetails,status", id=",".join(ids)).execute()["items"]
            if {video["id"] for video in videos} != set(ids):
                raise RuntimeError("Cannot verify every video in the uploads playlist")
            for video in videos:
                status = video["status"]
                when = status.get("publishAt") or video["snippet"]["publishedAt"]
                date = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(VIETNAM).date()
                # Private unscheduled drafts are not daily publications.
                if date != today or (status["privacyStatus"] == "private" and not status.get("publishAt")):
                    continue
                match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", video["contentDetails"]["duration"])
                if not match:
                    raise RuntimeError(f"Unknown video duration: {video['id']}")
                hours, minutes, seconds = (int(value or 0) for value in match.groups())
                if hours * 3600 + minutes * 60 + seconds >= 180:
                    print(f"Already published or scheduled today: {video['id']}")
                    return True
        page = result.get("nextPageToken")
        if not page:
            return False


def should_produce(root: Path, youtube, now: datetime, *, force: bool = False) -> bool:
    if unfinished_episodes(root):
        print("Resuming unfinished publishing, including missing Shorts.")
        return True
    if not force and now.astimezone(VIETNAM).weekday() in (2, 5):
        print("Rest day: comments only.")
        return False
    # API/parse failures deliberately propagate; never upload when verification fails.
    return not published_today(youtube, now)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="Override rest days, while retaining duplicate protection.")
    args = parser.parse_args()
    youtube = get_youtube_service(PROJECT_ROOT / "client_secrets.json", PROJECT_ROOT / "youtube_token.json")
    skip = not should_produce(PROJECT_ROOT, youtube, datetime.now(timezone.utc), force=args.force)
    print(f"skip={str(skip).lower()}")
    if os.getenv("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
            stream.write(f"skip={str(skip).lower()}\n")


if __name__ == "__main__":
    main()
