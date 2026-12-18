"""SQLite runtime state with legacy JSON import and Git checkpoint export."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class RuntimeState:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.database = self.root / ".runtime" / "state.sqlite3"


    def key(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        if write:
            self.database.parent.mkdir(parents=True, exist_ok=True)
        mode = "rwc" if write else "ro"
        with closing(sqlite3.connect(f"{self.database.as_uri()}?mode={mode}", uri=True)) as conn:
            if write:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                    yield conn
            else:
                yield conn

    def read(self, path: Path, default: Any = None) -> Any:
        if self.database.is_file():
            with self.connect() as conn:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='state'").fetchone():
                    row = conn.execute("SELECT value FROM state WHERE key=?", (self.key(path),)).fetchone()
                    if row:
                        return json.loads(row[0])
        return self.read_snapshot(path, default)

    @staticmethod
    def read_snapshot(path: Path, default: Any) -> Any:
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default

    def paths(self, folder: Path) -> list[Path]:
        paths = set(folder.glob("*.json"))
        if self.database.is_file():
            prefix = self.key(folder)
            with self.connect() as conn:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='state'").fetchone():
                    for (key,) in conn.execute("SELECT key FROM state WHERE key >= ? AND key < ?", (prefix + "/", prefix + "0")):
                        path = self.root / key
                        if path.parent == folder.resolve() and path.suffix == ".json":
                            paths.add(folder / path.name)
        return sorted(paths)

    def write(self, path: Path, data: Any) -> None:
        self.update(path, lambda _: data, None)

    def update(self, path: Path, transform: Callable[[Any], Any], default: Any) -> None:
        key = self.key(path)
        with self.connect(write=True) as conn:
            row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
            current = json.loads(row[0]) if row else self.read_snapshot(path, default)
            data = transform(current)
            conn.execute("INSERT INTO state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, json.dumps(data, ensure_ascii=False)))
            if os.getenv("PUBLISH_CHECKPOINT_GIT") == "true":
                atomic_json(path, data)


def load_string_set(path: Path, root: Path) -> set[str]:
    return _string_set(RuntimeState(root).read(path, []), path)


def merge_string_set(path: Path, root: Path, values: set[str]) -> None:
    RuntimeState(root).update(path, lambda current: sorted(_string_set(current, path) | values), [])


def _string_set(data: Any, path: Path) -> set[str]:
    if not isinstance(data, list) or any(not isinstance(value, str) for value in data):
        raise ValueError(f"Invalid state registry: {path}")
    return set(data)

def registry_root(path: Path) -> Path:
    parent = path.resolve().parent
    return parent.parent if parent.name == "assets_cache" else parent
