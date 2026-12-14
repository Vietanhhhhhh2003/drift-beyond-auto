"""Generate YouTube Avatar (800x800) and Channel Banner (2560x1440) for Drift Beyond."""

from __future__ import annotations

from drift_beyond.paths import PROJECT_ROOT

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _load_font(size: int, bold: bool = True) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = (
        ("C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf")
        if bold
        else ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf")
    )
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _draw_starfield(img: Image.Image, seed: int, count: int) -> None:
    rng = random.Random(seed)
    w, h = img.size
    draw = ImageDraw.Draw(img)
    for _ in range(count):
        x = rng.randint(0, w - 1)
        y = rng.randint(0, h - 1)
        b = rng.randint(130, 255)
        r = 1 if rng.random() < 0.85 else 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(b - 10, b, 255))


def create_avatar(out_path: Path) -> Path:
    size = 800
    img = Image.new("RGBA", (size, size), (7, 11, 24, 255))
    _draw_starfield(img, seed=101, count=220)
    draw = ImageDraw.Draw(img)
    cx, cy = size // 2, size // 2

    # Orbital ring glow
    for r, alpha in ((290, 30), (260, 45), (230, 60)):
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(90, 175, 255, alpha), width=4)

    # Planet horizon arc at bottom
    draw.ellipse((cx - 420, cy + 165, cx + 420, cy + 820), fill=(18, 36, 72, 255), outline=(105, 195, 255, 190), width=4)

    # Mini astronaut mascot centered
    bob_y = -20
    # Backpack
    draw.rounded_rectangle((cx - 72, cy + 18 + bob_y, cx + 72, cy + 128 + bob_y), radius=20, fill=(58, 76, 112, 255), outline=(135, 185, 255, 220), width=4)
    # Torso
    draw.rounded_rectangle((cx - 52, cy + 10 + bob_y, cx + 52, cy + 145 + bob_y), radius=26, fill=(236, 243, 255, 255), outline=(105, 170, 255, 255), width=5)
    draw.ellipse((cx - 18, cy + 48 + bob_y, cx + 18, cy + 84 + bob_y), fill=(40, 100, 220, 255))
    # Arms
    draw.line((cx - 52, cy + 40 + bob_y, cx - 105, cy + 75 + bob_y), fill=(236, 243, 255, 255), width=14)
    draw.line((cx + 52, cy + 40 + bob_y, cx + 108, cy - 10 + bob_y), fill=(236, 243, 255, 255), width=14)
    draw.ellipse((cx + 96, cy - 22 + bob_y, cx + 120, cy + 2 + bob_y), fill=(100, 175, 255, 255))
    # Antenna
    draw.line((cx, cy - 155 + bob_y, cx, cy - 195 + bob_y), fill=(185, 215, 255, 255), width=6)
    draw.ellipse((cx - 11, cy - 206 + bob_y, cx + 11, cy - 184 + bob_y), fill=(110, 235, 255, 255))
    # Helmet
    draw.ellipse((cx - 82, cy - 160 + bob_y, cx + 82, cy + 4 + bob_y), fill=(242, 247, 255, 255), outline=(105, 170, 255, 255), width=5)
    draw.rounded_rectangle((cx - 58, cy - 126 + bob_y, cx + 58, cy - 26 + bob_y), radius=28, fill=(13, 22, 46, 255), outline=(95, 205, 255, 220), width=4)
    # Glowing eyes
    draw.ellipse((cx - 34, cy - 92 + bob_y, cx - 14, cy - 68 + bob_y), fill=(130, 235, 255, 255))
    draw.ellipse((cx + 14, cy - 92 + bob_y, cx + 34, cy - 68 + bob_y), fill=(130, 235, 255, 255))

    # Channel text in lower arc
    font = _load_font(48, bold=True)
    text = "DRIFT BEYOND"
    bb = draw.textbbox((0, 0), text, font=font)
    tw = bb[2] - bb[0]
    draw.text(((size - tw) // 2, cy + 225), text, font=font, fill=(235, 245, 255, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, "PNG")
    return out_path


def create_banner(out_path: Path) -> Path:
    w, h = 2560, 1440
    img = Image.new("RGB", (w, h), (6, 10, 22))
    _draw_starfield(img, seed=202, count=700)
    draw = ImageDraw.Draw(img)
    cx, cy = w // 2, h // 2

    # Subtle orbital arcs across safe zone
    draw.ellipse((cx - 950, cy - 320, cx + 950, cy + 900), outline=(45, 95, 175), width=3)
    draw.ellipse((cx - 1200, cy - 450, cx + 1200, cy + 1050), outline=(30, 65, 125), width=2)

    title_font = _load_font(112, bold=True)
    sub_font = _load_font(38, bold=False)

    title = "DRIFT BEYOND"
    subtitle = "CALM SPACE & DEEP SEA DOCUMENTARIES"

    tb = draw.textbbox((0, 0), title, font=title_font)
    sb = draw.textbbox((0, 0), subtitle, font=sub_font)
    tw = tb[2] - tb[0]
    sw = sb[2] - sb[0]

    draw.text(((w - tw) // 2, cy - 82), title, font=title_font, fill=(242, 247, 255))
    draw.text(((w - sw) // 2, cy + 54), subtitle, font=sub_font, fill=(140, 195, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def create_video_watermark_150(out_path: Path) -> Path:
    """Create a 150x150 PNG video watermark for YouTube Studio Branding."""
    size = 150
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = size // 2, size // 2

    # Dark semi-transparent rounded badge so it stays visible on bright or dark scenes
    draw.rounded_rectangle(
        (4, 4, size - 4, size - 4),
        radius=28,
        fill=(10, 16, 34, 215),
        outline=(110, 185, 255, 230),
        width=3,
    )

    # Mini astronaut helmet icon centered
    draw.line((cx, 24, cx, 14), fill=(185, 215, 255, 255), width=3)
    draw.ellipse((cx - 4, 10, cx + 4, 18), fill=(110, 235, 255, 255))
    draw.ellipse((cx - 32, 24, cx + 32, 88), fill=(242, 247, 255, 255), outline=(105, 175, 255, 255), width=3)
    draw.rounded_rectangle((cx - 22, 38, cx + 22, 76), radius=10, fill=(14, 22, 44, 255), outline=(95, 205, 255, 210), width=2)
    draw.ellipse((cx - 13, 50, cx - 5, 60), fill=(130, 235, 255, 255))
    draw.ellipse((cx + 5, 50, cx + 13, 60), fill=(130, 235, 255, 255))

    # Crisp label at bottom
    font = _load_font(20, bold=True)
    label = "DRIFT"
    bb = draw.textbbox((0, 0), label, font=font)
    tw = bb[2] - bb[0]
    draw.text(((size - tw) // 2, 98), label, font=font, fill=(235, 245, 255, 245))

    font_sm = _load_font(13, bold=True)
    sub = "BEYOND"
    sb = draw.textbbox((0, 0), sub, font=font_sm)
    sw = sb[2] - sb[0]
    draw.text(((size - sw) // 2, 121), sub, font=font_sm, fill=(130, 205, 255, 240))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def main() -> None:
    av = create_avatar(PROJECT_ROOT / "branding" / "avatar_drift_beyond.png")
    bn = create_banner(PROJECT_ROOT / "branding" / "banner_drift_beyond.png")
    wm = create_video_watermark_150(PROJECT_ROOT / "branding" / "video_watermark_150x150.png")
    print(f"Created avatar -> {av}")
    print(f"Created banner -> {bn}")
    print(f"Created 150x150 watermark -> {wm}")


if __name__ == "__main__":
    main()
