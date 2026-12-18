"""Published history and generated artifact storage operations."""
import shutil
from pathlib import Path

from drift_beyond.infrastructure.runtime_state import load_string_set, merge_string_set


def load_published_titles(history_path: Path) -> set[str]:
    return {title.strip().lower() for title in load_string_set(history_path, _history_root(history_path))}


def save_published_titles(history_path: Path, titles: set[str]) -> None:
    merge_string_set(history_path, _history_root(history_path), titles)


def _history_root(path: Path) -> Path:
    parent = path.resolve().parent
    return parent.parent if parent.name == "queue" else parent


def cleanup_uploaded_files(slug: str, out_dir: Path, work_root: Path) -> None:
    """Remove rendered output and temporary work files after successful YouTube upload."""
    stems = {slug, f"{slug}_short_01", f"{slug}_short_02"}
    names = {stem + suffix for stem in stems for suffix in (
        ".mp4", ".srt", ".visuals.json", "_youtube_meta.txt", "_thumbnail.jpg",
    )}
    for name in sorted(names):
        target = out_dir / name
        if target.is_file():
            target.unlink()
            print(f"Deleted uploaded artifact: {target.name}")

    for stem in stems:
        work_sub = work_root / stem
        if work_sub.is_dir():
            shutil.rmtree(work_sub, ignore_errors=True)
