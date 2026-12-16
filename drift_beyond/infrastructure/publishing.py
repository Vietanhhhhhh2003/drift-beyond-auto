"""Durable, conservative upload journal for one documentary and its Shorts."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

SLOTS = ("long", "short_1", "short_2")


@contextmanager
def publisher_lock(root: Path):
    """Reject another publisher on the same machine; OS releases the lock on exit."""
    path = root / "work" / "publisher.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.write(b"0")
        stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as exc:
            raise RuntimeError("Another publisher is already running on this machine") from exc
        try:
            yield
        finally:
            release()


def validate_journal(data: dict, path: Path) -> None:
    if (not isinstance(data, dict) or data.get("version") != 1
            or not isinstance(data.get("completed"), bool)
            or not isinstance(data.get("fingerprint"), str)
            or not isinstance(data.get("episode"), str)
            or not isinstance(data.get("slots"), dict)
            or set(data["slots"]) != set(SLOTS)):
        raise RuntimeError(f"Invalid publishing journal: {path}")
    for entry in data["slots"].values():
        if not isinstance(entry, dict) or entry.get("phase") not in (None, "rendered", "uploading", "uploaded"):
            raise RuntimeError(f"Invalid upload state: {path}")
        if entry.get("phase") == "uploaded" and not isinstance(entry.get("video_id"), str):
            raise RuntimeError(f"Missing uploaded video ID: {path}")
    if data["completed"] and not all(entry.get("phase") == "uploaded" and entry.get("video_id") for entry in data["slots"].values()):
        raise RuntimeError(f"Completed journal has unfinished uploads: {path}")


def atomic_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def persist_checkpoint(path: Path, root: Path) -> None:
    """Publish intent before any YouTube insert; failure must stop the upload."""
    if os.getenv("PUBLISH_CHECKPOINT_GIT") != "true":
        return
    relative = path.resolve().relative_to(root.resolve()).as_posix()
    commands = [
        ["git", "config", "user.name", "drift-beyond-bot"],
        ["git", "config", "user.email", "bot@users.noreply.github.com"],
        ["git", "add", "--", relative],
    ]
    for command in commands:
        subprocess.run(command, cwd=root, check=True)
    changed = subprocess.run(["git", "diff", "--cached", "--quiet", "--", relative], cwd=root)
    if changed.returncode not in (0, 1):
        raise RuntimeError("Cannot inspect publishing checkpoint")
    if changed.returncode == 1:
        subprocess.run(["git", "commit", "-m", "chore: checkpoint YouTube publishing [skip ci]", "--", relative], cwd=root, check=True)
    subprocess.run(["git", "pull", "--rebase", "--autostash", "origin", "main"], cwd=root, check=True)
    subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=root, check=True)


class PublishJournal:
    def __init__(self, episode: Path, root: Path):
        self.root = root
        self.path = root / "queue" / "publishing" / f"{episode.stem}.json"
        fingerprint = file_hash(episode)
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            validate_journal(self.data, self.path)
            if self.data.get("version") != 1 or self.data.get("fingerprint") != fingerprint:
                raise RuntimeError(f"Publishing script changed or journal version unsupported: {self.path}")
            if set(self.data.get("slots", {})) != set(SLOTS):
                raise RuntimeError(f"Invalid publishing journal: {self.path}")
        else:
            self.data = {"version": 1, "episode": episode.name, "fingerprint": fingerprint,
                         "completed": False, "slots": {slot: {} for slot in SLOTS}}

    def save(self) -> None:
        atomic_json(self.path, self.data)
        persist_checkpoint(self.path, self.root)

    def marker(self, slot: str) -> str:
        identity = f"{self.data['episode']}:{self.data['fingerprint']}:{slot}"
        return "drift-beyond-" + hashlib.sha256(identity.encode()).hexdigest()[:24]

    def uploaded(self, slot: str, video_id: str) -> None:
        self.data["slots"][slot].update(phase="uploaded", video_id=video_id)
        self.save()

    def video_id(self, slot: str) -> str | None:
        entry = self.data["slots"][slot]
        if entry.get("phase") == "uploaded":
            if not entry.get("video_id"):
                raise RuntimeError(f"Missing uploaded video ID for {slot}")
            return entry["video_id"]
        return None


def unfinished_episodes(root: Path) -> list[Path]:
    pending = []
    for path in sorted((root / "queue" / "publishing").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        validate_journal(data, path)
        if not data["completed"]:
            name = data["episode"]
            if Path(name).name != name or not name.endswith(".json"):
                raise RuntimeError(f"Invalid episode filename in {path}")
            episode = root / "queue" / "long" / name
            if not episode.is_file():
                episode = root / "queue" / "long" / "done" / name
            if not episode.is_file():
                raise RuntimeError(f"Missing unfinished episode: {name}")
            pending.append(episode)
    return pending
