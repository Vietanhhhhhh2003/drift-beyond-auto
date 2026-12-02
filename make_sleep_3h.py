"""Build an ultra-fast 3-hour Black Screen Space Sleep Documentary from queued/done JSONs."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from ambient_gen import generate_space_ambient
from build_video import get_media_duration, run_cmd, synthesize_tts

WIDTH = 1280
HEIGHT = 720
FPS = 10  # Low framerate for dim/black-screen sleep videos = fast render & tiny file size


def create_dim_starfield(out_png: Path) -> Path:
    img = Image.new("RGB", (WIDTH, HEIGHT), (2, 3, 8))
    draw = ImageDraw.Draw(img)
    # Very faint, eye-friendly stars for dark room sleep playback
    import random
    rng = random.Random(42)
    for _ in range(140):
        x = rng.randint(0, WIDTH - 1)
        y = rng.randint(0, HEIGHT - 1)
        b = rng.randint(35, 95)
        draw.point((x, y), fill=(b, b, min(115, b + 15)))
    img.save(out_png, "PNG")
    return out_png


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a 3-hour Black Screen Space Sleep video.")
    parser.add_argument("--out", type=Path, default=Path("D:/yt-space-auto/output/sleep_3h_black_screen.mp4"))
    parser.add_argument("--hours", type=float, default=3.0)
    args = parser.parse_args()

    base = Path(__file__).resolve().parent
    done_files = sorted((base / "queue" / "done").glob("day*.json"))
    if not done_files:
        done_files = sorted((base / "queue").glob("day*.json"))[:5]

    work = base / "work" / "sleep_3h"
    work.mkdir(parents=True, exist_ok=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    bg_png = create_dim_starfield(work / "dim_bg.png")

    narrations: list[str] = []
    for f in done_files[:6]:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        for sc in d.get("scenes", []):
            narrations.append(sc["narration"])

    speech_mp3s: list[Path] = []
    for idx, text in enumerate(narrations, start=1):
        mp3 = work / f"part_{idx:03d}.mp3"
        srt = work / f"part_{idx:03d}.srt"
        if not mp3.is_file():
            asyncio.run(synthesize_tts(text, "en-US-AndrewNeural", "-13%", mp3, srt))
        speech_mp3s.append(mp3)

    concat_audio = work / "audio_list.txt"
    concat_audio.write_text("\n".join(f"file '{p.name}'" for p in speech_mp3s), encoding="utf-8")
    base_voice = work / "base_voice.mp3"
    run_cmd([ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_audio), "-c", "copy", str(base_voice)])

    base_dur = get_media_duration(ffmpeg_exe, base_voice)
    target_dur = args.hours * 3600.0
    ambient_wav = generate_space_ambient(work / "ambient.wav", min(target_dur, base_dur + 5.0))

    # Mix one loop of voice + ambient, then stream_loop to target hours with dim starfield
    mixed_loop = work / "mixed_loop.m4a"
    run_cmd([
        ffmpeg_exe, "-y",
        "-i", str(base_voice),
        "-i", str(ambient_wav),
        "-filter_complex", "[1:a]volume=0.16[amb];[0:a][amb]amix=inputs=2:duration=first[aout]",
        "-map", "[aout]", "-c:a", "aac", "-b:a", "128k",
        str(mixed_loop),
    ])

    run_cmd([
        ffmpeg_exe, "-y",
        "-loop", "1", "-framerate", str(FPS), "-i", str(bg_png),
        "-stream_loop", "-1", "-i", str(mixed_loop),
        "-t", f"{target_dur:.1f}",
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-crf", "28", "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        str(args.out),
    ])

    week_tag = datetime.now(timezone.utc).strftime("%Y-W%W")
    meta = args.out.with_name(f"{args.out.stem}_youtube_meta.txt")
    meta.write_text(
        f"TITLE:\n{int(args.hours)} Hours of Calm Space & Deep Sea Documentaries for Deep Sleep (Black Screen • {week_tag})\n\n"
        "DESCRIPTION:\nDrift into deep sleep with 3 hours of calm, ad-gentle space and deep-sea documentaries on a dim black screen designed for dark bedrooms.\n\n"
        "TAGS:\nsleep documentary, black screen space documentary, space for sleep, deep sea sleep, astronomy sleep, drift beyond\n",
        encoding="utf-8",
    )

    thumb = args.out.with_name(f"{args.out.stem}_thumbnail.jpg")
    timg = Image.open(bg_png).convert("RGB")
    tdraw = ImageDraw.Draw(timg)
    font_big = ImageFont.load_default()
    font_sub = ImageFont.load_default()
    for fp in (
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(fp).is_file():
            font_big = ImageFont.truetype(fp, 72)
            font_sub = ImageFont.truetype(fp, 32)
            break
    tdraw.text((80, 210), f"{int(args.hours)} HOURS", font=font_big, fill=(255, 208, 70))
    tdraw.text((80, 295), "BLACK SCREEN SLEEP", font=font_big, fill=(245, 248, 255))
    tdraw.text((80, 395), "Calm Space & Deep Sea Documentaries • Eye-Friendly Dark Screen", font=font_sub, fill=(165, 210, 255))
    timg.save(thumb, "JPEG", quality=92)
    print(f"Created {args.hours}h Black Screen Sleep Video -> {args.out}")


if __name__ == "__main__":
    main()
