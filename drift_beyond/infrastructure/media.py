"""Fetch royalty-free Public Domain space videos & images from NASA's official API without repeating used assets."""

from __future__ import annotations


import hashlib
import os
import random
import re
import threading
from datetime import datetime, timezone
from time import monotonic
from functools import partial
from html import unescape

from pathlib import Path
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote, urlsplit

import requests
from PIL import Image, ImageDraw
from drift_beyond.domain.media_selection import is_lunar_documentary_asset, is_earth_moon_query
from drift_beyond.infrastructure.footage_archives import archive_videos

from drift_beyond.infrastructure.runtime_state import load_string_set, merge_string_set, registry_root

_MEDIA_LOCK = threading.RLock()
_NASA_SEARCH_CACHE: dict[tuple[str, str, int], list] = {}
_NASA_SELECTED_METADATA: dict[str, dict] = {}
_MISSING_PROVIDER_KEYS: set[str] = set()

NASA_SEARCH_URL = "https://images-api.nasa.gov/search"
NASA_SCIENCE_MEDIA_URL = "https://science.nasa.gov/wp-json/wp/v2/media"
NOAA_VIDEO_SEARCH_URL = "https://data.noaa.gov/onestop/api/search/search/granule"
WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
OPENVERSE_API_URL = "https://api.openverse.org/v1/images/"

def selected_media_source(path: Path) -> dict:
    metadata = _NASA_SELECTED_METADATA.get(path.name)
    if not metadata:
        return {}
    return {**metadata, "retrieved_at": datetime.now(timezone.utc).date().isoformat()}


def _stock_source(item: dict, provider: str) -> dict:
    if provider == "Pexels":
        creator = item.get("photographer") or (item.get("user") or {}).get("name")
        url = item.get("url")
        license_url = "https://www.pexels.com/license/"
    else:
        creator = item.get("user")
        url = item.get("pageURL")
        license_url = "https://pixabay.com/service/license-summary/"
    return {"provider": provider, "source_url": url, "source_id": str(item.get("id", "")),
            "license": f"{provider} Content License", "license_url": license_url,
            "video_credit": f"{creator} / {provider}" if creator else provider}

OCEAN_KEYWORDS = (
    "ocean", "sea", "deep sea", "marine", "anglerfish", "jellyfish",
    "bioluminescen", "squid", "whale", "hydrothermal", "coral", "shark",
    "mariana", "trench", "submarine", "plankton", "abyss", "underwater",
    "eel", "octopus", "crustacean", "nautilus", "nemo", "pacific",
    "bathypelagic", "midnight zone", "gulper", "lanternfish", "tube worm",
    "seafloor", "seabed", "shipwreck", "brine pool", "comb jelly",
)


def _is_ocean_query(query: str) -> bool:
    q = query.lower()
    return any(kw in q for kw in OCEAN_KEYWORDS)


def _slug_hash(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:10]


def _provider_key(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value and name not in _MISSING_PROVIDER_KEYS:
        print(f"Media provider disabled: {name} is not configured")
        _MISSING_PROVIDER_KEYS.add(name)
    return value


def load_used_nasa_ids(registry_path: Path) -> set[str]:
    """Load previously used NASA asset IDs so different videos never reuse the same clip/photo."""
    return load_string_set(registry_path, registry_root(registry_path))


def save_used_nasa_ids(registry_path: Path, used_ids: set[str]) -> None:
    merge_string_set(registry_path, registry_root(registry_path), used_ids)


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


def create_abyss_fallback(out_path: Path, seed_text: str, width: int = 1920, height: int = 1080) -> Path:
    """Generate a deep-ocean abyssal gradient with soft marine snow if downloads fail."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed_text)
    img = Image.new("RGB", (width, height), (2, 10, 24))
    draw = ImageDraw.Draw(img)

    for y in range(height):
        ratio = y / max(1, height - 1)
        r = int(4 * (1 - ratio) + 1)
        g = int(24 * (1 - ratio) + 5)
        b = int(52 * (1 - ratio) + 14)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    for _ in range(280):
        x = rng.randint(0, width - 1)
        y = rng.randint(0, height - 1)
        brightness = rng.randint(80, 190)
        tint = (brightness // 2, int(brightness * 0.85), brightness)
        rad = 1 if rng.random() < 0.78 else 2
        draw.ellipse((x - rad, y - rad, x + rad, y + rad), fill=tint)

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


def _fetch_wikimedia_media(
    query: str,
    cache_dir: Path,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    session: requests.Session,
) -> tuple[Path, str] | None:
    """Search Wikimedia Commons for high-res Public Domain/CC bitmap images (great for Deep Sea/Ocean)."""
    search_queries = [query]
    words = [w for w in query.split() if len(w) > 2]
    if len(words) > 2:
        search_queries.append(" ".join(words[:2]))
    if _is_ocean_query(query):
        search_queries.append("deep sea ocean NOAA")

    for q in search_queries:
        try:
            resp = session.get(
                WIKIMEDIA_API_URL,
                params=dict[str, str | int | float]({
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": f"{q} filetype:bitmap",
                    "gsrnamespace": 6,
                    "gsrlimit": 20,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata",
                    "iiurlwidth": 1920,
                    "format": "json",
                }),
                timeout=20,
            )
            if resp.status_code != 200:
                print(f"Wikimedia search failed ({resp.status_code}) for {q!r}")
                continue
            pages = resp.json().get("query", {}).get("pages", {})
            if not pages:
                continue
            for page_id, page in pages.items():
                wiki_id = f"wiki_{page_id}"
                if wiki_id in used_ids:
                    continue
                infos = page.get("imageinfo", [])
                if not infos:
                    continue
                info = infos[0]
                metadata = info.get("extmetadata") or {}
                license_name = (metadata.get("LicenseShortName") or {}).get("value", "")
                if not isinstance(license_name, str) or license_name.casefold() not in {"public domain", "cc0"}:
                    continue
                mime = info.get("mime", "")
                if mime not in ("image/jpeg", "image/png"):
                    continue
                w = info.get("width", 0)
                h = info.get("height", 0)
                if w < 900 or h < 500 or (w < h * 0.85):
                    continue
                url = info.get("thumburl") or info.get("url")
                if not url:
                    continue
                ext = ".png" if mime == "image/png" else ".jpg"
                out_file = cache_dir / f"wiki_{page_id}{ext}"
                result = _download_and_register(
                    session, url, out_file, wiki_id, "image", used_ids, registry_path, record_usage
                )
                if result is not None:
                    _NASA_SELECTED_METADATA[out_file.name] = {
                        "provider": "Wikimedia Commons", "title": page.get("title", ""), "source_id": wiki_id,
                        "source_url": info.get("descriptionurl"), "license": license_name,
                        "video_credit": "Wikimedia Commons",
                    }
                    return result
        except Exception as exc:
            print(f"Wikimedia request failed for {q!r}: {type(exc).__name__}")
            continue
    return None


_COMMONS_VIDEO_SEARCH: dict[tuple[str, int], dict] = {}
_COMMONS_VIDEO_RETRY_AT = 0.0


def _fetch_wikimedia_video(
    query: str,
    media_type: str,
    cache_dir: Path,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    session: requests.Session,
    *,
    require_video: bool = True,
    min_duration: float = 0.0,
) -> tuple[Path, str] | None:
    """Look for original video files marked public domain or CC0 on Commons."""
    global _COMMONS_VIDEO_RETRY_AT
    if media_type != "video":
        return None
    offset = 0
    try:
        for _ in range(4):
            key = (query, offset)
            if key not in _COMMONS_VIDEO_SEARCH:
                if monotonic() < _COMMONS_VIDEO_RETRY_AT:
                    return None
                response = session.get(
                    WIKIMEDIA_API_URL,
                    params=dict[str, str | int | float]({"action": "query", "generator": "search", "gsrsearch": f"{query} filetype:video",
                            "gsrnamespace": 6, "gsrlimit": 40, "gsroffset": offset, "prop": "imageinfo",
                            "iiprop": "url|size|mime|extmetadata", "iiextmetadatafilter": "LicenseShortName",
                            "format": "json"}),
                    headers={"User-Agent": "DriftBeyondDocs/1.0 (https://github.com/Vietanhhhhhh2003/drift-beyond-auto)"},
                    timeout=20,
                )
                response.raise_for_status()
                payload = response.json()
                if error := payload.get("error"):
                    if error.get("code") in {"cirrussearch-too-busy-error", "maxlag", "ratelimited"}:
                        _COMMONS_VIDEO_RETRY_AT = monotonic() + 90
                    print(f"Commons video search error {error.get('code')} for {query!r}")
                    return None
                _COMMONS_VIDEO_SEARCH[key] = payload
            payload = _COMMONS_VIDEO_SEARCH[key]
            pages = sorted(payload.get("query", {}).get("pages", {}).values(), key=lambda page: page.get("index", 0))
            for page in pages:
                wiki_id = f"wiki_{page['pageid']}"
                records = page.get("imageinfo")
                if not isinstance(records, list) or not records or not isinstance(records[0], dict):
                    continue
                info = records[0]
                # Commons may serialize empty metadata as [] instead of an object.
                metadata = info.get("extmetadata")
                if not isinstance(metadata, dict):
                    continue
                license_field = metadata.get("LicenseShortName")
                if not isinstance(license_field, dict):
                    continue
                license_name = license_field.get("value")
                if not isinstance(license_name, str):
                    continue
                extension = {"video/webm": ".webm", "video/ogg": ".ogv", "application/ogg": ".ogv",
                             "video/mp4": ".mp4"}.get(info.get("mime", ""))
                if (wiki_id in used_ids or license_name.lower() not in {"public domain", "cc0"}
                        or not extension or not info.get("url") or not info.get("descriptionurl")
                        or info.get("width", 0) < max(720, info.get("height", 0))
                        or not 15_000 < info.get("size", 0) <= 96 * 1024**2
                        or not info.get("duration") or info["duration"] + 1 / 30 < min_duration):
                    continue
                out_file = cache_dir / f"{wiki_id}{extension}"
                result = _download_and_register(session, info["url"], out_file, wiki_id, "video",
                                                used_ids, registry_path, record_usage)
                if result is not None:
                    _NASA_SELECTED_METADATA[out_file.name] = {
                        "provider": "Wikimedia Commons", "title": page.get("title", "").removeprefix("File:"),
                        "source_url": info["descriptionurl"], "license": license_name,
                    }
                    return result
            next_offset = payload.get("continue", {}).get("gsroffset")
            if next_offset is None:
                break
            offset = next_offset
    except (requests.RequestException, ValueError) as exc:
        print(f"Commons video request failed for {query!r}: {type(exc).__name__}")
    return None


def _fetch_nasa_only(
    query: str,
    media_type: str,
    cache_dir: Path,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    session: requests.Session,
    *, require_video: bool = False,
) -> tuple[Path, str] | None:
    search_order = ["video"] if require_video else ([media_type] if media_type == "image" else ["video", "image"])

    for current_type in search_order:
        for page in range(1, 11):
            try:
                key = (query, current_type, page)
                if key not in _NASA_SEARCH_CACHE:
                    resp = session.get(
                        NASA_SEARCH_URL,
                        params=dict[str, str | int | float]({"q": query, "media_type": current_type, "page": page}),
                        timeout=20,
                    )
                    if resp.status_code != 200:
                        print(f"NASA {current_type} search failed ({resp.status_code}) for {query!r}")
                        break
                    _NASA_SEARCH_CACHE[key] = resp.json().get("collection", {}).get("items", [])
                items = _NASA_SEARCH_CACHE[key]
                if not items:
                    break
                for item in items:
                    data_list = item.get("data", [])
                    if not data_list:
                        continue
                    nasa_id = data_list[0].get("nasa_id")
                    if not nasa_id or nasa_id in used_ids:
                        continue
                    if is_earth_moon_query(query) and not is_lunar_documentary_asset(data_list[0]):
                        continue
                    url = _pick_asset_url(nasa_id, current_type, session)
                    if not url:
                        continue

                    out_ext = ".mp4" if current_type == "video" else ".jpg"
                    out_file = cache_dir / f"nasa_{_slug_hash(nasa_id)}{out_ext}"
                    result = _download_and_register(
                        session, url, out_file, nasa_id, current_type, used_ids, registry_path,
                        record_usage, min_bytes=10_000,
                    )
                    if result is not None:
                        info = data_list[0]
                        _NASA_SELECTED_METADATA[out_file.name] = {
                            **info, "provider": "NASA Image and Video Library", "source_id": nasa_id,
                            "source_url": f"https://images.nasa.gov/details/{quote(nasa_id, safe='')}",
                            "license": "NASA media usage guidelines",
                            "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
                            "video_credit": info.get("photographer") or info.get("center") or "NASA",
                        }
                        return result
            except Exception as exc:
                print(f"NASA {current_type} request failed for {query!r}: {type(exc).__name__}")
                continue
    return None


def _download_and_register(
    session: requests.Session,
    url: str,
    out_file: Path,
    asset_id: str,
    resolved_type: str,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    min_bytes: int = 15_000,
    max_bytes: int | None = None,
) -> tuple[Path, str] | None:
    if asset_id in used_ids or f"file:{out_file.name}" in used_ids:
        return None
    if not (out_file.is_file() and out_file.stat().st_size > min_bytes):
        temporary = out_file.with_suffix(out_file.suffix + ".part")
        try:
            with session.get(url, stream=True, timeout=60) as dl:
                if dl.status_code != 200:
                    return None
                if max_bytes is not None:
                    content_length = dl.headers.get("Content-Length", "")
                    if content_length.isdecimal() and int(content_length) > max_bytes:
                        return None
                with temporary.open("wb") as f:
                    downloaded = 0
                    for chunk in dl.iter_content(chunk_size=65536):
                        if chunk:
                            downloaded += len(chunk)
                            if max_bytes is not None and downloaded > max_bytes:
                                return None
                            f.write(chunk)
            if temporary.stat().st_size > min_bytes:
                temporary.replace(out_file)
        except requests.RequestException as exc:
            print(f"Media download failed for {asset_id}: {type(exc).__name__}")
            return None
        finally:
            temporary.unlink(missing_ok=True)
    if out_file.is_file() and out_file.stat().st_size > min_bytes:
        used_ids.add(asset_id)
        if record_usage:
            save_used_nasa_ids(registry_path, used_ids)
        return out_file, resolved_type
    return None


_NASA_SCIENCE_SEARCH: dict[tuple[str, int], list[dict]] = {}
_NOAA_VIDEO_SEARCH: dict[tuple[str, int], list[dict]] = {}


def _fetch_nasa_science_video(
    query: str, media_type: str, cache_dir: Path, used_ids: set[str], registry_path: Path,
    record_usage: bool, session: requests.Session, *, require_video: bool = True, min_duration: float = 0.0,
) -> tuple[Path, str] | None:
    if media_type != "video":
        return None
    for page in range(1, 5):
        key = (query, page)
        if key not in _NASA_SCIENCE_SEARCH:
            try:
                response = session.get(NASA_SCIENCE_MEDIA_URL, params=dict[str, str | int | float]({
                    "search": query, "media_type": "video", "per_page": 60, "page": page,
                    "_fields": "title,description,caption,media_details,source_url,link",
                }), timeout=15)
                if response.status_code == 400 and page > 1:
                    break
                response.raise_for_status()
                _NASA_SCIENCE_SEARCH[key] = response.json()
            except (requests.RequestException, ValueError) as exc:
                print(f"NASA Science search failed for {query!r}: {type(exc).__name__}")
                return None
        items = _NASA_SCIENCE_SEARCH[key]
        for item in items:
            url = urlsplit(item.get("source_url", ""))
            # Restrict to NASA visualization productions and Photojournal clips.
            asset = re.fullmatch(r"/content/dam/science/(?:cds/svs/a00\d{4}/.+|psd/photojournal/pia/.+)", url.path)
            extension = Path(url.path).suffix.lower()
            details = item.get("media_details") or {}
            width, height = details.get("width") or 0, details.get("height") or 0
            if (url.scheme != "https" or url.hostname != "assets.science.nasa.gov" or not asset
                    or extension not in {".mp4", ".webm", ".mov"} or width < max(720, height)
                    or not 15_000 < (details.get("filesize") or 0) <= 96 * 1024**2
                    or details.get("cc-file") or details.get("credits")):
                continue
            duration = details.get("length_formatted", "")
            if re.fullmatch(r"(?:\d+:)?\d+:\d+", duration or ""):
                seconds = sum(int(value) * 60**index for index, value in enumerate(reversed(duration.split(":"))))
                if seconds + 1 / 30 < min_duration:
                    continue
            title = unescape(item.get("title", {}).get("rendered", ""))
            description = item.get("description", {}).get("rendered", "")
            caption = item.get("caption", {}).get("rendered", "")
            if re.search(r"copyright|music|all rights reserved|third.party", f"{title} {description} {caption}", re.I):
                continue
            if is_earth_moon_query(query) and not is_lunar_documentary_asset({"title": title, "description": description}):
                continue
            # Photojournal publishes multiple encodes of the same entry.
            production_path = url.path.rsplit("/", 1)[0] if "/photojournal/" in url.path else url.path.rsplit(".", 1)[0]
            asset_id = f"nasa_science_{_slug_hash(production_path)}"
            path = cache_dir / f"nasa_science_{_slug_hash(url.path)}{extension}"
            result = _download_and_register(session, url.geturl(), path, asset_id, "video",
                                            used_ids, registry_path, record_usage)
            if result is not None:
                _NASA_SELECTED_METADATA[path.name] = {
                    "provider": "NASA Science", "title": title or Path(url.path).stem,
                    "source_url": item.get("link") or url.geturl(), "license": "Public domain",
                    "video_credit": "NASA SCIENCE",
                }
                return result
        if len(items) < 60:
            break
    return None


def noaa_video_segments(query: str, session: requests.Session, min_duration: float = 0.0) -> Iterator[dict]:
    for offset in range(0, 300, 100):
        key = (query, offset)
        if key not in _NOAA_VIDEO_SEARCH:
            try:
                response = session.post(NOAA_VIDEO_SEARCH_URL, json={
                    "queries": [{"type": "queryText", "value": f"Segment AND ({query})"}],
                    "filters": [{"type": "facet", "name": "projects", "values": ["NOAAOceanExploration"]}],
                    "page": {"max": 100, "offset": offset}, "facets": False, "summary": False,
                }, timeout=15)
                response.raise_for_status()
                _NOAA_VIDEO_SEARCH[key] = response.json().get("data", [])
            except (requests.RequestException, ValueError) as exc:
                print(f"NOAA Ocean Exploration search failed for {query!r}: {type(exc).__name__}")
                return
        items = _NOAA_VIDEO_SEARCH[key]
        for item in items:
            data = item.get("attributes") or {}
            title = data.get("title") or ""
            duration = re.search(r" for (\d+) seconds\b", title)
            if (not title.startswith("Video segment from") or "NOAAOceanExploration" not in data.get("gcmdProjects", [])
                    or not duration or not min_duration - 1 / 30 <= int(duration[1]) <= 480):
                continue
            for link in data.get("links", []):
                url = urlsplit(link.get("linkUrl", ""))
                if (url.scheme != "https" or url.hostname not in {"data.nodc.noaa.gov", "www.ncei.noaa.gov"}
                        or not url.path.lower().endswith(".mp4")):
                    continue
                asset_id = f"noaa_{_slug_hash(url.path)}"
                yield {
                    "source_id": asset_id, "download_url": url.geturl(), "duration": int(duration[1]),
                    "provider": "NOAA Ocean Exploration", "title": title,
                    "source_url": f"https://data.noaa.gov/onestop/collections/details/{data['internalParentIdentifier']}"
                    if data.get("internalParentIdentifier") else url.geturl(),
                    "license": "Public domain", "license_url": "https://oceanexplorer.noaa.gov/faqs/",
                    "video_credit": "NOAA OCEAN EXPLORATION",
                }
        if len(items) < 100:
            break


def _fetch_noaa_video(
    query: str, media_type: str, cache_dir: Path, used_ids: set[str], registry_path: Path,
    record_usage: bool, session: requests.Session, *, require_video: bool = True, min_duration: float = 0.0,
) -> tuple[Path, str] | None:
    if media_type != "video":
        return None
    return _download_noaa_candidates(noaa_video_segments(query, session, min_duration), session, cache_dir,
                                     used_ids, registry_path, record_usage)


def _download_noaa_candidates(
    clips: Iterator[dict], session: requests.Session, cache_dir: Path, used_ids: set[str],
    registry_path: Path, record_usage: bool,
) -> tuple[Path, str] | None:
    for clip in clips:
        asset_id = clip["source_id"]
        url = urlsplit(clip["download_url"])
        if (url.scheme != "https" or url.hostname not in {"data.nodc.noaa.gov", "www.ncei.noaa.gov"}
                or not url.path.lower().endswith(".mp4") or asset_id != f"noaa_{_slug_hash(url.path)}"):
            continue
        path = cache_dir / f"{asset_id}.mp4"
        result = _download_and_register(session, clip["download_url"], path, asset_id, "video",
                                        used_ids, registry_path, record_usage, max_bytes=256 * 1024**2)
        if result is not None:
            _NASA_SELECTED_METADATA[path.name] = clip
            return result
    return None


def _fetch_additional_archive_video(
    query: str, media_type: str, cache_dir: Path, used_ids: set[str], registry_path: Path,
    record_usage: bool, session: requests.Session, *, require_video: bool = True, min_duration: float = 0.0,
) -> tuple[Path, str] | None:
    if media_type != "video":
        return None
    for clip in archive_videos(session, query, min_duration):
        asset_id = f"archive_{_slug_hash(f'{clip.provider}:{clip.asset_key}')}"
        path = cache_dir / f"{asset_id}{clip.suffix}"
        result = _download_and_register(session, clip.download_url, path, asset_id, "video", used_ids,
                                         registry_path, record_usage, max_bytes=96 * 1024**2)
        if result is not None:
            credit = clip.credit if clip.license != "CC BY 4.0" else f"{clip.credit} / CC BY 4.0 / Excerpt"
            if clip.playback_rate != 1:
                credit = f"{credit} / Archive playback at {clip.playback_rate:g}x"
            _NASA_SELECTED_METADATA[path.name] = {
                "provider": clip.provider, "title": clip.title, "source_url": clip.source_url,
                "license": clip.license, "video_credit": credit, "playback_rate": clip.playback_rate,
            }
            return result
    return None


def _fetch_openverse_media(
    query: str,
    cache_dir: Path,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    session: requests.Session,
) -> tuple[Path, str] | None:
    """Search Openverse (Flickr CC, Smithsonian, NASA, StockSnap, Rawpixel) without API key."""
    words = [w for w in query.split() if len(w) > 2]
    search_queries = [query]
    if len(words) > 2:
        search_queries.append(" ".join(words[:3]))

    for q in search_queries:
        try:
            resp = session.get(
                OPENVERSE_API_URL,
                params=dict[str, str | int | float]({
                    "q": q,
                    "license_type": "commercial",
                    "aspect_ratio": "wide",
                    "page_size": 20,
                }),
                timeout=20,
            )
            if resp.status_code != 200:
                print(f"Openverse search failed ({resp.status_code}) for {q!r}")
                continue
            for item in resp.json().get("results", []):
                ov_raw_id = str(item.get("id", ""))
                if not ov_raw_id:
                    continue
                ov_id = f"ov_{_slug_hash(ov_raw_id)}"
                if ov_id in used_ids:
                    continue
                w = item.get("width") or 0
                h = item.get("height") or 0
                if w < 900 or h < 480:
                    continue
                url = item.get("url")
                if not url:
                    continue
                ext = ".png" if url.lower().endswith(".png") else ".jpg"
                out_file = cache_dir / f"{ov_id}{ext}"
                res = _download_and_register(
                    session, url, out_file, ov_id, "image", used_ids, registry_path, record_usage
                )
                if res is not None:
                    creator = item.get("creator")
                    _NASA_SELECTED_METADATA[out_file.name] = {
                        "provider": item.get("source") or "Openverse", "title": item.get("title"),
                        "source_id": ov_raw_id, "source_url": item.get("foreign_landing_url"),
                        "license": " ".join(filter(None, (item.get("license"), item.get("license_version")))).upper(),
                        "license_url": item.get("license_url"), "video_credit": creator or "Openverse",
                    }
                    return res
        except Exception as exc:
            print(f"Openverse request failed for {q!r}: {type(exc).__name__}")
            continue
    return None


_PEXELS_SEARCH_CACHE: dict[tuple, dict] = {}


def _fetch_pexels_media(
    query: str,
    media_type: str,
    cache_dir: Path,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    session: requests.Session,
    *, require_video: bool = False, min_duration: float = 0.0,
) -> tuple[Path, str] | None:
    """Optional Pexels API source (videos & photos) when PEXELS_API_KEY is set."""
    api_key = _provider_key("PEXELS_API_KEY")
    if not api_key:
        return None
    headers = {"Authorization": api_key, "User-Agent": "yt-space-auto/1.0"}
    try:
        if media_type == "video":
            for page in range(1, 11):
                cache_key: tuple[str, int] | tuple[str, str, int] = (query, page)
                if cache_key not in _PEXELS_SEARCH_CACHE:
                    resp = session.get(
                        "https://api.pexels.com/videos/search",
                        params=dict[str, str | int | float]({"query": query, "orientation": "landscape", "per_page": 80, "page": page}),
                        headers=headers,
                        timeout=20,
                    )
                    if resp.status_code != 200:
                        print(f"Pexels video search failed ({resp.status_code}) for {query!r}, page {page}")
                        break
                    _PEXELS_SEARCH_CACHE[cache_key] = resp.json()
                payload = _PEXELS_SEARCH_CACHE[cache_key]
                for vid in payload.get("videos", []):
                    if float(vid.get("duration") or 0) + 1 / 30 < min_duration:
                        continue
                    pid = f"pexels_v_{vid.get('id')}"
                    if pid in used_ids:
                        continue
                    files = [
                        f for f in vid.get("video_files", [])
                        if f.get("width", 0) >= 1280 and f.get("file_type") == "video/mp4"
                    ]
                    files.sort(key=lambda x: x.get("width", 0))
                    if not files:
                        continue
                    out_file = cache_dir / f"{pid}.mp4"
                    res = _download_and_register(
                        session, files[0]["link"], out_file, pid, "video", used_ids, registry_path, record_usage
                    )
                    if res is not None:
                        _NASA_SELECTED_METADATA[out_file.name] = _stock_source(vid, "Pexels")
                        return res
                if not payload.get("next_page"):
                    break
        if require_video:
            return None
        for page in range(1, 11):
            cache_key = ("image", query, page)
            if cache_key not in _PEXELS_SEARCH_CACHE:
                resp = session.get(
                    "https://api.pexels.com/v1/search",
                    params=dict[str, str | int | float]({"query": query, "orientation": "landscape", "per_page": 80, "page": page}),
                    headers=headers,
                    timeout=20,
                )
                if resp.status_code != 200:
                    print(f"Pexels image search failed ({resp.status_code}) for {query!r}, page {page}")
                    break
                _PEXELS_SEARCH_CACHE[cache_key] = resp.json()
            payload = _PEXELS_SEARCH_CACHE[cache_key]
            for photo in payload.get("photos", []):
                pid = f"pexels_i_{photo.get('id')}"
                if pid in used_ids:
                    continue
                url = photo.get("src", {}).get("large2x") or photo.get("src", {}).get("original")
                if not url:
                    continue
                out_file = cache_dir / f"{pid}.jpg"
                res = _download_and_register(
                    session, url, out_file, pid, "image", used_ids, registry_path, record_usage
                )
                if res is not None:
                    _NASA_SELECTED_METADATA[out_file.name] = _stock_source(photo, "Pexels")
                    return res
            if not payload.get("next_page"):
                break
    except Exception as exc:
        print(f"Pexels {media_type} request failed for {query!r}: {type(exc).__name__}")
    return None


def _fetch_pixabay_media(
    query: str,
    media_type: str,
    cache_dir: Path,
    used_ids: set[str],
    registry_path: Path,
    record_usage: bool,
    session: requests.Session,
    *, require_video: bool = False, min_duration: float = 0.0,
) -> tuple[Path, str] | None:
    """Optional Pixabay API source (videos & photos) when PIXABAY_API_KEY is set."""
    api_key = _provider_key("PIXABAY_API_KEY")
    if not api_key:
        return None
    try:
        if media_type == "video":
            resp = session.get(
                "https://pixabay.com/api/videos/",
                params=dict[str, str | int | float]({"key": api_key, "q": query, "per_page": 15}),
                timeout=20,
            )
            if resp.status_code != 200:
                print(f"Pixabay video search failed ({resp.status_code}) for {query!r}")
            if resp.status_code == 200:
                for hit in resp.json().get("hits", []):
                    if float(hit.get("duration") or 0) + 1 / 30 < min_duration:
                        continue
                    pid = f"pixabay_v_{hit.get('id')}"
                    if pid in used_ids:
                        continue
                    vids = hit.get("videos", {})
                    url = (vids.get("large") or vids.get("medium") or {}).get("url")
                    if not url:
                        continue
                    out_file = cache_dir / f"{pid}.mp4"
                    res = _download_and_register(
                        session, url, out_file, pid, "video", used_ids, registry_path, record_usage
                    )
                    if res is not None:
                        _NASA_SELECTED_METADATA[out_file.name] = _stock_source(hit, "Pixabay")
                        return res
        if require_video:
            return None
        resp = session.get(
            "https://pixabay.com/api/",
            params=dict[str, str | int | float]({"key": api_key, "q": query, "image_type": "photo", "orientation": "horizontal", "per_page": 15}),
            timeout=20,
        )
        if resp.status_code != 200:
            print(f"Pixabay image search failed ({resp.status_code}) for {query!r}")
        if resp.status_code == 200:
            for hit in resp.json().get("hits", []):
                pid = f"pixabay_i_{hit.get('id')}"
                if pid in used_ids:
                    continue
                url = hit.get("largeImageURL")
                if not url:
                    continue
                out_file = cache_dir / f"{pid}.jpg"
                res = _download_and_register(
                    session, url, out_file, pid, "image", used_ids, registry_path, record_usage
                )
                if res is not None:
                    _NASA_SELECTED_METADATA[out_file.name] = _stock_source(hit, "Pixabay")
                    return res
    except Exception as exc:
        print(f"Pixabay {media_type} request failed for {query!r}: {type(exc).__name__}")
    return None


def _fetch_media_candidate(
    query: str,
    media_type: str,
    cache_dir: Path,
    used_ids: set[str] | None = None,
    record_usage: bool = True,
    nasa_only: bool = False,
    require_video: bool = False,
    min_duration: float = 0.0,
    prefer_archive: bool = False,
    planned_sources: tuple[dict, ...] = (),
) -> tuple[Path, str]:
    """
    Download a Public Domain / CC video or image matching `query`, skipping any asset ID in `used_ids`.
    Combines NASA, NOAA, Wikimedia Commons, Openverse and optional Pexels/Pixabay keys.
    Returns (local_path, resolved_media_type) where resolved_media_type is 'video' or 'image'.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    registry_path = cache_dir / "used_nasa_ids.json"
    if used_ids is None:
        used_ids = load_used_nasa_ids(registry_path)

    session = requests.Session()
    session.headers.update({"User-Agent": "yt-space-auto/1.0"})

    def attempt(provider: Callable[..., tuple[Path, str] | None], *args: Any, **kwargs: Any) -> tuple[Path, str] | None:
        result = provider(*args, **kwargs)
        if result is None:
            name = getattr(provider, '__name__', 'provider').removeprefix('_fetch_').removesuffix('_media').removesuffix('_only')
            print(f"Media search: {name}, {media_type}, {query!r}: no usable unused candidate")
        return result

    if require_video:
        if planned_sources:
            clips = (entry for entry in planned_sources if entry["duration"] + 1 / 30 >= min_duration)
            planned_result = _download_noaa_candidates(clips, session, cache_dir, used_ids, registry_path, record_usage)
            if planned_result is not None:
                return planned_result
        video_providers = [_fetch_nasa_only, _fetch_nasa_science_video] if nasa_only else (
            [_fetch_pexels_media, _fetch_pixabay_media, _fetch_nasa_only, _fetch_nasa_science_video,
             _fetch_wikimedia_video, _fetch_noaa_video, _fetch_additional_archive_video]
            if _is_ocean_query(query) else [_fetch_nasa_only, _fetch_pexels_media, _fetch_pixabay_media,
                                            _fetch_nasa_science_video, _fetch_wikimedia_video,
                                            _fetch_additional_archive_video]
        )
        if prefer_archive and not nasa_only:
            video_providers = [_fetch_noaa_video, _fetch_additional_archive_video, _fetch_nasa_science_video,
                               _fetch_wikimedia_video, _fetch_pexels_media, _fetch_pixabay_media]
        for provider in video_providers:
            result = attempt(provider, query, "video", cache_dir, used_ids, registry_path,
                              record_usage, session, require_video=True,
                              **({"min_duration": min_duration} if provider is not _fetch_nasa_only else {}))
            if result is not None and result[1] == "video":
                return result
        raise RuntimeError(f"No unused video footage for {query!r}; photo substitution is disabled")
    if nasa_only:
        result = attempt(_fetch_nasa_only, query, media_type, cache_dir, used_ids, registry_path, record_usage, session)
        if result is None:
            raise RuntimeError(f"No unused NASA media for {query!r}")
        return result

    if _is_ocean_query(query) or prefer_archive:
        providers = [
            partial(attempt, _fetch_pexels_media, query, media_type, cache_dir, used_ids, registry_path, record_usage, session),
            partial(attempt, _fetch_pixabay_media, query, media_type, cache_dir, used_ids, registry_path, record_usage, session),
            partial(attempt, _fetch_wikimedia_media, query, cache_dir, used_ids, registry_path, record_usage, session),
            partial(attempt, _fetch_openverse_media, query, cache_dir, used_ids, registry_path, record_usage, session),
            partial(attempt, _fetch_nasa_only, query, media_type, cache_dir, used_ids, registry_path, record_usage, session),
        ]
        for fetch_fn in providers:
            res = fetch_fn()
            if res is not None:
                return res
        fallback = cache_dir / f"{_slug_hash(f'{query}:{len(used_ids)}')}_abyss_fallback.png"
        return create_abyss_fallback(fallback, f"{query}:{len(used_ids)}"), "image"

    providers = [
        partial(attempt, _fetch_nasa_only, query, media_type, cache_dir, used_ids, registry_path, record_usage, session),
        partial(attempt, _fetch_pexels_media, query, media_type, cache_dir, used_ids, registry_path, record_usage, session),
        partial(attempt, _fetch_pixabay_media, query, media_type, cache_dir, used_ids, registry_path, record_usage, session),
        partial(attempt, _fetch_openverse_media, query, cache_dir, used_ids, registry_path, record_usage, session),
        partial(attempt, _fetch_wikimedia_media, query, cache_dir, used_ids, registry_path, record_usage, session),
    ]
    for fetch_fn in providers:
        res = fetch_fn()
        if res is not None:
            return res

    fallback = cache_dir / f"{_slug_hash(f'{query}:{len(used_ids)}')}_fallback.png"
    return create_starfield_fallback(fallback, f"{query}:{len(used_ids)}"), "image"


def _media_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def image_signature(path: Path) -> str | None:
    """A 256-bit difference hash for detecting resized copies of an image."""
    try:
        with Image.open(path) as source:
            pixels = list(source.convert("L").resize((17, 16), Image.Resampling.LANCZOS).getdata())
        value = 0
        for row in range(16):
            for column in range(16):
                value = (value << 1) | (pixels[row * 17 + column] > pixels[row * 17 + column + 1])
        return f"dhash:{value:064x}"
    except (OSError, ValueError):
        return None


def similar_image(signature: str, exclusions: set[str]) -> bool:
    value = int(signature.split(":", 1)[1], 16)
    return any((value ^ int(old.split(":", 1)[1], 16)).bit_count() <= 8
               for old in exclusions if old.startswith("dhash:"))


def fetch_nasa_media(query, media_type, cache_dir, used_ids=None, record_usage=True, *, strict=False, nasa_only=False,
                     require_video=False, min_duration=0.0, require_source=False, planned_sources=()):
    """Reserve globally unique sources by provider ID, file name and content hash.

    Strict documentary renders stop when real sources are exhausted. They never
    substitute generated starfields or silently reuse an old source.
    """
    with _MEDIA_LOCK:
        registry = cache_dir / "used_nasa_ids.json"
        excluded = load_used_nasa_ids(registry)
        if used_ids is not None:
            excluded.update(used_ids)
        for _ in range(40):
            before_candidate = excluded.copy()
            archive_options: dict[str, Any] = {"prefer_archive": True} if require_source else {}
            if require_video:
                if planned_sources:
                    archive_options["planned_sources"] = planned_sources
                path, kind = _fetch_media_candidate(query, "video", cache_dir, excluded, False,
                                                   nasa_only=nasa_only, require_video=True, min_duration=min_duration,
                                                   **archive_options)
                if kind != "video":
                    raise RuntimeError(f"Video footage required for {query!r}")
            elif nasa_only:
                path, kind = _fetch_media_candidate(query, media_type, cache_dir, excluded, False, nasa_only=True)
            else:
                path, kind = _fetch_media_candidate(query, media_type, cache_dir, excluded, False,
                                                   **archive_options)
            if require_source:
                source = selected_media_source(path)
                if (not all(source.get(key) for key in ("source_url", "license", "video_credit"))
                        or source["license"] not in {"Public domain", "CC0", "CC BY 4.0", "CC BY 3.0",
                                                     "CC0 1.0", "PDM 1.0", "Pexels Content License",
                                                     "Pixabay Content License"}):
                    excluded.add("file:" + path.name)
                    continue
            if kind == "video" and min_duration > 0:
                import imageio_ffmpeg
                from drift_beyond.infrastructure.ffmpeg import get_media_duration
                try:
                    source_duration = get_media_duration(imageio_ffmpeg.get_ffmpeg_exe(), path)
                except RuntimeError:
                    excluded.add("file:" + path.name)
                    continue
                playback_rate = _NASA_SELECTED_METADATA.get(path.name, {}).get("playback_rate", 1.0)
                if source_duration / playback_rate + 1 / 30 < min_duration:
                    excluded.add("file:" + path.name)
                    continue
            if "fallback" in path.name:
                if strict:
                    raise RuntimeError(f"No unused real documentary media available for {query!r}")
                digest = _media_digest(path)
                if digest in excluded:
                    excluded.add("fallback:" + path.name)
                    continue
            else:
                digest = _media_digest(path)
                if digest in excluded:
                    excluded.add("file:" + path.name)
                    continue
            signature = image_signature(path) if kind == "image" else None
            if signature and similar_image(signature, excluded):
                excluded.add("file:" + path.name)
                continue
            selected = (excluded - before_candidate) | {digest, "file:" + path.name}
            if signature:
                selected.add(signature)
            if used_ids is not None:
                used_ids.update(selected)
            if record_usage:
                save_used_nasa_ids(registry, selected)
            return path, kind
        raise RuntimeError(f"Media providers returned duplicate content for {query!r}")
