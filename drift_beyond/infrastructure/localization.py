"""Translate YouTube Title, Description, and SRT Captions into DE, FR, ES, PT using free Google Translate."""

from __future__ import annotations


import re
import tempfile
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from googleapiclient.http import MediaFileUpload

TARGET_LANGUAGES = {
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "pt": "Portuguese",
}


def _request_translation(text: str, lang: str) -> str:
    if not text.strip() or lang == "en" or len(text) > 5000:
        return text
    with requests.get("https://translate.google.com/m", params={"sl": "en", "tl": lang, "q": text},
                      timeout=15) as response:
        response.raise_for_status()
        result = BeautifulSoup(response.text, "html.parser").select_one("div.result-container, div.t0")
    return result.get_text(strip=True) if result else text


def _translate_text(text: str, lang: str) -> str:
    if not text.strip():
        return text

    def _call(chunk: str) -> str:
        for attempt in range(3):
            try:
                time.sleep(1.2)
                return _request_translation(chunk, lang) or chunk
            except Exception:
                time.sleep(3 * (attempt + 1))
        return chunk

    if len(text) <= 4500:
        return _call(text)
    parts: list[str] = []
    cur = ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > 4200:
            parts.append(_call(cur))
            cur = line
        else:
            cur += line
    if cur:
        parts.append(_call(cur))
    return "".join(parts)


def translate_srt(srt_text: str, lang: str) -> str:
    """Translate SRT subtitle text while preserving exact timestamps and cue numbers."""
    blocks = [b.strip() for b in re.split(r"\r?\n\r?\n", srt_text.strip()) if b.strip()]
    parsed: list[tuple[str, str, str]] = []
    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        parsed.append((lines[0], lines[1], " ".join(ln.strip() for ln in lines[2:])))

    if not parsed:
        return srt_text

    # Batch translate joined by unique separator for speed
    sep = "\n|||\n"
    translated_lines: list[str] = []
    batch: list[str] = []
    batch_len = 0

    def flush_batch() -> None:
        if not batch:
            return
        joined = sep.join(batch)
        try:
            res = _request_translation(joined, lang) or joined
            split_res = [x.strip() for x in res.split("|||")]
            if len(split_res) == len(batch):
                translated_lines.extend(split_res)
                return
        except Exception:
            pass
        # Fallback item by item
        for item in batch:
            try:
                translated_lines.append(_request_translation(item, lang) or item)
            except Exception:
                translated_lines.append(item)

    for _, _, body in parsed:
        if batch_len + len(body) + len(sep) > 3800:
            flush_batch()
            batch = []
            batch_len = 0
        batch.append(body)
        batch_len += len(body) + len(sep)
    flush_batch()

    out_blocks: list[str] = []
    for (idx_str, ts_str, _), tr_body in zip(parsed, translated_lines):
        out_blocks.append(f"{idx_str}\n{ts_str}\n{tr_body}")
    return "\n\n".join(out_blocks) + "\n"


def localize_youtube_video(
    youtube,
    video_id: str,
    title: str,
    description: str,
    srt_path: Path | None = None,
    languages: dict[str, str] | None = None,
) -> None:
    """Add DE, FR, ES, PT localized title/description and SRT captions to a YouTube video."""
    langs = languages or TARGET_LANGUAGES

    # Keep localized description concise (summary + chapters, before full English transcript)
    short_desc = description.split("SCRIPT / TRANSCRIPT:")[0].strip()
    if not short_desc:
        short_desc = description[:1200]

    localizations: dict[str, dict[str, str]] = {}
    for code in langs:
        try:
            tr_title = _translate_text(title, code)[:100]
            tr_desc = _translate_text(short_desc, code)[:4800]
            localizations[code] = {"title": tr_title, "description": tr_desc}
        except Exception as exc:
            print(f"Localization text skipped for {code}: {exc}")

    if localizations:
        try:
            vid_res = youtube.videos().list(id=video_id, part="snippet,localizations").execute()["items"][0]
            snippet = vid_res["snippet"]
            snippet.setdefault("defaultLanguage", "en-US")
            existing_loc = vid_res.get("localizations", {})
            existing_loc.update(localizations)
            youtube.videos().update(
                part="snippet,localizations",
                body={"id": video_id, "snippet": snippet, "localizations": existing_loc},
            ).execute()
            print(f"Localized title/description on {video_id} -> {list(localizations.keys())}")
        except Exception as exc:
            print(f"Localization metadata update skipped: {exc}")

    if srt_path and srt_path.is_file():
        srt_text = srt_path.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            for code, label in langs.items():
                try:
                    tr_srt = translate_srt(srt_text, code)
                    tmp_srt = Path(tmp) / f"{video_id}_{code}.srt"
                    tmp_srt.write_text(tr_srt, encoding="utf-8")
                    youtube.captions().insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "videoId": video_id,
                                "language": code,
                                "name": label,
                                "isDraft": False,
                            }
                        },
                        media_body=MediaFileUpload(str(tmp_srt), mimetype="application/x-subrip"),
                    ).execute()
                    print(f"Uploaded {label} ({code}) captions on {video_id}")
                except Exception as exc:
                    print(f"Caption upload skipped for {code}: {exc}")
