"""Fetch royalty-free Public Domain space videos & images from NASA's official API without repeating used assets."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import requests
from PIL import Image, ImageDraw

NASA_SEARCH_URL = "https://images-api.nasa.gov/search"


def _slug_hash(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10]


def load_used_nasa_ids(registry_path: Path) -> set[str]:
    """Load previously used NASA asset IDs so different videos never reuse the same clip/photo."""
    if not registry_path.is_file():
        return set()
    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def save_used_nasa_ids(registry_path: Path, used_ids: set[str]) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(json.dumps(sorted(used_ids), indent=2), encoding="utf-8")


def create_starfield_fallback(out_path: Path, seed_text: str, width: int = 1920, height: int = 1080) -> Path:
    """Generate a dark deep-space starfield PNG if NASA download is unavailable."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed_text)
    img = Image.new("RGB", (width, height), (4, 6, 14))
    draw = ImageDraw.Draw(img)

    for _ in range(450):
        x = rng.randint(0, width - 1)
        y = rng.randint(0, height - 1)
        brightness = rng.randint(110, 255)
        tint = rng.choice([
            (brightness, brightness, brightness),
            (brightness - 20, brightness - 10, brightness),
            (brightness, brightness - 15, brightness - 30),
        ])
        r = 1 if rng.random() < 0.85 else 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=tint)

    img.save(out_path, "PNG")
    return out_path


def _pick_asset_url(nasa_id: str, media_type: str, session: requests.Session) -> str | None:
    resp = session.get(f"https://images-api.nasa.gov/asset/{nasa_id}", timeout=20)
    if resp.status_code != 200:
        return None
    items = resp.json().get("collection", {}).get("items", [])
    hrefs = [item.get("href", "") for item in items if item.get("href")]

    if media_type == "video":
        for suffix in ("~medium.mp4", "~large.mp4", "~small.mp4", "~orig.mp4", ".mp4"):
            for h in hrefs:
                if h.lower().endswith(suffix):
                    return h
    else:
        for suffix in ("~large.jpg", "~medium.jpg", "~orig.jpg", ".jpg", ".png"):
            for h in hrefs:
                if h.lower().endswith(suffix):
                    return h
    return None


def fetch_nasa_media(
    query: str,
    media_type: str,
    cache_dir: Path,
    used_ids: set[str] | None = None,
    record_usage: bool = True,
) -> tuple[Path, str]:
    """
    Download a NASA Public Domain video or image matching `query`, skipping any `nasa_id` in `used_ids`.
    Returns (local_path, resolved_media_type) where resolved_media_type is 'video' or 'image'.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    registry_path = cache_dir / "used_nasa_ids.json"
    if used_ids is None:
        used_ids = load_used_nasa_ids(registry_path)

    session = requests.Session()
    session.headers.update({"User-Agent": "yt-space-auto/1.0"})

    search_order = [media_type] if media_type == "image" else ["video", "image"]

    for current_type in search_order:
        for page in (1, 2):
            try:
                resp = session.get(
                    NASA_SEARCH_URL,
                    params={"q": query, "media_type": current_type, "page": page},
                    timeout=20,
                )
                if resp.status_code != 200:
                    continue
                items = resp.json().get("collection", {}).get("items", [])
                if not items:
                    break
                for item in items[:30]:
                    data_list = item.get("data", [])
                    if not data_list:
                        continue
                    nasa_id = data_list[0].get("nasa_id")
                    if not nasa_id or nasa_id in used_ids:
                        continue
                    url = _pick_asset_url(nasa_id, current_type, session)
                    if not url:
                        continue

                    out_ext = ".mp4" if current_type == "video" else ".jpg"
                    out_file = cache_dir / f"nasa_{_slug_hash(nasa_id)}{out_ext}"
                    if not (out_file.is_file() and out_file.stat().st_size > 10_000):
                        with session.get(url, stream=True, timeout=60) as dl:
                            if dl.status_code != 200:
                                continue
                            with out_file.open("wb") as f:
                                for chunk in dl.iter_content(chunk_size=65536):
                                    if chunk:
                                        f.write(chunk)
                    if out_file.stat().st_size > 10_000:
                        if record_usage:
                            used_ids.add(nasa_id)
                            save_used_nasa_ids(registry_path, used_ids)
                        return out_file, current_type
            except Exception:
                continue

    fallback = cache_dir / f"{_slug_hash(f'{query}:{len(used_ids)}')}_fallback.png"
    return create_starfield_fallback(fallback, f"{query}:{len(used_ids)}"), "image"
