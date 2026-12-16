"""Published history and generated artifact storage operations."""
import json
import shutil
from pathlib import Path
from drift_beyond.infrastructure.publishing import atomic_json

def load_published_titles(history_path: Path) -> set[str]:
    if not history_path.is_file():
        return set()
    data = json.loads(history_path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or any(not isinstance(title, str) for title in data):
        raise ValueError(f"Invalid published history: {history_path}")
    return {title.strip().lower() for title in data}


def save_published_titles(history_path: Path, titles: set[str]) -> None:
    atomic_json(history_path, sorted(titles))


def cleanup_uploaded_files(slug: str, out_dir: Path, work_root: Path) -> None:
    """Remove rendered output and temporary work files after successful YouTube upload."""
    for target in out_dir.glob(f"{slug}*"):
        if target.is_file():
            target.unlink()
            print(f"Deleted uploaded artifact: {target.name}")

    for work_sub in work_root.glob(f"{slug}*"):
        if work_sub.is_dir():
            shutil.rmtree(work_sub, ignore_errors=True)
