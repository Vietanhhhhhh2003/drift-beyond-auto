"""Build a 3-hour eye-friendly animated Sleep Documentary with channel branding & part indicators."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from ambient_gen import generate_space_ambient
from build_video import format_yt_timestamp, get_media_duration, run_cmd, synthesize_tts
from mascot_gen import ensure_space_mascot

WIDTH = 1280
HEIGHT = 720
FPS = 10  # Low framerate for dim/black-screen sleep videos = fast render & tiny file size


def _load_font(size: int, bold: bool = True) -> ImageFont.ImageFont:
    candidates = (
        ("C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if bold
        else ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    )
    for fp in candidates:
        if Path(fp).is_file():
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def _clean_episode_title(raw_title: str) -> str:
    title = re.sub(r"\s*\([^)]*documentary[^)]*\)\s*$", "", raw_title, flags=re.IGNORECASE).strip()
    return title or raw_title.strip()


def create_dim_animated_base(ffmpeg_exe: str, cache_dir: Path, work_dir: Path) -> Path:
    """Render an 8-second seamlessly looping dim starfield + subtle mascot + DRIFT BEYOND watermark."""
    frames_dir = work_dir / "_dim_frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir, ignore_errors=True)
    frames_dir.mkdir(parents=True, exist_ok=True)

    duration_sec = 8
    total_frames = duration_sec * FPS
    rng = random.Random(42)
    # (x0, y0, vx, vy, radius, base_brightness, phase)
    stars = [
        (
            rng.uniform(0, WIDTH),
            rng.uniform(0, HEIGHT),
            rng.uniform(-6.0, -1.5),
            rng.uniform(-1.5, 1.5),
            rng.choice((1, 1, 1, 2)),
            rng.randint(35, 95),
            rng.uniform(0, math.tau),
        )
        for _ in range(130)
    ]

    for idx in range(total_frames):
        t = idx / FPS
        # Subtle dark breathing background (eye-friendly for dark rooms)
        pulse = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / duration_sec)
        bg = (2, int(3 + pulse * 2), int(8 + pulse * 4))
        img = Image.new("RGB", (WIDTH, HEIGHT), bg)
        draw = ImageDraw.Draw(img)

        for x0, y0, vx, vy, r, base_b, phase in stars:
            # Seamless 8s wrap-around drift
            x = (x0 + vx * t) % WIDTH
            y = (y0 + vy * t) % HEIGHT
            twinkle = 0.72 + 0.28 * math.sin(2.0 * math.pi * t / duration_sec + phase)
            b = int(base_b * twinkle)
            color = (b, b, min(125, b + 18))
            if r == 1:
                draw.point((int(x), int(y)), fill=color)
            else:
                draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill=color)

        img.save(frames_dir / f"f_{idx:04d}.png", "PNG")

    raw_base = work_dir / "dim_stars_loop.mp4"
    run_cmd([
        ffmpeg_exe, "-y",
        "-framerate", str(FPS),
        "-i", str(frames_dir / "f_%04d.png"),
        "-c:v", "libx264", "-preset", "ultrafast", "-g", str(FPS), "-pix_fmt", "yuv420p",
        str(raw_base),
    ])
    shutil.rmtree(frames_dir, ignore_errors=True)

    # Overlay dimmed animated mascot (bottom-right) and subtle DRIFT BEYOND watermark (top-right)
    mascot_mov = ensure_space_mascot(ffmpeg_exe, cache_dir, theme="space")
    wm_png = work_dir / "sleep_watermark.png"
    wm = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    wdraw = ImageDraw.Draw(wm)
    wfont = _load_font(20, bold=True)
    wtext = "DRIFT BEYOND"
    wbbox = wdraw.textbbox((0, 0), wtext, font=wfont)
    wx = WIDTH - (wbbox[2] - wbbox[0]) - 36
    wdraw.text((wx, 28), wtext, font=wfont, fill=(180, 205, 240, 105))
    wm.save(wm_png, "PNG")

    branded_base = work_dir / "dim_branded_loop.mp4"
    run_cmd([
        ffmpeg_exe, "-y",
        "-i", str(raw_base),
        "-stream_loop", "-1", "-i", str(mascot_mov),
        "-loop", "1", "-i", str(wm_png),
        "-filter_complex",
        f"[1:v]fps={FPS},scale=130:-1,colorchannelmixer=rr=0.65:gg=0.68:bb=0.75:aa=0.55[mas];"
        "[0:v][mas]overlay=x='W-w-22':y='H-h-20+4*sin(t*0.785)':shortest=1[v1];"
        "[v1][2:v]overlay=0:0:shortest=1[vout]",
        "-map", "[vout]",
        "-t", f"{duration_sec:.2f}",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", str(FPS), "-crf", "26", "-pix_fmt", "yuv420p",
        str(branded_base),
    ])
    return branded_base


def create_part_overlay_png(part_num: int, total_parts: int, title: str, next_title: str | None, out_png: Path) -> Path:
    """Create a dim, eye-friendly top-left status card showing which part is currently playing."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_lbl = _load_font(15, bold=True)
    font_title = _load_font(21, bold=True)
    font_next = _load_font(14, bold=False)

    disp_title = title if len(title) <= 58 else title[:55].rstrip() + "..."
    lbl_text = f"NOW PLAYING  •  PART {part_num}/{total_parts}"
    next_text = f"Up next: {next_title[:52].rstrip() + ('...' if len(next_title) > 52 else '')}" if next_title else "Sleep Mode • Eye-Friendly Dark Screen"

    b1 = draw.textbbox((0, 0), lbl_text, font=font_lbl)
    b2 = draw.textbbox((0, 0), disp_title, font=font_title)
    b3 = draw.textbbox((0, 0), next_text, font=font_next)
    box_w = min(WIDTH - 120, max(b1[2] - b1[0], b2[2] - b2[0], b3[2] - b3[0]) + 44)
    box_h = 92

    x0, y0 = 32, 26
    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=10,
        fill=(6, 11, 22, 165),
        outline=(75, 115, 170, 90),
        width=1,
    )
    draw.rounded_rectangle([x0 + 8, y0 + 12, x0 + 12, y0 + box_h - 12], radius=2, fill=(100, 165, 235, 150))
    draw.text((x0 + 22, y0 + 11), lbl_text, font=font_lbl, fill=(125, 175, 230, 185))
    draw.text((x0 + 22, y0 + 34), disp_title, font=font_title, fill=(205, 220, 240, 200))
    draw.text((x0 + 22, y0 + 64), next_text, font=font_next, fill=(135, 155, 185, 160))

    img.save(out_png, "PNG")
    return out_png


def build_sleep_3h(out_mp4: Path, hours: float = 3.0) -> Path:
    base = Path(__file__).resolve().parent
    done_files = sorted((base / "queue" / "done").glob("day*.json"))
    if not done_files:
        done_files = sorted((base / "queue").glob("day*.json"))[:6]

    work = base / "work" / "sleep_3h"
    cache_dir = base / "assets_cache"
    work.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    branded_loop = create_dim_animated_base(ffmpeg_exe, cache_dir, work)

    target_dur = hours * 3600.0
    # Collect episode audio parts until we cover target_dur (reusing from start if needed)
    raw_episodes = [json.loads(f.read_text(encoding="utf-8-sig")) for f in done_files]
    episodes: list[tuple[str, list[str]]] = [
        (_clean_episode_title(d.get("title", f"Episode {i}")), [sc["narration"] for sc in d.get("scenes", []) if sc.get("narration")])
        for i, d in enumerate(raw_episodes, start=1)
    ]
    episodes = [(t, n) for t, n in episodes if n]
    if not episodes:
        raise RuntimeError("No episode narrations found in queue/done or queue.")

    # Synthesize each unique episode voice track once
    ep_voices: list[tuple[str, Path, float]] = []
    total_unique_dur = 0.0
    for idx, (ep_title, narrations) in enumerate(episodes, start=1):
        print(f"[TTS {idx}/{len(episodes)}] {ep_title} ({len(narrations)} scenes)")
        speech_mp3s: list[Path] = []
        for s_idx, text in enumerate(narrations, start=1):
            mp3 = work / f"ep{idx:02d}_s{s_idx:03d}.mp3"
            srt = work / f"ep{idx:02d}_s{s_idx:03d}.srt"
            if not mp3.is_file():
                asyncio.run(synthesize_tts(text, "en-US-AndrewNeural", "-13%", mp3, srt))
            speech_mp3s.append(mp3)

        concat_txt = work / f"ep{idx:02d}_audio.txt"
        concat_txt.write_text("\n".join(f"file '{p.name}'" for p in speech_mp3s), encoding="utf-8")
        ep_voice = work / f"ep{idx:02d}_voice.mp3"
        run_cmd([ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(ep_voice)])
        dur = get_media_duration(ffmpeg_exe, ep_voice)
        ep_voices.append((ep_title, ep_voice, dur))
        total_unique_dur += dur
        if total_unique_dur >= target_dur:
            break

    # Build scheduled playlist covering target_dur
    scheduled: list[tuple[str, Path, float]] = []
    acc_dur = 0.0
    ep_cursor = 0
    while acc_dur < target_dur - 1.0:
        ep_title, ep_voice, dur = ep_voices[ep_cursor % len(ep_voices)]
        remaining = target_dur - acc_dur
        use_dur = min(dur, remaining)
        scheduled.append((ep_title, ep_voice, use_dur))
        acc_dur += use_dur
        ep_cursor += 1

    max_part_dur = max(d for _, _, d in scheduled)
    ambient_wav = generate_space_ambient(work / "ambient.wav", max_part_dur + 2.0)

    part_mp4s: list[Path] = []
    chapters_meta: list[str] = []
    current_offset = 0.0
    total_parts = len(scheduled)

    for p_idx, (ep_title, ep_voice, use_dur) in enumerate(scheduled, start=1):
        next_title = scheduled[p_idx][0] if p_idx < total_parts else None
        chapters_meta.append(f"{format_yt_timestamp(current_offset)} Part {p_idx}: {ep_title}")
        print(f"[Part {p_idx}/{total_parts}] {ep_title} ({use_dur:.1f}s)")

        overlay_png = create_part_overlay_png(p_idx, total_parts, ep_title, next_title, work / f"part_ov_{p_idx:02d}.png")
        part_loop = work / f"part_loop_{p_idx:02d}.mp4"
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(branded_loop),
            "-loop", "1", "-i", str(overlay_png),
            "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1[vout]",
            "-map", "[vout]",
            "-c:v", "libx264", "-preset", "ultrafast", "-g", str(FPS), "-crf", "26", "-pix_fmt", "yuv420p",
            str(part_loop),
        ])

        part_mixed = work / f"part_mixed_{p_idx:02d}.m4a"
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(ep_voice),
            "-i", str(ambient_wav),
            "-t", f"{use_dur:.2f}",
            "-filter_complex", "[1:a]volume=0.16[amb];[0:a][amb]amix=inputs=2:duration=first[aout]",
            "-map", "[aout]", "-c:a", "aac", "-b:a", "128k",
            str(part_mixed),
        ])

        part_full = work / f"part_full_{p_idx:02d}.mp4"
        run_cmd([
            ffmpeg_exe, "-y",
            "-stream_loop", "-1", "-i", str(part_loop),
            "-i", str(part_mixed),
            "-t", f"{use_dur:.2f}",
            "-c:v", "copy", "-c:a", "copy",
            str(part_full),
        ])
        part_mp4s.append(part_full)
        current_offset += use_dur

    concat_list = work / "parts_concat.txt"
    concat_list.write_text("\n".join(f"file '{p.name}'" for p in part_mp4s), encoding="utf-8")
    run_cmd([ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(out_mp4)])

    week_tag = datetime.now(timezone.utc).strftime("%Y-W%W")
    meta = out_mp4.with_name(f"{out_mp4.stem}_youtube_meta.txt")
    meta.write_text(
        f"TITLE:\n{int(hours)} Hours of Calm Space & Deep Sea Documentaries for Deep Sleep (Dark Screen • {week_tag})\n\n"
        "DESCRIPTION:\nDrift into deep sleep with 3 hours of calm space and deep-sea documentaries on an eye-friendly animated dark screen designed for dark bedrooms.\n\n"
        "CHAPTERS:\n" + "\n".join(chapters_meta) + "\n\n"
        "TAGS:\nsleep documentary, black screen space documentary, space for sleep, deep sea sleep, astronomy sleep, drift beyond\n",
        encoding="utf-8",
    )

    thumb = out_mp4.with_name(f"{out_mp4.stem}_thumbnail.jpg")
    timg = Image.new("RGB", (WIDTH, HEIGHT), (3, 6, 16))
    tdraw = ImageDraw.Draw(timg)
    rng = random.Random(99)
    for _ in range(180):
        x, y, b = rng.randint(0, WIDTH - 1), rng.randint(0, HEIGHT - 1), rng.randint(50, 140)
        tdraw.point((x, y), fill=(b, b, min(170, b + 25)))
    font_big = _load_font(72, bold=True)
    font_sub = _load_font(30, bold=True)
    font_tag = _load_font(24, bold=True)
    tdraw.text((80, 140), "DRIFT BEYOND • SLEEP EDITION", font=font_tag, fill=(130, 185, 255))
    tdraw.text((80, 210), f"{int(hours)} HOURS", font=font_big, fill=(255, 208, 70))
    tdraw.text((80, 295), "DARK SCREEN SLEEP", font=font_big, fill=(245, 248, 255))
    tdraw.text((80, 395), f"{total_parts} Full Documentaries • Eye-Friendly Animated Night Sky", font=font_sub, fill=(165, 210, 255))
    timg.save(thumb, "JPEG", quality=92)
    print(f"Created {hours}h Animated Sleep Video ({total_parts} parts) -> {out_mp4}")
    return out_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a 3-hour animated Black Screen Space Sleep video.")
    parser.add_argument("--out", type=Path, default=Path("D:/yt-space-auto/output/sleep_3h_black_screen.mp4"))
    parser.add_argument("--hours", type=float, default=3.0)
    args = parser.parse_args()
    build_sleep_3h(args.out, hours=args.hours)


if __name__ == "__main__":
    main()
