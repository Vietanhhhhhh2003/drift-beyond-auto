"""Safely auto-reply to viewer comments on Drift Beyond videos without duplicates or spam."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT

import argparse
import hashlib
import json
import re
from pathlib import Path

from googleapiclient.discovery import build

from drift_beyond.infrastructure.youtube import get_youtube_service

SPAM_PATTERNS = ("http://", "https://", "t.me/", "whatsapp", "crypto", "forex", "telegram", ".xyz", ".ru")


def _load_replied(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def _save_replied(path: Path, ids: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(ids), indent=2), encoding="utf-8")


def _pick_variant(seed: str, options: list[str]) -> str:
    idx = int(hashlib.md5(seed.encode("utf-8")).hexdigest(), 16) % len(options)
    return options[idx]


def build_reply_text(comment_id: str, comment_text: str) -> str | None:
    """Return a natural, context-aware English reply, or None if the comment looks like spam."""
    low = comment_text.lower().strip()
    if not low or any(sp in low for sp in SPAM_PATTERNS):
        return None

    # Poll / topic vote (A, B, C or topic words)
    if re.fullmatch(r"[abcABC][).!?\s]*", low) or any(
        w in low for w in ("black hole", "deep sea", "ocean", "mars", "jupiter", "saturn", "next", "topic", "please make")
    ):
        return _pick_variant(comment_id, [
            "Love that choice! Adding it to our upcoming Drift Beyond documentary list — thanks for drifting with us! 🌌",
            "Noted! That's a fascinating topic to explore next on Drift Beyond. Appreciate you tuning in! 🌊✨",
            "Great pick! We're lining up new Space & Deep Sea episodes every week — stay tuned! 🔭",
        ])

    # Sleep / relaxation / positive feedback
    if any(w in low for w in ("sleep", "asleep", "calm", "relax", "peace", "voice", "love", "amazing", "great", "awesome", "chill", "bedtime")):
        return _pick_variant(comment_id, [
            "So glad this brought you some calm! Rest well and thank you for spending time with Drift Beyond. 🌙✨",
            "Thank you for the kind words! Wishing you a peaceful night and restful sleep. 🌌",
            "Hearing that means a lot — thank you for drifting beyond with us! 🌊💙",
        ])

    # Question
    if "?" in low:
        return _pick_variant(comment_id, [
            "Great question! Mysteries like this are exactly why we love making these deep dives — thanks for watching! 🔭",
            "Really thoughtful question! We'll definitely explore more details around this in future episodes. 🌌",
        ])

    # General warm appreciation
    return _pick_variant(comment_id, [
        "Thank you so much for watching and supporting Drift Beyond! 🌌✨",
        "Appreciate you stopping by! Wishing you a calm and wonderful day ahead. 🌊",
        "Thanks for drifting beyond with us — more cosmic & ocean journeys coming soon! 🔭",
    ])


def main() -> None:
    base_dir = PROJECT_ROOT
    parser = argparse.ArgumentParser(description="Reply warmly to unanswered viewer comments.")
    parser.add_argument("--max-videos", type=int, default=30)
    parser.add_argument("--max-replies", type=int, default=15)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--secrets", type=Path, default=base_dir / "client_secrets.json")
    parser.add_argument("--token", type=Path, default=base_dir / "youtube_token.json")
    args = parser.parse_args()

    registry_path = base_dir / "assets_cache" / "replied_comment_ids.json"
    replied_ids = _load_replied(registry_path)
    seeded_path = base_dir / "assets_cache" / "auto_commented_ids.json"
    seeded_ids = _load_replied(seeded_path)

    youtube = get_youtube_service(args.secrets, args.token)
    ch = youtube.channels().list(part="id,contentDetails", mine=True).execute()["items"][0]
    my_channel_id = ch["id"]
    uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    raw_vids = [
        it["snippet"]["resourceId"]["videoId"]
        for it in youtube.playlistItems().list(part="snippet", playlistId=uploads_pl, maxResults=args.max_videos).execute().get("items", [])
    ]

    # Filter to public videos: seed a first comment if 0 comments, then reply to viewer comments
    vids: list[str] = []
    seeded = 0
    seed_prompt = "🌌 Welcome to Drift Beyond! What cosmic or deep-sea mystery would you love to explore next? 👇"
    for i in range(0, len(raw_vids), 50):
        chunk = raw_vids[i : i + 50]
        details = youtube.videos().list(part="status,statistics", id=",".join(chunk)).execute().get("items", [])
        for d in details:
            if d.get("status", {}).get("privacyStatus") != "public":
                continue
            vid_id = d["id"]
            cmt_count = int(d.get("statistics", {}).get("commentCount", 0))
            if cmt_count == 0 and vid_id not in seeded_ids and seeded < args.max_replies:
                if args.dry_run:
                    print(f"[DRY-RUN SEED] {vid_id} -> '{seed_prompt}'")
                    seeded += 1
                else:
                    try:
                        youtube.commentThreads().insert(
                            part="snippet",
                            body={
                                "snippet": {
                                    "videoId": vid_id,
                                    "topLevelComment": {"snippet": {"textOriginal": seed_prompt}},
                                }
                            },
                        ).execute()
                        seeded_ids.add(vid_id)
                        _save_replied(seeded_path, seeded_ids)
                        seeded += 1
                        print(f"Seeded first comment on {vid_id}")
                    except Exception as exc:
                        print(f"Seed comment failed on {vid_id}: {exc}")
            elif cmt_count > 0:
                vids.append(vid_id)

    sent = 0
    for vid in vids:
        if sent >= args.max_replies:
            break
        try:
            threads = youtube.commentThreads().list(
                part="snippet,replies",
                videoId=vid,
                maxResults=20,
                textFormat="plainText",
            ).execute().get("items", [])
        except Exception as exc:
            print(f"Skipping comments for {vid}: {exc}")
            continue

        for th in threads:
            if sent >= args.max_replies:
                break
            top = th["snippet"]["topLevelComment"]
            cid = top["id"]
            if cid in replied_ids:
                continue
            top_sn = top["snippet"]
            author_id = top_sn.get("authorChannelId", {}).get("value", "")
            if author_id == my_channel_id:
                continue

            # Skip if channel owner already replied in this thread
            existing_replies = th.get("replies", {}).get("comments", [])
            if any(r["snippet"].get("authorChannelId", {}).get("value", "") == my_channel_id for r in existing_replies):
                replied_ids.add(cid)
                continue

            reply_txt = build_reply_text(cid, top_sn.get("textDisplay", ""))
            if not reply_txt:
                replied_ids.add(cid)
                continue

            if args.dry_run:
                print(f"[DRY-RUN] {vid} | '{top_sn.get('textDisplay', '')[:50]}' -> '{reply_txt}'")
                sent += 1
                continue

            try:
                youtube.comments().insert(
                    part="snippet",
                    body={"snippet": {"parentId": cid, "textOriginal": reply_txt}},
                ).execute()
                replied_ids.add(cid)
                _save_replied(registry_path, replied_ids)
                sent += 1
                print(f"Replied on {vid} ({cid}): {reply_txt}")
            except Exception as exc:
                print(f"Reply failed on {cid}: {exc}")

    if not args.dry_run:
        _save_replied(registry_path, replied_ids)
        _save_replied(seeded_path, seeded_ids)
    print(f"Done! Sent {sent} comment replies and seeded {seeded} first comments.")


if __name__ == "__main__":
    main()
