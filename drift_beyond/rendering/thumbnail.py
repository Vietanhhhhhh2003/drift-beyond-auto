"""Generate high-CTR 1280x720 YouTube Thumbnails for Drift Beyond episodes."""

from __future__ import annotations
from drift_beyond.domain.schemas import load_episode
from drift_beyond.paths import PROJECT_ROOT


import argparse
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from drift_beyond.infrastructure.media import fetch_nasa_media, selected_media_source
from drift_beyond.infrastructure.runtime_state import atomic_json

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


def _wrap_all_lines(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont | ImageFont.FreeTypeFont, max_w: int, uppercase: bool = True
) -> list[str]:
    words = (text.upper() if uppercase else text).split()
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
    draw: ImageDraw.ImageDraw, text: str, max_w: int = 760, max_lines: int = 2
) -> tuple[ImageFont.ImageFont | ImageFont.FreeTypeFont, list[str]]:
    """Pick the largest font size where a punchy 2-5 word headline fits cleanly in 1-2 lines."""
    for size in (104, 94, 84, 74, 66, 58):
        font = _load_font(size)
        lines = _wrap_all_lines(draw, text, font, max_w)
        if len(lines) <= max_lines:
            return font, lines
    font = _load_font(54)
    return font, _wrap_all_lines(draw, text, font, max_w)[:3]


def generate_thumbnail(episode_path: Path, out_dir: Path, *, cache_dir: Path | None = None) -> Path:
    data = load_episode(episode_path)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", episode_path.stem).strip("_")
    channel_name = str(data.get("channel_name", "Drift Beyond")).strip()
    thumb_text = (
        data.get("thumbnail_text")
        or data.get("short_hook")
        or data["title"].split("(")[0].strip()
    )

    if cache_dir is None:
        cache_dir = out_dir.parent / "assets_cache"
    bg_query = data.get("thumbnail_query") or data["scenes"][0]["query"]
    last_light = data.get("series") == "the_last_light"
    bg_path, _ = fetch_nasa_media(bg_query, "image", cache_dir,
                                 **({"strict": True, "require_source": True} if last_light else {}))

    with Image.open(bg_path).convert("RGB") as src:
        # Cover-resize to 1280x720
        scale = max(THUMB_W / src.width, THUMB_H / src.height)
        nw, nh = int(src.width * scale), int(src.height * scale)
        resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
        left = (nw - THUMB_W) // 2
        top = (nh - THUMB_H) // 2
        bg = resized.crop((left, top, left + THUMB_W, top + THUMB_H))

    # Keep background crisp and vivid for mobile CTR (no blur)
    bg = ImageEnhance.Contrast(bg).enhance(1.26)
    bg = ImageEnhance.Color(bg).enhance(1.22)
    base = bg.convert("RGBA")

    # Left-to-right dark gradient for crisp text readability while keeping right side vivid
    grad = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for x in range(THUMB_W):
        ratio = max(0.0, 1.0 - x / (THUMB_W * 0.64))
        alpha = int(205 * (ratio ** 1.35))
        gdraw.line((x, 0, x, THUMB_H), fill=(4, 7, 16, alpha))
    base = Image.alpha_composite(base, grad)

    draw = ImageDraw.Draw(base)

    # Top-left channel badge
    if channel_name:
        badge_font = _load_font(26)
        badge_text = channel_name.upper()
        bb = draw.textbbox((0, 0), badge_text, font=badge_font)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        draw.rounded_rectangle(
            [56, 48, 56 + bw + 34, 48 + bh + 18],
            radius=10,
            fill=(12, 22, 44, 225),
            outline=(100, 195, 255, 230),
            width=2,
        )
        draw.text((73, 55), badge_text, font=badge_font, fill=(225, 242, 255, 255))

    # Massive 1-2 line headline on the left with thick black stroke for mobile readability
    head_font, lines = _fit_headline(draw, thumb_text, max_w=760, max_lines=2)
    line_heights = [draw.textbbox((0, 0), ln, font=head_font)[3] - draw.textbbox((0, 0), ln, font=head_font)[1] for ln in lines]
    total_h = sum(line_heights) + max(0, len(lines) - 1) * 20
    y = max(160, (THUMB_H - total_h) // 2 - 15)
    for idx, line in enumerate(lines):
        color = (255, 212, 65, 255) if idx == len(lines) - 1 else (250, 252, 255, 255)
        draw.text(
            (56, y),
            line,
            font=head_font,
            fill=color,
            stroke_width=4,
            stroke_fill=(5, 8, 18, 245),
        )
        y += line_heights[idx] + 20

    # Clean bottom-left accent pill (replaces cluttered multi-line subtitle)
    pill_font = _load_font(24)
    pill_text = "CALM DOCUMENTARY • SLEEP & STUDY"
    pb = draw.textbbox((0, 0), pill_text, font=pill_font)
    pw, ph = pb[2] - pb[0], pb[3] - pb[1]
    py = THUMB_H - ph - 66
    draw.rounded_rectangle(
        [56, py, 56 + pw + 30, py + ph + 18],
        radius=8,
        fill=(10, 18, 36, 210),
        outline=(255, 212, 65, 180),
        width=2,
    )
    draw.text((71, py + 8), pill_text, font=pill_font, fill=(240, 246, 255, 255))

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
    atomic_json(out_jpg.with_suffix(".source.json"), {
        "query": bg_query, "source": bg_path.name, **selected_media_source(bg_path),
    })
    return out_jpg


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a 1280x720 YouTube thumbnail from episode JSON.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode JSON.")
    parser.add_argument("--out", default=PROJECT_ROOT / "output", type=Path, help="Output folder.")
    args = parser.parse_args()
    generate_thumbnail(args.episode, args.out)


if __name__ == "__main__":
    main()
