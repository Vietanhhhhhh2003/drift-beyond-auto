"""Generate high-CTR 1280x720 YouTube Thumbnails for Drift Beyond episodes."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from nasa_fetcher import fetch_nasa_media

THUMB_W = 1280
THUMB_H = 720


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for path in (
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _wrap_all_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> list[str]:
    words = text.upper().split()
    lines: list[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        bb = draw.textbbox((0, 0), test, font=font)
        if bb[2] - bb[0] <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _fit_headline(
    draw: ImageDraw.ImageDraw, text: str, max_w: int = 780, max_lines: int = 3
) -> tuple[ImageFont.ImageFont | ImageFont.FreeTypeFont, list[str]]:
    """Pick the largest font size where the entire headline fits within `max_lines` without cutting words."""
    for size in (78, 70, 64, 58, 52, 46):
        font = _load_font(size)
        lines = _wrap_all_lines(draw, text, font, max_w)
        if len(lines) <= max_lines:
            return font, lines
    font = _load_font(44)
    return font, _wrap_all_lines(draw, text, font, max_w)[:4]


def generate_thumbnail(episode_path: Path, out_dir: Path) -> Path:
    data = json.loads(episode_path.read_text(encoding="utf-8-sig"))
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", episode_path.stem).strip("_")
    channel_name = str(data.get("channel_name", "Drift Beyond")).strip()
    thumb_text = data.get("thumbnail_text") or data["title"].split("(")[0].strip()

    cache_dir = out_dir.parent / "assets_cache"
    bg_query = data.get("thumbnail_query") or data["scenes"][0]["query"]
    bg_path, _ = fetch_nasa_media(bg_query, "image", cache_dir)

    with Image.open(bg_path).convert("RGB") as src:
        # Cover-resize to 1280x720
        scale = max(THUMB_W / src.width, THUMB_H / src.height)
        nw, nh = int(src.width * scale), int(src.height * scale)
        resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
        left = (nw - THUMB_W) // 2
        top = (nh - THUMB_H) // 2
        bg = resized.crop((left, top, left + THUMB_W, top + THUMB_H))

    bg = ImageEnhance.Contrast(bg).enhance(1.18)
    bg = ImageEnhance.Color(bg).enhance(1.15)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=2.0))
    base = bg.convert("RGBA")

    # Left-to-right dark gradient for crisp text readability while keeping right side vivid
    grad = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for x in range(THUMB_W):
        ratio = max(0.0, 1.0 - x / (THUMB_W * 0.68))
        alpha = int(195 * (ratio ** 1.35))
        gdraw.line((x, 0, x, THUMB_H), fill=(5, 8, 18, alpha))
    base = Image.alpha_composite(base, grad)

    draw = ImageDraw.Draw(base)

    # Top-left channel badge
    if channel_name:
        badge_font = _load_font(28)
        badge_text = channel_name.upper()
        bb = draw.textbbox((0, 0), badge_text, font=badge_font)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        draw.rounded_rectangle(
            [56, 48, 56 + bw + 34, 48 + bh + 20],
            radius=10,
            fill=(15, 25, 48, 220),
            outline=(100, 195, 255, 220),
            width=2,
        )
        draw.text((73, 56), badge_text, font=badge_font, fill=(220, 240, 255, 255))

    # Main bold headline on the left half (auto-sized so words are never cut off)
    head_font, lines = _fit_headline(draw, thumb_text, max_w=780, max_lines=3)
    y = 165
    for idx, line in enumerate(lines):
        # Last line highlighted in bright amber/gold for CTR
        color = (255, 208, 70, 255) if idx == len(lines) - 1 else (248, 250, 255, 255)
        draw.text((61, y + 5), line, font=head_font, fill=(0, 0, 0, 230))
        draw.text((56, y), line, font=head_font, fill=color)
        bb = draw.textbbox((0, 0), line, font=head_font)
        y += (bb[3] - bb[1]) + 20

    # Short descriptive subtitle below headline
    sub_text = data.get("thumbnail_subtitle") or data.get("description", "").split(".")[0].strip()
    if sub_text:
        sub_font = _load_font(30)
        sub_words = sub_text.split()
        sub_lines: list[str] = []
        cur = ""
        for w in sub_words:
            test = f"{cur} {w}".strip()
            if draw.textbbox((0, 0), test, font=sub_font)[2] <= 720:
                cur = test
            else:
                if cur:
                    sub_lines.append(cur)
                cur = w
        if cur:
            sub_lines.append(cur)
        y += 14
        for sline in sub_lines[:2]:
            draw.text((58, y + 2), sline, font=sub_font, fill=(0, 0, 0, 210))
            draw.text((56, y), sline, font=sub_font, fill=(195, 222, 255, 245))
            sb = draw.textbbox((0, 0), sline, font=sub_font)
            y += (sb[3] - sb[1]) + 10

    # Subtle bottom-right mascot badge
    mx, my = THUMB_W - 125, THUMB_H - 135
    draw.ellipse((mx - 65, my - 65, mx + 65, my + 65), fill=(10, 18, 38, 200), outline=(100, 195, 255, 200), width=3)
    draw.ellipse((mx - 34, my - 36, mx + 34, my + 32), fill=(240, 246, 255, 255), outline=(100, 175, 255, 255), width=2)
    draw.rounded_rectangle((mx - 24, my - 22, mx + 24, my + 16), radius=12, fill=(14, 22, 44, 255))
    draw.ellipse((mx - 14, my - 10, mx - 5, my + 1), fill=(130, 235, 255, 255))
    draw.ellipse((mx + 5, my - 10, mx + 14, my + 1), fill=(130, 235, 255, 255))

    out_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = out_dir / f"{slug}_thumbnail.jpg"
    base.convert("RGB").save(out_jpg, "JPEG", quality=93, optimize=True)
    print(f"Created thumbnail -> {out_jpg}")
    return out_jpg


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a 1280x720 YouTube thumbnail from episode JSON.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode JSON.")
    parser.add_argument("--out", default=Path("D:/yt-space-auto/output"), type=Path, help="Output folder.")
    args = parser.parse_args()
    generate_thumbnail(args.episode, args.out)


if __name__ == "__main__":
    main()
