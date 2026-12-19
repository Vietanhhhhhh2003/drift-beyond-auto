"""Upload rendered video, metadata, and SRT captions to YouTube via YouTube Data API v3."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT

import argparse
import json
import os
import re
import socket
import threading
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timezone
from collections.abc import Callable
from typing import Any
import httplib2
from google_auth_httplib2 import AuthorizedHttp

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def parse_meta_file(meta_path: Path) -> tuple[str, str, list[str]]:
    """Parse TITLE, DESCRIPTION, CHAPTERS, and TAGS from *_youtube_meta.txt."""
    text = meta_path.read_text(encoding="utf-8")

    def extract_section(name: str, next_names: list[str]) -> str:
        next_pat = "|".join(f"{n}:" for n in next_names)
        pattern = rf"{name}:\s*\n(.*?)(?=\n(?:{next_pat})|\Z)" if next_names else rf"{name}:\s*\n(.*)\Z"
        m = re.search(pattern, text, flags=re.DOTALL)
        return m.group(1).strip() if m else ""

    title = extract_section("TITLE", ["DESCRIPTION", "CHAPTERS", "TAGS"])[:100]
    desc = extract_section("DESCRIPTION", ["CHAPTERS", "TAGS"])
    chapters = extract_section("CHAPTERS", ["TAGS"])
    tags_raw = extract_section("TAGS", [])

    full_desc = desc
    if chapters:
        if "SCRIPT / TRANSCRIPT:" in desc:
            head, tail = desc.split("SCRIPT / TRANSCRIPT:", 1)
            full_desc = f"{head.strip()}\n\nChapters:\n{chapters}\n\nSCRIPT / TRANSCRIPT:{tail}".strip()
        else:
            full_desc = f"{desc}\n\nChapters:\n{chapters}".strip()

    tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
    return title, full_desc, tags


def get_youtube_service(secrets_path: Path, token_path: Path):
    creds: Credentials | None = None
    if token_path.is_file():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        refreshed = False
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                refreshed = True
            except RefreshError as exc:
                if os.getenv("CI") or os.getenv("GITHUB_ACTIONS"):
                    raise SystemExit(
                        f"YouTube OAuth refresh failed in CI ({exc}). "
                        "Re-authenticate locally and update YOUTUBE_TOKEN secret."
                    ) from exc
                print(f"OAuth token expired/revoked ({exc}); starting browser login...")
        if not refreshed:
            if os.getenv("CI") or os.getenv("GITHUB_ACTIONS"):
                raise SystemExit("No refreshable YouTube credentials in CI. Re-authenticate locally and update YOUTUBE_TOKEN.")
            if not secrets_path.is_file():
                raise SystemExit(
                    f"Missing OAuth client secrets file: {secrets_path}\n"
                    "Download it from Google Cloud Console -> APIs & Services -> Credentials (Desktop App)."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(secrets_path), SCOPES)
            creds = flow.run_local_server(port=0)
        if creds is None:
            raise RuntimeError("OAuth did not return credentials")
        token_path.write_text(creds.to_json(), encoding="utf-8")

    http = httplib2.Http(timeout=120)
    # YouTube uses 308 for resumable-upload progress, without a Location header.
    # Match googleapiclient.http.build_http even with our custom timeout.
    http.redirect_codes = http.redirect_codes - {308}
    return build("youtube", "v3", http=AuthorizedHttp(creds, http=http))


@dataclass
class UploadOptions:
    video: Path
    meta: Path | None = None
    srt: Path | None = None
    thumbnail: Path | None = None
    related_url: str | None = None
    add_to_playlist: str | None = None
    auto_comment: str | None = None
    localize: bool = False
    privacy: str = "private"
    publish_at: str | None = None
    category_id: str = "28"
    secrets: Path = PROJECT_ROOT / "client_secrets.json"
    token: Path = PROJECT_ROOT / "youtube_token.json"
    marker: str | None = None


class UploadPending(RuntimeError):
    """YouTube has accepted the video but is still processing it."""


class UploadInventoryIncomplete(RuntimeError):
    """An uploads playlist entry is temporarily unavailable to videos.list."""


def playlist_video_ids(result: dict[str, Any]) -> list[str]:
    """Ignore deleted playlist tombstones, which have no video resource to check."""
    ids = []
    for item in result.get("items", []):
        tombstone = (item.get("status", {}).get("privacyStatus") == "privacyStatusUnspecified"
                     and item.get("snippet", {}).get("title") == "Deleted video")
        if not tombstone:
            ids.append(item["contentDetails"]["videoId"])
    return ids


def find_uploaded_video(youtube, marker: str) -> str | None:
    """Reconcile an interrupted insert using a stable, exact marker tag."""
    channel = youtube.channels().list(part="contentDetails", mine=True).execute(num_retries=3)
    playlist = channel["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    page = None
    matches: list[dict[str, Any]] = []
    incomplete = False
    while True:
        result = youtube.playlistItems().list(part="contentDetails,snippet,status", playlistId=playlist,
                                             maxResults=50, pageToken=page).execute(num_retries=3)
        ids = playlist_video_ids(result)
        if ids:
            videos = youtube.videos().list(part="snippet,status", id=",".join(ids)).execute(num_retries=3)
            items = videos.get("items", [])
            incomplete = incomplete or {video["id"] for video in items} != set(ids)
            matches.extend(v for v in items if marker in v["snippet"].get("tags", []))
        page = result.get("nextPageToken")
        if not page:
            break
    if len(matches) > 1:
        raise RuntimeError(f"Multiple YouTube videos have publishing marker {marker}")
    if incomplete:
        raise UploadInventoryIncomplete("Cannot verify every video while reconciling the publishing marker")
    if not matches:
        return None
    video = matches[0]
    upload_status = video.get("status", {}).get("uploadStatus")
    if upload_status != "processed":
        error = UploadPending if upload_status == "uploaded" else RuntimeError
        raise error(f"YouTube video {video['id']} with publishing marker {marker} "
                           "is not processed. It may be an incomplete upload; "
                           "inspect YouTube before resolving its journal.")
    return video["id"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload rendered video + SRT to YouTube.")
    parser.add_argument("--video", required=True, type=Path, help="Path to rendered .mp4 file.")
    parser.add_argument("--meta", type=Path, default=None, help="Path to *_youtube_meta.txt (auto-detected if omitted).")
    parser.add_argument("--srt", type=Path, default=None, help="Path to .srt captions (auto-detected if omitted).")
    parser.add_argument("--thumbnail", type=Path, default=None, help="Path to 1280x720 thumbnail .jpg/.png (auto-detected if omitted).")
    parser.add_argument("--related-url", default=None, help="Optional full documentary URL to prepend to description.")
    parser.add_argument("--add-to-playlist", default=None, help="Optional playlist title to add this video into (created if missing).")
    parser.add_argument("--auto-comment", default=None, help="Optional engagement comment to post under the uploaded video.")
    parser.add_argument("--localize", action="store_true", help="Auto-translate title, description, and SRT into DE, FR, ES, PT.")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    parser.add_argument("--publish-at", default=None, help="Optional ISO-8601 UTC time for scheduled publish (requires private), e.g. 2026-11-28T14:00:00Z")
    parser.add_argument("--category-id", default="28", help="YouTube category ID (28 = Science & Technology, 27 = Education).")
    base_dir = PROJECT_ROOT
    parser.add_argument("--secrets", type=Path, default=base_dir / "client_secrets.json")
    parser.add_argument("--token", type=Path, default=base_dir / "youtube_token.json")
    parser.add_argument("--dry-run", action="store_true")
    parsed = vars(parser.parse_args())
    dry_run = parsed.pop("dry_run")
    options = UploadOptions(**parsed)
    if options.publish_at:
        try:
            scheduled = datetime.fromisoformat(options.publish_at.replace("Z", "+00:00"))
            if scheduled.utcoffset() is None:
                raise ValueError
            options.publish_at = scheduled.astimezone(timezone.utc).isoformat()
        except ValueError:
            parser.error("--publish-at must be an ISO-8601 timestamp with a timezone")
    if not options.video.is_file() or not options.video.stat().st_size:
        parser.error(f"Missing or empty video: {options.video}")
    if dry_run:
        print(f"Dry run: would upload {options.video.name} ({'scheduled' if options.publish_at else options.privacy})")
        return
    publish_existing(options)


def publish_existing(options: UploadOptions) -> str:
    from drift_beyond.infrastructure.publishing import PublishJournal, file_hash, publisher_lock
    from drift_beyond.infrastructure.resumable_upload import publish_slot

    with publisher_lock(PROJECT_ROOT):
        journal = PublishJournal(options.video, PROJECT_ROOT, kind="standalone", slots=("long",),
                                 key=file_hash(options.video))
        known = journal.video_id("long")
        if known:
            print(f"Uploaded! Video ID: {known}")
            return known
        defaults = {"privacy": options.privacy, "publish_at": options.publish_at}
        config = journal.data.setdefault("config", defaults)
        if config != defaults:
            raise ValueError("Use the original privacy and schedule to recover this upload")
        journal.save()
        youtube = get_youtube_service(options.secrets, options.token)
        video_id = publish_slot(journal, "long", options, lambda: options.video, youtube)
        journal.data["completed"] = True
        journal.save()
        return video_id


def upload_video(args: UploadOptions, *, on_uploaded: Callable[[str], None] | None = None) -> str:
    """Upload once and persist the returned ID before optional metadata work."""
    if not args.video.is_file():
        raise SystemExit(f"Video not found: {args.video}")

    meta_path = args.meta or args.video.with_name(f"{args.video.stem}_youtube_meta.txt")
    srt_path = args.srt or args.video.with_suffix(".srt")
    thumb_path = args.thumbnail or args.video.with_name(f"{args.video.stem}_thumbnail.jpg")

    if meta_path.is_file():
        title, description, tags = parse_meta_file(meta_path)
    else:
        title, description, tags = args.video.stem.replace("_", " ").title(), "", []

    if args.marker:
        tags = tags + [args.marker]

    if args.related_url:
        description = f"▶ Watch the full documentary: {args.related_url}\n\n{description}".strip()

    monetization_path = PROJECT_ROOT / "monetization.json"
    if monetization_path.is_file():
        try:
            mdata = json.loads(monetization_path.read_text(encoding="utf-8-sig"))
            extra_lines: list[str] = []
            donate_url = str(mdata.get("donate_url", "")).strip()
            if donate_url:
                extra_lines.append(f"☕ {mdata.get('donate_label', 'Support the channel')}: {donate_url}")
            affs = [a for a in mdata.get("affiliate_links", []) if str(a.get("url", "")).strip()]
            if affs:
                extra_lines.append(mdata.get("affiliate_header", "Recommended Gear:"))
                for item in affs:
                    extra_lines.append(f"• {item['name']}: {item['url'].strip()}")
            if extra_lines:
                block = "\n".join(extra_lines)
                if "Chapters:" in description:
                    head, tail = description.split("Chapters:", 1)
                    description = f"{head.strip()}\n\n{block}\n\nChapters:{tail}"
                elif "SCRIPT / TRANSCRIPT:" in description:
                    head, tail = description.split("SCRIPT / TRANSCRIPT:", 1)
                    description = f"{head.strip()}\n\n{block}\n\nSCRIPT / TRANSCRIPT:{tail}"
                else:
                    description = f"{description}\n\n{block}".strip()
        except Exception:
            pass

    if len(description) > 4900:
        description = description[:4840].rsplit(" ", 1)[0] + "...\n[Turn on CC captions for full transcript]"

    status_body: dict[str, object] = {
        "privacyStatus": "private" if args.publish_at else args.privacy,
        "selfDeclaredMadeForKids": False,
    }
    if args.publish_at:
        status_body["publishAt"] = args.publish_at

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": args.category_id,
            "defaultLanguage": "en-US",
            "defaultAudioLanguage": "en-US",
        },
        "status": status_body,
    }

    youtube = get_youtube_service(args.secrets, args.token)

    print(f"Uploading {args.video.name} -> '{title}' ({status_body['privacyStatus']})...")
    media = MediaFileUpload(str(args.video), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    try:
        response = None
        while response is None:
            status, response = request.next_chunk(num_retries=3)
            if status:
                print(f"Upload progress: {int(status.progress() * 100)}%")
    finally:
        media.stream().close()

    video_id = response["id"]
    if on_uploaded is not None:
        on_uploaded(video_id)
    print(f"Uploaded! Video ID: {video_id} (https://youtu.be/{video_id})")

    if srt_path.is_file():
        try:
            print(f"Uploading English captions: {srt_path.name}...")
            youtube.captions().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "language": "en",
                        "name": "English",
                        "isDraft": False,
                    }
                },
                media_body=MediaFileUpload(str(srt_path), mimetype="application/x-subrip"),
            ).execute()
            print("Captions uploaded!")
        except Exception as exc:
            print(f"Captions skipped for existing upload {video_id}: {exc}")

    if thumb_path.is_file():
        print(f"Uploading thumbnail: {thumb_path.name}...")
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumb_path), mimetype="image/jpeg"),
            ).execute()
            print("Thumbnail uploaded!")
        except Exception as exc:
            print(f"Thumbnail upload skipped (verify phone number in YouTube Studio if needed): {exc}")

    pl_id: str | None = None
    if args.add_to_playlist:
        pl_title = args.add_to_playlist.strip()
        pls = youtube.playlists().list(part="snippet", mine=True, maxResults=25).execute().get("items", [])
        pl_id = next((p["id"] for p in pls if p["snippet"]["title"].strip().lower() == pl_title.lower()), None)
        if not pl_id:
            created = youtube.playlists().insert(
                part="snippet,status",
                body={
                    "snippet": {
                        "title": pl_title,
                        "description": "Calm Space & Deep Sea Documentaries for sleep, relaxation, and English listening.",
                    },
                    "status": {"privacyStatus": "public"},
                },
            ).execute()
            pl_id = created["id"]
            print(f"Created playlist: {pl_title} ({pl_id})")
        youtube.playlistItems().insert(
            part="snippet",
            body={"snippet": {"playlistId": pl_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
        ).execute()
        print(f"Added {video_id} to playlist '{pl_title}'")

    if args.auto_comment:
        comment_text = args.auto_comment.strip()
        if pl_id:
            comment_text = f"{comment_text}\n\n💤 Full Sleep & Study Playlist: https://www.youtube.com/playlist?list={pl_id}"
        try:
            youtube.commentThreads().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                    }
                },
            ).execute()
            print(f"Posted engagement comment on {video_id}")
        except Exception as exc:
            print(f"Auto-comment skipped: {exc}")

    if args.localize:
        from drift_beyond.infrastructure.localization import localize_youtube_video

        socket.setdefaulttimeout(60)

        def _run_localize() -> None:
            try:
                localize_youtube_video(
                    youtube=youtube,
                    video_id=video_id,
                    title=title,
                    description=description,
                    srt_path=srt_path if srt_path.is_file() else None,
                )
            except Exception as exc:
                print(f"Localization skipped: {exc}")

        loc_thread = threading.Thread(target=_run_localize, daemon=True)
        loc_thread.start()
        loc_thread.join(timeout=180)
        if loc_thread.is_alive():
            print("Localization timed out after 180s; continuing.")

    return video_id


if __name__ == "__main__":
    main()
