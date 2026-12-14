"""Fetch live YouTube channel, per-video, and country geography performance stats."""

from __future__ import annotations
from drift_beyond.paths import PROJECT_ROOT


from datetime import date, timedelta
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from drift_beyond.infrastructure.youtube import SCOPES, get_youtube_service


def main() -> None:
    base = PROJECT_ROOT
    yt = get_youtube_service(base / "client_secrets.json", base / "youtube_token.json")

    ch = yt.channels().list(mine=True, part="snippet,statistics,contentDetails").execute()["items"][0]
    stats = ch["statistics"]
    print(
        f"CHANNEL: {ch['snippet']['title']} | "
        f"Subs: {stats.get('subscriberCount', 0)} | "
        f"Total Views: {stats.get('viewCount', 0)} | "
        f"Total Videos: {stats.get('videoCount', 0)}"
    )
    print("-" * 95)

    upl_id = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    pl = yt.playlistItems().list(playlistId=upl_id, part="contentDetails", maxResults=25).execute()
    vids = [it["contentDetails"]["videoId"] for it in pl.get("items", [])]
    if vids:
        vinfo = yt.videos().list(id=",".join(vids), part="snippet,statistics,contentDetails,status").execute()["items"]
        for v in vinfo:
            s = v["statistics"]
            vid = v["id"]
            pub = v["snippet"]["publishedAt"][:16].replace("T", " ")
            dur = v["contentDetails"]["duration"].replace("PT", "")
            priv = v["status"]["privacyStatus"]
            views = s.get("viewCount", "0")
            likes = s.get("likeCount", "0")
            comments = s.get("commentCount", "0")
            title = v["snippet"]["title"][:60]
            print(f"{vid} | {pub} | {dur:>7} | {priv:>7} | views={views:>5} | likes={likes:>3} | cmt={comments:>2} | {title}")

    print("-" * 95)
    creds = Credentials.from_authorized_user_file(str(base / "youtube_token.json"), SCOPES)
    if "https://www.googleapis.com/auth/yt-analytics.readonly" not in (creds.scopes or []):
        print("Analytics scope not yet authorized. Re-authorize to see Top Geographies.")
        return

    try:
        yta = build("youtubeAnalytics", "v2", credentials=creds)
        end_d = date.today().isoformat()
        start_d = (date.today() - timedelta(days=28)).isoformat()
        res = yta.reports().query(
            ids="channel==MINE",
            startDate=start_d,
            endDate=end_d,
            metrics="views,estimatedMinutesWatched",
            dimensions="country",
            sort="-views",
            maxResults=15,
        ).execute()
        rows = res.get("rows", [])
        print(f"TOP GEOGRAPHIES ({start_d} to {end_d}):")
        if not rows:
            print("No country data yet (YouTube Analytics lags 24-48h for brand-new videos).")
        for country, c_views, c_mins in rows:
            print(f"  {country}: views={c_views}, watch_minutes={c_mins}")
    except Exception as exc:
        print(f"Analytics query failed (make sure YouTube Analytics API is enabled): {exc}")


if __name__ == "__main__":
    main()
