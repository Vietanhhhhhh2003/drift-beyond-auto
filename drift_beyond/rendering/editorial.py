"""Restrained documentary graphics and sentence-aligned text cues."""
from pathlib import Path
from math import ceil
from typing import TypedDict
import re

from PIL import Image, ImageDraw, ImageFont

from drift_beyond.domain.subtitles import _parse_srt_time

STYLE_VERSION = "archive-mixed-media-v2"
TRANSITION_SECONDS = 0.25


def footage_plan(duration: float, max_shot: float = 16.0, *, extended_archive: bool = False) -> list[tuple[str, float]]:
    """Equal-length groups of four footage shots and one archive image: 80% by time."""
    if duration <= 0 or max_shot <= 0:
        raise ValueError("Narration and maximum shot durations must be positive")
    if extended_archive:
        groups = ceil(duration / 150)
        step = duration / groups
        return [shot for _ in range(groups) for shot in (("video", step * 0.8), ("image", step * 0.2))]
    groups = ceil(duration / (5 * max_shot))
    count = groups * 5
    return [("image" if (i + 1) % 5 == 0 else "video", duration / count) for i in range(count)]


class SentenceCue(TypedDict):
    text: str
    start: float
    end: float


def sentence_cues(srt_path: Path, *, before: float = 180.0) -> list[SentenceCue]:
    """At most two factual phrases, timed to their spoken sentence, during the opening."""
    from drift_beyond.rendering.documentary import extract_data_callout
    if not srt_path.is_file():
        return []
    cues: list[SentenceCue] = []
    for block in re.split(r"\r?\n\r?\n", srt_path.read_text(encoding="utf-8").strip()):
        lines = block.splitlines()
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        start, end = (_parse_srt_time(t) for t in lines[1].split("-->"))
        text = extract_data_callout(" ".join(lines[2:]))
        end = min(end, start + 5.0, before)
        if text and start >= 8 and end - start >= 2 and (not cues or start >= cues[-1]["end"] + 45):
            cues.append({"text": text, "start": start, "end": end})
            if len(cues) == 2:
                break
    return cues


def text_card(text: str, out_png: Path, *, width: int = 1280, height: int = 720) -> Path:
    """A single quiet line of text, without a flashing badge or extra heading."""
    img = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(img)
    text = " ".join(text.split())
    font = ImageFont.load_default()
    for candidate in ("C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(candidate).is_file():
            font = ImageFont.truetype(candidate, 28)
            break
    while text and draw.textbbox((0, 0), text, font=font)[2] > width - 150:
        text = text[:-1]
    box = draw.textbbox((0, 0), text, font=font)
    x, y = 44, height - 132
    draw.rounded_rectangle((x, y, x + box[2] + 44, y + 55), radius=5, fill=(8, 14, 22, 175))
    draw.line((x, y + 6, x, y + 49), fill=(120, 170, 195, 185), width=2)
    draw.text((x + 20, y + 8), text, font=font, fill=(220, 228, 235, 240))
    img.save(out_png)
    return out_png


def archive_label(out_png: Path, label: str, *, width: int = 1280, height: int = 720) -> Path:
    """An archival caption below the image; never invent a date, provider or measurement."""
    img = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    for candidate in ("C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(candidate).is_file():
            font = ImageFont.truetype(candidate, 18)
            break
    text = " ".join(label.split())
    while text and draw.textbbox((0, 0), text, font=font)[2] > width - 110:
        text = text[:-1]
    draw.line((44, height - 55, 82, height - 55), fill=(115, 165, 195, 190), width=2)
    draw.text((98, height - 66), text, font=font, fill=(195, 208, 220, 225))
    img.save(out_png)
    return out_png
