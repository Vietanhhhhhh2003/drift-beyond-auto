"""Render checkpoints and conservative recovery for YouTube uploads."""
from collections.abc import Callable
from pathlib import Path
from typing import Any

from drift_beyond.infrastructure.publishing import PublishJournal, file_hash
from drift_beyond.infrastructure.telemetry import emit, observe
from drift_beyond.infrastructure.youtube import UploadOptions, find_uploaded_video, upload_video


def render_version(root: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    paths = sorted((root / "drift_beyond" / "rendering").glob("*.py"))
    paths += sorted((root / "drift_beyond" / "domain").glob("*.py"))
    paths += [root / "drift_beyond" / "infrastructure" / name for name in
              ("ffmpeg.py", "media.py", "speech.py", "content_history.py", "queue.py")]
    for path in paths + [root / "requirements.txt", root / "requirements.lock"]:
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def recover_upload(youtube: Any, marker: str, *,
                   lookup: Callable[[Any, str], str | None] = find_uploaded_video) -> str:
    found = lookup(youtube, marker)
    if not found:
        raise RuntimeError(f"Upload outcome is uncertain ({marker}). "
                           "No matching video is visible yet. Check YouTube and reconcile the journal before retrying; "
                           "automatic re-upload is blocked.")
    return found


def publish_slot(
    journal: PublishJournal,
    slot: str,
    options: UploadOptions,
    render: Callable[[], Path],
    youtube: Any,
    *,
    lookup: Callable[[Any, str], str | None] = find_uploaded_video,
    uploader: Callable[..., str] = upload_video,
) -> str:
    known = journal.video_id(slot)
    if known:
        print(f"Keeping uploaded {slot}: https://youtu.be/{known}")
        emit(journal.root, journal.kind, "publish", "skipped", slot=slot)
        return known
    with observe(journal.root, journal.kind, "publish", slot=slot):
        return _publish_slot(journal, slot, options, render, youtube, lookup, uploader)


def _publish_slot(
    journal: PublishJournal,
    slot: str,
    options: UploadOptions,
    render: Callable[[], Path],
    youtube: Any,
    lookup: Callable[[Any, str], str | None],
    uploader: Callable[..., str],
) -> str:
    marker = journal.marker(slot)
    entry = journal.data["slots"][slot]
    if entry.get("phase") == "uploading":
        with observe(journal.root, journal.kind, "recovery", slot=slot):
            recovered = recover_upload(youtube, marker, lookup=lookup)
            journal.uploaded(slot, recovered)
        return recovered
    found = lookup(youtube, marker)
    if found:
        journal.uploaded(slot, found)
        print(f"Recovered uploaded {slot}: https://youtu.be/{found}")
        return found
    version = render_version(journal.root)
    files = entry.get("rendered_files", {})
    reusable = (entry.get("render_version") == version and options.video.name in files
                and all(Path(name).name == name and (options.video.parent / name).is_file()
                        and file_hash(options.video.parent / name) == digest for name, digest in files.items()))
    if not reusable:
        if journal.kind == "standalone":
            result = render()
        else:
            with observe(journal.root, journal.kind, "render", slot=slot):
                result = render()
                if result != options.video or not result.is_file() or result.stat().st_size == 0:
                    raise RuntimeError(f"Render did not produce the expected video: {options.video}")
        companions = [options.video, options.video.with_suffix(".srt"),
                      options.video.with_name(options.video.stem + "_youtube_meta.txt"),
                      options.video.with_name(options.video.stem + "_thumbnail.jpg")]
        entry["rendered_files"] = {path.name: file_hash(path) for path in companions if path.is_file()}
        entry["render_version"] = version
        entry["phase"] = "rendered"
        history = journal.root / "queue" / "media_history"
        if journal.kind == "long" and history.is_dir():
            sources = tuple(path for path in (history / f"{options.video.stem}.json",
                                              history / f"{options.video.stem}.thumbnail.json") if path.is_file())
            journal.save(extra_paths=sources)
        else:
            journal.save()
    else:
        emit(journal.root, journal.kind, "render", "reused", slot=slot)
        print(f"Reusing hash-verified render for {slot}: {options.video.name}")
    # An intent is durably pushed BEFORE starting the external side effect.
    journal.begin_upload(slot)
    options.marker = marker
    video_id = uploader(options, on_uploaded=lambda value: journal.uploaded(slot, value))
    if journal.video_id(slot) != video_id:
        raise RuntimeError("Uploader did not persist its returned video ID")
    return video_id
