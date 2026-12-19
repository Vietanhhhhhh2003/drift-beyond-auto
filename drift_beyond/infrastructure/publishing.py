"""Durable, conservative upload journal for one documentary and its Shorts."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from drift_beyond.domain.schemas import PublishingCheckpoint
from drift_beyond.infrastructure.runtime_state import RuntimeState

SLOTS = ("long", "short_1", "short_2")
SUPPORTED_SLOTS = (*SLOTS, "short_3", "short_4", "short_5")


@contextmanager
def publisher_lock(root: Path):
    """Reject another publisher on the same machine; OS releases the lock on exit."""
    path = root / "work" / "publisher.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt
            def acquire() -> None:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

            def release() -> None:
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def acquire() -> None:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release() -> None:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as exc:
            raise RuntimeError("Another publisher is already running on this machine") from exc
        try:
            yield
        finally:
            release()


def validate_journal(data: dict, path: Path) -> None:
    try:
        PublishingCheckpoint.model_validate(data)
    except ValidationError as exc:
        raise RuntimeError(f"Invalid publishing journal: {path}: {exc}") from exc


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def persist_checkpoint(path: Path, root: Path, *extra_paths: Path) -> None:
    """Publish intent before any YouTube insert; failure must stop the upload."""
    if os.getenv("PUBLISH_CHECKPOINT_GIT") != "true":
        return
    paths = [path.resolve().relative_to(root.resolve()).as_posix()]
    for extra in dict.fromkeys(extra_paths):
        relative = extra.resolve().relative_to(root.resolve()).as_posix()
        if extra.exists() or subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", relative], cwd=root,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0:
            paths.append(relative)
    commands = [
        ["git", "config", "user.name", "drift-beyond-bot"],
        ["git", "config", "user.email", "bot@users.noreply.github.com"],
        ["git", "add", "--", *paths],
    ]
    for command in commands:
        subprocess.run(command, cwd=root, check=True)
    changed = subprocess.run(["git", "diff", "--cached", "--quiet", "--", *paths], cwd=root)
    if changed.returncode not in (0, 1):
        raise RuntimeError("Cannot inspect publishing checkpoint")
    if changed.returncode == 1:
        subprocess.run(["git", "commit", "-m", "chore: checkpoint YouTube publishing [skip ci]", "--", *paths], cwd=root, check=True)
    subprocess.run(["git", "pull", "--rebase", "--autostash", "origin", "main"], cwd=root, check=True)
    subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=root, check=True)


class PublishJournal:
    def __init__(self, episode: Path, root: Path, *, kind: str = "long",
                 slots: tuple[str, ...] = SLOTS, key: str | None = None):
        self.root = root
        self.state = RuntimeState(root)
        self.kind = kind
        folder = root / "queue" / "publishing"
        if kind != "long":
            folder /= kind
        self.path = folder / f"{key or episode.stem}.json"
        fingerprint = file_hash(episode)
        missing = object()
        saved = self.state.read(self.path, missing)
        self.exists = saved is not missing
        self._saved = deepcopy(saved) if self.exists else None
        if self.exists:
            self.data = saved
            validate_journal(self.data, self.path)
            if self.data.get("version") != 1 or self.data.get("fingerprint") != fingerprint:
                raise RuntimeError(f"Publishing script changed or journal version unsupported: {self.path}")
            if set(self.data["slots"]) != set(slots):
                raise RuntimeError(f"Publishing slots changed: {self.path}")
        else:
            self.data = {"version": 1, "episode": episode.name, "fingerprint": fingerprint,
                         "completed": False, "slots": {slot: {} for slot in slots}}

    def save(self, *, extra_paths: tuple[Path, ...] = ()) -> None:
        validate_journal(self.data, self.path)
        def replace(current: Any) -> dict:
            if current != self._saved:
                raise RuntimeError(f"Publishing journal changed concurrently: {self.path}")
            return self.data

        self.state.update(self.path, replace, None)
        self._saved = deepcopy(self.data)
        self.exists = True
        persist_checkpoint(self.path, self.root, *extra_paths)

    def marker(self, slot: str) -> str:
        return marker_for(self.data, self.path, self.kind, slot)

    def begin_upload(self, slot: str) -> None:
        # Two runners must never produce an identical Git update for the same insert.
        self.data["slots"][slot].update(upload_intent())
        self.save()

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


def upload_intent() -> dict[str, str]:
    return {"phase": "uploading", "attempt_id": uuid4().hex, "started_at": datetime.now(UTC).isoformat()}


def marker_for(data: dict, path: Path, kind: str, slot: str) -> str:
    prefix = "" if kind == "long" else f"{kind}:{path.stem}:"
    identity = prefix + f"{data['episode']}:{data['fingerprint']}:{slot}"
    return "drift-beyond-" + hashlib.sha256(identity.encode()).hexdigest()[:24]


def unfinished_episodes(root: Path, *, kind: str = "long", queue: Path | None = None,
                        allow_missing: bool = False) -> list[Path]:
    pending = []
    folder = root / "queue" / "publishing"
    if kind != "long":
        folder /= kind
    source = queue or root / "queue" / "long"
    state = RuntimeState(root)
    for path in state.paths(folder):
        data = state.read(path)
        validate_journal(data, path)
        if not data["completed"]:
            name = data["episode"]
            if Path(name).name != name or not name.endswith(".json"):
                raise RuntimeError(f"Invalid episode filename in {path}")
            episode = source / name
            if not episode.is_file():
                episode = source / "done" / name
            if not episode.is_file():
                if allow_missing:
                    continue
                raise RuntimeError(f"Missing unfinished episode: {name}")
            pending.append(episode)
    return pending


def archive_episode(episode: Path, done: Path) -> None:
    """Archive a script without overwriting another script."""
    if episode.resolve() == done.resolve():
        return
    if done.exists():
        raise FileExistsError(done)
    done.parent.mkdir(parents=True, exist_ok=True)
    episode.rename(done)
