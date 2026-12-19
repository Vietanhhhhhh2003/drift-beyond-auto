"""Inspect and reconcile an interrupted YouTube upload checkpoint."""

import argparse
from pathlib import Path
from typing import Any

from drift_beyond.infrastructure.publishing import SUPPORTED_SLOTS, marker_for, persist_checkpoint, publisher_lock, validate_journal
from drift_beyond.infrastructure.runtime_state import RuntimeState
from drift_beyond.infrastructure.youtube import find_uploaded_video, get_youtube_service
from drift_beyond.paths import PROJECT_ROOT


def reconcile(root: Path, path: Path, slot: str, *, confirmed_absent: bool = False) -> str | None:
    path = path.resolve()
    if not path.is_relative_to(root / "queue" / "publishing") or path.suffix != ".json":
        raise ValueError("Supply a checkpoint path under queue/publishing")
    with publisher_lock(root):
        state = RuntimeState(root)
        data: dict[str, Any] = state.read(path)
        validate_journal(data, path)
        entry = data["slots"].get(slot)
        if not entry or entry["phase"] != "uploading":
            raise ValueError(f"{slot} has no uncertain upload")
        folder = path.parent.relative_to(root / "queue" / "publishing")
        kind = "long" if folder == Path(".") else folder.name
        marker = marker_for(data, path, kind, slot)
        print(f"Checking marker {marker} for {slot}")
        youtube = get_youtube_service(root / "client_secrets.json", root / "youtube_token.json")
        video_id = find_uploaded_video(youtube, marker)
        if video_id:
            entry.update(phase="uploaded", video_id=video_id)
        elif confirmed_absent:
            entry["phase"] = "rendered"
        else:
            raise RuntimeError("Upload outcome is uncertain. Confirm in YouTube Studio that no video was created.")
        validate_journal(data, path)
        state.write(path, data)
        persist_checkpoint(path, root)
        return video_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--slot", choices=SUPPORTED_SLOTS, required=True)
    parser.add_argument("--confirmed-absent", action="store_true",
                        help="Allow a retry after confirming in YouTube Studio that no video was created.")
    args = parser.parse_args()
    video_id = reconcile(PROJECT_ROOT, args.journal, args.slot, confirmed_absent=args.confirmed_absent)
    if video_id:
        print(f"Recovered https://youtu.be/{video_id}")
    else:
        print("Reset to rendered. Retry the same pipeline to publish.")


if __name__ == "__main__":
    main()
